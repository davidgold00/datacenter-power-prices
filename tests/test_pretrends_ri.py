"""The randomization pre-trends test: valid with one treated zone, and still has power.

`pretrends_validation.csv` shows the cluster-bootstrap sup-t fires on every true-null
panel when one zone is treated. These tests pin that the replacement does not, and that
it still catches a real divergence.
"""

from __future__ import annotations

import pytest

from src.identification.pretrends import (
    lead_statistics,
    placebo_assignments,
    randomization_joint_test,
    sun_abraham,
)
from src.identification.sample import make_parallel_trends_panel

LEADS, LAGS = 12, 24


def test_placebo_assignments_enumerate_one_treated_unit():
    import numpy as np

    sample = make_parallel_trends_panel(n_units=15, n_treated=1, first_treat_range=(25, 25), seed=3)
    assignments, exact = placebo_assignments(sample, max_assignments=1000, rng=np.random.default_rng(0))
    assert exact and len(assignments) == 15
    assert all(len(a) == 1 for a in assignments)


def test_lead_statistics_are_pre_period_only():
    import pandas as pd

    coefs = pd.DataFrame({"rel_time": [-3, -2, 0, 1], "estimate": [1.0, -2.0, 50.0, 60.0]})
    stats = lead_statistics(coefs)
    assert stats["max_abs_lead"] == 2.0
    assert stats["n_leads"] == 2


@pytest.mark.slow
@pytest.mark.parametrize("seed", [7, 13])
def test_randomization_test_does_not_fire_on_a_null_panel_with_one_treated_unit(seed):
    sample = make_parallel_trends_panel(
        n_units=20, n_treated=1, trend_strength=0.0, first_treat_range=(28, 32), seed=seed
    )
    test = randomization_joint_test(sample, sun_abraham, LEADS, LAGS, label="sun_abraham", seed=1)
    assert test["ri_exact"] is True and test["n_assignments"] == 20
    assert test["p_value"] >= 0.05, f"false positive on a true-null panel: p = {test['p_value']}"


@pytest.mark.slow
def test_randomization_test_detects_a_strong_pretrend_with_one_treated_unit():
    sample = make_parallel_trends_panel(
        n_units=20, n_treated=1, trend_strength=1.5, first_treat_range=(30, 30), seed=11
    )
    test = randomization_joint_test(sample, sun_abraham, LEADS, LAGS, label="sun_abraham", seed=1)
    assert test["p_value"] <= 0.05, f"missed a 1.5 $/MWh-per-month pre-trend: p = {test['p_value']}"
