"""Seed a GA/ES population by interpolating between crease-pattern JSON files.

Run from the repository root:

    python examples/06_seed_interpolation.py

The example uses the four seed files in ``notebooks/data`` and shows the
provenance of every generated individual before scoring them with the batch
evaluator.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from origami_engine import (
    MAX_FOLD,
    Crease,
    build_pattern,
    evaluate_batch,
    initialize_population,
    load_seeds,
)

SEED_DIR = ROOT / "notebooks" / "data"


def main() -> None:
    seed_paths = sorted(SEED_DIR.glob("*.json"))
    seeds = load_seeds(seed_paths)

    # Scoring even a small population at the full 8 s horizon is the most
    # expensive part of the script, so keep the benchmark short here.
    duration = 0.5
    fold_duration = 0.25

    result = initialize_population(seeds, population_size=15)
    summary = result.summary()

    print(f"Seeds             : {summary['n_seed_files']}")
    print(f"Population size   : {summary['actual_population_size']}")
    print(f"Original seeds    : {summary['n_seed_individuals']}")
    print(f"Interpolated      : {summary['n_interpolated_individuals']}")
    print(f"Per segment       : {summary['n_per_segment']}")
    print(f"Unique patterns   : {summary['n_unique_patterns']}")
    print()

    for record in result.provenance:
        print(
            f"[{record['individual_id']:2d}] {record['origin']:12s} "
            f"{record['seed_a']:>18s} -> {record['seed_b']:<18s} t={record['t']:.3f}"
        )

    # Every generated individual is still a valid crease pattern.
    assert all(build_pattern(creases).valid for creases in result.population)

    # Mixed start: keep the interpolated population and append random genomes,
    # showing that the two strategies compose without touching the GA operators.
    rng = np.random.default_rng(0)
    base = seeds[0].as_list()
    for _ in range(3):
        scales = rng.uniform(0.5, 1.5, len(base))
        result.population.append(
            [Crease(c.p1, c.p2, float(np.clip(c.angle * s, -MAX_FOLD, MAX_FOLD))) for c, s in zip(base, scales)]
        )

    scores = evaluate_batch(result.population, duration=duration, fold_duration=fold_duration, n_workers=1)
    finite = np.isfinite(scores)
    print()
    print(f"Evaluated         : {len(scores)} individuals ({int(finite.sum())} valid, duration={duration}s)")
    if finite.any():
        print(f"Best displacement : {scores[finite].max():+.6f} m")


if __name__ == "__main__":
    main()
