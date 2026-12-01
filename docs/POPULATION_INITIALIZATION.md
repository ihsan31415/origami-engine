# Population initialization by seed interpolation

> **Documentation map:** [README](../README.md) · [Getting Started](GETTING_STARTED.md) · [Tutorials](TUTORIALS.md) · [Crease Format](CREASE_FORMAT.md) · [Simulation](SIMULATION.md) · [Evaluation](EVALUATION.md) · [Populations](POPULATION_INITIALIZATION.md) · [API Reference](API_REFERENCE.md) · [Architecture](ARCHITECTURE.md) · **Populations** · [Troubleshooting](TROUBLESHOOTING.md) · [Glossary](GLOSSARY.md) · [Contributing](CONTRIBUTING.md)

`origami_engine.initialization` builds the **starting population** for an
external optimizer (genetic algorithm, evolution strategy, CMA-ES, …). It is a
seeding helper only: it ships no selection, crossover or mutation.

Instead of filling the population with random individuals, the default strategy
interpolates between several **seed crease patterns** supplied as JSON files, so
an optimizer starts from a diverse but structurally coherent set of patterns.

- **Seed loading** — an arbitrary number of crease JSON files, each validated.
- **Topology-safe interpolation** — compatible seeds blend fold angles; seeds
  with displaced vertices or different crease sets are bridged by a vertex
  correspondence, so the whole 2D geometry morphs instead of freezing.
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

For two seeds `A` and `B` and a parameter `t ∈ [0, 1]`:

- **`t = 0` reproduces `A` exactly**, `t = 1` reproduces `B` exactly.
- Intermediate values blend **both fold angles and vertex coordinates**, so the
  2D geometry slides as the folds change.

**Compatible seeds (fast path).** Interpolation needs the same crease count
*and* the same crease topology (the same unordered endpoint segments, compared
as a multiset because a pattern may fold one line twice). Crease **ordering**
may differ between files: creases are matched by their endpoints, never by
index, so two files exported in different orders still line up. For these
seeds coordinate branching is unnecessary and `edit_interpolate` blends each
matched crease directly.

**Different topology or displaced vertices (morph path).** When the strict
predicate rejects the pair, `build_morph_plan` builds a **vertex
correspondence** and `MorphPlan.at(t)` interpolates positions and angles over
the shared topology (see
[Vertex morphing](#vertex-morphing-displaced-vertices-and-different-topologies)).
It never raises for topology and never falls back to random individuals.

**Angles.** Fold angles interpolate along the **shortest path on the circle**
(period `2π`). `+170° → −170°` therefore moves 20° through the `±180°` seam
rather than 340° back through zero. Zero folds stay exactly zero.

**Vertices.** Shared vertices are matched once and then move linearly:
`vertices(t) = (1−t)·A + t·B[matched]`. The same interpolated vertex feeds
every incident crease, so the pattern stays tiled. Edges that only one seed
folds become passive `0°` hinges in the other end. Every generated individual
is still a valid crease pattern; check with `build_pattern`.

## Vertex morphing: displaced vertices and different topologies

Seeds may differ in vertex positions, crease sets, or both. `build_morph_plan`
bridges them without freezing geometry or blanking a sheet:

1. Take the distinct crease endpoints of both seeds.
2. **Pad the sparser seed** by subdividing its longest creases at midpoint
   vertices until both sides have the same vertex count. Each half keeps the
   original fold angle, so the crease is not blanked; edges that only one seed
   has later become `0°` passive hinges.
3. **Match vertices** — topologically when the grids are isomorphic, otherwise
   by minimum-cost bipartite assignment
   (`scipy.optimize.linear_sum_assignment` when available; a deterministic
   greedy pairing otherwise) on squared `(x, y)` distance. The four sheet
   corners are pinned so the outline can never be matched across itself.
4. **Union the crease sets** over the shared vertex labels, splitting an edge at
   any matched vertex that lies inside it so T-junctions stay consistent.
5. **Validate the blend.** The label union is sampled at several `t` values
   (`0.1 … 0.9`); if any intermediate fails `build_pattern(...).valid` the plan
   falls back to a shared, well-conditioned template whose coordinates are
   **warped into each seed's own frame**: matched template vertices take the
   seed's exact position and the rest are displaced by an
   inverse-distance-weighted average of those displacements. This is what
   keeps a free-form pattern against a lattice from producing sliver faces.

`MorphPlan.at(t)` then returns the crease list at any `t`: every vertex moves
linearly from its `A` position to its matched `B` position, and each edge's
fold angle follows the shortest circular path. Edges unique to one seed are
passive (`0°`) at the other end, so no seed is resampled onto an axis-aligned
blank grid.

The plan is deterministic, uses independent arrays per individual, and never
mutates the seeds. `build_morph_plan` and `morph_interpolate` are public for
inspection; `edit_interpolate` uses the same plan for incompatible pairs.
`complete_topology` remains public as the underlying completion helper.

Population metadata reports the path taken:

| Key | Meaning |
|---|---|
| `topology_padded` | `True` when seeds needed a vertex correspondence. |
| `completion_path` | `["vertex_morph"]`, or `[]` when every neighbouring pair was already compatible. |
| `n_template_creases` | Edges in the shared morph topology, or `None` when no morphing was needed. |

> **Caveat.** The union topology is preferred only when it stays valid across
> the blend. For very dissimilar geometry (e.g. a free-form sketch against a
> regular lattice) the warped-template fallback is used; it preserves both
> endpoints' recognisable shape but may snap intermediate folds onto the
> template's connectivity. Check `build_pattern(...).valid` if you rely on
> specific intermediate geometry.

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
   (with its `t`) along the seed sequence;
4. a vertex-correspondence morph between displaced seeds at `t = 0.14 … 0.86`,
   drawn with `plot_creases`, where passive `0°` hinges appear as faint grey
   dotted lines.

Run it headless with:

```bash
python -m nbconvert --to notebook --execute --inplace \
  notebooks/inspect_population_interpolation.ipynb
```

The seed files it uses live in `notebooks/data/`.

## Limitations

- **Correspondence is geometric, not semantic.** Vertices are matched by
  position/topology, not by an authored crease identity. With near-symmetric
  patterns a vertex can pair with the "wrong" neighbour; the fallback template
  limits the damage but cannot know designer intent.
- **Warped-template fallback resamples intermediate folds.** When the label
  union would produce sliver faces, intermediate patterns follow a shared
  template with warped coordinates instead of the literal union of both crease
  sets. Endpoints still reproduce each seed's shape, and every sampled `t`
  validates, but intermediate fold connectivity is the template's.
- **Linear motion only.** Vertex paths are straight lines; seeds that would
  have to fold "through" each other are not detected (no collision-aware path).
- **Fixed fold directions per segment.** `t` is the only interpolation
  parameter; mountain/valley signs come from the seeds (the shortest-path rule
  can cross zero when seeds differ by more than 180°, e.g. a mismatched fold
  direction).
