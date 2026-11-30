# Population initialization by seed interpolation

> **Documentation map:** [README](../README.md) · [Getting Started](GETTING_STARTED.md) · [Tutorials](TUTORIALS.md) · [Crease Format](CREASE_FORMAT.md) · [Simulation](SIMULATION.md) · [Evaluation](EVALUATION.md) · [Populations](POPULATION_INITIALIZATION.md) · [API Reference](API_REFERENCE.md) · [Architecture](ARCHITECTURE.md) · **Populations** · [Troubleshooting](TROUBLESHOOTING.md) · [Glossary](GLOSSARY.md) · [Contributing](CONTRIBUTING.md)

`origami_engine.initialization` builds the **starting population** for an
external optimizer (genetic algorithm, evolution strategy, CMA-ES, …). It is a
seeding helper only: it ships no selection, crossover or mutation.

Instead of filling the population with random individuals, the default strategy
interpolates between several **seed crease patterns** supplied as JSON files, so
an optimizer starts from a diverse but structurally coherent set of patterns.

- **Seed loading** — an arbitrary number of crease JSON files, each validated.
- **Topology-safe interpolation** — compatible seeds only, with explicit errors.
- **Configurable distribution** — population size, samples per segment, duplicates.
- **Provenance** — every individual records where it came from.

The engine has one genome representation — a crease pattern is a
`list[Crease]` — and this module interpolates directly in that space. No second
genome encoding is introduced.

## Quick start

```python
from origami_engine import evaluate_batch, initialize_population, load_seeds

seeds = load_seeds(["seed_a.json", "seed_b.json", "seed_c.json"])
result = initialize_population(seeds, population_size=13)

scores = evaluate_batch(result.population, duration=8.0)
```

`result.population` is a list of `list[Crease]`, index-aligned with
`result.provenance`.

## Input files

Each seed is a normal crease-pattern JSON file (see [Crease Format](CREASE_FORMAT.md)),
validated against the packaged JSON Schema:

```json
{
  "angle_unit": "degree",
  "creases": [
    {"p1": [0.2, 0.0], "p2": [0.45, 0.25], "angle": -45},
    {"p1": [0.45, 0.25], "p2": [0.2, 0.5], "angle": -45}
  ]
}
```

On top of the schema, every seed must:

- contain at least one crease, none of them zero length;
- keep every endpoint inside the unit sheet;
- keep every fold angle within `MAX_FOLD` (176.4°);
- tile the sheet into valid faces (`build_pattern(...).valid`).

Seed files are only ever **read**. Loading returns immutable `SeedPattern`
objects whose `as_list()` hands out a fresh mutable copy each call, so one
individual can never alias another.

## Interpolation

For two compatible seeds `A` and `B` and a parameter `t ∈ [0, 1]`:

- **`t = 0` reproduces `A` exactly**, `t = 1` reproduces `B` exactly.
- Intermediate values blend every matched crease.

Three decisions make this safe:

**Compatibility.** Interpolation needs the same crease count *and* the same
crease topology (the same unordered endpoint segments, compared as a multiset
because a pattern may fold one line twice). Crease **ordering** may differ
between files: creases are matched by their endpoints, never by index, so two
files exported in different orders still line up.

