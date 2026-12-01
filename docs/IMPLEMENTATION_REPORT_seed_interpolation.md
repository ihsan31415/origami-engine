# Multi-seed crease-pattern interpolation — implementation report

**Branch:** `feat/seed-interpolation-init` (from `main` @ `6dbe321`)
**Status:** implementation, tests, notebook and docs complete; lint/format/types/tests green.
**Released:** 1.4.0 (vertex-coordinate morphing revision in §11).

## 1. Summary

`origami-engine` has no GA class: the genome *is* a `list[Crease]` (one fold-angle
multiplier per crease of the reference pattern, decoded in notebooks 01–03). The new
module `origami_engine/initialization.py` therefore interpolates **directly in that
genome space** — no second array genome, no change to fitness evaluation, GA operators
or the simulation backend.

Given N seed crease-pattern JSON files it produces a deterministic start population that
contains every seed exactly once plus interpolated individuals along the chain
`seed_0 → seed_1 → … → seed_{N-1}`, with per-individual provenance.

## 2. Modified / added files

| File | Change |
|---|---|
| `origami_engine/initialization.py` | **new** — all loading, validation, interpolation, population logic |
| `origami_engine/__init__.py` | exports `load_seed`, `load_seeds`, `check_compatible`, `complete_topology`, `edit_interpolate`, `interpolate_seeds`, `initialize_population`, `SeedPattern`, `InitialPopulation`, `SeedError`, `IncompatibleSeedsError` |
| `tests/test_initialization.py` | **new** — 55 tests |
| `notebooks/inspect_population_interpolation.ipynb` | **new** — executed inspection notebook (6 figures, drawn with `plot_creases`) |
| `origami_engine/plotting.py` | **new** public `plot_creases(creases, ax, ...)`; `plot_pattern` now delegates to it with byte-identical output |
| `tests/test_plotting.py` | **new** — 9 tests for `plot_creases` / `plot_pattern` |
| `notebooks/data/seed_{0..3}_*.json` | **new** — four compatible seed fixtures |
| `examples/06_seed_interpolation.py` | **new** — runnable mixed-start demo |
| `examples/05_plot_pattern.py` | fix: added the `sys.path` bootstrap the other examples have (it could not import the package from a checkout, independent of this feature) |
| `examples/README.md`, `Makefile` | list example 06; `make examples` now stops on the first failure |
| `docs/POPULATION_INITIALIZATION.md` | **new** — full guide |
| `docs/{API_REFERENCE,ARCHITECTURE,GLOSSARY,TUTORIALS,EVALUATION,GETTING_STARTED,SIMULATION,CREASE_FORMAT,TROUBLESHOOTING,CONTRIBUTING}.md`, `README.md` | new API section, module map, data-flow box, glossary terms, tutorial 6 recipe, docs-map links |
| `AGENT_PROGRESS.md` | phase checklist |

Not touched: `evaluation.py`, `dynamics.py`, `model.py`, `geometry.py`, `patterns.py`,
`serialization.py`.

## 3. How interpolation works

**Compatibility** (`check_compatible`) requires the same crease count **and** the same
*multiset* of unordered endpoint segments (`crease_topology`). Crease order is irrelevant
— creases are matched by endpoint key, never by index — which matters because the
packaged reference folds one line twice (creases 1 and 12).

**Differing topologies never raise** (`build_morph_plan`). `check_compatible` remains the
strict predicate, but `initialize_population` bridges incompatible neighbours with a vertex
correspondence so the full 2D geometry morphs instead of freezing:

1. **Pad** the sparser seed by subdividing its longest creases at midpoint vertices until
   both sides have the same vertex count; each half keeps the original fold angle, and
   edges present in only one seed become `0°` passive hinges.
2. **Match** seed-B vertices to seed-A labels (topologically when isomorphic, otherwise
   minimum-cost bipartite assignment on `(x, y)` with the sheet corners pinned; scipy when
   available, deterministic greedy pairing otherwise).
3. **Union** the crease sets over the shared labels, splitting edges at matched vertices so
   T-junctions stay consistent, and treat edges missing from one seed as `0°` passive hinges.
4. **Validate** the union on sampled `t`. If sliver faces appear (a free-form pattern against
   a lattice, say), fall back to a shared well-conditioned template whose coordinates are
   **warped** into each seed's frame — matched vertices take the seed's exact position and the
   rest receive an inverse-distance-weighted average of the matched displacements.

Both endpoints still reproduce their seed's geometry, coordinates move for every `t`, and
neither end is blank. The path is deterministic, never mutates the inputs, and reads seed
files only. There is no silent random fallback. `result.config["completion_path"]` is
`["vertex_morph"]` for a morphed segment and `[]` when every neighbour was already compatible.

**Angles** (`interpolate_fold_angle`) blend along the shortest path on the 2π circle, so
`+170° → −170°` moves 20° through the ±180° seam rather than 340° through 0. `t = 0`/`t = 1`
return the inputs bit-exactly; in-range values are returned unchanged (`wrap_fold_angle`
short-circuits), which preserves exact seed reproduction.

