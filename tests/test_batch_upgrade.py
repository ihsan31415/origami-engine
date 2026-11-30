from __future__ import annotations

"""Regression tests for the compiled-model batch evaluation upgrade."""

import math
import resource
import time

import numpy as np
import pytest

from origami_engine import (
    Crease,
    build_pattern,
    compile_model,
    evaluate_batch,
    evaluate_individual,
    evaluate_population,
    generate_xml,
    load_default_creases,
    reference_miura_legacy_creases,
)

DURATION = 0.5
FOLD_DURATION = 0.25


def _reference():
    return reference_miura_legacy_creases()


def _variant(scale):
    """Same topology as the reference pattern, different fold angles."""
    return [Crease(c.p1, c.p2, c.angle * scale) for c in _reference()]


def _invalid_creases():
    return [
        Crease((0.0, 0.0), (0.01, 0.0), 0.0),
        Crease((0.01, 0.0), (0.01, 0.0001), 0.0),
        Crease((0.01, 0.0001), (0.0, 0.0001), 0.0),
    ]


def test_compile_model_matches_xml_topology():
    mujoco = pytest.importorskip("mujoco")
    creases = _reference()
    pattern = build_pattern(creases)
    xml, _ = generate_xml(pattern, creases)
    xml_model = mujoco.MjModel.from_xml_string(xml)
    compiled = compile_model(pattern)

    assert compiled.nq == xml_model.nq
    assert compiled.nv == xml_model.nv
    assert compiled.nbody == xml_model.nbody
    assert compiled.ngeom == xml_model.ngeom
    assert compiled.neq == xml_model.neq
    assert compiled.nmesh == xml_model.nmesh
    # The compiled model adds the two table position servos used by rollout.
    assert compiled.nu == xml_model.nu + 2
    assert compiled.opt.timestep == pytest.approx(xml_model.opt.timestep)


def test_batch_matches_individual_within_tolerance():
    candidates = [_reference(), _variant(0.85), _variant(1.15)]
    scores = evaluate_batch(
        candidates,
        duration=DURATION,
        fold_duration=FOLD_DURATION,
        n_workers=2,
    )
    singles = np.asarray([evaluate_individual(c, duration=DURATION, fold_duration=FOLD_DURATION) for c in candidates])
    assert np.isfinite(scores).all()
    np.testing.assert_allclose(scores, singles, rtol=0.0, atol=1e-4)


def test_batch_handles_mixed_topologies_within_tolerance():
    # The 4x4 pattern has a different model signature, forcing a second
    # rollout group. Both groups must still match per-individual scoring.
    candidates = [_reference(), load_default_creases()]
    scores = evaluate_batch(
        candidates,
        duration=0.2,
        fold_duration=0.1,
        n_workers=2,
    )
    singles = np.asarray([evaluate_individual(c, duration=0.2, fold_duration=0.1) for c in candidates])
    assert np.isfinite(scores).all()
    np.testing.assert_allclose(scores, singles, rtol=0.0, atol=1e-4)


def test_faulty_candidates_get_minus_infinity_and_do_not_abort_batch():
    good = _reference()
    bad = _invalid_creases()
    scores = evaluate_batch(
        [good, bad, good],
        duration=DURATION,
        fold_duration=FOLD_DURATION,
        n_workers=2,
    )
    assert scores.shape == (3,)
    assert np.isfinite(scores[0])
    assert scores[1] == -np.inf
    assert scores[0] == pytest.approx(scores[2])

    nan_scores = evaluate_population(
        [good, bad, good],
        duration=DURATION,
        fold_duration=FOLD_DURATION,
        workers=2,
        error_policy="nan",
    )
    assert math.isnan(nan_scores[1])
    assert nan_scores[0] == pytest.approx(nan_scores[2])

    with pytest.raises(RuntimeError, match="individual 1 failed during evaluation"):
        evaluate_population(
            [good, bad, good],
            duration=DURATION,
            fold_duration=FOLD_DURATION,
            workers=2,
            error_policy="raise",
        )


def test_64_candidate_batch_speed_and_memory(capsys):
    population = [_variant(0.7 + 0.01 * i) for i in range(64)]
    args = {"duration": 0.1, "fold_duration": 0.05}

    rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    start = time.perf_counter()
    scores = evaluate_batch(population, n_workers=4, **args)
    elapsed = time.perf_counter() - start
    rss_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    assert scores.shape == (64,)
    assert np.isfinite(scores).all()
    # Generous ceiling: measured well under 2 s on a 4-core laptop.
    assert elapsed < 60.0

    grew_mb = max(0.0, (rss_after - rss_before) / 1024.0)
    # Batch states for 64 short rollouts are a few MB; allow a wide margin.
    assert grew_mb < 2048.0

    start = time.perf_counter()
    sequential = np.asarray([evaluate_individual(c, **args) for c in population])
    sequential_elapsed = time.perf_counter() - start
    np.testing.assert_allclose(scores, sequential, rtol=0.0, atol=1e-4)

    with capsys.disabled():
        print(
            f"\n64-candidate benchmark: batch {elapsed:.3f}s vs sequential "
            f"{sequential_elapsed:.3f}s, added peak RSS {grew_mb:.1f} MB"
        )
