"""Inference with few treated clusters: exactness, floors, and honest labels.

The earlier claim that the wild cluster bootstrap cannot fall below 2^-G was false
(AUDIT.md S2-1). These tests pin what is actually true: randomization inference is
exact and its floor is one over the number of assignments; the validation routine
reports size and power per method; the census never asserts a bootstrap floor.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from src.identification.inference import (
    _assignment_count,
    cluster_census,
    randomization_inference,
    validate,
)
from src.identification.sample import make_parallel_trends_panel
from src.utils.config import load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config("conf/config.yaml")


def _with_treated_post(sample):
    data = sample.data.copy()
    data["treated_post"] = (
        (data["cohort_idx"] > 0) & (data["time_idx"] >= data["cohort_idx"])
    ).astype(int)
    return data


def test_assignment_count_matches_combinatorics():
    assert _assignment_count(20, 1, 1) == 20
    assert _assignment_count(20, 2, 1) == math.comb(20, 2)
    assert _assignment_count(20, 2, 2) == math.comb(20, 2) * 2
    assert _assignment_count(20, 0, 0) == 0


def test_exact_randomization_p_is_a_multiple_of_the_floor():
    """One treated unit among twelve: exactly twelve assignments, p in {1/12, ..., 1}."""
    sample = make_parallel_trends_panel(
        n_units=12, n_periods=40, n_treated=1, effect=0.0, first_treat_range=(20, 20), seed=5
    )
    res = randomization_inference(_with_treated_post(sample), sample, seed=0)
    assert res["ri_exact"] is True
    assert res["n_permutations"] == 12
    assert res["ri_floor"] == pytest.approx(1 / 12)
    k = res["p_value"] * 12
    assert abs(k - round(k)) < 1e-9 and 1 <= round(k) <= 12


def test_exact_randomization_agrees_with_brute_force():
    """Recompute the enumerated p-value by hand and compare."""
    import pyfixest as pf

    sample = make_parallel_trends_panel(
        n_units=10, n_periods=36, n_treated=1, effect=4.0, first_treat_range=(18, 18), seed=2
    )
    data = _with_treated_post(sample)
    res = randomization_inference(data, sample, seed=0)
    onset = sample.cohorts[0]
    stats = []
    for zone in sorted(data["zone"].unique()):
        w = data.copy()
        w["tp"] = ((w["zone"] == zone) & (w["time_idx"] >= onset)).astype(int)
        r = pf.feols("retail_price_usd_mwh ~ tp | zone + time_idx", data=w, vcov={"CRV1": "zone"}).tidy().loc["tp"]
        stats.append(abs(float(r["Estimate"] / r["Std. Error"])))
    observed = abs(res["t_stat"])
    expected = np.mean(np.array(stats) >= observed - 1e-12)
    assert res["p_value"] == pytest.approx(expected)


def test_census_reports_the_randomization_floor_not_a_bootstrap_floor():
    sample = make_parallel_trends_panel(n_units=20, n_treated=1, first_treat_range=(30, 30), seed=1)
    census = cluster_census(sample)
    assert census["n_distinct_assignments"] == 20
    assert census["min_attainable_ri_p"] == pytest.approx(0.05)
    assert "2^" not in census["limitation"]
    assert "min_attainable_wcb_p" not in census


@pytest.mark.slow
def test_validation_table_reports_size_and_power_per_method(cfg):
    table = validate(cfg, treated_counts=(1, 4), effects=(0.0, 3.0), seeds=(7, 11, 13),
                     n_boot=199, ri_permutations=100)
    assert set(table["method"]) == {
        "analytical CRV1 (t reference)",
        "wild cluster bootstrap-t (WCR-11)",
        "randomization inference (onset permuted)",
    }
    assert set(table["n_treated_clusters"]) == {1, 4}
    ri_size = table[(table["method"].str.startswith("randomization")) & (table["true_effect"] == 0)]
    # Exact randomization inference cannot exceed its nominal size.
    assert (ri_size["reject_rate_5pct"] <= 0.05 + 1e-9).all()
    ri_power4 = table[(table["method"].str.startswith("randomization")) & (table["true_effect"] > 0)
                      & (table["n_treated_clusters"] == 4)]
    assert float(ri_power4["reject_rate_5pct"].iloc[0]) > 0.5
