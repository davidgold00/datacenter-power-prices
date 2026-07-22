"""Continuous-treatment double/debiased machine learning.

The estimand is the partially linear average marginal effect of one additional
GW of data-center load on price, in $/MWh per GW. Zone and calendar-period fixed
effects are removed before nuisance estimation. Cross-fitting is performed by
zone, and DoubleML's score variance is clustered at that same level.
"""

from __future__ import annotations

from collections.abc import Sequence

import pandas as pd
from doubleml import DoubleMLClusterData, DoubleMLPLR
from lightgbm import LGBMRegressor

from src.models.results import Estimate
from src.utils.config import Config
from src.utils.seeds import set_seeds


def configured_confounders(cfg: Config) -> list[str]:
    """Flatten configured confounder blocks while retaining YAML order."""
    names: list[str] = []
    for block in cfg.get("confounders.blocks", {}).values():
        for name in block:
            if name not in names:
                names.append(name)
    return names


def _two_way_demean(df: pd.DataFrame, column: str, unit_col: str, time_col: str) -> pd.Series:
    """Remove additive unit and time effects from a balanced panel column."""
    return (
        df[column]
        - df.groupby(unit_col, observed=True)[column].transform("mean")
        - df.groupby(time_col, observed=True)[column].transform("mean")
        + df[column].mean()
    )


def prepare_dml_data(
    df: pd.DataFrame,
    *,
    outcome: str,
    treatment: str,
    confounders: Sequence[str],
    unit_col: str,
    time_col: str,
) -> tuple[pd.DataFrame, str, str, list[str]]:
    """Create fixed-effect residuals and auditable nonlinear nuisance features.

    The nonlinear terms represent known electricity-market relationships:
    quadratic gas costs, fuel-by-cooling interaction, and convex scarcity as
    reserve margin approaches zero. LightGBM remains free to learn additional
    nonlinearities and interactions among all features.
    """
    required = [unit_col, time_col, outcome, treatment, *confounders]
    missing = sorted(set(required) - set(df.columns))
    if missing:
        raise KeyError(f"DML input is missing required columns: {missing}")
    if df[required].isna().any().any():
        bad = df[required].columns[df[required].isna().any()].tolist()
        raise ValueError(f"DML input contains missing values in: {bad}")
    if df.duplicated([unit_col, time_col]).any():
        raise ValueError(f"DML input has duplicate {unit_col} x {time_col} rows")

    work = df[required].copy()
    engineered: list[str] = []
    if "henry_hub_usd_mmbtu" in work:
        work["gas_price_squared"] = work["henry_hub_usd_mmbtu"] ** 2
        engineered.append("gas_price_squared")
    if {"cooling_degree_days", "henry_hub_usd_mmbtu"}.issubset(work.columns):
        work["cooling_x_gas_price"] = (
            work["cooling_degree_days"] * work["henry_hub_usd_mmbtu"]
        )
        engineered.append("cooling_x_gas_price")
    if "reserve_margin" in work:
        if (work["reserve_margin"] <= 0).any():
            raise ValueError("reserve_margin must be positive for the scarcity transform")
        work["inverse_reserve_margin"] = 1.0 / work["reserve_margin"]
        engineered.append("inverse_reserve_margin")

    transformed: list[str] = []
    for column in [outcome, treatment, *confounders, *engineered]:
        output = f"{column}__within"
        work[output] = _two_way_demean(work, column, unit_col, time_col)
        transformed.append(output)

    y_col, d_col = transformed[:2]
    x_cols = transformed[2:]
    return work, y_col, d_col, x_cols


def fit_dml(
    df: pd.DataFrame,
    cfg: Config,
    *,
    outcome: str = "retail_price_usd_mwh",
    treatment: str = "dc_load_gw",
    unit_col: str = "zone",
    time_col: str = "time_idx",
) -> Estimate:
    """Fit cluster-cross-fitted DoubleMLPLR for the per-GW marginal effect."""
    seed = int(cfg["seed"])
    set_seeds(seed)
    work, y_col, d_col, x_cols = prepare_dml_data(
        df,
        outcome=outcome,
        treatment=treatment,
        confounders=configured_confounders(cfg),
        unit_col=unit_col,
        time_col=time_col,
    )
    params = dict(cfg.get("estimation.learner.lightgbm"))
    params.update(random_state=seed, n_jobs=1)
    nuisance = LGBMRegressor(**params)
    data = DoubleMLClusterData(
        work,
        y_col=y_col,
        d_cols=d_col,
        cluster_cols=unit_col,
        x_cols=x_cols,
    )
    model = DoubleMLPLR(
        data,
        ml_l=nuisance,
        ml_m=nuisance,
        n_folds=int(cfg.get("estimation.n_folds")),
        n_rep=int(cfg.get("estimation.n_rep")),
        score="partialling out",
    )
    model.fit()
    bounds = model.confint(level=1.0 - float(cfg.get("estimation.alpha"))).iloc[0]
    return Estimate(
        estimator="DoubleMLPLR (LightGBM)",
        estimand="$/MWh per GW",
        estimate=float(model.coef[0]),
        std_error=float(model.se[0]),
        ci_low=float(bounds.iloc[0]),
        ci_high=float(bounds.iloc[1]),
    )
