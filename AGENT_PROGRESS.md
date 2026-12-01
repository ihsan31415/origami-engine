# Agent progress — multi-seed crease interpolation

Resume from the first unchecked item after a restart. Each item is ticked only
after its output has been verified locally.

## Phase 0 — Reconnaissance

- [x] Inspect repo layout and confirm the real "GA" surface (`examples/notebooks/01..03` + `evaluate_batch`).
- [x] Read genome/JSON parser (`serialization.py`), `Crease`/`Pattern` types, `build_pattern`, `plot_pattern`, `model.compile_model`.

### Findings

`origami-engine` ships **no GA class**: the GA notebooks build a genome
(one fold-angle multiplier per crease of the 24-crease reference), decode it to
`list[Crease]`, and batch-evaluate it with `evaluate_batch`. The only genome
representation is therefore `list[Crease]`; there is no separate array genome
that could silently desynchronise. Interpolation is therefore defined on the
geo/angle space of *topology-compatible* crease patterns.

## Phase 1 — Core library module `origami_engine/initialization.py`

- [x] `SeedPattern` + `load_seeds` (multi-JSON, immutable, validated source).
- [x] Compatibility checks (crease count + matched endpoint topology).
- [x] Sheet-bounds validation (endpoints inside `[0, S]`).
- [x] Shortest-path angle interpolation (`wrap_fold_angle`).
- [x] Pairwise `edit_interpolate` (vertex blend + shortest angle, multiplicity-aware).
- [x] `initialize_population` + `InitialPopulation` + provenance.
- [x] Exports in `__init__.py`.

## Phase 2 — Tests `tests/test_initialization.py`

- [x] 55 tests; full suite 78 passed; ruff/format/mypy clean; module coverage 96 %.

## Phase 2b — Seed fixtures `notebooks/data/*.json`

- [x] Four valid, mutually-compatible seed files sharing one vertex layout
      (`seed_0_reference`, `seed_1_soft`, `seed_2_medium`, `seed_3_reversed`).
- [x] Population of 15 = 4 seeds + 11 interpolated, distributed 4/4/3, all valid.
- [x] Byte-identical after notebook + examples runs (`sha256sum -c`).

## Phase 3 — Notebook `notebooks/inspect_population_interpolation.ipynb`

- [x] 7-step flow built on the real `initialize_population`; all individuals via `plot_creases` grids.
- [x] Progression axis plot from `result.provenance`.
- [x] Executed on a clean kernel: 10/10 code cells, 6 figures, 0 errors, 0 stderr.

## Phase 3b — Public `plot_creases`

- [x] `plot_creases(creases, ax=None, ...)` in `plotting.py`; `plot_pattern` delegates to it.
- [x] `plot_pattern` output byte-identical to `main` on 4 cases.
- [x] `tests/test_plotting.py`: 9 tests (+3 mutation checks caught).

## Phase 4 — Docs / report

- [x] `docs/POPULATION_INITIALIZATION.md` guide.
- [x] `docs/IMPLEMENTATION_REPORT_seed_interpolation.md` report.
- [x] API reference, architecture (module map + data flow), glossary, tutorials, README, examples index, docs-map links.
- [x] `examples/06_seed_interpolation.py` (verified, ~13 s).
- [x] Fixed pre-existing `examples/05_plot_pattern.py` import failure (missing `sys.path` bootstrap).

## Phase 5 — Lint, mypy, pytest

- [x] `ruff check .`, `ruff format --check .` (46 files), `mypy origami_engine`, `pytest -q` (78 passed).
- [x] All `examples/01..06` run green.

### Phase 1 notes / corrections found while verifying

- The packaged reference contains the **same segment twice** (creases 1 and 12,
  opposite directions). A dict keyed by segment silently dropped one; matching
  now keeps multiplicities and prefers the directionally agreeing copy.
- `round(-0.0, 6) == -0.0` made tuple ordering, hence orientation matching,
  depend on the sign of zero (turned a -0.56 rad angle into -2.155 rad).
  Vertex keys now normalise `-0.0` to `0.0`.
- `MAX_FOLD` is exactly 176.4 deg, the largest fold in the reference; an
  inclusive comparison failed on it, so seed validation allows 1e-5 rad slack.
- `build_pattern` accepts a pattern with a crease dropped, so "tiles" is not a
  complete validity test; seed validation also rejects endpoints outside the sheet.