**Endpoints** blend per shared vertex (identical seed vertices always map to the same
interpolated vertex), which keeps the interpolated arrangement tiled. For incompatible seeds
the same rule runs over a matched correspondence instead, so displaced vertices genuinely
travel rather than being rewritten onto a static template. All fixture-derived individuals
were verified with `build_pattern(...).valid`.

## 4. Seed validation

Each seed must pass the JSON schema, have non-zero-length creases, keep every endpoint
inside the `1×1` sheet, keep `|angle| ≤ MAX_FOLD` (176.4°, with `1e-5` slack — the reference
folds exactly at the limit), and tile the sheet into valid faces. Failures raise
`SeedError` naming the file and crease index. Seed files are only read: their bytes were
verified unchanged (`sha256sum -c`) before and after the notebook and examples run.
`SeedPattern` is immutable and `as_list()` returns a fresh mutable copy on every call.

## 5. Population construction

`initialize_population(seeds, population_size, samples_per_segment=None, allow_duplicates=False)`

- seeds accepted as `SeedPattern`, JSON paths, or raw `list[Crease]`;
- every seed appears once, first, in input order;
- remaining slots split evenly across the `N−1` segments, remainder to the earliest;
- within a segment with `n` individuals, parameters are `k/(n+1)` → no boundary duplicates;
- `samples_per_segment=n` fixes exactly `n` per segment (size must be
  `N + (N−1)·n`, otherwise `ValueError`);
- deterministic (no RNG in this strategy, so no seed needed);
- `allow_duplicates=False` raises if an interpolated individual reproduces an existing one.

Provenance (`result.provenance`, index-aligned, kept separate from the genome):
`individual_id, origin, seed_a, seed_b, t, segment, n_creases, crease_hash`.
`result.summary()` reports all counts, the per-segment split, unique pattern count and config.

## 6. Configuration examples

```python
from origami_engine import initialize_population, load_seeds

seeds = load_seeds(["seed_a.json", "seed_b.json", "seed_c.json"])  # paths, in chain order
result = initialize_population(seeds, population_size=13)  # 3 seeds + 10 interpolated

# Or fix the sampling density instead of the total size:
result = initialize_population(seeds, population_size=12, samples_per_segment=3)

# Random initialization remains a separate strategy and composes freely:
result.population += random_genomes
scores = evaluate_batch(result.population)
```

With the four committed fixtures and `population_size=15`:

| Segment | Interpolated | `t` values |
|---|---|---|
| 0: reference → soft | 4 | 0.2, 0.4, 0.6, 0.8 |
| 1: soft → medium | 4 | 0.2, 0.4, 0.6, 0.8 |
| 2: medium → reversed | 3 | 0.25, 0.5, 0.75 |

## 7. Execution instructions

```bash
. .venv/bin/activate

# Notebook (already executed; re-run on a clean kernel)
python -m nbconvert --to notebook --execute --inplace \
  notebooks/inspect_population_interpolation.ipynb

# Demo script (~13 s on CPU, no GPU)
python examples/06_seed_interpolation.py

# Quality gates
ruff check . && ruff format --check . && mypy origami_engine && pytest -q
```

## 8. Test results (local CPU, existing `.venv`)

| Check | Result |
|---|---|
| `pytest tests/test_initialization.py` | **55 passed** |
| `pytest -q` (full suite) | **78 passed** in ~7 s |
| `origami_engine/initialization.py` coverage | 96 % |
| `ruff check .` | clean |
| `ruff format --check .` | 46 files formatted |
| `mypy origami_engine` | no issues in 15 source files |
| `pytest tests/test_plotting.py` | **9 passed** (+ 3 mutation checks, all caught) |
| `plot_pattern` vs `main` | byte-identical PNG output on 4 cases (valid, JSON, no pattern, invalid) |
| Notebook execution | 10/10 code cells, 6 figures, 0 errors, 0 stderr |
| `examples/01–06` | all pass |
| Seed files after all runs | byte-identical (`sha256sum -c`) |

Key behaviours covered: exact seed preservation (incl. shuffled seed order), `t=0/1`
endpoints, midpoint = mean, monotonicity, ±180° shortest path, incompatible
count/topology/order, population sizing and remainder rule, `samples_per_segment`
consistency, duplicate rejection, provenance completeness, no shared mutable objects,
determinism, direct usability with `evaluate_batch`, and random-init sanity.

## 9. Known limitations

- **Geometric, not semantic, correspondence.** Vertices are matched by position/topology,
  not by an authored crease identity; near-symmetric patterns can pair the "wrong"
  neighbours. The warped-template fallback limits the damage but cannot know designer intent.
- **Fallback resamples intermediate folds.** When the literal union would produce sliver
  faces, intermediate patterns follow a shared template with warped coordinates. Endpoints
  still reproduce each seed's shape and sampled `t` values validate, but intermediate fold
  connectivity is the template's.
- **Linear vertex motion.** Seeds that would have to fold "through" each other are not
  detected; there is no collision-aware path.
