"""The pre-trends check must have both correct size and real power.

A check that never fires is not evidence, and a check that always fires is worse than
none. These tests pin both directions on panels whose truth is known by construction:

* `trend_strength = 0`  -- parallel trends is exactly true; the leads must come back
  jointly insignificant.
* `trend_strength > 0`  -- a linear divergence of known size; it must be detected.

The size direction is what caught two real defects during Phase 4: unclustered standard
errors out of `pyfixest`'s saturated event study (~80% false positives), and a
bootstrap-Wald joint test whose covariance inversion was miscalibrated (~60%). Both
would have produced a confident, wrong RED verdict on the real panel.
"""

from __future__ import annotations

import pytest

from src.identification.pretrends import (
    bootstrap_std_errors,
    cluster_bootstrap_paths,
    combined_verdict,
    joint_test_from_bootstrap,
    lead_slope,
    sun_abraham,
)
from src.identification.sample import make_parallel_trends_panel
from src.utils.config import load_config

LEADS, LAGS = 12, 24
N_BOOT = 200


def _pretrends_verdict(sample, *, n_boot: int = N_BOOT, seed: int = 1):
    coefs = sun_abraham(sample, LEADS, LAGS)
    draws = cluster_bootstrap_paths(
        sample, sun_abraham, LEADS, LAGS, n_boot=n_boot, seed=seed
    )
    coefs = bootstrap_std_errors(coefs, draws)
    test = joint_test_from_bootstrap(coefs, draws, label="sun_abraham")
    test.update(lead_slope(coefs))
    test["verdict"] = combined_verdict(test)
    return test


@pytest.fixture(scope="module")
def cfg():
    return load_config("conf/config.yaml")


@pytest.mark.slow
@pytest.mark.parametrize("seed", [7, 13, 19])
def test_flat_leads_are_not_flagged(seed):
    """Size: on a true-null panel the joint test must not reject."""
    sample = make_parallel_trends_panel(trend_strength=0.0, seed=seed)
    test = _pretrends_verdict(sample)

    assert test["n_leads"] >= 5, "too few leads estimated to be a meaningful test"
    assert test["p_value"] > 0.05, (
        f"false positive on a parallel-trends panel (seed={seed}): "
        f"sup-t p = {test['p_value']:.4f}"
    )


@pytest.mark.slow
@pytest.mark.parametrize("seed", [7, 13, 19])
def test_sloping_leads_are_detected(seed):
    """Power: a linear pre-trend of known size must be caught by at least one test.

    The joint sup-t and the precision-weighted lead slope target different alternatives
    -- arbitrary versus monotone -- so a monotone violation is allowed to be caught by
    the slope test alone. That is the division of labour the two tests exist for, and
    `combined_verdict` treats either firing as RED.
    """
    sample = make_parallel_trends_panel(trend_strength=0.6, seed=seed)
    test = _pretrends_verdict(sample)

    assert not str(test["verdict"]).startswith("GREEN"), (
        f"missed a 0.6 $/MWh-per-month pre-trend (seed={seed}): "
        f"sup-t p = {test['p_value']:.4f}, slope p = {test['lead_slope_p']:.4f}"
    )


@pytest.mark.slow
def test_lead_slope_recovers_the_injected_trend():
    """The slope estimate should land near the trend actually injected."""
    truth = 0.5
    sample = make_parallel_trends_panel(trend_strength=truth, seed=11)
    coefs = sun_abraham(sample, LEADS, LAGS)
    draws = cluster_bootstrap_paths(sample, sun_abraham, LEADS, LAGS, n_boot=N_BOOT, seed=1)
    slope = lead_slope(bootstrap_std_errors(coefs, draws))

    assert slope["lead_slope"] == pytest.approx(truth, abs=0.25), (
        f"recovered lead slope {slope['lead_slope']:.3f} against an injected {truth}"
    )


def test_parallel_trends_panel_is_actually_parallel():
    """Guard the fixture itself: the null panel must have no differential trend.

    If this fails, every size test above is meaningless -- so it is asserted directly
    rather than assumed.
    """
    import numpy as np
    from scipy import stats

    sample = make_parallel_trends_panel(trend_strength=0.0, seed=7)
    d = sample.data
    # Remove the treatment effect to recover the untreated potential outcome.
    y0 = d["retail_price_usd_mwh"] - sample.meta["true_effect"] * d["treated_post"]
    grouped = d.assign(y0=y0).groupby(["ever_treated", "time_idx"])["y0"].mean().unstack(0)
    diff = grouped[1] - grouped[0]
    result = stats.linregress(diff.index.to_numpy(dtype=float), diff.to_numpy())

    assert result.pvalue > 0.05, (
        f"the 'parallel trends' fixture has a differential trend of "
        f"{result.slope:.4f} per month (p={result.pvalue:.4g})"
    )
    assert abs(result.slope) < 0.05
    assert np.isfinite(result.slope)


def test_phase1_dgp_is_documented_as_non_parallel(cfg):
    """The Phase 1 DGP is a power fixture, not a size fixture -- keep that true.

    `sample.load_synthetic` documents that randomising onset does NOT restore parallel
    trends, because selection into *who builds* survives. If a future change to the DGP
    made it parallel, the docstring and the verdict report would both be wrong, so the
    claim is pinned here.
    """
    from scipy import stats

    from src.identification.sample import load_synthetic

    sample = load_synthetic(cfg, timing="random")
    d = sample.data
    y0 = d["retail_price_usd_mwh"] - d["_true_effect"]
    grouped = d.assign(y0=y0).groupby(["ever_treated", "time_idx"])["y0"].mean().unstack(0)
    diff = grouped[1] - grouped[0]
    result = stats.linregress(diff.index.to_numpy(dtype=float), diff.to_numpy())

    assert result.pvalue < 0.05, (
        "the Phase 1 DGP now has parallel trends even under random timing; "
        "src/identification/sample.py and reports/identification.md both claim it does not"
    )
