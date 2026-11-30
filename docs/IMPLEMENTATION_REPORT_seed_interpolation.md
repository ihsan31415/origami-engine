# Multi-seed crease-pattern interpolation — implementation report

**Branch:** `feat/seed-interpolation-init` (from `main` @ `6dbe321`)
**Status:** implementation, tests, notebook and docs complete; lint/format/types/tests green.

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

**Differing topologies never raise** (`complete_topology`). `check_compatible` remains the
strict predicate, but `initialize_population` completes neighbours with different topologies
onto one shared template before interpolating. Two deterministic strategies, in order:

1. **Exact union** (`completion_path == ["exact_union"]`): union of all seeds' segments split
   at crossings; used when it tiles with faces no sharper than `min_face_angle_deg` (10°).
   Each seed is padded with `0`-degree bridges on template edges it does not fold — every
   fold is preserved to float precision (lossless).
2. **Dominant projection** (`completion_path == ["dominant_projection"]`): when the union is
   ill-conditioned (free-form folds crossing a lattice leave slivers), the seed with the
   richest well-conditioned fold structure becomes the template and the others are projected
   onto it by `cos(Δθ)`-weighted edge pooling within `projection_radius`. The dominant seed is
   filled directly (all its folds kept); sparser seeds snap onto it. A free-form seed is never
   faded to a blank sheet.

Both paths are deterministic, never mutate the inputs, and read seed files only. There is no
silent random fallback. The chosen path is reported via `result.config["completion_path"]`
(`["exact_union"]`, `["dominant_projection"]`, or `[]` when already compatible).

**Caveat.** Exact union preserves lattice/axis-aligned folds perfectly. A genuinely free-form
seed (folds in many directions) cannot keep every fold on any single shared lattice; dominant
projection keeps *its* shape on the template and snaps the other seeds onto it.

**Angles** (`interpolate_fold_angle`) blend along the shortest path on the 2π circle, so
`+170° → −170°` moves 20° through the ±180° seam rather than 340° through 0. `t = 0`/`t = 1`
return the inputs bit-exactly; in-range values are returned unchanged (`wrap_fold_angle`
short-circuits), which preserves exact seed reproduction.

**Endpoints** blend per shared vertex (identical seed vertices always map to the same
interpolated vertex), which keeps the interpolated arrangement tiled. All fixture-derived
individuals were verified with `build_pattern(...).valid`.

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

- **Fixed topology only.** Seeds with different crease correspondences are rejected by
  design rather than guessed. Supporting them needs a crease-alignment step
  (matching, inserting/removing creases) — a deliberate non-goal here.
- **No validity repair.** Endpoint sharing preserves tiling in practice (all generated
  fixtures were valid), but very dissimilar seeds could in principle create a sliver
  face; callers can check `build_pattern(...).valid`.
- **Linear endpoint motion.** Seeds that would have to fold "through" each other are not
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
