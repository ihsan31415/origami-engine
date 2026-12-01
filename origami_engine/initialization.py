from __future__ import annotations

"""Multi-seed crease-pattern initialization for genetic/evolutionary search.

The engine has a single genome representation: a crease pattern is a
``list[Crease]`` (see :mod:`origami_engine.types`).  There is no separate
array genome, so this module interpolates directly in that space and never
introduces a second, potentially divergent representation.

Pipeline
--------
1. :func:`load_seeds` reads an arbitrary number of crease-pattern JSON files,
   validates each with the same JSON Schema used by
   :func:`origami_engine.load_creases_from_json`, and checks that every seed
   tiles the sheet.
2. :func:`check_compatible` reports whether a pair of seeds share the same
   crease count *and* the exact same crease segments (a strict, topology-only
   predicate).
3. :func:`edit_interpolate` blends two seeds: compatible seeds blend per
   crease, while seeds with displaced vertices or different connectivity are
   morphed through a shared *vertex correspondence* (:func:`build_morph_plan`),
   so both the 2-D vertex coordinates and the signed fold angles move with
   ``t``.  Unequal vertex counts are resolved by subdividing the sparser
   seed's longest creases into collinear pieces (each keeping the original
   fold angle); edges one seed does not have become 0-degree passive hinges.
4. :func:`initialize_population` builds the GA starting population: every
   original seed exactly once, plus interpolated individuals distributed
   evenly across the neighbouring seed segments, with provenance metadata.

Interpolation is deterministic and does not fall back to random
initialization.  Differing topologies are never an error: they are bridged by
vertex correspondence instead of by freezing both seeds onto one static
template.

Example
-------
>>> seeds = load_seeds(["seed_a.json", "seed_b.json", "seed_c.json"])
>>> result = initialize_population(seeds, population_size=13)
>>> result.population[0] is result.seeds[0]  # seed genomes kept verbatim
True
>>> result.provenance[-1]["origin"]
'interpolated'
"""

import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

try:  # scipy is strongly recommended but optional; a deterministic greedy
    # assignment keeps the package usable without it.
    from scipy.optimize import linear_sum_assignment as _linear_sum_assignment
except Exception:  # noqa: BLE001 - broad catch: any import failure is non-fatal
    _linear_sum_assignment = None  # type: ignore[assignment]

from .constants import MAX_FOLD, S
from .geometry import build_pattern
from .serialization import normalize_creases
from .types import Crease, Pattern

# Angles at or below this magnitude are not re-wrapped: a zero fold must stay
# a zero fold, not jump to ``-0.0`` or to ``2*pi``.
_ANGLE_EPS = 1e-12

# Crease endpoints are rounded to this many digits when matching seeds.
_TOPOLOGY_DIGITS = 6

# Fold-angle validation tolerance: the packaged reference uses a 176.4 deg
# fold, which rounds to the MAX_FOLD limit (176.4 deg), so allow a slack of
# one milli-degree before rejecting a seed.
_ANGLE_TOL = 1e-5

# Endpoints must lie within [-tol, S + tol] on each axis.
_SHEET_TOL = 1e-9


class SeedError(ValueError):
    """Raised when a seed crease pattern is missing or invalid."""


class IncompatibleSeedsError(ValueError):
    """Raised when two seeds cannot be interpolated even after template padding.

    Topology differences are normally resolved by completion (:func:`complete_topology`);
    this is only raised when the *completed* seeds still disagree, e.g. because their
    crease graphs cannot be united into a single valid tiling.
    """


# Segment matching tolerance (in sheet units, the sheet is 1x1) for deciding
# whether a crease lies along a template segment after splitting.
_GEOM_TOL = 1e-7


