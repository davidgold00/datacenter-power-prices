"""Classic synthetic control for a single treated zone."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from pysyncon import Dataprep, Synth

from src.models.results import Estimate


@dataclass(frozen=True)
class SyntheticFit:
    """Synthetic-control scalar result plus pre-treatment fit diagnostics."""

    result: Estimate
    treated_unit: str
    treatment_period: int
    pre_mspe: float
    weights: dict[str, float]


def fit_synthetic_control(
    df: pd.DataFrame,
    *,
    treated_unit: str,
    donor_units: list[str],
    treatment_period: int,
    predictors: list[str],
    outcome: str = "retail_price_usd_mwh",
    unit_col: str = "zone",
    time_col: str = "time_idx",
    n_outcome_predictors: int = 10,
    optimizer_maxiter: int = 350,
) -> SyntheticFit:
    """Fit a convex donor combination and return its mean post-treatment gap."""
    periods = np.sort(df[time_col].unique())
    pre = periods[periods < treatment_period].tolist()
    post = periods[periods >= treatment_period].tolist()
    if not pre or not post:
        raise ValueError("Synthetic control requires nonempty pre and post periods")
    outcome_periods = np.linspace(
        pre[0], pre[-1], min(n_outcome_predictors, len(pre)), dtype=int
    )
    special = [(outcome, [int(period)], "mean") for period in outcome_periods]
    dataprep = Dataprep(
        foo=df,
        predictors=predictors,
        predictors_op="mean",
        dependent=outcome,
        unit_variable=unit_col,
        time_variable=time_col,
        treatment_identifier=treated_unit,
        controls_identifier=donor_units,
        time_predictors_prior=pre,
        time_optimize_ssr=pre,
        special_predictors=special,
    )
    model = Synth()
    model.fit(
        dataprep,
        optim_method="Nelder-Mead",
        optim_options={"maxiter": optimizer_maxiter},
    )
    att = model.att(post)
    estimate = float(att["att"])
    std_error = float(att["se"])
    return SyntheticFit(
        result=Estimate(
            estimator="Classic synthetic control",
            estimand="mean post-treatment gap ($/MWh)",
            estimate=estimate,
            std_error=std_error,
            ci_low=estimate - 1.96 * std_error,
            ci_high=estimate + 1.96 * std_error,
        ),
        treated_unit=str(treated_unit),
        treatment_period=int(treatment_period),
        pre_mspe=float(model.mspe()),
        weights={str(k): float(v) for k, v in model.weights(round=8).items()},
    )
