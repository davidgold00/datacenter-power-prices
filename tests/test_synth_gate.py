"""The synthetic control must fail loudly, never write a failed fit as an estimate.

AUDIT.md S1-3: the previous module reported -13 $/MWh with uniform donor weights after
the optimizer hit NaN. These tests pin the gate and the per-GW arithmetic.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.models.synth import (
    SynthFitError,
    fit_synthetic_control,
    per_gw_reading,
    permutation_pvalues,
)


def _panel(seed=0, n_donors=8, T=48, onset=24, effect=6.0, nan_predictor=False):
    rng = np.random.default_rng(seed)
    rows = []
    factor = np.cumsum(rng.normal(0, 1, T))
    for i in range(n_donors + 1):
        unit = "TREATED" if i == 0 else f"D{i}"
        load = rng.uniform(0.5, 1.5)
        for t in range(T):
            y = 100 + load * factor[t] + rng.normal(0, 1)
            if unit == "TREATED" and t >= onset:
                y += effect
            rows.append({"zone": unit, "time_idx": t, "retail_price_usd_mwh": y,
                         "x1": load + rng.normal(0, 0.05), "x2": np.nan if nan_predictor else rng.normal()})
    return pd.DataFrame(rows)


def test_nan_predictor_is_dropped_not_propagated():
    df = _panel(nan_predictor=True)
    fit = fit_synthetic_control(
        df, treated_unit="TREATED", donor_units=[f"D{i}" for i in range(1, 9)],
        treatment_period=24, predictors=["x1", "x2"], n_outcome_predictors=6,
    )
    assert np.all(np.isfinite(list(fit.weights.values())))
    assert sum(fit.weights.values()) == pytest.approx(1.0, abs=1e-6)


def test_fit_recovers_a_step_effect_and_beats_uniform_weights():
    df = _panel(effect=6.0)
    fit = fit_synthetic_control(
        df, treated_unit="TREATED", donor_units=[f"D{i}" for i in range(1, 9)],
        treatment_period=24, predictors=["x1"], n_outcome_predictors=6,
    )
    assert fit.pre_mspe < fit.loss_uniform
    assert fit.result.estimate == pytest.approx(6.0, abs=2.0)


def test_uniform_weight_gate_raises_instead_of_reporting():
    """A treated unit that is pure noise shares nothing with the donors: the optimizer
    cannot beat uniform weights on the pre-period path, and must say so."""
    df = _panel()
    rng = np.random.default_rng(9)
    treated = df["zone"] == "TREATED"
    df.loc[treated, "retail_price_usd_mwh"] = 100 + rng.normal(0, 40, treated.sum())
    df.loc[treated, "x1"] = 50.0
    with pytest.raises(SynthFitError):
        fit_synthetic_control(
            df, treated_unit="TREATED", donor_units=[f"D{i}" for i in range(1, 9)],
            treatment_period=24, predictors=["x1"], n_outcome_predictors=6,
            optimizer_maxiter=50, require_improvement_over_uniform=True,
        )


def test_per_gw_reading_divides_by_the_dose_increment():
    panel = pd.DataFrame({
        "zone": ["DOM"] * 4, "time_idx": [0, 10, 20, 30],
        "dc_load_gw": [1.0, 1.0, 2.0, 4.0],
    })
    out = per_gw_reading(panel, "DOM", onset=15, att=6.0)
    assert out["dose_pre_onset_gw"] == pytest.approx(1.0)
    assert out["dose_post_mean_gw"] == pytest.approx(3.0)
    assert out["dose_increment_gw"] == pytest.approx(2.0)
    assert out["per_gw_incremental"] == pytest.approx(3.0)
    assert out["per_gw_gross"] == pytest.approx(2.0)


def test_permutation_pvalue_counts_the_treated_unit():
    class Fit:  # minimal stand-in
        rmspe_ratio = 3.0

        class result:
            estimate = 5.0

    placebos = pd.DataFrame({
        "unit": list("abcd"), "status": ["fitted"] * 4,
        "rmspe_ratio": [1.0, 2.0, 4.0, 0.5], "att": [1.0, -6.0, 2.0, 0.5],
    })
    p = permutation_pvalues(Fit(), placebos)
    assert p["p_rmspe_ratio"] == pytest.approx(2 / 5)   # treated + one donor at or above 3.0
    assert p["p_abs_gap"] == pytest.approx(2 / 5)       # |5| and |-6|
    assert p["placebo_floor"] == pytest.approx(1 / 5)
