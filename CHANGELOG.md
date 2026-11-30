# Changelog

All notable changes to Origami Engine (formerly the MuJoCo Origami Simulator)
are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.2.0] - 2026-12-01

### Added
- `compile_model(pat)` — build a validated `Pattern` directly into a
  `mujoco.MjModel` through `MjSpec`, with native table position servos for
  open-loop rollout. `generate_xml` remains available for XML output.
- `evaluate_batch(creases_list, ...)` — batch fitness scoring through the C++
  `mujoco.rollout` thread pool. Models are compiled concurrently, grouped by
  MuJoCo size signature, and scored from precomputed control matrices. Invalid
  or unstable candidates return `-np.inf` instead of aborting the batch.
- Three executed `evosax` notebooks under `examples/notebooks/`: CMA-ES,
  EvoTF, and CMA-LES optimization of the reference pattern against
  `evaluate_batch`.
- `tests/test_batch_upgrade.py` — compiled-vs-XML topology parity,
  batch/individual numerical equivalence, mixed-topology groups, fault
  tolerance and error policies, plus a 64-candidate speed/memory benchmark.

### Changed
- `evaluate_population` keeps its signature and return format but now delegates
  to `evaluate_batch`; `workers` means C++ rollout threads rather than Python
  processes. `error_policy` behavior is preserved.
- `evaluate_individual` uses the same compiled model and control matrix as the
  batch path, so single and batch scores agree to floating-point precision.
- Fitness is now true net centroid displacement (`final - initial`); the legacy
  simulation path also computes the initial centroid after `mj_forward`.
- Batch rollout keeps only the final state of each trajectory and chunks large
  groups to a bounded temporary-state budget.
- Documentation updated for the batch API, thread-pool semantics, chunked state
  memory, compiled models, and the new notebooks.

### Fixed
- Validation errors in one candidate no longer abort a population evaluation.
- Table servo damping is critically damped, preventing non-finite states for
  large fold patterns during long rollouts.

## [1.1.0] - 2026-11-22

### Added
- Fragmented documentation set under `docs/`: pip/uv install guide, tutorials,
  crease format, simulation, evaluation, API reference, architecture,
  troubleshooting, glossary, and contributing guide
- Quick start guide for `origami-engine` installation
- README docs section linking every dedicated documentation file

### Changed
- Moved the documentation set into `docs/`; files are linked by bare filename
- Expanded the README with project details and features

### Fixed
- Reference crease JSON is now shipped in the wheel
- `origami-render` now writes its output to the current working directory
- Removed a stray empty `EOF` file that was committed by accident
- Bumped the package version (0.1.0 → 0.1.1 → 1.1.0) so the PyPI publish no
  longer collides with the existing 0.1.0 upload and matches the release tag

## [1.0.0] - 2026-11-20

### Added
- `origami_engine/plotting.py` with `plot_pattern(creases, pat=None)` for
  reference-style crease pattern plots (Mountain = crimson dashed,
  Valley = royalblue dash-dot, degree labels, face indices, loop-edge markers,
  legend at lower center)
- `examples/05_plot_pattern.py` runnable plotting snippet
- `docs/crease_pattern_plot.png` committed reference image
- README "Crease pattern visualization" section and reference crease pattern
  table (image on the left, description and JSON reference on the right)
- Quick start installation methods for pip and uv, since the package is on PyPI
- Modular docs split out of the README into `GETTING_STARTED.md` and
  `API_REFERENCE.md`
- `.github/workflows/ci.yml`: ruff, mypy and pytest on Python 3.10/3.11, plus a
  publish-to-PyPI job via OIDC
- `ARCHITECTURE.md` with module overview, data flow, design decisions and a
  public API table
- `CHANGELOG.md` in Keep a Changelog format
- `MANIFEST.in` so the source distribution includes schemas, the docs image,
  examples, experiments and LICENSE
- `tests/conftest.py` shared pytest fixtures
- `pytest-cov` coverage reporting
- `matplotlib` runtime dependency

### Changed
- Renamed the package and repository from `origami-simulator` to
  `origami-engine` (packaging, CI and README updated)
- `pyproject.toml`: classifiers, project URLs, authors, keywords, license-file
  reference, and `pytest-cov` dev dependency
- README rewritten to be library-focused and minimal: banner, badges (release,
  PyPI version, CI, license, Python, mypy, ruff, pre-commit), release link,
  prominent Getting Started, Installation, Quick Start and API Reference
  sections, with the original video tables preserved
- `render_individual.py`: removed the `format="FFMPEG"` argument and let
  `imageio` infer the format

### Fixed
- `ruff format` issues in `README.md`, `plotting.py`, `example.py` and
  `render_individual.py`
- `mypy` error in `render_individual.py` caused by the `imageio` format
  argument type

## [0.8.0-alpha] - 2026-11-20

### Added
- Initial modularized `origami_engine` package (refactored from `origami_sim`):
  `constants.py`, `types.py`, `backend.py`, `geometry.py`, `model.py`,
  `serialization.py`, `dynamics.py`, `simulation.py`, `evaluation.py`,
  `patterns.py`, `render_individual.py`, `example.py`
- `Makefile`, `.pre-commit-config.yaml`, `CONTRIBUTING.md`
- `pyproject.toml` with dev extras (`pytest`, `ruff`, `mypy`, `pre-commit`)
- `examples/` with 4 runnable snippets and a README
- `experiments/` archive: `TIMELINE.md` and `prototype_notebooks.zip`
- README badge row (CI, Python 3.10+, Apache-2.0, ruff, pre-commit, MuJoCo)

[Unreleased]: https://github.com/ihsan31415/origami-engine/compare/1.2.0...HEAD
[1.2.0]: https://github.com/ihsan31415/origami-engine/compare/1.1.0...1.2.0
[1.1.0]: https://github.com/ihsan31415/origami-engine/compare/v1.0.0...1.1.0
[1.0.0]: https://github.com/ihsan31415/origami-engine/compare/v0.8.0-alpha...v1.0.0
[0.8.0-alpha]: https://github.com/ihsan31415/origami-engine/releases/tag/v0.8.0-alpha
