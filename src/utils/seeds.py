"""Seed management. Fixed seeds are a reproducibility requirement, not a nicety."""

from __future__ import annotations

import os
import random

import numpy as np


def set_seeds(seed: int) -> np.random.Generator:
    """Seed every RNG we touch and return a NumPy Generator for explicit use."""
    random.seed(seed)
    np.random.seed(seed)
    os.environ["PYTHONHASHSEED"] = str(seed)
    return np.random.default_rng(seed)
