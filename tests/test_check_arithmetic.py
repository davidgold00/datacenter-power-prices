"""Arithmetic of the identification checks, pinned on hand-computable fixtures.

Oster's delta, the standardized mean difference, the fold-isolation guard and the
mediator guard are each simple enough to check by hand; a wrong sign or a swapped
argument in any of them would produce a confident wrong verdict.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.identification.balance import standardized_mean_differences
from src.identification.coef_stability import oster_beta_star, oster_delta
from src.identification.nuisance_diag import verify_fold_isolation, verify_no_mediators
from src.identification.sample import IdentificationSample
from src.utils.config import load_config


def test_oster_delta_matches_hand_calculation():
    # beta moves 2.0 -> 1.5 as R2 rises 0.10 -> 0.30; R2max = 0.50
    delta = oster_delta(beta_full=1.5, r2_full=0.30, beta_restricted=2.0, r2_restricted=0.10, r2_max=0.50)
    # delta = beta_full (R2f - R2r) / ((beta_r - beta_f)(R2max - R2f)) = 1.5*0.2 / (0.5*0.2) = 3
    assert delta == pytest.approx(3.0)


def test_oster_delta_is_undefined_when_controls_do_not_move_beta():
    assert np.isnan(oster_delta(1.5, 0.30, 1.5, 0.10, 0.50))


def test_oster_beta_star_at_delta_one():
    # beta* = beta_f - 1 * (beta_r - beta_f)(R2max - R2f)/(R2f - R2r) = 1.5 - 0.5*0.2/0.2 = 1.0
    assert oster_beta_star(1.5, 0.30, 2.0, 0.10, 0.50, delta=1.0) == pytest.approx(1.0)


def test_smd_uses_pooled_sd_and_flags_single_treated_unit():
    zone_means = pd.DataFrame({
        "x": [10.0, 12.0, 14.0, 20.0, 22.0],
        "ever_treated": [0, 0, 0, 1, 1],
    }, index=list("abcde"))
    table = standardized_mean_differences(zone_means, ["x"])
    mt, mc = 21.0, 12.0
    pooled = np.sqrt((np.var([20, 22], ddof=1) + np.var([10, 12, 14], ddof=1)) / 2)
    assert table.loc[0, "smd"] == pytest.approx((mt - mc) / pooled)
    assert table.loc[0, "smd_denominator"] == "pooled_sd"
    single = standardized_mean_differences(zone_means.iloc[:4], ["x"])
    assert single.loc[0, "smd_denominator"] == "control_sd_only"
    assert np.isnan(single.loc[0, "smd_se"])


def test_fold_isolation_is_leakage_free_by_unit():
    data = pd.DataFrame({"zone": np.repeat([f"Z{i}" for i in range(8)], 5), "y": np.arange(40.0)})
    out = verify_fold_isolation(data, "zone", n_folds=4)
    assert out["cross_fitting_leakage_free"] is True
    assert out["zones_appearing_in_both_train_and_test"] == 0


def test_mediator_guard_catches_a_forbidden_control():
    cfg = load_config("conf/config.yaml")
    sample = IdentificationSample(
        data=pd.DataFrame({"zone": ["A"], "time_idx": [0]}), source="real",
        outcome="retail_price_usd_mwh", treatment="dc_load_gw",
        controls=["henry_hub_usd_mmbtu", "sysload_total_mwh"],
    )
    out = verify_no_mediators(cfg, sample)
    assert out["no_bad_controls"] is False
    assert "sysload_total_mwh" in out["forbidden_control_names"]
