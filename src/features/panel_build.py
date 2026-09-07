"""Phase 3 -- assemble the analysis-ready panels from the Phase 2 raw cache.

Two artifacts:

* ``data/processed/panel_monthly.parquet`` -- the primary ``zone x month`` panel:
  outcomes, both treatment variants, the confounder set, engineered features,
  the mediators (kept but fenced off), and a per-variable imputation flag for
  every value that was ever filled.
* ``data/processed/panel_hourly.parquet``  -- ``zone x hour`` zonal LMP and
  calendar, built for the Phase 5 time-of-day mechanism analysis and not
  analyzed here.

Four rules the code enforces rather than merely documents:

1. **The control set is never hand-assembled.** `X` is read from
   ``data/reference/causal_roles.csv`` via :mod:`src.features.roles`. A mediator
   cannot enter it without someone first writing down why it is a confounder.
2. **Every join is a left-join onto a complete spine, and the row count is
   asserted after each one.** A merge that changes the row count is a bug -- a
   many-to-many key or a duplicated source row -- not something to notice later
   in a regression table.
3. **No silent imputation.** Every filled value carries a ``<col>_imputed``
   flag and a rule recorded in ``docs/data_dictionary.md``. Outcomes and the
   treatment are never filled.
4. **No lookahead.** Every lag is strictly backward-looking, and nothing derived
   from an outcome enters `X`.

Deliberate deviation from the Phase 3 brief, recorded here because it matters:
the brief asks that rows missing the outcome or treatment be *dropped*, while
also asking that the spine be complete. Those cannot both hold, so this builder
keeps the complete spine and marks the estimation sample with
``row_complete_core`` and ``row_estimable``. The counts that a physical drop
would have removed are logged and reported instead of vanishing.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.data.eia import (
    DegreeDayFetcher,
    FuelTypeFetcher,
    HenryHubFetcher,
    RegionDataFetcher,
    RetailSalesFetcher,
    fuel_shares,
)
from src.features.capacity_mix import build_capacity_mix
from src.features.roles import CausalRoles
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("features.panel_build")

MW_PER_GW = 1000.0
SUMMER_MONTHS = (6, 7, 8, 9)

# Added by the curated treatment builder (src/data/treatment.py). Carried through
# verbatim when present; absent (older events-only build) they are simply not
# joined, and the roles registry still classifies them so nothing is unlabelled.
CURATED_TREATMENT_COLUMNS = [
    "dc_load_value_status",
    "dc_load_gw_lower_bound",
    "dc_load_share_zone_peak",
    "forecast_dose_gw",
    "forecast_dose_gw_from2021",
    "forecast_dose_share_from2015",
    "forecast_dose_share_from2021",
    "forecast_revision_mw",
    "forecast_vintage_year",
]
SEASONS = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
           6: "summer", 7: "summer", 8: "summer", 9: "fall", 10: "fall", 11: "fall"}


# ---------------------------------------------------------------------------
# Join discipline
# ---------------------------------------------------------------------------


class PanelJoinError(AssertionError):
    """A merge changed the panel's shape. Always a bug, never a data quirk."""


def safe_join(
    panel: pd.DataFrame,
    right: pd.DataFrame,
    *,
    on: list[str],
    label: str,
    how: str = "left",
) -> pd.DataFrame:
    """Left-join onto the spine, asserting the row count and keys survive.

    The right frame must be unique on the join keys. If it is not, pandas would
    silently multiply rows and every downstream mean would be wrong.
    """
    if right.empty:
        LOG.warning("join %-22s | right frame is EMPTY -- columns left missing", label)
        return panel

    dupes = right.duplicated(on).sum()
    if dupes:
        sample = right.loc[right.duplicated(on, keep=False), on].head(5).to_string()
        raise PanelJoinError(
            f"{label}: right frame has {dupes} duplicate rows on {on}:\n{sample}"
        )

    before = len(panel)
    # many_to_one, not one_to_one: national series (Henry Hub) join on `period`
    # alone, which repeats across units. Uniqueness of the RIGHT frame is what
    # protects the row count, and it is asserted above.
    out = panel.merge(right, on=on, how=how, validate="many_to_one")
    if len(out) != before:
        raise PanelJoinError(
            f"{label}: row count changed {before} -> {len(out)} on join keys {on}"
        )
    new_cols = [c for c in out.columns if c not in panel.columns]
    filled = (
        float(out[new_cols[0]].notna().mean()) if new_cols else float("nan")
    )
    LOG.info(
        "join %-22s | rows=%d (unchanged) | +%d cols | first-col coverage %.1f%%",
        label, len(out), len(new_cols), 100 * filled,
    )
    return out


