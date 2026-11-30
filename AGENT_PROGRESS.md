# AGENT_PROGRESS

Autonomous CPU batch-upgrade run for `origami-engine`.

## Environment (verified)

- OS: Linux (native x86_64), kernel `6.17.9-arch1-1`
- CPU: Intel Core i7-1165G7, 4 cores / 8 threads (`nproc` = 8)
- RAM: 20 GB total
- Repo: `/home/syntropy/origami/origami-engine`
- Active venv: `/home/syntropy/origami/origami-engine/.venv` (Python 3.14.4)
- Packages: mujoco 3.17.0, jax 0.12.1, jaxlib 0.12.1, evosax 0.3.2, numpy 2.5.4, scipy 1.18.1
- Notebook tooling: nbconvert 7.17.2, nbclient 0.11.0, ipykernel 7.4.0, jupyter_client 8.10.0
- `evosax.algorithms` verified classes: `CMA_ES`, `EvoTF_ES` (EvoTF), `CMAAnchoredLES` (CMA-LES), `LearnedES`
- evosax API is the 0.3.x functional API: `init(key, mean, params)`, `ask(key, state, params)`,
  `tell(key, population, fitness, state, params)`. Pretrained checkpoints are bundled and load by default.

## Phase checklist

- [x] Phase 0: Environment & codebase inspection
- [x] Phase 1: Baseline pytest + baseline benchmark
- [x] Phase 2: `compile_model`, `evaluate_batch`, upgraded `evaluate_population`
- [x] Phase 3: `tests/test_batch_upgrade.py` + before/after benchmark
- [x] Phase 4: 3 executed evosax notebooks
- [x] Phase 5: Final audit & summary

## Phase 0 notes

- Repo has `examples/` (scripts) but no notebook folder; notebooks will live in `examples/notebooks/`.
- `mujoco.rollout.rollout` is available as `mujoco.rollout` submodule (not top-level attribute).
- `rollout` requires models in one call to share the `(nstate, ncontrol, nv, nsensordata)` signature.
  Heterogeneous topologies will be grouped by signature, each group dispatched to one C++ thread-pool call.
- `control_spec` is restricted to `mjSTATE_USER` bits, so table vibration is implemented with native
  position actuators driven by the pre-computed `ctrl` matrix (no Python callbacks while stepping).

## Phase 1 baseline

- `pytest`: 18 passed (1.36 s, 71% coverage).
- Unmodified `evaluate_population` (`reference_miura_legacy_creases`, duration=1.0, fold_duration=0.5):

| n | workers | wall time | max RSS | child max RSS |
|---|---|---|---|---|
| 16 | 1 | 3.003 s | 111.6 MB | 49.4 MB |
| 16 | 4 | 1.396 s | 111.8 MB | 49.4 MB |
| 32 | 4 | 1.750 s | 111.8 MB | 49.4 MB |

- Single `evaluate_individual`: 1 s sim = 0.192 s; 8 s sim = 1.447 s.

## Phase 2 notes

- Added `compile_model(pat) -> mujoco.MjModel` in `origami_engine/model.py`. It builds through
  `mujoco.MjSpec` only and never parses XML. Structure matches `generate_xml` exactly
  (`nq/nv/nbody/ngeom/neq/nmesh`) plus two native position actuators for the table servos
  (`nu = xml.nu + 2`), so one `mujoco.rollout` call can drive fold and table together.
- Added `TABLE_SERVO_KP = 4.0e8` / `TABLE_SERVO_KV = 1.26e6` (critical damping for the 1000 kg
  table). Lower damping made large patterns numerically unstable at 75 Hz.
- `evaluate_batch(...)` compiles candidates concurrently, groups models by
  `(nstate, nu, nv, nsensordata)`, and runs C++ `mujoco.rollout.rollout` thread-pool calls with
  `persistent_pool=True` and `skip_checks=True`. Invalid candidates become `-np.inf` and never
  abort the batch.
- Control commands for the whole rollout are precomputed into one `(n_steps, nu)` matrix; no Python
  callback runs while MuJoCo steps. `rollout` always writes a full per-step state history, so the
  batch is split into chunks bounded by a 128 MB temporary state budget; only each chunk's final
  state is scored and the state buffer is deleted immediately. Chunk size 1 produces bit-identical
  scores to the unchunked path.
- `evaluate_individual` now uses the same compiled model, table servos, control matrix and
  `mj_kinematics` refresh. Batch and individual scores are identical (`diff 0.0`) for both legacy
  and default patterns.
- `evaluate_population` keeps its public signature and delegates to the batch path. `workers` now
  means worker threads; `error_policy="raise"` includes the original failure reason.
- `run_simulation` now calls `mj_forward` before reading the initial centroid, so it also reports
  true net displacement.

## Phase 3 notes

- Added `tests/test_batch_upgrade.py`:
  - `compile_model` structural parity with `generate_xml`.
  - Batch vs individual equivalence at `atol=1e-4`, including a mixed-signature pair.
  - Invalid candidates -> `-np.inf`, plus `error_policy` `"nan"` / `"raise"` behavior.
  - 64-candidate speed / peak-RSS benchmark and exact batch-vs-sequential agreement.
- Full suite: `23 passed` (~5.3 s). The 64-candidate short benchmark (duration=0.1, fold=0.05)
  measured `batch 0.818 s` vs `sequential 1.684 s`, added peak RSS `33.3 MB`.

## Phase 4 notebooks