# ---------------------------------------------------------------------------
# Seed loading
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SeedPattern:
    """A validated seed crease pattern, kept immutable and in its original order.

    Attributes
    ----------
    name:
        Human-readable identifier; the JSON file stem for loaded files.
    path:
        Source JSON path, or ``None`` for seeds built in memory.
    creases:
        The seed creases exactly as written in the JSON file (radians).
    pattern:
        Validation result from :func:`origami_engine.build_pattern`.
    """

    name: str
    creases: tuple[Crease, ...]
    path: Path | None = None
    pattern: Pattern | None = field(default=None, compare=False)

    @property
    def n_creases(self) -> int:
        """Number of creases in the seed."""
        return len(self.creases)

    def as_list(self) -> list[Crease]:
        """Return a fresh mutable list of creases (independent of other callers)."""
        return [Crease(c.p1, c.p2, c.angle) for c in self.creases]

    def hash(self, digits: int = 9) -> str:
        """Stable digest of the crease geometry, used for duplicate detection."""
        payload = [[*c.p1, *c.p2, c.angle] for c in self.creases]
        text = json.dumps(np.round(payload, digits).tolist(), separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()


def crease_hash(creases: Sequence[Crease], digits: int = 9) -> str:
    """Stable digest of an arbitrary crease list, used for duplicate detection."""
    return SeedPattern("", tuple(creases)).hash(digits)


def _validate_seed(creases: list[Crease], name: str) -> Pattern:
    """Validate a seed's geometry and fold angles, or raise :class:`SeedError`."""
    for i, c in enumerate(creases):
        if np.hypot(c.p2[0] - c.p1[0], c.p2[1] - c.p1[1]) < 1e-9:
            raise SeedError(f"seed {name!r}: crease {i} has zero length")
        if not np.isfinite(c.angle):
            raise SeedError(f"seed {name!r}: crease {i} has a non-finite angle {c.angle!r}")
        if abs(c.angle) > MAX_FOLD + _ANGLE_TOL:
            raise SeedError(
                f"seed {name!r}: crease {i} angle {np.degrees(c.angle):.2f} deg exceeds the fold limit "
                f"of {np.degrees(MAX_FOLD):.2f} deg"
            )
        for end, point in (("p1", c.p1), ("p2", c.p2)):
            if not (-_SHEET_TOL <= point[0] <= S + _SHEET_TOL and -_SHEET_TOL <= point[1] <= S + _SHEET_TOL):
                raise SeedError(
                    f"seed {name!r}: crease {i} {end}={tuple(point)} lies outside the {S:.0f}x{S:.0f} sheet"
                )
    pattern = build_pattern(creases)
    if not pattern.valid:
        raise SeedError(f"seed {name!r}: invalid crease pattern ({pattern.reason})")
    return pattern


def load_seed(path: str | Path) -> SeedPattern:
    """Load and validate a single seed JSON file."""
    path_obj = Path(path)
    creases = normalize_creases(path_obj)
    pattern = _validate_seed(creases, path_obj.stem)
    return SeedPattern(
        name=path_obj.stem,
        creases=tuple(creases),
        path=path_obj,
        pattern=pattern,
    )


def load_seeds(paths: Sequence[str | Path]) -> list[SeedPattern]:
    """Load an arbitrary number of seed JSON files, in the given order.

    Every file is parsed with the packaged JSON Schema, must tile the sheet,
    and must have a unique file stem (used as the seed name).  Seed files are
    only ever read, never written.

    Raises
    ------
    SeedError
        If no paths are given, a stem is repeated, or a seed is invalid.
    ValueError
        If a file is not valid crease JSON.
    """
    if not paths:
        raise SeedError("at least one seed JSON file is required")
    seeds = [load_seed(p) for p in paths]
    seen: dict[str, Path] = {}
    for seed in seeds:
        key = seed.name.casefold()
        if key in seen:
            raise SeedError(f"duplicate seed name {seed.name!r}: {seen[key]} and {seed.path}")
        seen[key] = seed.path  # type: ignore[assignment]
    return seeds


# ---------------------------------------------------------------------------
# Topology & interpolation
# ---------------------------------------------------------------------------


def wrap_fold_angle(angle: float) -> float:
    """Wrap an angle into ``(-pi, pi]``, preserving zero, sign of zero and in-range values."""
    value = float(angle)
    if abs(value) <= _ANGLE_EPS:
        return 0.0
    if -np.pi < value <= np.pi:
        return value
    wrapped = (value + np.pi) % (2.0 * np.pi) - np.pi
    # A fold of exactly +/-pi is ambiguous (mountain or valley); keep the
    # original sign rather than flipping it through the wrap.
    if abs(wrapped + np.pi) <= 1e-12 and value > 0:
        return float(np.pi)
    return float(wrapped)


def interpolate_fold_angle(angle_a: float, angle_b: float, t: float) -> float:
    """Interpolate two fold angles along the shortest path on the circle.

    ``t=0`` returns ``wrap(angle_a)``, ``t=1`` returns ``wrap(angle_b)``, and
    values beyond the midpoint follow the shorter of the two arcs.  This keeps
    e.g. ``+170 deg`` and ``-170 deg`` a 20 deg step instead of a 340 deg flip.
    """
    a = wrap_fold_angle(angle_a)
    b = wrap_fold_angle(angle_b)
    t = float(t)
    if t == 0.0:
        return a
    if t == 1.0:
        return b
    delta = wrap_fold_angle(b - a)
    return wrap_fold_angle(a + t * delta)


# ---------------------------------------------------------------------------
# Vertex correspondence & coordinate morphing
# ---------------------------------------------------------------------------

# The four corners of the S x S sheet.  When both seeds contain a vertex at a
# corner, that pairing is pinned so the outline of the sheet never turns
# inside out during the morph.
_SHEET_CORNERS: tuple[tuple[float, float], ...] = ((0.0, 0.0), (S, 0.0), (0.0, S), (S, S))

# Cut fractions tried when subdividing a long crease to pad a sparse seed.
# Several fractions are offered so a seed whose edge midpoints are already
# vertices can still gain a new passive hinge.
_CUT_FRACTIONS: tuple[float, ...] = (0.5, 1 / 3, 2 / 3, 1 / 4, 3 / 4, 1 / 5, 2 / 5, 3 / 5, 4 / 5)


@dataclass(frozen=True, eq=False)
class MorphPlan:
    """A shared vertex correspondence between two seeds and its edge angles.

    Every vertex ``k`` has an ``A`` position and a ``B`` position, and every
    edge ``(i, j)`` has an ``A`` angle and a ``B`` angle (``0`` when the seed
    has no fold there, which makes it a passive hinge).  :meth:`at` moves the
    positions linearly and the angles along the shortest circular path, so
    intermediate patterns slide *and* fade.

    The plan is immutable and can be reused for every ``t`` on a segment.
    """

    positions_a: np.ndarray
    positions_b: np.ndarray
    edges: tuple[tuple[int, int], ...]
    angles_a: tuple[float, ...]
    angles_b: tuple[float, ...]

    @property
    def n_vertices(self) -> int:
        """Number of matched vertices (equal in both seeds)."""
        return int(self.positions_a.shape[0])

    @property
    def n_edges(self) -> int:
        """Number of shared edges, including 0-degree passive hinges."""
        return len(self.edges)

    @property
    def n_passive_a(self) -> int:
        """Edges that are passive (0 degrees) at ``t = 0``."""
        return sum(1 for a in self.angles_a if abs(a) <= _ANGLE_EPS)

    @property
    def n_passive_b(self) -> int:
        """Edges that are passive (0 degrees) at ``t = 1``."""
        return sum(1 for b in self.angles_b if abs(b) <= _ANGLE_EPS)

    def at(self, t: float) -> list[Crease]:
        """Return the crease pattern at blend factor ``t``.

        Vertex ``k`` moves linearly from ``positions_a[k]`` to
        ``positions_b[k]`` while each edge's fold angle follows the shortest
        circular path.  ``t = 0`` and ``t = 1`` reproduce the seeds' geometry
        exactly (edges unique to the other seed are passive ``0``-degree
        hinges, since the shared topology must hold at every ``t``).
        """
        t = float(t)
        if not np.isfinite(t):
            raise ValueError(f"interpolation parameter t must be finite, got {t!r}")
        out: list[Crease] = []
        for (i, j), angle_a, angle_b in zip(self.edges, self.angles_a, self.angles_b):
            a1, a2 = self.positions_a[i], self.positions_a[j]
            b1, b2 = self.positions_b[i], self.positions_b[j]
            if t == 0.0:
                p1 = (float(a1[0]), float(a1[1]))
                p2 = (float(a2[0]), float(a2[1]))
            elif t == 1.0:
                p1 = (float(b1[0]), float(b1[1]))
                p2 = (float(b2[0]), float(b2[1]))
            else:
                p1 = (float(a1[0] + t * (b1[0] - a1[0])), float(a1[1] + t * (b1[1] - a1[1])))
                p2 = (float(a2[0] + t * (b2[0] - a2[0])), float(a2[1] + t * (b2[1] - a2[1])))
            out.append(Crease(p1, p2, interpolate_fold_angle(float(angle_a), float(angle_b), t)))
        return out


def _unique_vertices(creases: Sequence[Crease]) -> list[tuple[float, float]]:
    """Distinct crease endpoints, in first-seen order (deterministic)."""
    seen: set[tuple[float, float]] = set()
    out: list[tuple[float, float]] = []
    for c in creases:
        for point in (c.p1, c.p2):
            key = _vertex_key(point)
            if key in seen:
                continue
            seen.add(key)
            out.append((float(point[0]), float(point[1])))
    return out


def _vertex_lookup(vertices: Sequence[tuple[float, float]]) -> dict[tuple[float, float], int]:
    """Map rounded vertex coordinates to their index (first occurrence wins)."""
    lookup: dict[tuple[float, float], int] = {}
    for index, point in enumerate(vertices):
        lookup.setdefault(_vertex_key(point), index)
    return lookup


def _crease_length(crease: Crease) -> float:
    return float(np.hypot(crease.p2[0] - crease.p1[0], crease.p2[1] - crease.p1[1]))


def _pad_with_midpoints(creases: Sequence[Crease], target: int) -> list[Crease]:
    """Subdivide the longest creases of ``creases`` until it has ``target`` vertices.

    Each subdivision inserts a new vertex at a free fraction of the longest
    crease and replaces the crease with two collinear pieces that keep the
    original fold angle.  This pads a sparse seed *without* blanking it or
    resampling it onto a synthetic grid.
    """
    working = [Crease(c.p1, c.p2, c.angle) for c in creases]
    vertices = _unique_vertices(working)
    attempts = 0
    max_attempts = max(target * 8, 16)
    while len(vertices) < target and attempts < max_attempts:
        attempts += 1
        occupied = {_vertex_key(point) for point in vertices}
        order = sorted(range(len(working)), key=lambda idx: _crease_length(working[idx]), reverse=True)
        cut: tuple[int, tuple[float, float]] | None = None
        for index in order:
            crease = working[index]
            a = np.array(crease.p1, dtype=float)
            b = np.array(crease.p2, dtype=float)
            for fraction in _CUT_FRACTIONS:
                candidate = a + fraction * (b - a)
                point = (float(candidate[0]), float(candidate[1]))
                if _vertex_key(point) in occupied:
                    continue
                if _point_on_segment(candidate, a, b):
                    cut = (index, point)
                    break
            if cut is not None:
                break
        if cut is None:
            break
        index, point = cut
        crease = working.pop(index)
        working.insert(index, Crease(crease.p1, point, crease.angle))
        working.insert(index + 1, Crease(point, crease.p2, crease.angle))
        vertices = _unique_vertices(working)
    return working


def _assign_square(cost: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Minimum-cost square assignment, via scipy when available.

    Falls back to a deterministic greedy pairing (sort all pairs by cost) so
    the module keeps working in an environment without scipy.
    """
    n = int(cost.shape[0])
    if n == 0:
        return np.empty(0, dtype=int), np.empty(0, dtype=int)
    if _linear_sum_assignment is not None:
        matched_rows, matched_cols = _linear_sum_assignment(cost)
        return np.asarray(matched_rows, dtype=int), np.asarray(matched_cols, dtype=int)
    triples = sorted((float(cost[i, j]), i, j) for i in range(n) for j in range(n))
    used_rows: set[int] = set()
    used_cols: set[int] = set()
    rows: list[int] = []
    cols: list[int] = []
    for _, i, j in triples:
        if i in used_rows or j in used_cols:
            continue
        used_rows.add(i)
        used_cols.add(j)
        rows.append(i)
        cols.append(j)
    return np.asarray(rows, dtype=int), np.asarray(cols, dtype=int)


def _assign_cost(cost: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Minimum-cost (possibly rectangular) assignment.

    Uses ``scipy.optimize.linear_sum_assignment`` when scipy is importable and
    otherwise a deterministic greedy pairing over globally sorted costs.
    """
    n_rows, n_cols = int(cost.shape[0]), int(cost.shape[1])
    if n_rows == 0 or n_cols == 0:
        return np.empty(0, dtype=int), np.empty(0, dtype=int)
    if _linear_sum_assignment is not None:
        matched_rows, matched_cols = _linear_sum_assignment(cost)
        return np.asarray(matched_rows, dtype=int), np.asarray(matched_cols, dtype=int)
    limit = min(n_rows, n_cols)
    triples = sorted((float(cost[i, j]), i, j) for i in range(n_rows) for j in range(n_cols))
    used_rows: set[int] = set()
    used_cols: set[int] = set()
    rows: list[int] = []
    cols: list[int] = []
    for _, i, j in triples:
        if i in used_rows or j in used_cols:
            continue
        used_rows.add(i)
        used_cols.add(j)
        rows.append(i)
        cols.append(j)
        if len(rows) == limit:
            break
    return np.asarray(rows, dtype=int), np.asarray(cols, dtype=int)


def _nearest_exact(vertices: np.ndarray, point: tuple[float, float], tol: float = 1e-6) -> int | None:
    """Index of the vertex exactly at ``point`` (within ``tol``), or ``None``."""
    if len(vertices) == 0:
        return None
    distances = np.hypot(vertices[:, 0] - point[0], vertices[:, 1] - point[1])
    index = int(np.argmin(distances))
    return index if float(distances[index]) <= tol else None


def _match_vertices(positions_a: np.ndarray, positions_b: np.ndarray) -> list[int]:
    """Bijection from seed-B vertices to seed-A vertices, minimising travel.

    Sheet corners present in both seeds are pinned first; the remaining
    vertices are matched with :func:`_assign_square` on squared Euclidean
    distance (``scipy.optimize.linear_sum_assignment`` when scipy is
    installed).  The result is deterministic.
    """
    n = int(positions_a.shape[0])
    pairs: dict[int, int] = {}  # B index -> A index
    used_a: set[int] = set()
    for corner in _SHEET_CORNERS:
        a_index = _nearest_exact(positions_a, corner)
        b_index = _nearest_exact(positions_b, corner)
        if a_index is None or b_index is None:
            continue
        if a_index in used_a or b_index in pairs:
            continue
        pairs[b_index] = a_index
        used_a.add(a_index)

    free_a = [i for i in range(n) if i not in used_a]
    free_b = [j for j in range(n) if j not in pairs]
    if free_a and free_b:
        sub = np.array(
            [[float(np.sum((positions_a[i] - positions_b[j]) ** 2)) for j in free_b] for i in free_a],
            dtype=float,
        )
        rows, cols = _assign_square(sub)
        for row, col in zip(rows, cols):
            pairs[free_b[int(col)]] = free_a[int(row)]

    # Defensive completion for any vertex the assignment could not place.
    remaining_a = [i for i in range(n) if i not in pairs.values()]
    for j in range(n):
        if j in pairs or not remaining_a:
            continue
        best = min(remaining_a, key=lambda i: float(np.sum((positions_a[i] - positions_b[j]) ** 2)))
        pairs[j] = best
        remaining_a.remove(best)
    return [pairs[j] for j in range(n)]


def _labelled_edges(
    creases: Sequence[Crease],
    lookup: dict[tuple[float, float], int],
    positions: Sequence[tuple[float, float]],
    labels: Sequence[int],
) -> list[tuple[int, int, float]]:
    """Express a seed's creases as edges over shared vertex labels.

    Each crease is split at any shared vertex that lies strictly inside it in
    *this seed's* frame, so T-junctions never leave an edge passing through a
    matched vertex.
    """
    edges: list[tuple[int, int, float]] = []
    for crease in creases:
        start = lookup.get(_vertex_key(crease.p1))
        end = lookup.get(_vertex_key(crease.p2))
        if start is None or end is None:
            continue
        i, j = labels[start], labels[end]
        if i == j:
            continue
        a = np.array(crease.p1, dtype=float)
        b = np.array(crease.p2, dtype=float)
        direction = b - a
        length_sq = float(np.dot(direction, direction))
        if length_sq == 0.0:
            continue
        cuts: list[tuple[float, int]] = []
        for k, point in enumerate(positions):
            label = labels[k]
            if label == i or label == j:
                continue
            p = np.asarray(point, dtype=float)
            if not _point_on_segment(p, a, b):
                continue
            cuts.append((float(np.dot(p - a, direction) / length_sq), label))
        cuts.sort(key=lambda item: (item[0], item[1]))
        sequence = [i]
        for _, label in cuts:
            if label != sequence[-1]:
                sequence.append(label)
        if sequence[-1] != j:
            sequence.append(j)
        for u, v in pairwise(sequence):
            if u != v:
                edges.append((u, v, float(crease.angle)))
    return edges


def _edge_angle_map(edges: Sequence[tuple[int, int, float]]) -> dict[tuple[int, int], float]:
    """Collapse oriented edges to an unordered ``(i, j) -> angle`` map."""
    out: dict[tuple[int, int], float] = {}
    for i, j, angle in edges:
        key = (i, j) if i < j else (j, i)
        # A duplicated line carries two folds; keep the stronger one.
        if key not in out or abs(angle) > abs(out[key]):
            out[key] = angle
    return out


# Blend factors used to check that a morph stays a valid tiling.  A candidate
# topology that produces sliver faces is rejected in favour of the dominant
# template warp below.
_MORPH_VALIDATION_TS: tuple[float, ...] = (0.1, 0.2, 0.35, 0.5, 0.65, 0.8, 0.9)


def _match_sets(reference: np.ndarray, other: np.ndarray) -> dict[int, int]:
    """Match template vertices to distinct seed vertices, minimising travel.

    The polygon corners are pinned by a large negative cost so the sheet
    outline can never be matched across itself.  Works for unequal counts: the
    shorter side is matched exhaustively.
    """
    n_ref, n_other = int(reference.shape[0]), int(other.shape[0])
    if n_ref == 0 or n_other == 0:
        return {}
    cost = np.empty((n_ref, n_other), dtype=float)
    for i in range(n_ref):
        delta = other - reference[i]
        cost[i] = np.sum(delta * delta, axis=1)
    for corner in _SHEET_CORNERS:
        ref_index = _nearest_exact(reference, corner)
        other_index = _nearest_exact(other, corner)
        if ref_index is not None and other_index is not None:
            cost[ref_index, other_index] -= 1e6
    rows, cols = _assign_cost(cost)
    return {int(r): int(c) for r, c in zip(rows, cols)}


def _warp_positions(template_positions: np.ndarray, seed_creases: Sequence[Crease]) -> np.ndarray:
    """Map static template vertices into one seed's own coordinate frame.

    Vertices that have a direct counterpart in the seed take that counterpart's
    position exactly; every other template vertex is displaced by an
    inverse-distance-weighted average of the matched displacements.  The
    dominant seed (whose own vertices generated the template) therefore keeps
    its exact geometry, while another seed pulls the whole template towards its
    own displaced vertices instead of freezing it on the dominant frame.
    """
    reference = np.asarray(template_positions, dtype=float)
    seed_vertices = _unique_vertices(seed_creases)
    other = np.asarray(seed_vertices, dtype=float)
    if reference.size == 0 or other.size == 0:
        return reference.copy()
    matches = _match_sets(reference, other)
    if not matches:
        return reference.copy()

    out = reference.copy()
    ref_indices = list(matches)
    other_indices = list(matches.values())
    anchored = reference[ref_indices]
    targets = other[other_indices]
    displacement = targets - anchored
    for index in range(len(reference)):
        if index in matches:
            out[index] = targets[ref_indices.index(index)]
            continue
        delta = targets - reference[index]
        distance_sq = np.sum(delta * delta, axis=1) + 1e-8
        weights = 1.0 / distance_sq
        out[index] = reference[index] + (weights[:, None] * displacement).sum(axis=0) / weights.sum()
    return out


def _plan_from_template(
    template: Sequence[Crease],
    aligned_a: Sequence[Crease],
    aligned_b: Sequence[Crease],
    seed_a: Sequence[Crease],
    seed_b: Sequence[Crease],
) -> MorphPlan | None:
    """Turn a shared template + per-seed angle maps into a warped morph plan."""
    if not template:
        return None
    vertices = _unique_vertices(template)
    lookup = _vertex_lookup(vertices)
    edges: list[tuple[int, int]] = []
    angles_a: list[float] = []
    angles_b: list[float] = []
    for origin, first, second in zip(template, aligned_a, aligned_b):
        start = lookup.get(_vertex_key(origin.p1))
        end = lookup.get(_vertex_key(origin.p2))
        if start is None or end is None or start == end:
            continue
        edges.append((start, end))
        angles_a.append(float(first.angle))
        angles_b.append(float(second.angle))
    if not edges:
        return None
    reference = np.asarray(vertices, dtype=float)
    return MorphPlan(
        positions_a=_warp_positions(reference, seed_a),
        positions_b=_warp_positions(reference, seed_b),
        edges=tuple(edges),
        angles_a=tuple(angles_a),
        angles_b=tuple(angles_b),
    )


def _simplest_template(seed_a: Sequence[Crease], seed_b: Sequence[Crease]) -> list[Crease] | None:
    """The sparsest seed's split template that still tiles the sheet cleanly.

    Warping the *simplest* topology onto a more complex seed is far more stable
    than warping a dense free-form mesh, because the warp is close to a
    vertex bijection.
    """
    best: list[Crease] | None = None
    for creases in (seed_a, seed_b):
        template = _template_from(_split_segments(list(creases)))
        if not build_pattern(template).valid:
            continue
        if best is None or len(template) < len(best):
            best = template
    return best


def _template_morph_plan(seed_a: Sequence[Crease], seed_b: Sequence[Crease]) -> MorphPlan | None:
    """Coordinate-morphing plan on a shared, well-conditioned template.

    Fallback for pairs whose label union has sliver faces (for example a
    free-form fold pattern against a lattice).  Two shared topologies are
    tried -- the dominant seed's split template and the *simplest* seed's split
    template -- each carrying a per-seed fold angle on every template edge
    (exact for the source seed, orientation-pooled for the other).  The static
    template coordinates are then replaced by a per-seed vertex warp
    (:func:`_warp_positions`), so the geometry moves with ``t`` and neither end
    collapses to a blank sheet.
    """
    candidates: list[tuple[Sequence[Crease], Sequence[Crease], Sequence[Crease]]] = []

    try:
        completed, template, _path = complete_topology([list(seed_a), list(seed_b)])
    except IncompatibleSeedsError:
        completed, template = [], []
    if template:
        candidates.append((template, completed[0].creases, completed[1].creases))

    simple = _simplest_template(seed_a, seed_b)
    if simple is not None:
        aligned_a = _project_onto_template(seed_a, simple)
        aligned_b = _project_onto_template(seed_b, simple)
        candidates.append((simple, aligned_a, aligned_b))

    best: MorphPlan | None = None
    best_invalid = 1 << 30
    for cand_template, cand_a, cand_b in candidates:
        plan = _plan_from_template(cand_template, cand_a, cand_b, seed_a, seed_b)
        if plan is None:
            continue
        invalid = _invalid_sample_count(plan)
        if invalid < best_invalid:
            best = plan
            best_invalid = invalid
        if invalid == 0:
            break
    return best


def _invalid_sample_count(plan: MorphPlan) -> int:
    """Number of sampled blend factors whose geometry is not a valid tiling."""
    return sum(1 for t in _MORPH_VALIDATION_TS if not build_pattern(plan.at(t)).valid)


def build_morph_plan(seed_a: Sequence[Crease], seed_b: Sequence[Crease]) -> MorphPlan:
    """Build a shared vertex correspondence between two (possibly different) seeds.

    The algorithm never raises for topology differences:

    1. Take the distinct crease endpoints of both seeds.
    2. Pad the sparser seed by subdividing its longest creases with passive
       (0-degree) hinges until both have the same vertex count.
    3. Match seed-B vertices to seed-A vertices, pinning the sheet corners,
       with :func:`_match_vertices` (bipartite min-cost assignment).
    4. Express both seeds' creases over the shared labels, splitting at
       T-junction vertices, and union the edge sets.  Edges that a seed does
       not have become passive ``0``-degree hinges in that seed.

    The label union is used whenever it stays a valid tiling across the blend.
    When two very different patterns (a free-form fold pattern and a lattice,
    say) would produce sliver faces, the plan falls back to a shared valid
    template whose vertices are warped into each seed's own frame, so
    coordinates still move and neither end is blank.

    Parameters
    ----------
    seed_a, seed_b:
        Crease sequences.  They may share topology (fast path) or be as
        different as a free-form crease pattern and a lattice.

    Returns
    -------
    MorphPlan
        Reusable correspondence; call :meth:`MorphPlan.at` for any ``t``.
    """
    a = [c if isinstance(c, Crease) else Crease(**c) for c in seed_a]  # type: ignore[misc]
    b = [c if isinstance(c, Crease) else Crease(**c) for c in seed_b]  # type: ignore[misc]

    target = max(len(_unique_vertices(a)), len(_unique_vertices(b)))
    if len(_unique_vertices(a)) < target:
        a = _pad_with_midpoints(a, target)
    if len(_unique_vertices(b)) < target:
        b = _pad_with_midpoints(b, target)

    vertices_a = _unique_vertices(a)
    vertices_b = _unique_vertices(b)
    # ``_pad_with_midpoints`` is guaranteed to add a vertex whenever a free cut
    # point exists; duplicate positions are a last-resort way to keep the
    # bijection total (they are never referenced by an edge).
    while len(vertices_a) < len(vertices_b):
        vertices_a.append(vertices_a[-1])
    while len(vertices_b) < len(vertices_a):
        vertices_b.append(vertices_b[-1])

    positions_a = np.asarray(vertices_a, dtype=float)
    positions_b_by_vertex = np.asarray(vertices_b, dtype=float)
    permutation = _match_vertices(positions_a, positions_b_by_vertex)  # B index -> A label

    # Re-index the B positions by the shared label.
    positions_b = np.empty_like(positions_a)
    for b_index, label in enumerate(permutation):
        positions_b[label] = positions_b_by_vertex[b_index]

    edges_a = _labelled_edges(a, _vertex_lookup(vertices_a), vertices_a, list(range(len(vertices_a))))
    edges_b = _labelled_edges(b, _vertex_lookup(vertices_b), vertices_b, permutation)

    angles_a = _edge_angle_map(edges_a)
    angles_b = _edge_angle_map(edges_b)
    edge_keys: list[tuple[int, int]] = list(angles_a)
    seen = set(edge_keys)
    for key in angles_b:
        if key not in seen:
            edge_keys.append(key)
            seen.add(key)

    # Drop only truly degenerate edges (both seeds collapse the edge to a point).
    kept = []
    for i, j in edge_keys:
        if np.array_equal(positions_a[i], positions_a[j]) and np.array_equal(positions_b[i], positions_b[j]):
            continue
        kept.append((i, j))

    union_plan = MorphPlan(
        positions_a=positions_a,
        positions_b=positions_b,
        edges=tuple(kept),
        angles_a=tuple(angles_a.get(key, 0.0) for key in kept),
        angles_b=tuple(angles_b.get(key, 0.0) for key in kept),
    )

    union_invalid = _invalid_sample_count(union_plan)
    if union_invalid == 0:
        return union_plan

    fallback = _template_morph_plan(seed_a, seed_b)
    if fallback is not None and _invalid_sample_count(fallback) <= union_invalid:
        return fallback
    return union_plan


def morph_interpolate(seed_a: Sequence[Crease], seed_b: Sequence[Crease], t: float) -> list[Crease]:
    """Interpolate two seeds by matching vertices and moving their coordinates.

    Unlike :func:`edit_interpolate`, this always builds a vertex
    correspondence and returns the shared morph topology, even at ``t = 0`` /
    ``t = 1`` (where edges unique to the *other* seed appear as passive
    ``0``-degree hinges).
    """
    return build_morph_plan(seed_a, seed_b).at(float(t))


def _vertex_key(point: Sequence[float]) -> tuple[float, float]:
    # ``x + 0.0`` turns -0.0 into 0.0: ``round(-0.0) == -0.0`` and
    # ``-0.0 < 0.0`` is False, which would otherwise make tuple ordering
    # (and therefore crease orientation matching) depend on the sign of zero.
    return (round(float(point[0]), _TOPOLOGY_DIGITS) + 0.0, round(float(point[1]), _TOPOLOGY_DIGITS) + 0.0)


def _crease_key(crease: Crease) -> tuple[tuple[float, float], tuple[float, float]]:
    a, b = _vertex_key(crease.p1), _vertex_key(crease.p2)
    return (a, b) if a <= b else (b, a)


def crease_topology(creases: Sequence[Crease]) -> Counter[tuple[tuple[float, float], tuple[float, float]]]:
    """Order-independent multiset of unscaled crease segments (topology signature).

    A ``Counter`` is used rather than a ``set`` because a pattern may legally
    contain the same segment more than once (the packaged reference has two
    collinear copies), and multiplicity is part of the topology.
    """
    return Counter(_crease_key(c) for c in creases)


def check_compatible(seed_a: SeedPattern | Sequence[Crease], seed_b: SeedPattern | Sequence[Crease]) -> None:
    """Raise :class:`IncompatibleSeedsError` unless two seeds can be interpolated.

    Compatibility requires the same crease count and identical crease topology
    (same unordered endpoint segments).  Crease *ordering* may differ between
    files: creases are matched by their endpoints, never by index.

    Seeds that differ only in topology do not need to satisfy this: use
    :func:`complete_topology` (or :func:`initialize_population`, which pads
    automatically) to graft both onto one common template first.

    Raises
    ------
    IncompatibleSeedsError
        With a message naming the offending seeds and the mismatch.
    """
    a = seed_a.creases if isinstance(seed_a, SeedPattern) else tuple(seed_a)
    b = seed_b.creases if isinstance(seed_b, SeedPattern) else tuple(seed_b)
    name_a = seed_a.name if isinstance(seed_a, SeedPattern) else "A"
    name_b = seed_b.name if isinstance(seed_b, SeedPattern) else "B"

    if len(a) != len(b):
        raise IncompatibleSeedsError(
            f"seeds {name_a!r} and {name_b!r} have different crease counts "
            f"({len(a)} vs {len(b)}); interpolating across crease counts would change topology"
        )
    # Compare segment *multiplicities*: a segment may legitimately appear twice
    # (the packaged reference does), and counts must agree in both directions.
    count_a = Counter(_crease_key(c) for c in a)
    count_b = Counter(_crease_key(c) for c in b)
    if count_a != count_b:
        missing = sorted((count_a - count_b).items())
        extra = sorted((count_b - count_a).items())
        detail = f"{len(missing)} segment(s) only in {name_a!r}"
        if missing:
            detail += f" e.g. {missing[0][0]}"
        detail += f"; {len(extra)} segment(s) only in {name_b!r}"
        if extra:
            detail += f" e.g. {extra[0][0]}"
        raise IncompatibleSeedsError(
            f"seeds {name_a!r} and {name_b!r} have different crease topology: {detail}. "
            "Align the crease endpoints (or provide seeds sharing a template) before interpolating."
        )


def _segments_cross_point(p1: np.ndarray, p2: np.ndarray, q1: np.ndarray, q2: np.ndarray) -> np.ndarray | None:
    """Intersection of the *infinite lines* through two segments, or ``None`` if parallel."""
    r = p2 - p1
    direction = q2 - q1
    denom = float(r[0] * direction[1] - r[1] * direction[0])
    if abs(denom) < 1e-12:
        return None
    diff = q1 - p1
    t = float((diff[0] * direction[1] - diff[1] * direction[0]) / denom)
    return p1 + t * r


def _split_segments(creases: Sequence[Crease]) -> list[tuple[np.ndarray, np.ndarray]]:
    """Split every crease at each crossing with every other crease.

    Crossings include shared endpoints (``t`` near 0 or 1) and proper interior
    crossings.  Collinear overlapping creases get no interior split, which is
    intentional: they are the same fold line.
    """
    segments = [(np.array(c.p1, dtype=float), np.array(c.p2, dtype=float)) for c in creases]
    out: list[tuple[np.ndarray, np.ndarray]] = []
    for i, (a1, a2) in enumerate(segments):
        params = {0.0, 1.0}
        direction = a2 - a1
        len_sq = float(np.dot(direction, direction))
        for j, (b1, b2) in enumerate(segments):
            if i == j:
                continue
            point = _segments_cross_point(a1, a2, b1, b2)
            if point is not None:
                t = float(np.dot(point - a1, direction) / len_sq)
                # A crossing splits only when it lies on *both* segments, which
                # for two straight non-collinear segments is the same condition.
                if _GEOM_TOL < t < 1.0 - _GEOM_TOL and _point_in_segment(point, a1, a2):
                    params.add(t)
            # T-junctions: a crease *endpoint* lying on this crease's interior
            # (e.g. a horizontal grid line meeting a vertical one).
            for endpoint in (b1, b2):
                if _point_in_segment(endpoint, a1, a2):
                    t = float(np.dot(endpoint - a1, direction) / len_sq)
                    if _GEOM_TOL < t < 1.0 - _GEOM_TOL:
                        params.add(t)
        points = [a1 + t * direction for t in sorted(params)]
        out.extend((p, q) for p, q in pairwise(points) if np.hypot(*(q - p)) > 1e-12)
    return out


def _point_on_segment(point: np.ndarray | Sequence[float], a: np.ndarray, b: np.ndarray) -> bool:
    """True when ``point`` lies strictly on the open segment ``a``-``b``.

    Strictness matters: the template is a *planar subdivision*, so nothing can
    cross a template segment's interior.  A point merely lying on its
    extension (which is what happens to free-form folds from another seed) is
    not on the segment.
    """
    p = np.asarray(point, dtype=float)
    d = b - a
    len_sq = float(np.dot(d, d))
    if len_sq == 0.0:
        return False
    length = np.sqrt(len_sq)
    t = float(np.dot(p - a, d) / len_sq)
    if t <= _GEOM_TOL or t >= 1.0 - _GEOM_TOL:
        return False
    return abs(float(d[0] * (p[1] - a[1]) - d[1] * (p[0] - a[0]))) / length <= _GEOM_TOL


def _point_in_segment(point: np.ndarray | Sequence[float], a: np.ndarray, b: np.ndarray) -> bool:
    """True when ``point`` lies on the *closed* segment ``a``-``b`` (endpoints included)."""
    p = np.asarray(point, dtype=float)
    d = b - a
    len_sq = float(np.dot(d, d))
    if len_sq == 0.0:
        return bool(np.hypot(*(p - a)) <= _GEOM_TOL)
    length = np.sqrt(len_sq)
    t = float(np.dot(p - a, d) / len_sq)
    if not -_GEOM_TOL <= t <= 1.0 + _GEOM_TOL:
        return False
    return abs(float(d[0] * (p[1] - a[1]) - d[1] * (p[0] - a[0]))) / length <= _GEOM_TOL


def _segment_on_segment(seg: Sequence[np.ndarray] | Sequence[Sequence[float]], a: np.ndarray, b: np.ndarray) -> bool:
    """True when segment ``seg`` lies along the closed segment ``a``-``b``.

    In a planar subdivision a non-identical segment may only *touch* another,
    never overlap it, so both endpoints of a covered segment lie strictly
    inside (or exactly on an end of) its piece.
    """
    return _point_in_segment(seg[0], a, b) and _point_in_segment(seg[1], a, b)


def _template_from(raw: Sequence[tuple[np.ndarray, np.ndarray]]) -> list[Crease]:
    """Deduplicate split segments into a zero-angle template, in first-seen order."""
    template: list[Crease] = []
    seen: set[tuple[tuple[float, float], tuple[float, float]]] = set()
    for p, q in raw:
        start = (float(p[0]), float(p[1]))
        end = (float(q[0]), float(q[1]))
        key = _crease_key(Crease(start, end, 0.0))
        if key in seen:
            continue
        seen.add(key)
        template.append(Crease(start, end, 0.0))
    return template


def _min_face_angle(pattern: Pattern) -> float:
    """Smallest interior angle (radians) over every face vertex of ``pattern``.

    A well-conditioned tiling has every face angle comfortably away from 0: a
    tiny angle means the mesh has sliver triangles, which make the union
    template numerically useless.  Returns ``0.0`` when the pattern has no
    faces.
    """
    if not pattern.faces:
        return 0.0
    smallest = np.inf
    for face in pattern.faces:
        coords = np.asarray(face.exterior.coords, dtype=float)[:-1]
        n = len(coords)
        if n < 3:
            return 0.0
        for k in range(n):
            a = coords[(k - 1) % n]
            b = coords[k]
            c = coords[(k + 1) % n]
            u = a - b
            v = c - b
            nv = float(np.hypot(*u) * np.hypot(*v))
            if nv == 0.0:
                return 0.0
            smallest = min(smallest, float(np.arccos(np.clip(np.dot(u, v) / nv, -1.0, 1.0))))
    return smallest if np.isfinite(smallest) else 0.0


def _dominant_template(
    prepared: Sequence[tuple[str, list[Crease], Pattern | None]],
) -> tuple[int, list[Crease]] | None:
    """Split segments of the seed with the richest, well-conditioned fold structure.

    "Dominant" means the seed whose own split template has the most crease
    edges and tiles cleanly.  Its edges become the shared grid that every other
    seed is projected onto, so the richest seed keeps all of its folds and the
    sparser seeds snap onto it (not the other way round).  Returns
    ``(index, template)`` or ``None`` when no seed tiles on its own.
    """
    best: tuple[int, int, list[Crease]] | None = None
    for index, (_, creases, _) in enumerate(prepared):
        if not creases:
            continue
        template = _template_from(_split_segments(list(creases)))
        if not build_pattern(template).valid:
            continue
        if best is None or len(template) > best[0]:
            best = (len(template), index, template)
    return (best[1], best[2]) if best else None


def _project_onto_template(
    creases: Sequence[Crease],
    template: Sequence[Crease],
    *,
    radius: float = 0.06,
) -> list[Crease]:
    """Project one seed's folds onto ``template`` by edge-orientation pooling.

    For each template edge, every seed fold whose midpoint is within ``radius``
    contributes its fold angle weighted by ``cos(delta_theta)`` (the alignment
    between the fold's direction and the edge's direction).  Aligning folds
    (``cos ~ 1``) project at full strength; crossing or perpendicular folds
    (``cos ~ 0`` or negative) do not.  The weighted mean is the edge's angle.

    This preserves a free-form seed's *shape* on the dominant mesh without
    requiring exact coordinate overlap, exactly as "project the other seed's
    folds onto the nearest edges weighted by cos(delta_theta)".  Edges with no
    nearby aligned fold stay at ``0`` (bridge).
    """
    folds = [
        (
            np.array(c.p1, dtype=float),
            np.array(c.p2, dtype=float),
            float(c.angle),
        )
        for c in creases
    ]
    out: list[Crease] = []
    for edge in template:
        a = np.array(edge.p1, dtype=float)
        b = np.array(edge.p2, dtype=float)
        mid = (a + b) / 2.0
        d = b - a
        d_len = float(np.hypot(*d))
        if d_len == 0.0:
            out.append(Crease(edge.p1, edge.p2, 0.0))
            continue
        d_hat = d / d_len
        weight_total = 0.0
        angle_total = 0.0
        for fa, fb, f_angle in folds:
            f_mid = (fa + fb) / 2.0
            if float(np.hypot(*(f_mid - mid))) > radius:
                continue
            fd = fb - fa
            f_len = float(np.hypot(*fd))
            if f_len == 0.0:
                continue
            alignment = abs(float(np.dot(d_hat, fd / f_len)))  # direction-agnostic
            if alignment <= 1e-6:
                continue
            weight = alignment * (1.0 - float(np.hypot(*(f_mid - mid))) / radius)
            if weight <= 0.0:
                continue
            angle_total += weight * f_angle
            weight_total += weight
        angle = angle_total / weight_total if weight_total > 0.0 else 0.0
        out.append(Crease(edge.p1, edge.p2, angle))
    return out


def _fold_angle_along(creases: Sequence[Crease], seg: tuple[np.ndarray, np.ndarray]) -> float:
    """Fold angle of the seed crease that produced ``seg`` (0 if ambiguous/none).

    ``seg`` is a template piece, produced by splitting the seeds' folds, so it
    is always *contained* in the seed fold that covers it.
    """
    for c in creases:
        a = np.array(c.p1, dtype=float)
        b = np.array(c.p2, dtype=float)
        if _segment_on_segment(seg, a, b):
            return c.angle
    return 0.0


def complete_topology(
    seeds: Sequence[SeedPattern | Sequence[Crease]],
    *,
    min_face_angle_deg: float = 10.0,
    projection_radius: float = 0.06,
) -> tuple[list[SeedPattern], list[Crease], list[str]]:
    """Make any set of differently-topologised seeds interpolate on shared topology.

    Two paths are used, decided by how well-conditioned the *union* of every
    seed's folds is:

    * **Exact union grafting** -- if the union of all folds tiles the sheet with
      no sliver and a minimum face angle of at least ``min_face_angle_deg``, the
      template is that union (split at every crossing) and each seed is padded
      with ``0``-degree bridges wherever it has no fold. Every original fold is
      preserved to floating-point precision.
    * **Dominant projection** -- if the union is ill-conditioned (free-form
      seeds whose slanted folds cross a lattice at non-lattice points leave
      slivers or sharp triangles), the seed with the richest well-conditioned
      fold structure becomes the shared template and every seed is projected
      onto it by edge-orientation pooling (:func:`_project_onto_template`):
      folds contribute to nearby template edges weighted by ``cos(delta_theta)``.
      The richest seed keeps all of its folds; sparser seeds snap onto them.
      This follows the "resample onto the dominant seed with cos-weighted edge
      pooling" strategy and never fades a populated seed to a blank sheet.

    Returns
    -------
    (completed_seeds, template, path)
        ``completed_seeds`` are fresh :class:`SeedPattern` objects, in input
        order, sharing ``template``'s creases. ``template`` is the zero-angle
        crease list they all carry. ``path`` is ``["exact_union"]`` or
        ``["dominant_projection"]`` describing which strategy was used (empty
        when the inputs were already compatible and needed no completion).

    Raises
    ------
    IncompatibleSeedsError
        If the seeds cannot be united *and* none tiles on its own.
    """
    seeds_list = list(seeds)
    if not seeds_list:
        raise SeedError("at least one seed is required")

    prepared: list[tuple[str, list[Crease], Pattern | None]] = []
    for i, s in enumerate(seeds_list):
        if isinstance(s, SeedPattern):
            prepared.append((s.name, list(s.creases), s.pattern))
        else:
            creases = [c if isinstance(c, Crease) else Crease(**c) for c in s]  # type: ignore[misc]
            prepared.append((f"seed_{i}", creases, None))

    if len(prepared) > 1 and all(check_compatible_pair(a[1], b[1]) for a, b in pairwise(prepared)):
        out = [
            SeedPattern(name, tuple(creases), path=None, pattern=pat or build_pattern(creases))
            for name, creases, pat in prepared
        ]
        return out, list(prepared[0][1]), []

    # Path 1: exact union of every seed's folds.
    raw_all = _split_segments([c for _, creases, _ in prepared for c in creases])
    template = _template_from(raw_all)
    union_pattern = build_pattern(template)
    if union_pattern.valid and np.degrees(_min_face_angle(union_pattern)) >= min_face_angle_deg:
        completed = [_pad_seed(name, creases, template) for name, creases, _ in prepared]
        return completed, template, ["exact_union"]

    # Path 2: ill-conditioned union -> project every seed onto the dominant
    # seed's own (well-conditioned) split template by orientation pooling.
    dominant = _dominant_template(prepared)
    if dominant is None:
        names = ", ".join(repr(name) for name, _, _ in prepared)
        raise IncompatibleSeedsError(
            f"the seeds ({names}) cannot be united onto one crease template and none of them "
            "tiles on its own, so there is no dominant template to project onto"
        )
    dominant_index, template = dominant
    completed = []
    for index, (name, creases, _) in enumerate(prepared):
        if index == dominant_index:
            # The dominant seed *is* the template source: fill it directly so
            # every one of its folds is reproduced exactly, never projected.
            projected = list(_pad_seed(name, creases, template).creases)
        else:
            projected = _project_onto_template(creases, template, radius=projection_radius)
        completed.append(SeedPattern(name, tuple(projected), path=None, pattern=build_pattern(projected)))
    return completed, template, ["dominant_projection"]


def _pad_seed(name: str, creases: Sequence[Crease], template: Sequence[Crease]) -> SeedPattern:
    """Give ``creases`` the ``template`` topology, keeping each seed's own angles.

    A template segment folds at the seed's angle when the seed has that fold;
    otherwise it is a ``0``-degree bridge. Every original fold must be
    expressible as template segments, which the caller guarantees by checking
    the union tiles.
    """
    pieces: list[Crease] = []
    for origin in template:
        a = np.array(origin.p1, dtype=float)
        b = np.array(origin.p2, dtype=float)
        angle = _fold_angle_along(creases, (a, b))
        pieces.append(Crease(origin.p1, origin.p2, angle))
    return SeedPattern(name, tuple(pieces), path=None, pattern=build_pattern(pieces))


def check_compatible_pair(a: Sequence[Crease], b: Sequence[Crease]) -> bool:
    """``True`` when :func:`check_compatible` accepts the pair (topology only)."""
    try:
        check_compatible(a, b)
    except IncompatibleSeedsError:
        return False
    return True


def edit_interpolate(
    seed_a: Sequence[Crease],
    seed_b: Sequence[Crease],
    t: float,
    *,
    name_a: str = "A",
    name_b: str = "B",
) -> list[Crease]:
    """Interpolate between two seeds at parameter ``t`` in ``[0, 1]``.

    Compatible seeds (identical crease segments) are matched per crease: the
    fold angle follows the shortest circular path and the endpoints are blended.
    Seeds with displaced vertices or different connectivity are instead morphed
    through a shared *vertex correspondence* (:func:`build_morph_plan`): both
    the 2-D vertex coordinates and the fold angles move with ``t``, and edges
    unique to one seed become passive ``0``-degree hinges.  The pair is never
    rejected because of topology.

    Parameters
    ----------
    seed_a, seed_b:
        Crease patterns.  They may differ in topology or vertex positions.
    t:
        Blend factor. ``0`` reproduces ``seed_a`` and ``1`` reproduces
        ``seed_b`` exactly (same order as ``seed_a``).

    Returns
    -------
    list[Crease]
        A fresh list of fresh ``Crease`` objects.  For compatible seeds the
        order matches ``seed_a``; for a morph it is the shared edge order of
        the correspondence.
    """
    t = float(t)
    if not np.isfinite(t):
        raise ValueError(f"interpolation parameter t must be finite, got {t!r}")
    # ``t = 0`` always reproduces ``seed_a`` bit-for-bit, in its own order.
    if t == 0.0:
        return [Crease(c.p1, c.p2, c.angle) for c in seed_a]

    # Displaced vertices / different connectivity: morph through a shared
    # vertex correspondence instead of rejecting the pair or freezing it.
    if not check_compatible_pair(seed_a, seed_b):
        if t == 1.0:
            return [Crease(c.p1, c.p2, c.angle) for c in seed_b]
        return build_morph_plan(seed_a, seed_b).at(t)

    by_key: dict[tuple[tuple[float, float], tuple[float, float]], list[Crease]] = {}
    for c_b in seed_b:
        by_key.setdefault(_crease_key(c_b), []).append(c_b)
    out: list[Crease] = []
    for c_a in seed_a:
        # Patterns may contain the same segment more than once (e.g. creases 1
        # and 12 of the packaged reference). Match multiplicities in order,
        # preferring the candidate whose folded direction agrees with A, then
        # leaving only geometrically identical candidates to disambiguate.
        candidates = by_key[_crease_key(c_a)]
        if len(candidates) > 1:
            same_dir = next((c for c in candidates if _vertex_key(c.p1) == _vertex_key(c_a.p1)), candidates[0])
            candidates.remove(same_dir)
            c_b = same_dir
        else:
            c_b = candidates[0]
        # B's endpoints are stored in either orientation; blend each of A's
        # endpoints with B's endpoint at the *same* vertex so p1 maps to p1.
        b_at_start = c_b if _vertex_key(c_b.p1) == _vertex_key(c_a.p1) else Crease(c_b.p2, c_b.p1, c_b.angle)
        p1 = (
            c_a.p1[0] + t * (b_at_start.p1[0] - c_a.p1[0]),
            c_a.p1[1] + t * (b_at_start.p1[1] - c_a.p1[1]),
        )
        p2 = (
            c_a.p2[0] + t * (b_at_start.p2[0] - c_a.p2[0]),
            c_a.p2[1] + t * (b_at_start.p2[1] - c_a.p2[1]),
        )
        # Endpoints are reproduced bit-for-bit at t=0 / t=1 so the
        # interpolation endpoints are exactly the original seeds.
        if t == 0.0:
            p1, p2 = c_a.p1, c_a.p2
        elif t == 1.0:
            p1, p2 = b_at_start.p1, b_at_start.p2
        angle = interpolate_fold_angle(c_a.angle, c_b.angle, t)
        out.append(Crease((float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1])), angle))
    return out


