"""Overlap: the treatment residual `v = D - m(X)` must be non-degenerate.

For a continuous dose there is no propensity score to trim. The analogue of positivity
is that the dose retains variation after `X` is partialled out -- if `v` collapses in
some region of the covariate space, the dose is determined by `X` there and no
counterfactual exists to identify a response.

These tests pin the diagnostic's behaviour in both directions: it must pass a panel
where the dose carries genuine exogenous variation, and it must fire on one where the
dose is a deterministic function of `X`.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.identification.overlap import (
    THIN_SUPPORT_RATIO,
    cross_fit,
    overlap_diagnostics,
    run,
    verdict,
)
from src.identification.sample import IdentificationSample, load_real
from src.utils.config import load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config("conf/config.yaml")


def _panel(deterministic: bool, seed: int = 0) -> IdentificationSample:
    """A panel whose dose is either genuinely stochastic or a pure function of X."""
    rng = np.random.default_rng(seed)
    n_units, n_periods = 24, 48
    rows = []
    for i in range(n_units):
        level = rng.normal(0, 1)
        for t in range(n_periods):
            x1 = rng.normal(level, 1.0)
            x2 = rng.normal(0, 1.0)
            signal = 0.6 * x1 + 0.3 * x2
            dose = signal if deterministic else signal + rng.normal(0, 1.5)
            rows.append(
                {
                    "zone": f"Z{i:02d}",
                    "time_idx": t,
                    "retail_price_usd_mwh": 100 + 3 * dose + rng.normal(0, 2),
                    "dc_load_gw": dose,
                    "henry_hub_usd_mmbtu": x1,
                    "cooling_degree_days": x2,
                    "cohort_idx": 0,
                    "ever_treated": 0,
                    "treated_post": 0,
                    "rel_time": np.nan,
                }
            )
    return IdentificationSample(
        data=pd.DataFrame(rows),
        source="synthetic",
        outcome="retail_price_usd_mwh",
        treatment="dc_load_gw",
        controls=["henry_hub_usd_mmbtu", "cooling_degree_days"],
        reason=None,
        meta={"threshold_gw": 1.0},
    )


def test_residual_is_non_degenerate_when_dose_has_exogenous_variation(cfg):
    sample = _panel(deterministic=False)
    data = sample.data
    fitted = cross_fit(
        data, sample.controls, sample.treatment,
        unit_col="zone", n_folds=5, cfg=cfg, seed=0,
    )
    residual = data[sample.treatment] - fitted
    binned, summary = overlap_diagnostics(data, fitted, residual, sample)

    assert summary["residual_sd"] > 0
    assert summary["residual_share_of_dose_variance"] > 0.20, (
        "less than 20% of dose variance survived X on a panel built with a large "
        "exogenous dose component"
    )
    assert summary["n_thin_bins"] == 0, binned.to_string()
    assert not binned["residual_sd_ratio"].isna().any()


def test_thin_support_is_detected_when_dose_is_determined_by_x(cfg):
    """The check must be able to fail: a dose that is a pure function of X is a RED."""
    sample = _panel(deterministic=True)
    data = sample.data
    fitted = cross_fit(
        data, sample.controls, sample.treatment,
        unit_col="zone", n_folds=5, cfg=cfg, seed=0,
    )
    residual = data[sample.treatment] - fitted
    _, summary = overlap_diagnostics(data, fitted, residual, sample)

    assert summary["m_cross_fit_r2"] > 0.5, (
        "m(X) should predict a deterministic dose well; if it cannot, this test is "
        "not exercising what it claims to"
    )
    assert summary["residual_share_of_dose_variance"] < 0.30
    assert not verdict(summary).startswith("GREEN")


def test_negative_r2_is_not_reported_as_green():
    """A big residual from an unpredictive model is not demonstrated overlap.

    This distinction matters on the real panel: folds are grouped by zone and the dose
    is largely a fixed zone characteristic, so `m(X)` can score a negative out-of-fold
    R2 while the residual looks healthy. Calling that GREEN would invert the finding.
    """
    summary = {
        "m_cross_fit_r2": -0.85,
        "residual_share_of_dose_variance": 1.8,
        "share_obs_in_thin_bins": 0.0,
    }
    assert verdict(summary).startswith("AMBER")
    assert "uninformative" in verdict(summary)


def test_thin_support_ratio_is_a_documented_constant():
    assert 0 < THIN_SUPPORT_RATIO < 1


def test_real_panel_reports_not_estimable_rather_than_guessing(cfg):
    """With no treatment series the check must decline, not fabricate a verdict."""
    sample = load_real(cfg)
    out = run(cfg, sample)
    if sample.estimable:
        pytest.skip("treatment series is now populated; this guard no longer applies")
    assert out["summary"] is None
    assert out["binned"]["status"].iloc[0] == "not_estimable"
    assert "dc_load_events.csv" in out["binned"]["reason"].iloc[0]