def weighted_to_units(
    values: pd.DataFrame,
    crosswalk: pd.DataFrame,
    *,
    value_keys: list[str],
    value_columns: list[str],
    crosswalk_keys: list[str],
    weight_col: str = "pop_weight",
    coverage_name: str | None = None,
) -> pd.DataFrame:
    """Blend state/division values into analysis units with crosswalk weights.

    Weights are renormalized over the sub-geographies that actually report a
    value in that period. Without renormalization a state missing one month
    would silently shrink the blend toward zero rather than being reported as
    partial coverage.
    """
    weights = crosswalk.groupby(["unit", *crosswalk_keys], as_index=False)[weight_col].sum()
    joined = weights.merge(
        values, left_on=crosswalk_keys, right_on=value_keys, how="left", validate="many_to_many"
    )
    joined = joined.dropna(subset=["period"])

    frames: list[pd.DataFrame] = []
    for column in value_columns:
        present = joined[joined[column].notna()].copy()
        present["_w"] = present[weight_col]
        present["_wv"] = present[column] * present["_w"]
        agg = present.groupby(["unit", "period"], as_index=False).agg(
            _sum_wv=("_wv", "sum"), _sum_w=("_w", "sum")
        )
        agg[column] = agg["_sum_wv"] / agg["_sum_w"].replace(0, np.nan)
        agg[f"_cov_{column}"] = agg["_sum_w"]
        frames.append(agg[["unit", "period", column, f"_cov_{column}"]])

    out = frames[0].copy()
    for frame in frames[1:]:
        out = out.merge(frame, on=["unit", "period"], how="outer")

    cov_cols = [c for c in out.columns if c.startswith("_cov_")]
    if coverage_name:
        out[coverage_name] = out[cov_cols].min(axis=1)
    return out.drop(columns=cov_cols)


# ---------------------------------------------------------------------------
# Spine
# ---------------------------------------------------------------------------


def build_spine(cfg: Config, crosswalk: pd.DataFrame) -> pd.DataFrame:
    """The complete unit x month grid every later join left-joins onto."""
    units = (
        crosswalk.groupby("unit", as_index=False)
        .agg(
            unit_name=("unit_name", "first"),
            unit_kind=("unit_kind", "first"),
            eia_ba_code=("eia_ba_code", "first"),
            donor_flag=("donor_flag", "max"),
            n_states_in_zone=("state", "nunique"),
        )
        .sort_values("unit")
    )
    months = pd.period_range(
        str(cfg.get("data.window.start")), str(cfg.get("data.window.end")), freq="M"
    ).astype(str)
    spine = (
        pd.MultiIndex.from_product([units["unit"], months], names=["unit", "period"])
        .to_frame(index=False)
        .merge(units, on="unit", how="left", validate="many_to_one")
    )
    expected = len(units) * len(months)
    if len(spine) != expected:
        raise PanelJoinError(f"spine is {len(spine)} rows, expected {expected}")
    LOG.info(
        "spine | %d units x %d months = %d rows (%s..%s)",
        len(units), len(months), len(spine), months[0], months[-1],
    )
    return spine


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


def retail_prices(cfg: Config, crosswalk: pd.DataFrame) -> pd.DataFrame:
    """Retail price by sector, state prices blended into units.

    Geography confirmed with the user on 2026-07-28: EIA-861M reports price by
    state x sector monthly, and utility-level price exists only in the annual
    form, so state prices are blended with residential-customer weights. Zones
    spanning many states, or whose utility is a small slice of its state, are
    the weak cases -- listed in reports/panel_profile.md.
    """
    retail = RetailSalesFetcher(cfg).load()
    sectors: dict[str, str] = dict(cfg.get("panel_build.retail.sectors", {"RES": "retail_price_usd_mwh"}))
    out: pd.DataFrame | None = None
    for sector, column in sectors.items():
        sub = retail[retail["sectorid"] == sector][["period", "stateid", "retail_price_usd_mwh"]]
        sub = sub.rename(columns={"retail_price_usd_mwh": column})
        blended = weighted_to_units(
            sub, crosswalk,
            value_keys=["stateid"], value_columns=[column], crosswalk_keys=["state"],
            weight_col="pop_weight",
            coverage_name=f"{column}_weight_coverage" if sector == cfg.get(
                "panel_build.retail.headline_sector", "RES"
            ) else None,
        )
        out = blended if out is None else out.merge(blended, on=["unit", "period"], how="outer")
    return out if out is not None else pd.DataFrame(columns=["unit", "period"])