# ---------------------------------------------------------------------------
# Population initialization
# ---------------------------------------------------------------------------


@dataclass
class InitialPopulation:
    """The GA starting population plus provenance and the seeds it came from.

    Attributes
    ----------
    population:
        ``len(provenance)`` crease patterns, index-aligned with ``provenance``.
        Original seeds are stored first (in input order), interpolated
        individuals follow, grouped by segment.
    provenance:
        One dict per individual: ``individual_id``, ``origin``
        (``"seed"`` / ``"interpolated"``), ``seed_a``, ``seed_b``, ``t``,
        ``segment`` and derived geometry metadata.
    seeds:
        The :class:`SeedPattern` inputs, unchanged.
    config:
        The initialization configuration actually used.
    """

    population: list[list[Crease]]
    provenance: list[dict[str, Any]]
    seeds: list[SeedPattern]
    config: dict[str, Any]

    def __len__(self) -> int:
        return len(self.population)

    def __getitem__(self, index: int) -> list[Crease]:
        return self.population[index]

    def summary(self) -> dict[str, Any]:
        """Population summary: counts per origin type and per segment, unique patterns."""
        n_seeds = sum(1 for p in self.provenance if p["origin"] == "seed")
        per_segment: dict[int, int] = {i: 0 for i in range(max(len(self.seeds) - 1, 0))}
        for record in self.provenance:
            if record["origin"] == "interpolated":
                per_segment[record["segment"]] += 1
        unique = {crease_hash(creases) for creases in self.population}
        return {
            "n_seed_files": len(self.seeds),
            "configured_population_size": self.config["population_size"],
            "actual_population_size": len(self.population),
            "n_seed_individuals": n_seeds,
            "n_interpolated_individuals": len(self.population) - n_seeds,
            "n_per_segment": per_segment,
            "n_unique_patterns": len(unique),
            "config": dict(self.config),
        }


