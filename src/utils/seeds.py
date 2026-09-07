"""Seed management. Fixed seeds are a reproducibility requirement, not a nicety."""

from __future__ import annotations

import os
import random
import sys
import warnings

import numpy as np


def hash_randomization_pinned() -> bool:
    """True when this interpreter started with a fixed PYTHONHASHSEED.

    Python's hash randomization is fixed at interpreter start-up, so it can only be
    pinned from outside the process (the Makefile exports ``PYTHONHASHSEED=0``).
    Setting ``os.environ`` here would affect child processes only, and the earlier
    version of this module did exactly that while appearing to pin the current one.
    """
    return not sys.flags.hash_randomization or os.environ.get("PYTHONHASHSEED") not in (None, "", "random")


def set_seeds(seed: int) -> np.random.Generator:
    """Seed every RNG we touch and return a NumPy Generator for explicit use.

    Warns once when hash randomization is active: pyfixest's saturated event study
    then iterates part of its design in a per-process order, which moves analytical
    standard errors at the 1e-4 level between runs (AUDIT.md S4-5). Run modules through
    ``make`` or with ``PYTHONHASHSEED=0`` for byte-reproducible artifacts.
    """
    random.seed(seed)
    np.random.seed(seed)
    if not hash_randomization_pinned():
        warnings.warn(
            "PYTHONHASHSEED is not pinned for this process; pyfixest-based artifacts may "
            "differ at the 1e-4 level between runs. Use `make` (which exports "
            "PYTHONHASHSEED=0) or set it before starting Python.",
            RuntimeWarning,
            stacklevel=2,
        )
    return np.random.default_rng(seed)
