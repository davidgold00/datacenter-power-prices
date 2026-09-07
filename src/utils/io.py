"""Table writers that make regenerated artifacts byte-stable.

Two consecutive runs of the same estimator differ in the sixteenth digit whenever a
BLAS reduction order changes. Writing floats with ten significant digits keeps every
number meaningfully identical while making `git diff` on a regenerated table empty,
which is what lets `make all` prove it reproduces the committed results.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

FLOAT_FORMAT = "%.10g"


def write_csv(df: pd.DataFrame, path: Path | str, **kwargs) -> Path:
    """Write a table with stable float formatting and no index."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    kwargs.setdefault("index", False)
    kwargs.setdefault("float_format", FLOAT_FORMAT)
    df.to_csv(path, **kwargs)
    return path
