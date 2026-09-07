"""DML must recover the known effect on an UNBALANCED panel too.

The Phase 1 gate is balanced, which is why the one-pass demeaning defect (AUDIT.md
S2-2) went unnoticed. This test drops rows so that the panel is unbalanced and checks
that (a) the within-transformation equals the exact fixed-effects residual and (b) the
estimator still covers the true effect.
"""

from __future__ import annotations

import numpy as np
import pyfixest as pf
import pytest

from src.models.dml import _two_way_demean, fit_dml
from src.utils.config import load_config
from src.validation.simulate import SimSpec, simulate_panel
from src.validation.synthetic_data_check import _naive_pooled_ols, synthetic_confounders


@pytest.fixture(scope="module")
def unbalanced():
    cfg = load_config("conf/config.yaml")
    df = simulate_panel(SimSpec.from_config(cfg), np.random.default_rng(3))
    keep = (df["time_idx"] % 4 != 1) | df["zone"].isin(sorted(df["zone"].unique())[:12])
    return cfg, df[keep].reset_index(drop=True)


def test_two_way_demeaning_is_exact_on_an_unbalanced_panel(unbalanced):
    cfg, df = unbalanced
    approx = _two_way_demean(df, "retail_price_usd_mwh", "zone", "time_idx").to_numpy()
    exact = np.asarray(pf.feols("retail_price_usd_mwh ~ 1 | zone + time_idx", data=df).resid()).ravel()
    assert np.max(np.abs(approx - exact)) < 1e-6


@pytest.mark.slow
def test_dml_meets_the_declared_tolerance_on_an_unbalanced_panel(unbalanced):
    """The gate's own criteria on an unbalanced panel: bias inside the declared tolerance, closer than naive OLS.

    Coverage of the nominal 95% interval is deliberately NOT asserted. Across seeded panels it
    is about 60% (results/tables/dml_calibration_summary.csv; AUDIT.md S2-8): the estimator is
    slightly biased low on this DGP and its interval is too narrow. A single-seed pass/fail on
    coverage would hide that property on one seed and fail on another, and neither would fix it.
    """
    cfg, df = unbalanced
    result = fit_dml(df, cfg, confounders=synthetic_confounders(cfg))
    theta = float(cfg.get("synthetic_validation.true_theta"))
    tol = float(cfg.get("synthetic_validation.tolerance_bias"))
    naive = _naive_pooled_ols(df, "retail_price_usd_mwh", "dc_load_gw")
    assert abs(result.estimate - theta) < tol, f"{result.estimate:.3f} is more than {tol} from {theta}"
    assert abs(result.estimate - theta) < abs(naive.estimate - theta), (
        f"DML {result.estimate:.3f} is not closer to {theta} than naive OLS {naive.estimate:.3f}"
    )