def degree_days(cfg: Config, crosswalk: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Zone-level heating/cooling degree days, and the source actually used.

    NOAA GSOM is state-level and is the default. The EIA STEO series resolves
    only to nine census divisions, which would give DOM, BGE, PEPCO and DPL
    identical weather -- too coarse for a zone-month confounder. STEO remains
    the fallback and the cross-check.
    """
    preferred = str(cfg.get("panel_build.degree_days.source", "noaa"))
    if preferred == "noaa":
        try:
            frame = noaa_degree_days(cfg, crosswalk)
            if not frame.empty:
                return frame, "noaa_gsom_state"
            LOG.warning("NOAA degree days returned no rows -- falling back to STEO")
        except (FileNotFoundError, KeyError, ValueError) as exc:
            LOG.warning("NOAA degree days unavailable (%s) -- falling back to STEO", exc)
    return steo_degree_days(cfg, crosswalk), "eia_steo_census_division"


def noaa_degree_days(cfg: Config, crosswalk: pd.DataFrame) -> pd.DataFrame:
    from src.data.noaa import NoaaDegreeDayFetcher

    raw = NoaaDegreeDayFetcher(cfg).load()
    wide = raw.pivot_table(
        index=["period", "state_fips"], columns="datatype", values="degree_days", aggfunc="mean"
    ).reset_index()
    wide = wide.rename(columns={"CLDD": "cooling_degree_days", "HTDD": "heating_degree_days"})
    for column in ("cooling_degree_days", "heating_degree_days"):
        if column not in wide:
            wide[column] = np.nan
    xw = crosswalk.copy()
    xw["state_fips"] = xw["state_fips"].astype(str).str.zfill(2)
    wide["state_fips"] = wide["state_fips"].astype(str).str.zfill(2)
    return weighted_to_units(
        wide, xw,
        value_keys=["state_fips"],
        value_columns=["cooling_degree_days", "heating_degree_days"],
        crosswalk_keys=["state_fips"],
        coverage_name="degree_days_weight_coverage",
    )


def steo_degree_days(cfg: Config, crosswalk: pd.DataFrame) -> pd.DataFrame:
    weather = DegreeDayFetcher(cfg).load()
    wide = weather.pivot_table(
        index=["period", "census_division"], columns="measure", values="degree_days", aggfunc="mean"
    ).reset_index()
    wide = wide.rename(
        columns={"cooling": "cooling_degree_days", "heating": "heating_degree_days"}
    )
    for column in ("cooling_degree_days", "heating_degree_days"):
        if column not in wide:
            wide[column] = np.nan
    return weighted_to_units(
        wide, crosswalk,
        value_keys=["census_division"],
        value_columns=["cooling_degree_days", "heating_degree_days"],
        crosswalk_keys=["census_division"],
        coverage_name="degree_days_weight_coverage",
    )


def capacity_prices(cfg: Config) -> pd.DataFrame:
    """RPM Base Residual Auction clearing prices expanded to delivery months."""
    path = REPO_ROOT / str(cfg.get("pjm_bra.output", "data/reference/pjm_bra_results.csv"))
    if not path.exists():
        return pd.DataFrame(columns=["unit", "period", "capacity_price_usd_mwday"])
    bra = pd.read_csv(path)
    start = pd.Period(str(cfg.get("data.window.start")), freq="M")
    end = pd.Period(str(cfg.get("data.window.end")), freq="M")
    rows: list[dict[str, object]] = []
    for row in bra.itertuples(index=False):
        lo = max(pd.Period(row.delivery_start, freq="M"), start)
        hi = min(pd.Period(row.delivery_end, freq="M"), end)
        if lo > hi:
            continue
        rows.extend(
            {
                "unit": row.zone,
                "period": str(month),
                "capacity_price_usd_mwday": float(row.capacity_price_usd_mwday),
                "capacity_price_source_vintage": str(row.delivery_year),
                "priced_lda": str(getattr(row, "priced_lda", "")),
            }
            for month in pd.period_range(lo, hi, freq="M")
        )
    return pd.DataFrame(rows)


def lmp_monthly(cfg: Config) -> pd.DataFrame:
    """Monthly-mean day-ahead zonal LMP. Empty while PJM_API_KEY is unset."""
    from src.data.pjm import DayAheadLmpFetcher

    columns = ["unit", "period", "lmp_da_usd_mwh", "congestion_price_da",
               "marginal_loss_price_da", "lmp_n_hours"]
    try:
        lmp = DayAheadLmpFetcher(cfg).load()
    except (FileNotFoundError, KeyError, ValueError) as exc:
        LOG.warning("day-ahead LMP unavailable: %s", exc)
        return pd.DataFrame(columns=columns)
    return lmp.rename(
        columns={
            "zone": "unit",
            "lmp_usd_mwh": "lmp_da_usd_mwh",
            "congestion_usd_mwh": "congestion_price_da",
            "loss_usd_mwh": "marginal_loss_price_da",
            "n_hours": "lmp_n_hours",
        }
    )[columns]


def treatment_panel(cfg: Config) -> tuple[pd.DataFrame, bool]:
    """Both treatment variants plus cohort/treated_post, and whether D exists.

    When ``data/reference/dc_load_events.csv`` holds no curated events, the
    treatment is *unknown*, not zero. Returning zeros would assert that no data
    center energized anywhere in PJM over eleven years, which is false. Every
    treatment column stays missing and the gap is reported.
    """
    path = REPO_ROOT / "data/processed/treatment_panel.parquet"
    columns = ["unit", "period", "dc_load_gw", "dc_load_gw_request",
               "dc_load_gw_energized", "n_events_cumulative", "cohort", "treated_post",
               *CURATED_TREATMENT_COLUMNS]
    if not path.exists():
        LOG.warning("%s not built -- treatment columns will be missing", path)
        return pd.DataFrame(columns=columns), False

    tp = pd.read_parquet(path).rename(
        columns={
            "zone": "unit",
            "month": "period",
            "treatment_cohort": "cohort",
            "value_status": "dc_load_value_status",
        }
    )
    available = bool(pd.to_numeric(tp["dc_load_gw"], errors="coerce").fillna(0).abs().sum() > 0)
    if not available:
        LOG.error(
            "TREATMENT UNAVAILABLE: %s is all zeros because data/reference/"
            "dc_load_events.csv holds no curated events. Treatment columns are "
            "written as MISSING, not zero -- zero would assert that no data center "
            "energized in PJM in eleven years.",
            path.name,
        )
        for column in ("dc_load_gw", "dc_load_gw_request", "dc_load_gw_energized"):
            tp[column] = np.nan
        tp["treated_post"] = np.nan
        tp["cohort"] = pd.NaT
        tp["n_events_cumulative"] = np.nan
    return tp[[c for c in columns if c in tp.columns]], available


def mediators(cfg: Config, units: pd.DataFrame) -> pd.DataFrame:
    """EIA-930 realized load and dispatch. Kept, prefixed, and fenced out of X.

    Everything this function returns is downstream of the treatment (docs/dag.md
    §3.1, §3.3). The `sysload_` / `gen_share_` prefixes exist so a mediator
    cannot be mistaken for a control by eye; `causal_roles.csv` is what actually
    enforces it.

    Note the resolution limit: EIA-930 reports at balancing-authority level, so
    every PJM zone carries PJM-wide load. Zone-level realized load would need
    the sub-BA route; that is a Phase 5 mechanism concern, not a Phase 3 control.
    """
    region = RegionDataFetcher(cfg).load()
    wide = region.pivot_table(
        index=["period", "respondent"], columns="type", values="value_mwh", aggfunc="sum"
    ).reset_index()
    wide = wide.rename(columns={
        "D": "sysload_total_mwh",
        "NG": "sysload_net_generation_mwh",
        "TI": "sysload_interchange_mwh",
        "DF": "sysload_demand_forecast_mwh",
    })
    if "peak_mw" in region.columns:
        peak = region[region["type"] == "D"].groupby(["period", "respondent"], as_index=False)[
            "peak_mw"
        ].max().rename(columns={"peak_mw": "sysload_peak_mw"})
        wide = wide.merge(peak, on=["period", "respondent"], how="left")
    else:
        wide["sysload_peak_mw"] = np.nan

    # EIA-930 occasionally publishes a physically impossible demand month (a
    # sign error upstream). Flag it rather than deleting it: the value stays
    # visible and auditable, and anything using the mediator can exclude it.
    wide["sysload_total_mwh_implausible"] = wide["sysload_total_mwh"] <= 0
    n_bad = int(wide["sysload_total_mwh_implausible"].sum())
    if n_bad:
        rows = wide.loc[wide["sysload_total_mwh_implausible"], ["period", "respondent"]]
        LOG.warning(
            "EIA-930: %d respondent-month(s) report non-positive total demand -- kept and "
            "flagged as sysload_total_mwh_implausible, never silently corrected: %s",
            n_bad, list(rows.itertuples(index=False, name=None))[:5],
        )

    # Realized reserve margin: post-treatment in both numerator and denominator.
    # Kept only so the profile can show why it is not the X-eligible measure.
    ratio = wide["sysload_net_generation_mwh"] / wide["sysload_total_mwh"].where(
        wide["sysload_total_mwh"] > 0
    )
    wide["reserve_margin_realized"] = ratio.clip(lower=0.001)

    shares = fuel_shares(FuelTypeFetcher(cfg).load()).rename(columns={
        "gas_share": "gen_share_gas",
        "coal_share": "gen_share_coal",
        "nuclear_share": "gen_share_nuclear",
        "renewable_share": "gen_share_renewable",
    })
    wide = wide.merge(shares, on=["period", "respondent"], how="outer")

    out = units.merge(wide, left_on="eia_ba_code", right_on="respondent", how="inner")
    return out.drop(columns=["respondent", "eia_ba_code"])


# ---------------------------------------------------------------------------
# Engineered features (§3.3)
# ---------------------------------------------------------------------------


def add_calendar(panel: pd.DataFrame) -> pd.DataFrame:
    dates = pd.PeriodIndex(panel["period"], freq="M")
    panel["year"] = dates.year.astype(int)
    panel["month_num"] = dates.month.astype(int)
    panel["month_of_year"] = panel["month_num"]
    panel["season"] = panel["month_num"].map(SEASONS)
    panel["summer_peak"] = panel["month_num"].isin(SUMMER_MONTHS).astype(int)
    panel["month_date"] = dates.to_timestamp()
    # `month` is the YYYY-MM string the Phase 4-7 modules already key on. It is
    # an alias of `period`, kept so those phases read this panel unchanged
    # rather than the superseded analysis_panel.parquet.
    panel["month"] = panel["period"]
    order = {p: i for i, p in enumerate(sorted(panel["period"].unique()))}
    panel["time_idx"] = panel["period"].map(order).astype(int)
    return panel


def add_engineered(cfg: Config, panel: pd.DataFrame) -> pd.DataFrame:
    """gas_cost_exposure, treatment lags, logs, and the installed reserve margin."""
    panel = panel.sort_values(["unit", "time_idx"]).reset_index(drop=True)

    # The control that survives both zone and time fixed effects: a national gas
    # shock hits a gas-heavy zone harder than a nuclear-heavy one, and the
    # national price alone is collinear with time FE.
    panel["gas_cost_exposure"] = (
        panel["henry_hub_usd_mmbtu"] * panel["installed_gas_capacity_share"]
    )

    # Planning adequacy from PRE-DETERMINED capacity over lagged peak load. The
    # realized net-generation ratio is a mediator and is kept separately.
    lag = int(cfg.get("panel_build.capacity_mix.lag_months", 12))
    if "sysload_peak_mw" in panel.columns:
        peak_lagged = panel.groupby("unit")["sysload_peak_mw"].shift(lag)
        panel["reserve_margin_installed"] = panel["installed_capacity_mw"] / peak_lagged.replace(
            0, np.nan
        )
    else:
        panel["reserve_margin_installed"] = np.nan

    # Strictly backward-looking treatment lags: price effects materialize over
    # months. shift(k) within unit on a sorted, gapless spine cannot look ahead.
    for k in cfg.get("panel_build.treatment.lags", [1, 2, 3, 4, 5, 6]):
        panel[f"dc_load_gw_l{int(k)}"] = panel.groupby("unit")["dc_load_gw"].shift(int(k))
    # The forecast dose steps once a year (each January vintage), so its useful
    # lags are annual: the auction that priced delivery year t cleared against a
    # vintage published one to three years earlier.
    if "forecast_dose_gw" in panel.columns:
        for k in cfg.get("panel_build.treatment.forecast_lags", [12, 24, 36]):
            panel[f"forecast_dose_gw_l{int(k)}"] = (
                panel.groupby("unit")["forecast_dose_gw"].shift(int(k))
            )

    # Logs for the percent-effect robustness spec; headline stays in levels.
    for source, target in (("retail_price_usd_mwh", "log_retail_price"),
                           ("lmp_da_usd_mwh", "log_lmp")):
        if source in panel.columns:
            values = pd.to_numeric(panel[source], errors="coerce")
            panel[target] = np.log(values.where(values > 0))
    return panel


# ---------------------------------------------------------------------------
# Missing data and outliers (§3.4)
# ---------------------------------------------------------------------------


def apply_missing_policy(cfg: Config, panel: pd.DataFrame, roles: CausalRoles) -> pd.DataFrame:
    """Fill what the policy allows, flag every fill, never touch Y or D."""
    never = sorted(set(cfg.get("panel_build.missing.never_impute", [])))
    max_gap = int(cfg.get("panel_build.missing.interpolate_max_gap", 1))
    panel = panel.sort_values(["unit", "time_idx"]).reset_index(drop=True)

    # Degree days: isolated single-month gaps only. A longer run means the
    # station record is genuinely absent and interpolation would invent weather.
    for column in ("cooling_degree_days", "heating_degree_days"):
        if column not in panel.columns:
            continue
        before = panel[column].isna()
        filled = panel.groupby("unit")[column].transform(
            lambda s: s.interpolate(method="linear", limit=max_gap, limit_area="inside")
        )
        panel[column] = filled
        panel[f"{column}_imputed"] = (before & panel[column].notna()).astype(bool)

    # Henry Hub is a single national series and should be complete; a gap is
    # reported rather than filled.
    if "henry_hub_usd_mmbtu" in panel.columns:
        gaps = int(panel.loc[panel["henry_hub_usd_mmbtu"].isna(), "period"].nunique())
        if gaps:
            LOG.warning("henry_hub_usd_mmbtu missing for %d month(s) -- left missing", gaps)
        panel["henry_hub_usd_mmbtu_imputed"] = False

    # Installed capacity shares were already snapshot-filled in capacity_mix;
    # carry that flag through under the standard name.
    if "installed_capacity_imputed" in panel.columns:
        for column in roles.control_set:
            if column.startswith("installed_") and column in panel.columns:
                panel[f"{column}_imputed"] = panel["installed_capacity_imputed"].fillna(False)

    for column in sorted(never):
        if column in panel.columns and panel[column].notna().any():
            panel[f"{column}_imputed"] = False
    # The forecast dose is a step function by construction (the level between
    # vintages genuinely is the last published one), never a fill of unknowns.
    if "forecast_dose_gw" in panel.columns and panel["forecast_dose_gw"].notna().any():
        panel["forecast_dose_gw_imputed"] = False

    return panel


def add_sample_flags(cfg: Config, panel: pd.DataFrame, roles: CausalRoles) -> pd.DataFrame:
    """row_complete_core (outcome + X present) and row_estimable (also D)."""
    headline = str(cfg.get("outcomes.retail.col", "retail_price_usd_mwh"))
    x_available = roles.available_control_set(panel)
    missing_x = [c for c in roles.control_set if c not in panel.columns]
    if missing_x:
        LOG.warning(
            "confounders declared in causal_roles.csv but absent from the panel: %s",
            missing_x,
        )

    core = panel[headline].notna()
    for column in x_available:
        core &= panel[column].notna()
    panel["row_complete_core"] = core.astype(bool)

    treatment = str(cfg.get("treatment.continuous_col", "dc_load_gw"))
    panel["row_estimable"] = (
        panel["row_complete_core"] & panel[treatment].notna()
    ).astype(bool)

    # The brief asks that rows missing Y or D be dropped. Dropping them would
    # break spine completeness, so the counts are logged instead and the flags
    # define the estimation sample.
    LOG.info(
        "sample | %d/%d rows have the headline outcome | %d have outcome + all %d "
        "available confounders | %d also have treatment",
        int(panel[headline].notna().sum()), len(panel),
        int(panel["row_complete_core"].sum()), len(x_available),
        int(panel["row_estimable"].sum()),
    )
    return panel


def add_winsorized(cfg: Config, panel: pd.DataFrame) -> pd.DataFrame:
    """Winsorized outcome for a Phase 6 robustness check ONLY.

    The 2021 winter storm and the 2022 gas spike are real price events, not
    recording errors, and stay in the headline series untouched.
    """
    lo_q, hi_q = cfg.get("panel_build.outliers.winsor_quantiles", [0.01, 0.99])
    for column in cfg.get("panel_build.outliers.winsor_columns", []):
        if column not in panel.columns or panel[column].notna().sum() == 0:
            continue
        values = pd.to_numeric(panel[column], errors="coerce")
        lo, hi = values.quantile(float(lo_q)), values.quantile(float(hi_q))
        panel[f"{column}_winsor"] = values.clip(lo, hi)
        n_clipped = int(((values < lo) | (values > hi)).sum())
        LOG.info(
            "winsor | %s clipped at [%.1f, %.1f] -> %d rows affected (ROBUSTNESS ONLY)",
            column, lo, hi, n_clipped,
        )
    return panel


# ---------------------------------------------------------------------------
# Monthly panel
# ---------------------------------------------------------------------------


def build_monthly_panel(cfg: Config) -> tuple[pd.DataFrame, dict[str, object]]:
    """Assemble the zone x month panel, validating after every join."""
    from src.data.crosswalk import load_crosswalk

    roles = CausalRoles.load(cfg)
    crosswalk = load_crosswalk(cfg)
    notes: dict[str, object] = {}

    panel = build_spine(cfg, crosswalk)
    n_spine = len(panel)

    # --- outcomes --------------------------------------------------------
    panel = safe_join(panel, retail_prices(cfg, crosswalk), on=["unit", "period"],
                      label="retail_price")
    dd, dd_source = degree_days(cfg, crosswalk)
    notes["degree_day_source"] = dd_source
    panel = safe_join(panel, capacity_prices(cfg), on=["unit", "period"], label="capacity_price")
    panel = safe_join(panel, lmp_monthly(cfg), on=["unit", "period"], label="da_lmp")

    # --- treatment -------------------------------------------------------
    treatment, treatment_available = treatment_panel(cfg)
    notes["treatment_available"] = treatment_available
    panel = safe_join(panel, treatment, on=["unit", "period"], label="treatment")
    for column in ("dc_load_gw", "dc_load_gw_request", "dc_load_gw_energized",
                   "n_events_cumulative", "treated_post", "cohort"):
        if column not in panel.columns:
            panel[column] = pd.NaT if column == "cohort" else np.nan
    if treatment_available:
        # Donor balancing authorities sit outside the PJM treatment population,
        # so their zero is structural rather than missing. Only assert it once
        # there is an events table to be outside of. The forecast dose is a PJM
        # planning product and is left missing for donors: their exposure is
        # unmeasured, not zero (docs/donor_pool_assessment.md).
        donors = panel["unit_kind"].eq("donor_ba")
        for column in ("dc_load_gw", "dc_load_gw_request", "dc_load_gw_energized",
                       "n_events_cumulative", "treated_post"):
            panel.loc[donors, column] = 0.0
        if "dc_load_value_status" in panel.columns:
            panel["dc_load_value_status"] = panel["dc_load_value_status"].fillna("missing")
            panel.loc[donors, "dc_load_value_status"] = "outside_population"

    # --- confounders -----------------------------------------------------
    panel = safe_join(panel, dd, on=["unit", "period"], label="degree_days")
    panel = safe_join(panel, HenryHubFetcher(cfg).load()[["period", "henry_hub_usd_mmbtu"]],
                      on=["period"], label="henry_hub")

    months = sorted(panel["period"].unique())
    units = sorted(panel["unit"].unique())
    try:
        capacity = build_capacity_mix(cfg, months, units)
        keep = ["unit", "period", "installed_capacity_mw", "installed_capacity_imputed"] + [
            c for c in capacity.columns if c.endswith("_capacity_share")
        ]
        panel = safe_join(panel, capacity[keep], on=["unit", "period"], label="installed_capacity")
        notes["installed_capacity"] = "eia_860m_county_mapped"
    except (FileNotFoundError, KeyError, ValueError) as exc:
        LOG.error("installed capacity unavailable: %s", exc)
        notes["installed_capacity"] = f"UNAVAILABLE: {exc}"

    # --- mediators (kept, prefixed, forbidden in X) ----------------------
    try:
        med = mediators(cfg, panel[["unit", "eia_ba_code"]].drop_duplicates())
        panel = safe_join(panel, med, on=["unit", "period"], label="mediators")
    except (FileNotFoundError, KeyError, ValueError) as exc:
        LOG.error("EIA-930 mediators unavailable: %s", exc)

    # --- features, missingness, flags ------------------------------------
    panel = add_calendar(panel)
    panel = add_engineered(cfg, panel)
    panel = apply_missing_policy(cfg, panel, roles)
    panel = add_winsorized(cfg, panel)
    panel = panel.rename(columns={"unit": "zone"})
    panel = add_sample_flags(cfg, panel, roles)

    if len(panel) != n_spine:
        raise PanelJoinError(f"panel is {len(panel)} rows, spine was {n_spine}")
    if panel.duplicated(["zone", "period"]).any():
        raise PanelJoinError("panel has duplicate (zone, period) rows")

    audit = roles.audit(list(panel.columns))
    unclassified = audit[audit["issue"] == "in panel but unclassified"]["variable"].tolist()
    if unclassified:
        LOG.warning(
            "panel columns with no entry in causal_roles.csv (ineligible for X until "
            "classified): %s", unclassified,
        )
    notes["unclassified_columns"] = unclassified
    notes["control_set"] = roles.available_control_set(panel)
    notes["control_set_missing"] = [c for c in roles.control_set if c not in panel.columns]
    return panel.sort_values(["zone", "time_idx"]).reset_index(drop=True), notes


# ---------------------------------------------------------------------------
# Hourly panel (§6)
# ---------------------------------------------------------------------------


HOURLY_COLUMNS = ["zone", "datetime_ept", "lmp_da_usd_mwh", "congestion_price_da",
                  "marginal_loss_price_da", "hour", "dow", "month", "year",
                  "sysload_mwh", "dc_load_gw", "treated_post"]


def build_hourly_panel(cfg: Config, monthly: pd.DataFrame) -> pd.DataFrame:
    """zone x hour zonal LMP and calendar, with the month's D broadcast.

    Built now, analyzed in Phase 5. Zonal LMP is the only hourly source resolved
    to PJM zones, so without PJM_API_KEY this returns the declared schema with
    no rows -- an honest empty artifact rather than a fabricated one.
    """
    from src.data.pjm import DayAheadLmpFetcher

    try:
        hourly = DayAheadLmpFetcher(cfg).load_hourly()
    except (AttributeError, FileNotFoundError, KeyError, ValueError) as exc:
        LOG.warning(
            "hourly panel: zonal LMP unavailable (%s) -- writing the declared schema "
            "with zero rows. It fills in once PJM_API_KEY is set and `make data` reruns.",
            exc,
        )
        return pd.DataFrame(columns=HOURLY_COLUMNS)

    hourly = hourly.rename(columns={
        "total_lmp_da": "lmp_da_usd_mwh",
        "datetime_beginning_ept": "datetime_ept",
    })
    hourly["datetime_ept"] = pd.to_datetime(hourly["datetime_ept"], errors="coerce")
    hourly = hourly.dropna(subset=["datetime_ept"])
    hourly["hour"] = hourly["datetime_ept"].dt.hour
    hourly["dow"] = hourly["datetime_ept"].dt.dayofweek
    hourly["month"] = hourly["datetime_ept"].dt.month
    hourly["year"] = hourly["datetime_ept"].dt.year
    hourly["period"] = hourly["datetime_ept"].dt.to_period("M").astype(str)

    broadcast = list(cfg.get("panel_build.hourly.broadcast_monthly", ["dc_load_gw", "treated_post"]))
    monthly_slice = monthly[["zone", "period", *broadcast]].drop_duplicates(["zone", "period"])
    out = hourly.merge(monthly_slice, on=["zone", "period"], how="left")

    if "sysload_mwh" not in out.columns:
        out["sysload_mwh"] = np.nan
    return out[[c for c in HOURLY_COLUMNS if c in out.columns]]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _summary(cfg: Config, panel: pd.DataFrame, hourly: pd.DataFrame,
             notes: dict[str, object], path: Path) -> dict[str, object]:
    headline = str(cfg.get("outcomes.retail.col", "retail_price_usd_mwh"))
    treatment_col = str(cfg.get("treatment.continuous_col", "dc_load_gw"))
    treated = (
        int(panel.groupby("zone")["treated_post"].max().fillna(0).sum())
        if "treated_post" in panel else 0
    )
    return {
        "panel_path": str(path.relative_to(REPO_ROOT)),
        "rows": len(panel),
        "zones": int(panel["zone"].nunique()),
        "pjm_zones": int(panel.loc[panel["unit_kind"] == "pjm_zone", "zone"].nunique()),
        "donor_bas": int(panel.loc[panel["unit_kind"] == "donor_ba", "zone"].nunique()),
        "months": int(panel["period"].nunique()),
        "period_min": str(panel["period"].min()),
        "period_max": str(panel["period"].max()),
        "control_set": notes.get("control_set", []),
        "control_set_missing": notes.get("control_set_missing", []),
        "treated_zones": treated,
        "treatment_available": notes.get("treatment_available", False),
        "degree_day_source": notes.get("degree_day_source"),
        "installed_capacity": notes.get("installed_capacity"),
        "unclassified_columns": notes.get("unclassified_columns", []),
        "rows_with_outcome": int(panel[headline].notna().sum()),
        "rows_complete_core": int(panel["row_complete_core"].sum()),
        "rows_estimable": int(panel["row_estimable"].sum()),
        # S3-2: row_estimable counts non-PJM donors' structural zeros; this is the
        # number that matters for a realized-dose design.
        "rows_with_realized_dose": int(
            (panel["unit_kind"].eq("pjm_zone") & panel["row_complete_core"].astype(bool)
             & panel[treatment_col].notna()).sum()
        ) if treatment_col in panel.columns else 0,
        "zones_with_realized_dose": int(
            panel.loc[panel["unit_kind"].eq("pjm_zone") & panel[treatment_col].notna(), "zone"].nunique()
        ) if treatment_col in panel.columns else 0,
        "hourly_rows": len(hourly),
        "columns": len(panel.columns),
    }


def main() -> None:
    """CLI entry point: phase 3 -- assemble the analysis-ready panels from the Phase 2 raw cache."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 3 -- PANEL CONSTRUCTION")

    panel, notes = build_monthly_panel(cfg)
    monthly_path = REPO_ROOT / str(cfg.get("panel_build.outputs.monthly",
                                           "data/processed/panel_monthly.parquet"))
    monthly_path.parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(monthly_path, index=False)
    LOG.info("wrote %s | %d rows x %d cols", monthly_path, len(panel), panel.shape[1])

    hourly = build_hourly_panel(cfg, panel)
    hourly_path = REPO_ROOT / str(cfg.get("panel_build.outputs.hourly",
                                          "data/processed/panel_hourly.parquet"))
    hourly.to_parquet(hourly_path, index=False)
    LOG.info("wrote %s | %d rows", hourly_path, len(hourly))

    summary = _summary(cfg, panel, hourly, notes, monthly_path)
    destination = cfg.table(str(cfg.get("panel_build.outputs.summary", "panel_build_summary.json")))
    destination.write_text(json.dumps(summary, indent=2, default=str) + "\n")
    LOG.info("wrote %s", destination)
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
