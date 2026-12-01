"""Origami simulation package.

Public entry points are grouped into:

- simulation domain/model construction in `geometry`, `model`, `dynamics`
- fitness/evaluation interfaces in `evaluation`
- reusable reference inputs in `patterns`
- crease input normalization in `serialization`
"""

from .constants import (
    MAX_FOLD,
    PAPER_MASS,
    THICK,
    VIB_AMP_X,
    VIB_AMP_Z,
    VIB_FREQ,
    Z0,
    M,
    S,
    V,
)
from .dynamics import drive_table, paper_centroid, run_simulation
from .evaluation import compute_forward_displacement, evaluate_batch, evaluate_individual, evaluate_population
from .geometry import build_pattern
from .initialization import (
    IncompatibleSeedsError,
    InitialPopulation,
    MorphPlan,
    SeedError,
    SeedPattern,
    build_morph_plan,
    check_compatible,
    complete_topology,
    edit_interpolate,
    initialize_population,
    interpolate_seeds,
    load_seed,
    load_seeds,
    morph_interpolate,
)
from .model import compile_model, generate_xml
from .patterns import (
    DEFAULT_PATTERN_JSON,
    load_default_creases,
    reference_miura_legacy_creases,
    reference_miura_render_creases,
)
from .plotting import plot_creases, plot_pattern
from .serialization import CREASE_SCHEMA, load_creases_from_json, normalize_creases, save_creases_to_json
from .types import Crease, Pattern, SimulationResult

__version__ = "1.4.0"

__all__ = [
    "CREASE_SCHEMA",
    "DEFAULT_PATTERN_JSON",
    "MAX_FOLD",
    "PAPER_MASS",
    "THICK",
    "VIB_AMP_X",
    "VIB_AMP_Z",
    "VIB_FREQ",
    "Z0",
    "Crease",
    "IncompatibleSeedsError",
    "InitialPopulation",
    "M",
    "MorphPlan",
    "Pattern",
    "S",
    "SeedError",
    "SeedPattern",
    "SimulationResult",
    "V",
    "build_morph_plan",
    "build_pattern",
    "check_compatible",
    "compile_model",
    "complete_topology",
    "compute_forward_displacement",
    "drive_table",
    "edit_interpolate",
    "evaluate_batch",
    "evaluate_individual",
    "evaluate_population",
    "generate_xml",
    "initialize_population",
    "interpolate_seeds",
    "load_creases_from_json",
    "load_default_creases",
    "load_seed",
    "load_seeds",
    "morph_interpolate",
    "normalize_creases",
    "paper_centroid",
    "plot_creases",
    "plot_pattern",
    "reference_miura_legacy_creases",
    "reference_miura_render_creases",
    "run_simulation",
    "save_creases_to_json",
]