**Differing topologies never raise.** When neighbouring seeds do not share a
topology, `initialize_population` *completes* them onto one shared template
before interpolating (see [Topology completion](#topology-completion-mixing-different-topologies)).
It never falls back to random individuals and never raises for a topology
mismatch on well-formed seeds.

**Angles.** Fold angles interpolate along the **shortest path on the circle**
(period `2π`). `+170° → −170°` therefore moves 20° through the `±180°` seam
rather than 340° back through zero. Zero folds stay exactly zero.

**Endpoints.** Endpoint coordinates are *shared vertices* in these patterns, so
they are blended per vertex (the same seed vertex always maps to the same
interpolated vertex). This keeps the interpolated pattern tiled. Every
generated individual is still a valid crease pattern; you can check with
`build_pattern`.

## Topology completion: mixing different topologies

Seeds with **different crease topologies** (a 4×4 Miura next to a free-form
sketch, two lattices at different resolutions, …) are accepted. Before
interpolating, `complete_topology` grafts every seed onto **one shared crease
template** so they become compatible. It tries two strategies in order:

1. **Exact union** (`completion_path == ["exact_union"]`). Take the union of
   every seed's segments, split at all crossings. If that union tiles the sheet
   into well-conditioned faces (smallest face angle ≥ `min_face_angle_deg`,
   default 10°), it becomes the template. Each seed is *padded* with
   `0`-degree bridges on the template edges it does not fold, so every fold is
   preserved to float precision — **lossless**.
2. **Dominant projection** (`completion_path == ["dominant_projection"]`).
   If the union is ill-conditioned (free-form folds crossing a lattice at
   non-lattice points leave slivers), the seed with the richest well-conditioned
   fold structure becomes the template and the others are **projected** onto it
   by edge-orientation pooling: each seed fold contributes to nearby template
   edges weighted by `cos(Δθ)` (alignment of directions) and proximity within
   `projection_radius`. The dominant seed is filled directly, so it keeps *all*
   of its folds exactly; sparser seeds snap onto it. A free-form seed is never
   faded to a blank sheet.

The two paths are deterministic and seed files are never modified. The chosen
strategy is reported in `result.config`:

| Key | Meaning |
|---|---|
| `topology_padded` | `True` when seeds were completed (topologies differed). |
| `completion_path` | `["exact_union"]`, `["dominant_projection"]`, or `[]` (already compatible). |
| `n_template_creases` | Template size in creases, or `None` when no completion was needed. |

`complete_topology(seeds, *, min_face_angle_deg=10.0, projection_radius=0.06)`
is public if you want to inspect the completed seeds, the template and the
path yourself.

> **Caveat.** Exact union preserves *axis-aligned / lattice* folds perfectly.
> A genuinely free-form seed (folds pointing in many directions) cannot keep
> every fold under *any* single shared lattice; dominant projection keeps its
> shape on the template but snaps the other seeds onto that template. If the
> union path applies, nothing is lost.

## Population distribution

`initialize_population(seeds, population_size, samples_per_segment=None, allow_duplicates=False)`

- Every original seed appears **exactly once**, first, in input order.
- The remaining `population_size - len(seeds)` slots are split evenly across the
  `len(seeds) - 1` neighbouring segments (`seed_k → seed_{k+1}`); the remainder
  goes to the earliest segments.
- Interpolation points inside a segment with `n` individuals are
  `k / (n + 1)`, so no individual ever duplicates a seed at `t = 0` or `t = 1`.
- `samples_per_segment=n` fixes exactly `n` interpolated individuals per
  segment instead; `population_size` must then be
  `len(seeds) + (len(seeds) - 1) * n`.
- Initialization is **deterministic**: the same inputs always give the same
  population.
- `allow_duplicates=False` (default) raises if an interpolated individual
  reproduces an existing pattern.

With four seeds and `population_size=15`:

| Segment | Seeds | Interpolated | `t` values |
|---|---|---|---|
| – (seeds) | 4 | – | – |
| 0: A → B | | 4 | 0.2, 0.4, 0.6, 0.8 |
| 1: B → C | | 4 | 0.2, 0.4, 0.6, 0.8 |
| 2: C → D | | 3 | 0.25, 0.5, 0.75 |

## Provenance

Each individual has a record at the same index:

```python
{
    "individual_id": 6,
    "origin": "interpolated",  # or "seed"
    "seed_a": "seed_1_soft",
    "seed_b": "seed_2_medium",
    "t": 0.6,
    "segment": 1,
    "n_creases": 24,
    "crease_hash": "…",
}
```

Original seeds record `origin="seed"`, `seed_a == seed_b`, `t = 0.0`.
`InitialPopulation.summary()` aggregates counts, the per-segment
distribution, the number of unique patterns and the configuration used.

## Choosing between strategies

`initialize_population` is one strategy. Random initialization remains
available: sample genomes yourself (uniform scales, Gaussian perturbation, …),
decode them to `list[Crease]`, and pass them straight to `evaluate_batch`. The
two compose — see `examples/06_seed_interpolation.py` for a mixed start that
prepends the seeds to a random remainder.

## Inspection notebook

`notebooks/inspect_population_interpolation.ipynb` runs the real
`initialize_population` pipeline and shows:

1. every original seed pattern;
2. every generated individual, grouped by interpolation segment, using the
   project's `plot_creases`;
3. a progression plot marking each seed and each interpolated individual
   (with its `t`) along the seed sequence.

Run it headless with:

```bash
python -m nbconvert --to notebook --execute --inplace \
  notebooks/inspect_population_interpolation.ipynb
```

The seed files it uses live in `notebooks/data/`.

## Limitations

- **Fixed topology.** Seeds must share crease count and endpoint topology.
  Supporting seeds with different topologies would need a crease
  correspondence/alignment step (matching creases across patterns, inserting or
  removing creases); that is deliberately not implemented rather than silently
  guessing.
- **No geometric validity repair.** Interpolation preserves endpoint sharing,
  so it keeps tiling in practice, but a wildly different pair of seeds can in
  principle produce a degenerate face. Check `build_pattern(...).valid` if you
  interpolate very dissimilar seeds.
- **Linear motion only.** Endpoint paths are straight lines; seeds that would
  have to fold "through" each other are not detected.
- **Frozen angles during a segment.** `t` is the only interpolation parameter;
  mountain/valley signs come from the seeds (the shortest-path rule can cross
  zero when seeds differ by more than 180°, e.g. a mismatched fold direction).
