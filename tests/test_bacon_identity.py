"""The Goodman-Bacon decomposition must reproduce the TWFE coefficient exactly.

No maintained Python package implements this decomposition, so `src/identification/
bacon.py` implements Theorem 1 directly. The correctness proof for that implementation
is the paper's central identity: on a balanced panel, the naive two-way fixed-effects
DiD coefficient equals the weight-weighted average of every 2x2 comparison.

If the weights are wrong, this identity breaks. That makes it a far stronger test than
checking any individual number looks plausible.
"""

from __future__ import annotations

import numpy as np
import pytest

from src.identification.bacon import (
    FORBIDDEN,
    decompose,
    summarise,
    twfe_coefficient,
    verdict,
)
from src.identification.sample import make_parallel_trends_panel


@pytest.mark.parametrize("seed", [3, 7, 15])
def test_weighted_2x2s_reproduce_the_twfe_coefficient(seed):
    """The identity. This is what proves the weights are right."""
    sample = make_parallel_trends_panel(
        n_units=24, n_periods=60, n_treated=12, effect=5.0, seed=seed
    )
    table = decompose(sample)
    assert not table.empty

    implied = float((table["weight"] * table["estimate"]).sum())
    actual = twfe_coefficient(sample)

    assert implied == pytest.approx(actual, rel=1e-6, abs=1e-8), (
        f"Bacon weights do not reproduce TWFE: implied {implied:.8f} vs actual {actual:.8f}"
    )


def test_weights_sum_to_one():
    sample = make_parallel_trends_panel(n_units=24, n_periods=60, n_treated=12, seed=3)
    table = decompose(sample)
    assert table["weight"].sum() == pytest.approx(1.0, abs=1e-10)
    assert (table["weight"] >= -1e-12).all(), "a Bacon weight came out negative"


def test_forbidden_comparisons_are_labelled():
    """Already-treated-as-control 2x2s must be flagged, since that is the whole point."""
    sample = make_parallel_trends_panel(n_units=24, n_periods=60, n_treated=12, seed=3)
    table = decompose(sample)

    forbidden = table[table["comparison"] == FORBIDDEN]
    assert len(forbidden) > 0, "a staggered panel must generate forbidden comparisons"
    assert forbidden["forbidden"].all()
    assert not table[table["comparison"] != FORBIDDEN]["forbidden"].any()

    # In every forbidden row the control cohort must be treated strictly earlier.
    assert (forbidden["control_group"] < forbidden["treated_group"]).all()


def test_no_forbidden_weight_without_staggering():
    """With a single adoption cohort there are no bad comparisons to make."""
    sample = make_parallel_trends_panel(
        n_units=20, n_periods=50, n_treated=8, first_treat_range=(25, 25), seed=5
    )
    table = decompose(sample)
    summary = summarise(table, twfe_coefficient(sample))
    bad = float(summary.loc[summary["forbidden"], "weight"].sum())

    assert bad == pytest.approx(0.0, abs=1e-12)
    assert verdict(summary).startswith("GREEN")


def test_summary_partitions_the_estimand():
    sample = make_parallel_trends_panel(n_units=24, n_periods=60, n_treated=12, seed=3)
    table = decompose(sample)
    summary = summarise(table, twfe_coefficient(sample))

    assert summary["weight"].sum() == pytest.approx(1.0, abs=1e-10)
    assert summary["implied_twfe"].iloc[0] == pytest.approx(
        summary["twfe_coefficient"].iloc[0], rel=1e-6
    )
    assert np.isfinite(summary["avg_estimate"]).all()