def _t_values(n_between: int) -> list[float]:
    """Interior sample points ``k/(n_between+1)`` for ``k = 1..n_between``."""
    return [(k / (n_between + 1.0)) for k in range(1, n_between + 1)]


def _even_split(total: int, parts: int) -> list[int]:
    """Split ``total`` across ``parts`` segments, giving the remainder to the earliest."""
    if parts <= 0:
        if total:
            raise ValueError("cannot distribute interpolated individuals with fewer than two seeds")
        return []
    base, extra = divmod(total, parts)
    return [base + (1 if i < extra else 0) for i in range(parts)]


def interpolate_seeds(
    seeds: Sequence[SeedPattern | Sequence[Crease]],
    t: float,
    segment: int,
) -> list[Crease]:
    """Interpolate across the seed chain at global ``t`` in ``[0, len(seeds)-1]``.

    ``t = k`` reproduces seed ``k``; fractional ``t`` lies inside segment
    ``floor(t)``.  Useful for a smooth scalar index over the whole chain.
    """
    n = len(seeds)
    if n < 2:
        raise ValueError("interpolating along the chain needs at least two seeds")
    t = float(t)
    if not (0.0 <= t <= n - 1):
        raise ValueError(f"chain parameter t must lie in [0, {n - 1}], got {t}")
    if t == n - 1:
        a_idx = b_idx = n - 1
        local = 0.0
    else:
        a_idx = int(np.floor(t))
        b_idx = a_idx + 1
        local = t - a_idx

    def _creases(seed: SeedPattern | Sequence[Crease]) -> Sequence[Crease]:
        return seed.creases if isinstance(seed, SeedPattern) else seed

    creases_a = _creases(seeds[a_idx])
    if a_idx == b_idx:
        return list(creases_a)
    creases_b = _creases(seeds[b_idx])
    return edit_interpolate(creases_a, creases_b, local, name_a=f"seed_{a_idx}", name_b=f"seed_{b_idx}")