Executed on a clean `python3` kernel from `examples/notebooks/` with nbconvert. Every code cell has
saved output, no stderr, and no errors. Each notebook has the same seven steps: configuration,
reference pattern, genotype decoder, batch fitness, optimizer init, evolution loop, results/plot.

| Notebook | Algorithm | Best displacement | Reference |
|---|---|---|---|
| `01_ga_cma_es_origami.ipynb` | `CMA_ES` | 0.012252 m | 0.003753 m |
| `02_ga_evo_tf_origami.ipynb` | `EvoTF_ES` | 0.014099 m | 0.003753 m |
| `03_ga_cma_les_origami.ipynb` | `CMAAnchoredLES` | 0.010801 m | 0.003753 m |

Notebook settings: 16 candidates x 10 generations, `duration=0.5`, `fold_duration=0.25`,
`n_workers=4`, CPU only. Wall time was about 11 s per notebook.

## Fair before/after benchmark

Same hardware, same `reference_miura_legacy_creases` pattern, each case in a fresh process. Old
code is `HEAD` in `/tmp/origami-base`; new code is the working tree.

| n | workers | duration | old `evaluate_population` | new `evaluate_population` |
|---|---|---|---|---|
| 16 | 4 | 1.0 s | 1.425 s | 0.995 s |
| 32 | 4 | 1.0 s | 2.446 s | 1.802 s |
| 64 | 8 | 1.0 s | 3.536 s | 3.234 s |
| 16 | 4 | 8.0 s | 7.614 s | 7.581 s |
| 64 | 8 | 8.0 s | 26.025 s | 28.961 s |

Single runs on a 4-core/8-thread laptop; run-to-run variance is roughly ±10–15%. At typical
short/medium durations the batch path is faster (16 x 1 s: 1.425 → 0.995 s, 32 x 1 s:
2.446 → 1.802 s, 64 x 1 s: 3.536 → 3.234 s). At 8 s, MuJoCo stepping dominates and the new path is
at parity for 16 candidates and about 11% slower for 64 candidates, because `rollout` writes a full
per-step state history that the old per-individual `mj_step` loop never materialized. That history
is chunked to a 128 MB budget, so the slowdown is memory-bandwidth cost rather than unbounded
memory growth. The batch path's wins are lower process/pickle overhead on short/medium runs, no
per-step Python, a single C++ thread pool, and bounded temporary state memory. Old parent/child
peak RSS was ~99 MB parent + ~49–99 MB per worker process; new peak RSS was ~142 MB (16),
~227 MB (64 x 1 s), and ~514 MB (64 x 8 s) in one process. Fitness values differ because the old
path read the initial centroid before `mj_forward` and therefore scored absolute final position;
the new path scores true net displacement.

## Files modified / created so far

- Created `AGENT_PROGRESS.md`
- Modified `origami_engine/model.py` (`compile_model`, `_prism_vertices`, `_emit_layout`, `_hinge_targets`)
- Modified `origami_engine/evaluation.py` (`evaluate_batch`, chunked rollout, refactored individual/population)
- Modified `origami_engine/constants.py` (table servo gains)
- Modified `origami_engine/dynamics.py` (initial centroid after `mj_forward`)
- Modified `origami_engine/__init__.py` (export `compile_model`, `evaluate_batch`)
- Modified `docs/EVALUATION.md`, `docs/API_REFERENCE.md`, `docs/ARCHITECTURE.md`,
  `docs/GLOSSARY.md`, `docs/SIMULATION.md`, `docs/TROUBLESHOOTING.md`
- Created `tests/test_batch_upgrade.py`
- Created `examples/notebooks/01_ga_cma_es_origami.ipynb`
- Created `examples/notebooks/02_ga_evo_tf_origami.ipynb`
- Created `examples/notebooks/03_ga_cma_les_origami.ipynb`

## Phase 5 final audit

- `pytest`: `23 passed` in 5.31 s (76% coverage).
- `ruff check .`: all checks passed. `ruff format --check .`: 41 files already formatted.
- Notebooks: each has 7 labeled steps, 7 executed code cells, no empty outputs, no stderr, no
  errors, and one saved convergence figure. All were re-executed after the final formatting pass.
- Documentation: `ProcessPoolExecutor` / process-pool wording removed from all docs and examples;
  `compile_model`, `evaluate_batch`, chunked rollout memory behavior, and true-net-displacement
  scoring are documented.
- iGPU check (optional): host has an Intel Iris Xe (`0000:00:02.0`), but the installed JAX 0.12.1
  exposes only `CpuDevice`, and no Intel XPU/SYCL JAX plugin is published for this environment
  (`jax-sycl`, `jax-xpu`, `intel-jax`, `intel-extension-for-jax` are unavailable). MuJoCo stepping
  is CPU-only in any case, so all benchmarks and notebooks ran on CPU and no `.venv-igpu` was
  created.

## Per-algorithm result (executed notebook outputs)

| Algorithm | Reference displacement | Best displacement | Improvement |
|---|---|---|---|
| `CMA_ES` | 0.003753 m | 0.012252 m | +0.008499 m |
| `EvoTF_ES` | 0.003753 m | 0.014099 m | +0.010346 m |
| `CMAAnchoredLES` | 0.003753 m | 0.010801 m | +0.007048 m |

## Next command if interrupted

Work is complete. Re-run `pytest`, `ruff check .`, and `ruff format --check .` if resuming.