- **Angles follow the chain only.** `t` is the sole parameter per segment; the
  shortest-path rule can cross zero if neighbouring seeds differ by more than 180° in one
  crease (i.e. mountain/valley swapped).
- **Deterministic strategy.** No random sampling of the interpolation space; diversity
  comes from the seed geometry/angles and the number of seeds.

## 10. Follow-up: public `plot_creases`

The notebook originally plotted through `plot_pattern`, which opens its own figure per call, so
only one panel appeared per figure. The removed private helper `_plot_creases(ax, creases)` (from
`fafbbfb`, deleted in `0af9c86`) was restored as a **public** `plot_creases(creases, ax=None, ...)`
that draws onto a supplied axis, with opt-in overlays (`show_angles`, `show_face_numbers`,
`show_loop_edges`, `fix_axes`, `legend`).

- `plot_pattern` now delegates to it. Its rendered output was compared pixel-for-pixel against
  `main` across four inputs and is **byte-identical**, so the fix touched nothing users see.
- The notebook's step 6 draws each group (seeds, then each segment) as a single grid of
  `plot_creases` panels — 15 individuals in 4 grids, with a `Plotted 15 individuals in 4 grids.`
  assertion that every individual appears.
- Covered by `tests/test_plotting.py`, including a check that `plot_creases` leaves other axes
  untouched and that overlays require a `Pattern`.

## 11. Revision: vertex-coordinate morphing

The first completion design rewrote every seed onto one *static* coordinate template
(`_pad_seed` / `_project_onto_template`). Fold angles interpolated, but crease lines stayed
put whenever seeds had displaced vertices or different topology. This revision replaces the
static graft with a correspondence that moves the whole 2D geometry.

**New public surface**

- `MorphPlan` — `positions_a/positions_b` (`N × 2`), `edges`, `angles_a`, `angles_b`,
  `n_vertices`, `n_edges`, `n_passive_a`, `n_passive_b`, and `at(t)`.
- `build_morph_plan(seed_a, seed_b)` — pad → match → unioned edges → validity check, with a
  warped-template fallback.
- `morph_interpolate(seed_a, seed_b, t)` — `build_morph_plan(...).at(t)`.

`edit_interpolate` keeps the fast per-crease path for strictly compatible seeds and uses the
plan for everything else; `t = 0` / `t = 1` still reproduce the inputs bit-exactly.
`initialize_population` builds one plan per incompatible segment, reports
`completion_path == ["vertex_morph"]`, and sets `n_template_creases` to the plan's edge count.
No change was made to fitness evaluation, GA operators, or the simulation backend.

**Padding and matching.** The sparser seed has its longest creases subdivided at midpoint
vertices (both collinear halves keep the original fold angle) until vertex counts agree; edges
that only one seed has become `0°` hinges. Matching uses a minimum-cost assignment on
squared `(x, y)` distance (`scipy.optimize.linear_sum_assignment` when importable, otherwise a
deterministic greedy pairing), with the sheet corners pinned by a large negative cost. The
module imports scipy under a guard and does not declare a new dependency.

**Validation and fallback.** The union plan is sampled at `t ∈ {0.1, 0.2, 0.35, 0.5, 0.65,
0.8, 0.9}`. If any sample is not a valid tiling, the plan is rebuilt on a shared
well-conditioned template (the dominant seed's split template or the simplest seed's) with
per-seed warped coordinates: matched vertices take the seed's exact position and unmatched
ones receive an inverse-distance-weighted displacement. This removed the sliver invalids that
a free-form packaged pattern produced against the lattice seeds.

**Plotting.** `plot_creases` draws `0°` hinges as faint grey dotted lines (`color="0.55"`,
`ls=":"`, `lw=0.9`, `alpha=0.7`) and adds a `Passive (0°)` legend key only when present, so
morph notebook panels distinguish passive structural edges from active mountain/valley folds.

**Notebook.** Section 8 builds two deliberately different seeds (one with displaced interior
vertices, a dropped crease, and a shared `0°` hinge) and renders `t = 0.14 → 0.86` with
`plot_creases`. Every panel is valid with `45` faces; one passive hinge and a moving vertex
are visible throughout.

**Verification (local CPU, existing `.venv`).**

| Check | Result |
|---|---|
| `ruff check origami_engine tests` | clean |
| `ruff format --check origami_engine tests` | 21 files formatted |
| `mypy origami_engine` | no issues in 15 source files |
| `pytest -q` | **103 passed**, 1 expected failure (`test_repo_root_copy_matches_packaged_copy`, caused only by the user's uncommitted edit to the repo-root reference) |
| Notebook execution | 12/12 code cells, 7 figures, 0 errors |
| Morph validity probes | packaged↔lattice, lattice↔displaced-lattice, displaced↔reference all valid at every sampled `t`; no blank sheets |

New tests cover: morphing different topology never raises, coordinates actually move,
unequal vertex counts are padded, passive hinges stay within `MAX_FOLD`, shared vertices stay
shared, transformed `t` positions are the exact linear blends, endpoint exactness,
determinism, input immutability, and the public exports. The two population tests now assert
`completion_path == ["vertex_morph"]` and that interpolated vertices moved.
