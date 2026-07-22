"""Synthetic panel with a KNOWN causal effect, used to validate the pipeline.

Design goals (§7 of the brief). The DGP must be hard enough that naive methods
visibly fail, so that the sophisticated ones are demonstrably necessary:

1.  **Siting selection.**  Data centers are built where power is structurally
    cheap, so dose_i is *negatively* correlated with the zone fixed effect that
    raises price.  Naive OLS of price on load is therefore biased *downward* --
    it can even report that data centers lower prices.

2.  **A time-varying confounder.**  Regional demand booms both pull data-center
    energization forward and raise prices on their own.  Unit + time fixed
    effects cannot absorb this, so plain TWFE stays biased.

3.  **Nonlinearity.**  Price responds convexly to a tightening reserve margin
    (scarcity pricing) and quadratically to gas.  A linear control for these
    leaves residual bias; flexible ML nuisance estimation does not.  This is the
    concrete reason DML is the right primary estimator.

4.  **Staggered, heterogeneous, dynamic treatment.**  Zones energize in different
    months with different megawattages that grow over time, so the binary-treatment
    effect is heterogeneous across cohorts -- the exact setting in which two-way
    fixed effects makes "bad comparisons" (Goodman-Bacon) and modern DiD does not.

The structural parameter we must recover is `theta` = $/MWh per GW of data-center
load, held at `synthetic_validation.true_theta` in conf/config.yaml.

Note on `total_system_load_mwh`: it is generated as load *excluding* data centers.
Total load is a mediator of the treatment, not a confounder -- conditioning on it
would block the causal channel and bias theta toward zero.  The real panel must
make the same distinction; see docs/methodology.md.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

# Columns the simulator emits that the estimators must never see.
ORACLE_COLS = ["_zone_fe", "_boom", "_dose_gw", "_energize_month", "_true_effect"]


@dataclass(frozen=True)
class SimSpec:
    """Parameters of the data-generating process (read from config)."""

    n_units: int = 40
    n_periods: int = 72
    true_theta: float = 4.0
    confounding_strength: float = 3.0
    selection_strength: float = -2.0
    unit_fe_sd: float = 8.0
    time_fe_sd: float = 5.0
    noise_sd: float = 3.0
    n_treated: int = 12
    first_treat_range: tuple[int, int] = (24, 60)
    threshold_gw: float = 1.0

    @classmethod
    def from_config(cls, cfg) -> "SimSpec":
        sv = cfg["synthetic_validation"]
        return cls(
            n_units=sv["n_units"],
            n_periods=sv["n_periods"],
            true_theta=sv["true_theta"],
            confounding_strength=sv["confounding_strength"],
            selection_strength=sv["selection_strength"],
            unit_fe_sd=sv["unit_fe_sd"],
            time_fe_sd=sv["time_fe_sd"],
            noise_sd=sv["noise_sd"],
            n_treated=sv["n_treated"],
            first_treat_range=tuple(sv["first_treat_range"]),
            threshold_gw=cfg.get("treatment.threshold_gw", 1.0),
        )


def _ar1(rng: np.random.Generator, n_units: int, n_periods: int, rho: float, sd: float):
    """Unit-specific AR(1) paths, shape (n_units, n_periods)."""
    out = np.zeros((n_units, n_periods))
    out[:, 0] = rng.normal(0, sd, n_units)
    for t in range(1, n_periods):
        out[:, t] = rho * out[:, t - 1] + rng.normal(0, sd * np.sqrt(1 - rho**2), n_units)
    return out


def _zscore(x: np.ndarray) -> np.ndarray:
    return (x - x.mean()) / (x.std() + 1e-12)


def simulate_panel(spec: SimSpec, rng: np.random.Generator) -> pd.DataFrame:
    """Generate one zone x month panel with a known theta.

    Returns a tidy DataFrame whose observable columns mirror the real panel's
    schema, plus underscore-prefixed oracle columns for validation only.
    """
    n, t = spec.n_units, spec.n_periods
    idx_t = np.arange(t)
    month_of_year = idx_t % 12 + 1

    # ---- structural zone level (the thing siting selects on) -------------
    zone_fe = rng.normal(0, spec.unit_fe_sd, n)
    time_fe = np.cumsum(rng.normal(0, spec.time_fe_sd / np.sqrt(t), t))

    # ---- observed confounders -------------------------------------------
    # Gas: a common national price with small basis differentials by zone.
    gas_common = 3.0 + _ar1(rng, 1, t, rho=0.85, sd=0.9)[0]
    gas_common = np.clip(gas_common, 1.2, None)
    gas = np.clip(gas_common[None, :] + rng.normal(0, 0.15, (n, t)), 1.0, None)

    # Weather: seasonal degree days with zone-level climate differences.
    climate = rng.normal(0, 1, n)[:, None]
    cdd = np.clip(
        180 * np.exp(-0.5 * ((month_of_year - 7.5) / 1.9) ** 2)[None, :] * (1 + 0.25 * climate)
        + rng.normal(0, 12, (n, t)),
        0,
        None,
    )
    hdd = np.clip(
        700 * np.exp(-0.5 * ((((month_of_year + 5) % 12) - 7.5) / 2.4) ** 2)[None, :]
        * (1 - 0.25 * climate)
        + rng.normal(0, 40, (n, t)),
        0,
        None,
    )

    # Regional demand boom: the time-varying confounder that FE cannot absorb.
    # A low-rank factor structure makes the synthetic-control identifying
    # assumption true in the DGP: donor combinations can reproduce untreated
    # potential outcomes. A smaller idiosyncratic AR component prevents a
    # mechanically perfect synthetic match.
    common_factors = _ar1(rng, 3, t, rho=0.92, sd=1.0)
    factor_loadings = rng.normal(0, 1, (n, 3))
    factor_boom = factor_loadings @ common_factors / np.sqrt(3)
    idiosyncratic_boom = _ar1(rng, n, t, rho=0.75, sd=1.0)
    boom = _zscore(factor_boom) + 0.20 * idiosyncratic_boom

    # Non-data-center system load (a confounder, NOT total load -- see module docstring).
    zone_size = np.exp(rng.normal(0, 0.45, n))[:, None]
    load = 1_000_000 * zone_size * (
        1.0 + 0.10 * boom + 0.0008 * cdd + 0.0002 * hdd + rng.normal(0, 0.02, (n, t))
    )

    # Fuel mix + reserve margin.  Reserve margin tightens when the region booms;
    # it is NOT affected by data centers here, keeping it a clean confounder.
    gas_share = np.clip(0.40 + 0.06 * rng.normal(0, 1, n)[:, None] + 0.02 * boom, 0.05, 0.9)
    coal_share = np.clip(0.25 + 0.06 * rng.normal(0, 1, n)[:, None] - 0.015 * idx_t / t, 0.0, 0.7)
    renewable_share = np.clip(
        0.10 + 0.05 * rng.normal(0, 1, n)[:, None] + 0.10 * idx_t / t, 0.0, 0.8
    )
    reserve_margin = np.clip(0.20 - 0.045 * boom + rng.normal(0, 0.012, (n, t)), 0.02, 0.45)

    # ---- treatment: staggered energization of data-center blocks ---------
    z_fe = _zscore(zone_fe)
    # Cheap zones attract the big campuses (selection_strength is negative).
    dose = 1.6 + spec.selection_strength * z_fe + rng.normal(0, 0.35, n)
    dose = np.clip(dose, 0.0, 6.0)

    # The n_treated largest doses actually get built.
    order = np.argsort(-dose)
    builds = order[: spec.n_treated]
    dose_final = np.zeros(n)
    dose_final[builds] = np.clip(dose[builds], 0.3, 6.0)

    # Zones booming early energize earlier: timing correlates with the confounder.
    early_boom = boom[:, : max(1, t // 4)].mean(axis=1)
    lo, hi = spec.first_treat_range
    energize = np.full(n, -1, dtype=int)
    if len(builds) > 0:
        rank = np.argsort(-early_boom[builds])  # highest early boom -> earliest
        slots = np.linspace(lo, hi, len(builds)).astype(int)
        jitter = rng.integers(-2, 3, len(builds))
        energize[builds[rank]] = np.clip(slots + jitter, 1, t - 1)

    # Dose steps in at energization, then grows ~5%/mo as the campus fills out.
    dc_load = np.zeros((n, t))
    for i in range(n):
        if energize[i] >= 0:
            k = idx_t[energize[i] :] - energize[i]
            dc_load[i, energize[i] :] = dose_final[i] * (1.0 + 0.05 * k)

    # ---- outcome ---------------------------------------------------------
    c = spec.confounding_strength / 3.0  # config knob scales the confounding block
    g_x = (
        30.0
        + c * (7.5 * gas + 1.1 * (gas - 3.0) ** 2)          # nonlinear in gas
        + c * (0.014 * cdd + 0.006 * hdd)
        + c * (0.004 * cdd * gas)                            # weather x fuel interaction
        + c * (2.2 * boom)
        + c * (0.55 / np.clip(reserve_margin, 0.02, None))   # convex scarcity pricing
        + 6.0 * (load / load.mean() - 1.0)
    )
    noise = rng.normal(0, spec.noise_sd, (n, t))
    price = spec.true_theta * dc_load + g_x + zone_fe[:, None] + time_fe[None, :] + noise

    # ---- tidy up ---------------------------------------------------------
    zones = np.array([f"Z{i:02d}" for i in range(n)])
    months = pd.date_range("2015-01-01", periods=t, freq="MS")
    ii, tt = np.meshgrid(np.arange(n), np.arange(t), indexing="ij")

    df = pd.DataFrame(
        {
            "zone": zones[ii.ravel()],
            "month": months[tt.ravel()],
            "time_idx": tt.ravel(),
            "retail_price_usd_mwh": price.ravel(),
            "dc_load_gw": dc_load.ravel(),
            "henry_hub_usd_mmbtu": gas.ravel(),
            "cooling_degree_days": cdd.ravel(),
            "heating_degree_days": hdd.ravel(),
            "total_system_load_mwh": load.ravel(),
            "gas_share": np.broadcast_to(gas_share, (n, t)).ravel(),
            "coal_share": np.broadcast_to(coal_share, (n, t)).ravel(),
            "renewable_share": np.broadcast_to(renewable_share, (n, t)).ravel(),
            "reserve_margin": reserve_margin.ravel(),
            "_zone_fe": np.repeat(zone_fe, t),
            "_boom": boom.ravel(),
            "_dose_gw": np.repeat(dose_final, t),
            "_energize_month": np.repeat(energize, t),
        }
    )
    df["month_of_year"] = df["month"].dt.month
    df["year"] = df["month"].dt.year
    df["_true_effect"] = spec.true_theta * df["dc_load_gw"]
    return add_binary_treatment(df, spec.threshold_gw)


def add_binary_treatment(df: pd.DataFrame, threshold_gw: float) -> pd.DataFrame:
    """Derive the staggered-DiD treatment: cohort = first month load exceeds threshold.

    `treatment_cohort` is 0 for never-treated units, matching the convention used
    by Callaway--Sant'Anna and Sun--Abraham implementations.
    """
    df = df.sort_values(["zone", "time_idx"]).copy()
    over = df["dc_load_gw"] >= threshold_gw
    first = (
        df.assign(_over=over)
        .query("_over")
        .groupby("zone", observed=True)["time_idx"]
        .min()
        .rename("treatment_cohort")
    )
    df = df.merge(first, on="zone", how="left")
    df["treatment_cohort"] = df["treatment_cohort"].fillna(0).astype(int)
    df["ever_treated"] = (df["treatment_cohort"] > 0).astype(int)
    df["treated_post"] = (
        (df["treatment_cohort"] > 0) & (df["time_idx"] >= df["treatment_cohort"])
    ).astype(int)
    df["rel_time"] = np.where(
        df["treatment_cohort"] > 0, df["time_idx"] - df["treatment_cohort"], -1000
    )
    return df.reset_index(drop=True)


def true_event_study(df: pd.DataFrame, theta: float, leads: int, lags: int) -> pd.DataFrame:
    """The event-study path implied by the DGP: theta x mean dose at each lead/lag.

    This is the benchmark curve a correct staggered-DiD estimator should trace.
    """
    tr = df[df["treatment_cohort"] > 0]
    rows = []
    for k in range(-leads, lags + 1):
        sub = tr[tr["rel_time"] == k]
        rows.append({"rel_time": k, "true_effect": theta * sub["dc_load_gw"].mean() if len(sub) else np.nan})
    out = pd.DataFrame(rows)
    # Event studies are normalised to the reference period (-1), where load is 0.
    ref = out.loc[out["rel_time"] == -1, "true_effect"]
    if len(ref) and not np.isnan(ref.iloc[0]):
        out["true_effect"] -= ref.iloc[0]
    return out
