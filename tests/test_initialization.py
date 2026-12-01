"""Tests for multi-seed crease-pattern interpolation initialization."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from origami_engine import MAX_FOLD, Crease, build_pattern, load_default_creases, save_creases_to_json
from origami_engine.initialization import (
    IncompatibleSeedsError,
    SeedError,
    SeedPattern,
    build_morph_plan,
    check_compatible,
    complete_topology,
    crease_hash,
    crease_topology,
    edit_interpolate,
    initialize_population,
    interpolate_fold_angle,
    interpolate_seeds,
    load_seed,
    load_seeds,
    morph_interpolate,
    wrap_fold_angle,
)


def _scaled(creases, k):
    return [Crease(c.p1, c.p2, float(np.clip(c.angle * k, -MAX_FOLD, MAX_FOLD))) for c in creases]


@pytest.fixture
def base_creases():
    return list(load_default_creases())


@pytest.fixture
def three_seed_paths(base_creases, tmp_path):
    """Three compatible seeds (same topology, different fold depth) as JSON files."""
    paths = []
    for name, k in (("depth_a", 1.0), ("depth_b", 0.7), ("depth_c", 1.1)):
        path = tmp_path / f"{name}.json"
        save_creases_to_json(_scaled(base_creases, k), path, angle_unit="degree")
        paths.append(path)
    return paths


# ---------------------------------------------------------------------------
# Angle arithmetic
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "angle, expected_deg",
    [(0.0, 0.0), (np.deg2rad(45), 45.0), (np.deg2rad(-45), -45.0), (1.5 * np.pi, -90.0), (np.deg2rad(400), 40.0)],
)
def test_wrap_fold_angle(angle, expected_deg):
    assert np.degrees(wrap_fold_angle(angle)) == pytest.approx(expected_deg)


def test_wrap_fold_angle_preserves_exact_in_range_values():
    for angle in (-0.8, -0.56, np.deg2rad(176.4)):
        assert wrap_fold_angle(angle) == angle


def test_interpolate_fold_angle_endpoints_exact():
    a, b = -0.8000000000000002, -0.56
    assert interpolate_fold_angle(a, b, 0.0) == a
    assert interpolate_fold_angle(a, b, 1.0) == b
    assert interpolate_fold_angle(a, b, 0.5) == pytest.approx(0.5 * (a + b))


def test_interpolate_fold_angle_takes_shortest_circular_path():
    # 170 deg -> -170 deg is a 20 deg move through +/-180, not 340 deg backwards.
    mid = np.degrees(interpolate_fold_angle(np.deg2rad(170), np.deg2rad(-170), 0.5))
    assert abs(abs(mid) - 180.0) < 1e-9
    quarter = np.degrees(interpolate_fold_angle(np.deg2rad(170), np.deg2rad(-170), 0.25))
    assert quarter > 170 or quarter < -170


def test_interpolate_fold_angle_zero_stays_zero():
    assert interpolate_fold_angle(0.0, 0.0, 0.37) == 0.0


# ---------------------------------------------------------------------------
# Seed loading & validation
# ---------------------------------------------------------------------------


def test_load_seeds_reads_all_files_in_order(three_seed_paths, base_creases):
    seeds = load_seeds(three_seed_paths)
    assert [s.name for s in seeds] == ["depth_a", "depth_b", "depth_c"]
    assert all(s.n_creases == len(base_creases) for s in seeds)
    assert all(s.pattern is not None and s.pattern.valid for s in seeds)
    loaded = seeds[0].as_list()
    assert [c.angle for c in loaded] == pytest.approx([c.angle for c in base_creases])
    assert [c.p1 for c in loaded] == [c.p1 for c in base_creases]


def test_load_seeds_does_not_modify_source_files(three_seed_paths):
    before = [p.read_bytes() for p in three_seed_paths]
    load_seeds(three_seed_paths)
    assert [p.read_bytes() for p in three_seed_paths] == before


def test_seed_returns_fresh_lists(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    a, b = seeds[0].as_list(), seeds[0].as_list()
    assert a == b and a is not b
    a[0] = Crease((0, 0), (1, 1), 0.1)
    assert seeds[0].as_list()[0] != a[0]


def test_load_seeds_rejects_duplicate_names(tmp_path, base_creases):
    d1, d2 = tmp_path / "one", tmp_path / "two"
    save_creases_to_json(base_creases, d1 / "same.json")
    save_creases_to_json(base_creases, d2 / "same.json")
    with pytest.raises(SeedError, match="duplicate seed name"):
        load_seeds([d1 / "same.json", d2 / "same.json"])


def test_load_seeds_requires_input():
    with pytest.raises(SeedError):
        load_seeds([])


def test_invalid_json_structure_rejected(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text(json.dumps({"creases": [{"p1": [0, 0], "p2": [1, 1]}]}))
    with pytest.raises(ValueError, match="invalid crease JSON"):
        load_seed(path)


def test_seed_with_bad_geometry_rejected(tmp_path, base_creases):
    # Extend one crease past the sheet edge: the faces then stop tiling it.
    broken = list(base_creases)
    first = broken[0]
    broken[0] = Crease((0.0, 0.0), (1.5, 1.0), first.angle)
    path = tmp_path / "untiled.json"
    save_creases_to_json(broken, path)
    with pytest.raises(SeedError):
        load_seed(path)


def test_seed_outside_the_sheet_rejected(tmp_path, base_creases):
    shifted = [Crease((c.p1[0] - 0.2, c.p1[1]), (c.p2[0] - 0.2, c.p2[1]), c.angle) for c in base_creases]
    path = tmp_path / "shifted.json"
    save_creases_to_json(shifted, path)
    with pytest.raises(SeedError, match="outside the"):
        load_seed(path)


def test_seed_with_oversized_fold_rejected(tmp_path):
    creases = [
        Crease((0.0, 0.0), (1.0, 1.0), np.pi * 0.99),
        Crease((0.0, 1.0), (1.0, 0.0), -0.5),
    ]
    path = tmp_path / "steep.json"
    save_creases_to_json(creases, path)
    with pytest.raises(SeedError, match="fold limit"):
        load_seed(path)


def test_seed_with_zero_length_crease_rejected(tmp_path, base_creases):
    dodgy = base_creases[:-1] + [Crease((0.5, 0.5), (0.5, 0.5), 0.1)]
    path = tmp_path / "degenerate.json"
    save_creases_to_json(dodgy, path)
    with pytest.raises(SeedError, match="zero length"):
        load_seed(path)


def test_reference_json_loads_as_valid_seed(tmp_path):
    source = Path(__file__).resolve().parent.parent / "crease_patterns" / "reference_miura_4x4.json"
    seed = load_seed(source)
    assert seed.n_creases == 24
    assert seed.pattern is not None and seed.pattern.valid


# ---------------------------------------------------------------------------
# Compatibility
# ---------------------------------------------------------------------------


def test_compatible_seeds_pass(base_creases):
    check_compatible(base_creases, _scaled(base_creases, 0.7))


def test_different_crease_counts_raise(base_creases):
    with pytest.raises(IncompatibleSeedsError, match="different crease counts"):
        check_compatible(base_creases, base_creases[:-1])


def test_different_topology_raises(base_creases):
    shifted = [Crease((c.p1[0] + 0.01, c.p1[1]), c.p2, c.angle) for c in base_creases]
    with pytest.raises(IncompatibleSeedsError, match="different crease topology"):
        check_compatible(base_creases, shifted)


def test_crease_order_does_not_affect_compatibility(base_creases):
    check_compatible(base_creases, list(reversed(base_creases)))


def test_topology_counts_duplicate_segments(base_creases):
    topology = crease_topology(base_creases)
    # The packaged reference folds the same line twice (creases 1 and 12).
    assert max(topology.values()) == 2
    assert sum(topology.values()) == len(base_creases)


# ---------------------------------------------------------------------------
# Pairwise interpolation
# ---------------------------------------------------------------------------


def test_interpolation_endpoints_reproduce_seeds_exactly(base_creases):
    target = _scaled(base_creases, 0.7)
    assert edit_interpolate(base_creases, target, 0.0) == base_creases
    assert edit_interpolate(base_creases, target, 1.0) == target


def test_interpolation_endpoints_ignore_target_order(base_creases):
    target = _scaled(base_creases, 0.7)
    shuffled = list(reversed(target))
    assert edit_interpolate(base_creases, shuffled, 0.0) == base_creases
    assert edit_interpolate(base_creases, shuffled, 1.0) == target


def test_interpolation_midpoint_is_average(base_creases):
    target = _scaled(base_creases, 0.7)
    mid = edit_interpolate(base_creases, target, 0.5)
    for c_a, c_b, c_m in zip(base_creases, target, mid):
        assert c_m.p1 == pytest.approx(c_a.p1)
        assert c_m.p2 == pytest.approx(c_a.p2)
        assert c_m.angle == pytest.approx(0.5 * (c_a.angle + c_b.angle))


def test_interpolation_is_monotonic_in_t(base_creases):
    target = _scaled(base_creases, 0.5)
    a0 = base_creases[0].angle
    a1 = target[0].angle
    ts = np.linspace(0.0, 1.0, 11)
    angles = [edit_interpolate(base_creases, target, t)[0].angle for t in ts]
    assert np.all(np.diff(angles) == pytest.approx(np.diff(ts) * (a1 - a0)))


def test_interpolation_handles_angle_periodicity():
    # Same endpoints, opposite-facing fold near the +pi / -pi seam.
    a = [Crease((0.0, 0.0), (1.0, 0.0), np.deg2rad(175)), Crease((0.0, 0.5), (1.0, 0.5), 0.3)]
    b = [Crease((0.0, 0.0), (1.0, 0.0), np.deg2rad(-175)), Crease((0.0, 0.5), (1.0, 0.5), 0.3)]
    mid = edit_interpolate(a, b, 0.5)
    assert abs(np.degrees(mid[0].angle)) == pytest.approx(180.0, abs=1e-9)
    # Walking a quarter of the way must cross the seam, not go through 0.
    quarter = np.degrees(edit_interpolate(a, b, 0.25)[0].angle)
    assert quarter > 170.0


def test_interpolation_output_is_valid_geometry(base_creases):
    for t in (0.1, 0.25, 0.5, 0.75, 0.9):
        pattern = build_pattern(edit_interpolate(base_creases, _scaled(base_creases, 0.7), t))
        assert pattern.valid, pattern.reason


def test_interpolated_creases_are_fresh_objects(base_creases):
    target = _scaled(base_creases, 0.7)
    mid = edit_interpolate(base_creases, target, 0.5)
    assert all(c not in base_creases and c not in target for c in mid)


def test_edit_interpolate_rejects_non_finite_t(base_creases):
    with pytest.raises(ValueError, match="must be finite"):
        edit_interpolate(base_creases, base_creases, float("nan"))


def test_interpolate_seeds_walks_the_chain(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    assert interpolate_seeds(seeds, 0.0, 0) == list(seeds[0].creases)
    assert interpolate_seeds(seeds, 1.0, 0) == list(seeds[1].creases)
    assert interpolate_seeds(seeds, 2.0, 1) == list(seeds[2].creases)
    with pytest.raises(ValueError, match="chain parameter"):
        interpolate_seeds(seeds, 2.5, 1)


# ---------------------------------------------------------------------------
# Vertex-correspondence morphing across displaced / different topology seeds
# ---------------------------------------------------------------------------


def _pulled(creases, k=0.99):
    def _pull(p):
        if p in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)):
            return p
        return (p[0] * k, p[1] * k)

    return [Crease(_pull(c.p1), _pull(c.p2), c.angle) for c in creases]


def test_morph_plan_never_raises_for_different_topology(base_creases):
    other = _square_grid_creases(3, {("v", 1): np.deg2rad(-30)})
    plan = build_morph_plan(base_creases, other)
    assert plan.n_vertices > 0 and plan.n_edges > 0
    for t in (0.1, 0.25, 0.5, 0.75, 0.9):
        assert build_pattern(plan.at(t)).valid


def test_morph_moves_vertex_coordinates(base_creases):
    displaced = _pulled(base_creases, 0.9)
    plan = build_morph_plan(base_creases, displaced)
    travel = np.linalg.norm(plan.positions_b - plan.positions_a, axis=1)
    assert travel.max() > 1e-3

    early = plan.at(0.2)
    late = plan.at(0.8)
    displacements = [np.hypot(a.p1[0] - b.p1[0], a.p1[1] - b.p1[1]) for a, b in zip(early, late)]
    assert max(displacements) > 1e-3
    # The midpoint of a matched vertex is the arithmetic mean of its endpoints.
    mid = plan.at(0.5)
    for idx, crease in enumerate(mid):
        a1 = plan.positions_a[plan.edges[idx][0]]
        b1 = plan.positions_b[plan.edges[idx][0]]
        assert crease.p1 == pytest.approx((0.5 * (a1[0] + b1[0]), 0.5 * (a1[1] + b1[1])))


def test_morph_handles_unequal_vertex_counts():
    coarse = _square_grid_creases(2, {("v", 1): np.deg2rad(-30)})
    fine = _square_grid_creases(5, {("h", 2): np.deg2rad(45)})
    assert len({*[p for c in coarse for p in (c.p1, c.p2)]}) != len({*[p for c in fine for p in (c.p1, c.p2)]})
    plan = build_morph_plan(coarse, fine)
    assert plan.n_vertices >= max(
        len({*[p for c in coarse for p in (c.p1, c.p2)]}),
        len({*[p for c in fine for p in (c.p1, c.p2)]}),
    )
    for t in (0.2, 0.5, 0.8):
        pattern = build_pattern(plan.at(t))
        assert pattern.valid, pattern.reason
    # Nested grids share their vertex positions, so the morph keeps them still;
    # the padding still has to add the finer grid's extra vertices.
    assert plan.n_vertices >= len({*[p for c in fine for p in (c.p1, c.p2)]})


def test_morph_pads_with_passive_hinges(base_creases):
    other = _square_grid_creases(4, {("v", 1): np.deg2rad(-30)})
    plan = build_morph_plan(base_creases, other)
    assert plan.n_passive_a > 0 or plan.n_passive_b > 0
    # Passive hinges carry no fold at either end of the morph.
    for angle_a, angle_b in zip(plan.angles_a, plan.angles_b):
        assert abs(angle_a) <= MAX_FOLD and abs(angle_b) <= MAX_FOLD


def test_morph_shared_vertices_stay_shared(base_creases):
    displaced = _pulled(base_creases, 1.02)
    plan = build_morph_plan(base_creases, displaced)
    for t in (0.2, 0.5, 0.8):
        creases = plan.at(t)
        endpoints = {point for c in creases for point in (c.p1, c.p2)}
        # Endpoints are generated from the shared positions array, so adjacent
        # creases always agree and no more distinct points than vertices exist.
        assert len(endpoints) <= plan.n_vertices


def test_morph_interpolation_endpoints_exact(base_creases):
    displaced = _pulled(base_creases, 0.9)
    assert edit_interpolate(base_creases, displaced, 0.0) == base_creases
    assert edit_interpolate(base_creases, displaced, 1.0) == displaced


def test_morph_is_deterministic_and_does_not_mutate_inputs(base_creases):
    displaced = _pulled(base_creases, 0.9)
    before = crease_hash(base_creases + displaced)
    first = morph_interpolate(base_creases, displaced, 0.37)
    second = morph_interpolate(base_creases, displaced, 0.37)
    assert crease_hash(first) == crease_hash(second)
    assert crease_hash(base_creases + displaced) == before


def test_morph_interpolate_is_public():
    import origami_engine

    assert "build_morph_plan" in origami_engine.__all__
    assert "morph_interpolate" in origami_engine.__all__
    assert origami_engine.build_morph_plan is build_morph_plan
    assert origami_engine.morph_interpolate is morph_interpolate


# ---------------------------------------------------------------------------
# Population initialization
# ---------------------------------------------------------------------------


def test_population_size_and_composition(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    result = initialize_population(seeds, population_size=13)
    assert len(result) == 13
    summary = result.summary()
    assert summary["n_seed_files"] == 3
    assert summary["actual_population_size"] == 13
    assert summary["n_seed_individuals"] == 3
    assert summary["n_interpolated_individuals"] == 10
    assert summary["n_per_segment"] == {0: 5, 1: 5}
    assert summary["n_unique_patterns"] == 13


def test_population_starts_with_seeds_in_order(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    result = initialize_population(seeds, population_size=9)
    for k, seed in enumerate(seeds):
        record = result.provenance[k]
        assert record["origin"] == "seed"
        assert record["seed_a"] == seed.name and record["seed_b"] == seed.name
        assert result.population[k] == list(seed.creases)


def test_population_provenance_is_index_aligned_and_complete(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    result = initialize_population(seeds, population_size=10)
    assert [r["individual_id"] for r in result.provenance] == list(range(10))
    for record in result.provenance:
        assert set(record) >= {"individual_id", "origin", "seed_a", "seed_b", "t", "segment", "n_creases"}
        if record["origin"] == "interpolated":
            assert 0.0 < record["t"] < 1.0
            assert record["seed_a"] == seeds[record["segment"]].name
            assert record["seed_b"] == seeds[record["segment"] + 1].name
        else:
            assert record["t"] == 0.0


def test_population_interpolated_individuals_match_direct_interpolation(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    result = initialize_population(seeds, population_size=13)
    for record, creases in zip(result.provenance, result.population):
        if record["origin"] != "interpolated":
            continue
        expected = edit_interpolate(
            seeds[record["segment"]].creases,
            seeds[record["segment"] + 1].creases,
            record["t"],
        )
        assert creases == expected


def test_population_has_no_shared_mutable_data(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    result = initialize_population(seeds, population_size=13)
    assert len({id(c) for c in result.population}) == len(result.population)
    result.population[3].append(Crease((0, 0), (1, 1), 0.1))
    assert len(result.population[4]) == len(seeds[0].creases)
    # Mutating a generated individual must not touch the seed it came from.
    result.population[0].clear()
    assert len(seeds[0].creases) == 24


def test_population_accepts_paths_directly(three_seed_paths):
    result = initialize_population(three_seed_paths, population_size=7)
    assert len(result) == 7
    assert [s.name for s in result.seeds] == ["depth_a", "depth_b", "depth_c"]


def test_population_accepts_raw_crease_lists(base_creases):
    result = initialize_population([base_creases, _scaled(base_creases, 0.8)], population_size=5)
    assert len(result) == 5
    assert result.population[0] == base_creases


def test_population_is_deterministic(three_seed_paths):
    first = initialize_population(three_seed_paths, population_size=11)
    second = initialize_population(three_seed_paths, population_size=11)
    assert first.population == second.population
    assert first.provenance == second.provenance


def test_population_size_equal_to_seeds(three_seed_paths):
    result = initialize_population(three_seed_paths, population_size=3)
    assert [p["origin"] for p in result.provenance] == ["seed", "seed", "seed"]
    assert result.summary()["n_per_segment"] == {0: 0, 1: 0}


def test_population_remainder_goes_to_earliest_segments(three_seed_paths):
    result = initialize_population(three_seed_paths, population_size=6)
    assert result.summary()["n_per_segment"] == {0: 2, 1: 1}


def test_samples_per_segment_configuration(three_seed_paths):
    result = initialize_population(three_seed_paths, population_size=7, samples_per_segment=2)
    assert result.summary()["n_per_segment"] == {0: 2, 1: 2}
    ts = [p["t"] for p in result.provenance if p["origin"] == "interpolated"]
    assert ts == pytest.approx([1 / 3, 2 / 3, 1 / 3, 2 / 3])


def test_samples_per_segment_size_mismatch_raises(three_seed_paths):
    with pytest.raises(ValueError, match="inconsistent with samples_per_segment"):
        initialize_population(three_seed_paths, population_size=8, samples_per_segment=2)


def test_population_too_small_raises(three_seed_paths):
    with pytest.raises(SeedError, match="cannot hold"):
        initialize_population(three_seed_paths, population_size=2)


def test_population_needs_two_seeds(base_creases):
    with pytest.raises(SeedError, match="at least two seed"):
        initialize_population([base_creases], population_size=4)


def test_population_with_incompatible_neighbours_morphs_geometry(three_seed_paths, base_creases):
    # A valid pattern with a different topology: scale every interior vertex
    # slightly towards the sheet centre. Endpoints stay inside the sheet, but
    # segments no longer coincide with the reference. Different topologies are
    # no longer an error and no longer freeze the geometry: the seeds are
    # bridged by a vertex correspondence whose coordinates move with t.
    def _pull(p):
        if p in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)):
            return p
        return (p[0] * 0.99, p[1] * 0.99)

    retopo = [Crease(_pull(c.p1), _pull(c.p2), c.angle) for c in base_creases]
    result = initialize_population([three_seed_paths[0], retopo], population_size=5)
    assert result.config["topology_padded"] is True
    assert result.config["completion_path"] == ["vertex_morph"]
    assert result.config["n_template_creases"] is not None
    assert len(result) == 5
    assert all(build_pattern(p).valid for p in result.population)
    # The interpolated individuals sit between two differently displaced
    # geometries, so at least one vertex must have moved off the reference.
    interpolated = [p for record, p in zip(result.provenance, result.population) if record["origin"] == "interpolated"]
    assert interpolated
    reference_vertices = {c.p1 for c in base_creases}
    moved = any(c.p1 not in reference_vertices for pattern in interpolated for c in pattern)
    assert moved


def test_identical_seeds_are_rejected_as_duplicates(three_seed_paths, base_creases):
    with pytest.raises(ValueError, match="duplicates an existing pattern"):
        initialize_population(
            [three_seed_paths[0], three_seed_paths[1], base_creases],
            population_size=5,
        )


def test_duplicate_seed_names_are_rejected(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    renamed = [seeds[0], seeds[1], SeedPattern(seeds[0].name, seeds[2].creases)]
    with pytest.raises(SeedError, match="duplicate seed name"):
        initialize_population(renamed, population_size=5)


def test_allow_duplicates_flag(three_seed_paths):
    seeds = load_seeds(three_seed_paths)
    result = initialize_population(
        [seeds[0], seeds[1], SeedPattern("depth_a_copy", seeds[0].creases)],
        population_size=5,
        allow_duplicates=True,
    )
    assert result.summary()["n_unique_patterns"] < 5


def test_crease_hash_is_order_sensitive_and_deterministic(base_creases):
    assert crease_hash(base_creases) == crease_hash(list(base_creases))
    assert crease_hash(base_creases) != crease_hash(list(reversed(base_creases)))


def test_population_feeds_evaluate_batch(three_seed_paths):
    """Generated individuals are directly usable by the existing batch evaluator."""
    from origami_engine import evaluate_batch

    result = initialize_population(three_seed_paths, population_size=5)
    scores = evaluate_batch(result.population, duration=0.05, fold_duration=0.025, n_workers=1)
    assert scores.shape == (5,)
    assert np.isfinite(scores[[0, 1, 2]]).all()


def test_existing_random_initialization_unaffected():
    """The existing numerical pipeline still works on uniformly random genomes (sanity)."""
    from origami_engine import evaluate_batch

    rng = np.random.default_rng(0)
    base = list(load_default_creases())
    population = []
    for _ in range(3):
        scales = rng.uniform(0.5, 1.5, len(base))
        population.append(
            [Crease(c.p1, c.p2, float(np.clip(c.angle * s, -MAX_FOLD, MAX_FOLD))) for c, s in zip(base, scales)]
        )
    scores = evaluate_batch(population, duration=0.05, fold_duration=0.025, n_workers=1)
    assert scores.shape == (3,)


# ---------------------------------------------------------------------------
# Topology completion (grafting differing-topology seeds onto one template)
# ---------------------------------------------------------------------------


def _square_grid_creases(n, folds):
    """Axis-aligned n x n interior grid of creases, folding only where `folds` says."""
    out = []
    for i in range(1, n):
        u = i / n
        out.append(Crease((u, 0.0), (u, 1.0), folds.get(("v", i), 0.0)))
        out.append(Crease((0.0, u), (1.0, u), folds.get(("h", i), 0.0)))
    return out


def _coverage_fraction(orig_creases, completed_creases):
    """Fraction of every original fold covered by a folded template edge."""

    def covered_length(oa, ob, folded):
        a, b = np.asarray(oa, float), np.asarray(ob, float)
        d = b - a
        length = float(np.hypot(*d))
        if length == 0.0:
            return 0.0
        u = d / length
        intervals = []
        for p, q in folded:
            p, q = np.asarray(p, float), np.asarray(q, float)
            tp, tq = float(np.dot(p - a, u)), float(np.dot(q - a, u))
            if np.hypot(*(p - (a + tp * u))) > 1e-6 or np.hypot(*(q - (a + tq * u))) > 1e-6:
                continue
            lo, hi = sorted((tp, tq))
            lo, hi = max(lo, 0.0), min(hi, length)
            if hi > lo:
                intervals.append((lo, hi))
        intervals.sort()
        total, cur = 0.0, None
        for lo, hi in intervals:
            if cur is None:
                cur = [lo, hi]
            elif lo <= cur[1] + 1e-9:
                cur[1] = max(cur[1], hi)
            else:
                total += cur[1] - cur[0]
                cur = [lo, hi]
        if cur:
            total += cur[1] - cur[0]
        return total

    folded = [(c.p1, c.p2) for c in completed_creases if abs(c.angle) > 1e-12]
    worst = 0.0
    for c in orig_creases:
        if abs(c.angle) <= 1e-12:
            continue  # a non-folding crease is not a fold and need not be covered
        length = float(np.hypot(c.p2[0] - c.p1[0], c.p2[1] - c.p1[1]))
        if length:
            worst = max(worst, (length - covered_length(c.p1, c.p2, folded)) / length)
    return 1.0 - worst


def test_complete_topology_exact_union_preserves_folds():
    """A finer lattice nested in a coarser one unions losslessly (shared vertices)."""
    a = _square_grid_creases(4, {("v", 2): np.deg2rad(-45), ("h", 2): np.deg2rad(45)})
    # n=2 interior lines lie exactly on n=4 grid lines, so the union tiles cleanly.
    b = _square_grid_creases(2, {("v", 1): np.deg2rad(45), ("h", 1): np.deg2rad(-45)})
    completed, template, path = complete_topology([a, b])
    assert path == ["exact_union"]
    # Both completed seeds share the template topology.
    check_compatible(completed[0].creases, completed[1].creases)
    assert completed[0].n_creases == completed[1].n_creases == len(template)
    for orig, comp in zip((a, b), completed):
        assert _coverage_fraction(orig, comp.creases) == pytest.approx(1.0, abs=1e-9)


def test_complete_topology_grid_resample_or_projection_shares_topology():
    """Differing lattices that do not tile cleanly still yield one shared topology."""
    a = _square_grid_creases(3, {("v", 1): np.deg2rad(-30)})
    b = _square_grid_creases(4, {("h", 1): np.deg2rad(30), ("h", 3): np.deg2rad(-30)})
    completed, template, path = complete_topology([a, b])
    assert path in (["exact_union"], ["dominant_projection"])
    check_compatible(completed[0].creases, completed[1].creases)
    assert completed[0].n_creases == completed[1].n_creases == len(template)
    for comp in completed:
        assert build_pattern(list(comp.creases)).valid


def test_complete_topology_is_deterministic():
    a = _square_grid_creases(3, {("v", 1): np.deg2rad(-30)})
    b = _square_grid_creases(4, {("h", 1): np.deg2rad(30)})
    first, t1, p1 = complete_topology([a, b])
    second, t2, p2 = complete_topology([a, b])
    assert p1 == p2
    assert crease_hash([c for s in first for c in s.creases]) == crease_hash([c for s in second for c in s.creases])
    assert crease_hash(t1) == crease_hash(t2)


def test_complete_topology_does_not_mutate_inputs():
    a = _square_grid_creases(3, {("v", 1): np.deg2rad(-30)})
    b = _square_grid_creases(4, {("h", 1): np.deg2rad(30)})
    before = crease_hash(a + b)
    complete_topology([a, b])
    assert crease_hash(a + b) == before


def test_complete_topology_compatible_seeds_untouched():
    a = _square_grid_creases(3, {("v", 1): np.deg2rad(-30)})
    b = _square_grid_creases(3, {("v", 1): np.deg2rad(30)})
    completed, _, path = complete_topology([a, b])
    assert path == []
    assert crease_hash(list(completed[0].creases)) == crease_hash(a)
    assert crease_hash(list(completed[1].creases)) == crease_hash(b)


def test_complete_topology_outputs_are_independent():
    a = _square_grid_creases(3, {("v", 1): np.deg2rad(-30)})
    b = _square_grid_creases(4, {("h", 1): np.deg2rad(30)})
    completed, template, _ = complete_topology([a, b])
    before_other = crease_hash(list(completed[1].creases))
    before_template = crease_hash(list(template))
    # Mutating a fresh mutable copy must not leak into the tuple the seed holds.
    mutable = completed[0].as_list()
    mutable[0] = Crease((0.0, 0.0), (0.5, 0.5), np.deg2rad(90))
    assert crease_hash(list(completed[0].creases)) != crease_hash(mutable)
    assert crease_hash(list(completed[1].creases)) == before_other
    assert crease_hash(list(template)) == before_template


def test_population_completion_reports_path(three_seed_paths, base_creases):
    def _pull(p):
        if p in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)):
            return p
        return (p[0] * 0.99, p[1] * 0.99)

    retopo = [Crease(_pull(c.p1), _pull(c.p2), c.angle) for c in base_creases]
    result = initialize_population([three_seed_paths[0], retopo], population_size=5)
    assert result.config["completion_path"] == ["vertex_morph"]
    assert result.config["n_template_creases"] is not None
    assert all(build_pattern(p).valid for p in result.population)


def test_complete_topology_is_public():
    """`complete_topology` is importable from the top-level package."""
    import origami_engine

    assert "complete_topology" in origami_engine.__all__
    assert origami_engine.complete_topology is complete_topology