- `%matplotlib inline` is required in the notebook; an exported `MPLBACKEND=Agg`
  suppresses `plt.show()` output and leaves the saved notebook image-less.

## Phase 6 — Differing-topology completion (never raise for topologies)

- [x] New public `complete_topology(seeds, *, min_face_angle_deg=10.0, projection_radius=0.06)`
      grafts seeds with different topologies onto one shared crease template. Two
      deterministic paths, in order: **exact union** (lossless; union split at
      crossings, used when it tiles with faces ≥ 10°) then **dominant projection**
      (richest well-conditioned seed is the template; others projected by
      `cos(Δθ)`-weighted edge pooling; dominant seed filled directly and kept exactly).
- [x] `initialize_population` completes incompatible neighbours automatically; no
      random fallback and no topology-mismatch raise for well-formed seeds.
      `config` now reports `topology_padded`, `completion_path`
      (`["exact_union"]` / `["dominant_projection"]` / `[]`) and `n_template_creases`.
      `check_compatible` stays strict.
- [x] Free-form caveat: exact union is lossless for lattices; a free-form seed
      (many fold directions) has its shape kept under dominant projection (it is
      no longer faded to a blank sheet) while other seeds snap onto it.
- [x] Exported `complete_topology` from `origami_engine` (package `__all__` +
      `initialization.__all__`), with a test guarding the export.
- [x] `origami_engine/__init__.py` trimmed imports bug fixed; `itertools.pairwise`
      replaces `zip(x, x[1:])`; mypy helper-arg types widened for ndarray callers.
- [x] Tests: `complete_topology` exact-union fold preservation (length coverage),
      resample/projection shared topology + validity, determinism, input
      immutability, output independence, public export; the old
      `…_raises` test now asserts grafting succeeds. Full suite: 94 passed
      (1 deselected: `test_repo_root_copy_matches_packaged_copy`, broken only by
      the user's own uncommitted edit to `crease_patterns/reference_miura_4x4.json`).
- [x] `ruff check`, `ruff format`, `mypy origami_engine` clean.
- [x] Notebook executes clean (10 cells, 6 figures, 15/15 valid, `Plotted 15 individuals in 4 grids.`).
- [x] `examples/05_plot_pattern.py`, `examples/06_seed_interpolation.py` run green.
- [x] Docs updated: POPULATION_INITIALIZATION (new completion section), API_REFERENCE,
      ARCHITECTURE, IMPLEMENTATION_REPORT.

## Phase 7 — Vertex-coordinate morphing (replaces the static graft)

- [x] `MorphPlan` (`positions_a/b`, `edges`, `angles_a/b`, passive counts, `at(t)`).
- [x] `build_morph_plan`: pad sparser seed with midpoint vertices (both halves
      keep the original fold), match B→A (scipy rectangular assignment when
      importable, deterministic greedy fallback), split edges at matched
      vertices, union the crease sets with `0°` hinges for missing edges.
- [x] Sliver-safe fallback: if the union fails `build_pattern(...).valid` on
      sampled `t`, morph over a shared valid template with per-seed warped
      coordinates (corner-pinned matching + inverse-distance-weighted
      displacement). Free-form vs lattice now valid at every sampled `t`.
- [x] `edit_interpolate` uses the plan for incompatible pairs and keeps exact
      `t = 0/1`; `initialize_population` reports `completion_path
      == ["vertex_morph"]` and one plan per segment.
- [x] Public exports `MorphPlan`, `build_morph_plan`, `morph_interpolate`.
- [x] `plot_creases` draws `0°` hinges faint grey dotted + `Passive (0°)` legend key.
- [x] Tests: different topology never raises, coordinates move, unequal counts
      pad, passive hinges within `MAX_FOLD`, shared vertices stay shared, exact
      endpoint blends, determinism, input immutability, public exports; both
      population tests updated to `["vertex_morph"]`. 103 passed (1 expected
      failure from the user's uncommitted reference edit).
- [x] Notebook section 8: two deliberately different seeds rendered at
      `t = 0.14 … 0.86` via `plot_creases`; 12/12 code cells, 7 figures, 0 errors.
- [x] `ruff check`, `ruff format --check`, `mypy origami_engine` clean.
- [x] Docs: POPULATION_INITIALIZATION, IMPLEMENTATION_REPORT §11, API_REFERENCE,
      ARCHITECTURE, CHANGELOG.