def initialize_population(
    seeds: Sequence[SeedPattern | str | Path | Sequence[Crease]],
    population_size: int,
    *,
    samples_per_segment: int | None = None,
    allow_duplicates: bool = False,
) -> InitialPopulation:
    """Build the GA starting population by interpolating between seed patterns.

    The population contains every original seed exactly once (first,
    input order) and ``population_size - len(seeds)`` interpolated individuals
    distributed evenly across the neighbouring seed segments: segment ``k``
    joins ``seed_k`` and ``seed_{k+1}``.  Interpolation is deterministic (no
    random component), so the same inputs always give the same population.

    Parameters
    ----------
    seeds:
        Two or more seeds: :class:`SeedPattern` objects, JSON paths, or raw
        crease lists.  Neighbouring seeds may have different topology or
        displaced vertices; they are morphed through a vertex correspondence
        (:func:`build_morph_plan`) rather than rejected.
    population_size:
        Total number of individuals, including the seeds.  Must be at least
        ``len(seeds)``; extra room goes to the interpolated individuals.
    samples_per_segment:
        Optional fixed number of interpolated individuals in *every* segment.
        When given it overrides ``population_size`` for the interpolated
        portion, and the requested ``population_size`` must match exactly
        ``len(seeds) + (len(seeds) - 1) * samples_per_segment``.
    allow_duplicates:
        When ``False`` (default) an interpolated individual that reproduces an
        earlier pattern raises :class:`ValueError`, so silent duplicates at
        interpolation boundaries are never accepted.

    Raises
    ------
    SeedError
        If fewer than two seeds are supplied or ``population_size`` is too small.
    ValueError
        On inconsistent sizing or accidental duplicate individuals.
    """
    seed_list: list[SeedPattern] = []
    for s in seeds:
        if isinstance(s, (str, Path)):
            seed_list.append(load_seed(s))
        elif isinstance(s, SeedPattern):
            seed_list.append(s)
        else:
            creases = [c if isinstance(c, Crease) else Crease(**c) for c in s]  # type: ignore[misc]
            pattern = _validate_seed(list(creases), f"seed_{len(seed_list)}")
            seed_list.append(SeedPattern(f"seed_{len(seed_list)}", tuple(creases), pattern=pattern))

    # Reject repeated seed names so provenance stays unambiguous, while
    # preserving the caller's order.
    unique_seeds: list[SeedPattern] = []
    seen_names: set[str] = set()
    for seed in seed_list:
        if seed.name.casefold() in seen_names:
            raise SeedError(f"duplicate seed name {seed.name!r}")
        seen_names.add(seed.name.casefold())
        unique_seeds.append(seed)
    seed_list = unique_seeds

    if len(seed_list) < 2:
        raise SeedError("interpolation initialization needs at least two seed patterns")
    population_size = int(population_size)
    n_seeds = len(seed_list)
    n_segments = n_seeds - 1

    # Seeds may legitimately differ in topology or vertex positions.  Each
    # neighbouring pair gets a vertex correspondence so both coordinates and
    # fold angles move with t; no static template freezes the geometry.
    topology_padded = False
    plans: dict[int, MorphPlan] = {}
    for k in range(n_segments):
        if not check_compatible_pair(seed_list[k].creases, seed_list[k + 1].creases):
            topology_padded = True
            plans[k] = build_morph_plan(seed_list[k].creases, seed_list[k + 1].creases)
    completion_path: list[str] = ["vertex_morph"] if plans else []
    n_template_creases = max((plan.n_edges for plan in plans.values()), default=None)

    if samples_per_segment is not None:
        if samples_per_segment < 1:
            raise ValueError("samples_per_segment must be >= 1")
        n_interpolated = n_segments * int(samples_per_segment)
        expected = n_seeds + n_interpolated
        if population_size != expected:
            raise ValueError(
                f"population_size={population_size} is inconsistent with samples_per_segment="
                f"{samples_per_segment}: expected {expected} (= {n_seeds} seeds + "
                f"{n_segments} segments x {samples_per_segment})"
            )
    if population_size < n_seeds:
        raise SeedError(f"population_size={population_size} cannot hold {n_seeds} distinct seeds")
    n_interpolated = population_size - n_seeds
    per_segment = _even_split(n_interpolated, n_segments)

    population: list[list[Crease]] = []
    provenance: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()

    for k, seed in enumerate(seed_list):
        creases = seed.as_list()
        digest = crease_hash(creases)
        seen_hashes.add(digest)
        population.append(creases)
        provenance.append(
            {
                "individual_id": len(population) - 1,
                "origin": "seed",
                "seed_a": seed.name,
                "seed_b": seed.name,
                "t": 0.0,
                "segment": k if n_segments else 0,
                "n_creases": len(creases),
                "crease_hash": digest,
            }
        )

    for k in range(n_segments):
        seed_a, seed_b = seed_list[k], seed_list[k + 1]
        plan = plans.get(k)
        for local_t in _t_values(per_segment[k]):
            if plan is not None:
                creases = plan.at(local_t)
            else:
                creases = edit_interpolate(
                    seed_a.creases, seed_b.creases, local_t, name_a=seed_a.name, name_b=seed_b.name
                )
            digest = crease_hash(creases)
            if digest in seen_hashes and not allow_duplicates:
                raise ValueError(
                    f"interpolated individual on segment {k} ({seed_a.name!r} -> {seed_b.name!r}, "
                    f"t={local_t:.6f}) duplicates an existing pattern; use allow_duplicates=True"
                )
            seen_hashes.add(digest)
            population.append(creases)
            provenance.append(
                {
                    "individual_id": len(population) - 1,
                    "origin": "interpolated",
                    "seed_a": seed_a.name,
                    "seed_b": seed_b.name,
                    "t": local_t,
                    "segment": k,
                    "n_creases": len(creases),
                    "crease_hash": digest,
                }
            )

    config = {
        "population_size": population_size,
        "samples_per_segment": samples_per_segment,
        "n_segments": n_segments,
        "per_segment": per_segment,
        "allow_duplicates": allow_duplicates,
        "seed_names": [s.name for s in seed_list],
        "strategy": "seed_interpolation",
        "topology_padded": topology_padded,
        "n_template_creases": n_template_creases,
        "completion_path": completion_path,
    }
    return InitialPopulation(population=population, provenance=provenance, seeds=list(seed_list), config=config)


__all__ = [
    "IncompatibleSeedsError",
    "InitialPopulation",
    "MorphPlan",
    "SeedError",
    "SeedPattern",
    "build_morph_plan",
    "check_compatible",
    "check_compatible_pair",
    "complete_topology",
    "crease_hash",
    "crease_topology",
    "edit_interpolate",
    "initialize_population",
    "interpolate_fold_angle",
    "interpolate_seeds",
    "load_seed",
    "load_seeds",
    "morph_interpolate",
    "wrap_fold_angle",
]
