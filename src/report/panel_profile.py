"""Descriptive profile of the Phase 3 panels -- explicitly NOT causal.

Everything in `reports/panel_profile.md` is a description of the assembled data:
dimensions, balance, missingness, confounder collinearity, and raw group means.
Nothing here is an effect estimate. Raw treated-vs-control differences are the
thing the rest of the study exists to *correct*; parallel trends are tested in
Phase 4 and effects estimated in Phase 5.

The report is written to be readable by someone who did not build the panel, so
each section says what the numbers mean and where they are weak.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap

from src.features.capacity_mix import county_map_quality
from src.features.roles import CausalRoles
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("report.panel_profile")

# Categorical slots 1-3 of the validated default palette; all-pairs safe for
# normal vision and the common CVD types at three series.
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, MUTED, GRID = "#1a1a19", "#6b6a63", "#e4e3dd"
SEQUENTIAL = LinearSegmentedColormap.from_list("seq_blue", ["#f2f6fc", BLUE])

NOT_CAUSAL = (
    "**Raw differences, NOT causal estimates.** Treated and comparison units differ "
    "in level and trend for many reasons other than data-center load; that is the "
    "entire problem the design addresses. Parallel trends are tested in Phase 4 and "
    "effects estimated in Phase 5."
)


def _style(ax: plt.Axes) -> None:
    """Recessive axes and grid: the data should be the darkest thing on the chart."""
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.grid(True, color=GRID, linewidth=0.6, alpha=0.9)
    ax.set_axisbelow(True)
    ax.title.set_color(INK)


def _save(cfg: Config, name: str) -> str:
    path = cfg.figure(name)
    plt.tight_layout()
    plt.savefig(path, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close()
    LOG.info("wrote %s", path)
    return f"../results/figures/{name}"


def _md_table(frame: pd.DataFrame, floatfmt: str = "{:.3f}") -> str:
    show = frame.copy()
    for col in show.columns:
        if pd.api.types.is_float_dtype(show[col]):
            show[col] = show[col].map(lambda v: "" if pd.isna(v) else floatfmt.format(v))
    return show.to_markdown(index=False)


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


def dimensions_section(cfg: Config, panel: pd.DataFrame) -> str:
    months = sorted(panel["period"].unique())
    zones = sorted(panel["zone"].unique())
    cells = len(zones) * len(months)
    headline = str(cfg.get("outcomes.retail.col", "retail_price_usd_mwh"))

    per_zone = (
        panel.groupby("zone")
        .agg(
            months=("period", "nunique"),
            outcome_months=(headline, lambda s: int(s.notna().sum())),
            core_months=("row_complete_core", "sum"),
        )
        .reset_index()
    )
    per_zone["outcome_share"] = per_zone["outcome_months"] / len(months)
    threshold = float(cfg.get("panel_build.balance.min_cell_share", 0.95))
    imbalanced = per_zone[per_zone["outcome_share"] < threshold]

    lines = [
        "## 1. Panel dimensions and balance",
        "",
        f"- **Grid:** {len(zones)} units x {len(months)} months = **{cells:,} cells**, "
        f"{months[0]} to {months[-1]}. The spine is complete by construction: every "
        f"unit-month exists as a row, and gaps show up as missing values rather than "
        f"absent rows.",
        f"- **Units:** {int((panel.groupby('zone')['unit_kind'].first() == 'pjm_zone').sum())} "
        f"PJM transmission zones (the treatment population) and "
        f"{int((panel.groupby('zone')['unit_kind'].first() == 'donor_ba').sum())} non-PJM "
        f"balancing authorities (never-treated comparisons and the synthetic-control "
        f"donor pool).",
        f"- **Headline outcome present:** {int(panel[headline].notna().sum()):,} of "
        f"{cells:,} cells ({100 * panel[headline].notna().mean():.1f}%).",
        f"- **`row_complete_core`** (outcome + every available confounder): "
        f"{int(panel['row_complete_core'].sum()):,} cells "
        f"({100 * panel['row_complete_core'].mean():.1f}%).",
        f"- **`row_estimable`** (also has the treatment): "
        f"{int(panel['row_estimable'].sum()):,} cells "
        f"({100 * panel['row_estimable'].mean():.1f}%). Read with care: non-PJM donors carry a "
        f"structural zero dose, so {int(panel.loc[panel['unit_kind'].eq('donor_ba'), 'row_estimable'].sum()):,} "
        f"of these are donors.",
        f"- **PJM cells with an evidenced realized dose:** "
        f"{int((panel['unit_kind'].eq('pjm_zone') & panel['dc_load_gw'].notna()).sum()):,} "
        f"(PJM's annual July peaks, "
        f"{panel.loc[panel['unit_kind'].eq('pjm_zone') & panel['dc_load_gw'].notna(), 'zone'].nunique()} zones). "
        f"This, not `row_estimable`, is the support a realized-dose design has.",
        "",
    ]
    if len(imbalanced):
        lines += [
            f"**Imbalance.** {len(imbalanced)} unit(s) fall below the configured "
            f"{threshold:.0%} outcome-coverage threshold:",
            "",
            _md_table(imbalanced[["zone", "outcome_months", "outcome_share"]]),
            "",
        ]
    else:
        lines += [
            f"**Balance.** Every unit clears the configured {threshold:.0%} "
            f"outcome-coverage threshold. The panel is balanced on the headline "
            f"outcome apart from the reporting lag described below.",
            "",
        ]
    return "\n".join(lines)


def treatment_section(cfg: Config, panel: pd.DataFrame) -> str:
    treatment = str(cfg.get("treatment.continuous_col", "dc_load_gw"))
    available = bool(panel[treatment].notna().any())
    lines = ["## 2. Treatment rollout", ""]

    if not available:
        lines += [
            "> **The treatment variable does not exist yet.** "
            "`data/reference/dc_load_events.csv` holds no curated data-center load "
            "events, so `dc_load_gw`, its request-date variant, its six lags, `cohort` "
            "and `treated_post` are all written as **missing**, not zero. Zero would "
            "assert that no data center energized anywhere in PJM between 2015 and "
            "2026, which is false.",
            "",
            "Consequently this section has no rollout timeline, no cohort distribution, "
            "and no dose histogram, and `row_estimable` is 0 for every cell. Everything "
            "else in the panel is real and complete; curating the events file and "
            "re-running `make panel` fills these columns in without touching anything "
            "else.",
            "",
            "What a populated events table would produce here: the staggered-adoption "
            "timeline (each zone's threshold-crossing month), the distribution of "
            "cumulative GW by zone, and the never-treated set used as comparisons.",
            "",
        ]
        return "\n".join(lines)

    pjm = panel[panel["unit_kind"].eq("pjm_zone")]
    cohorts = pjm.groupby("zone")["cohort"].first().dropna().sort_values()
    evidenced = pjm.dropna(subset=[treatment])
    latest = evidenced.groupby("zone")[treatment].max().sort_values()
    n_evidenced_zones = int(evidenced["zone"].nunique())

    fig, axes = plt.subplots(1, 2, figsize=(11, 5))
    ax = axes[0]
    for i, (zone, grp) in enumerate(evidenced.groupby("zone")):
        ax.plot(grp["month_date"], grp[treatment], marker="o", ms=4, lw=1.2,
                color=BLUE if zone != "DOM" else ORANGE, label=zone)
    ax.set_ylabel("Realized data-center load, July peak (GW)", color=MUTED, fontsize=9)
    ax.set_title("Evidenced realized dose (July peaks only)", loc="left", fontsize=11)
    ax.legend(frameon=False, fontsize=8)
    _style(ax)
    ax = axes[1]
    if "forecast_dose_gw" in pjm.columns and pjm["forecast_dose_gw"].notna().any():
        for zone, grp in pjm.groupby("zone"):
            ax.plot(grp["month_date"], grp["forecast_dose_gw"], lw=1.0,
                    color=ORANGE if zone == "DOM" else GRID if zone not in latest.index else BLUE,
                    alpha=1.0 if zone in latest.index else 0.9)
        ax.set_ylabel("Cumulative forecast revision since 2015 (GW)", color=MUTED, fontsize=9)
        ax.set_title("Anticipatory dose, all 20 zones (DOM orange)", loc="left", fontsize=11)
    else:
        ax.barh(range(len(latest)), latest.to_numpy(), color=BLUE, height=0.55)
        ax.set_yticks(range(len(latest)), list(latest.index))
        ax.set_title("Treatment dose by zone", loc="left", fontsize=11)
    _style(ax)
    path = _save(cfg, "panel_treatment_rollout.png")

    cohort_text = ", ".join(f"{z} ({m})" for z, m in cohorts.items()) or "none"
    lines += [
        f"**Realized treatment.** {n_evidenced_zones} of {pjm['zone'].nunique()} PJM zones "
        f"carry a census-quality realized series (PJM's own zonal data-center July "
        f"peak): {', '.join(latest.index)}. Peak evidenced dose: "
        f"{', '.join(f'{z} {v:.2f} GW' for z, v in latest.sort_values(ascending=False).items())}. "
        f"{len(cohorts)} zone(s) cross the {cfg.get('treatment.threshold_gw')} GW threshold "
        f"inside the window: {cohort_text}. The remaining zones are **missing, not "
        f"untreated** -- PJM shows history only where the utility supplied it.",
        "",
        "**Anticipatory treatment.** `forecast_dose_gw` -- the cumulative like-for-like "
        "revision to PJM's three-year-ahead zonal peak forecast -- is complete for all "
        "20 zones and 138 months, stepped at each January vintage. It is the encoding "
        "with real cross-sectional variation, and the one RPM actually clears against.",
        "",
        f"![Treatment rollout]({path})",
        "",
    ]
    return "\n".join(lines)


def missingness_section(cfg: Config, panel: pd.DataFrame, roles: CausalRoles) -> str:
    interesting = [
        c for c in panel.columns
        if panel[c].dtype.kind in "fc"
        and not c.endswith(("_imputed", "_weight_coverage"))
        and c not in ("year", "month", "month_of_year", "summer_peak", "time_idx")
    ]
    grid = (
        panel.assign(year=panel["year"])
        .groupby("year")[interesting]
        .apply(lambda g: g.notna().mean())
    )

    fig, ax = plt.subplots(figsize=(11, max(5, 0.26 * len(interesting))))
    image = ax.imshow(grid.T.to_numpy(), aspect="auto", cmap=SEQUENTIAL, vmin=0, vmax=1)
    ax.set_xticks(range(len(grid.index)), [str(y) for y in grid.index], fontsize=8)
    ax.set_yticks(range(len(interesting)), interesting, fontsize=7)
    ax.set_title("Share of unit-months present, by variable and year", loc="left", fontsize=11)
    ax.tick_params(colors=MUTED)
    ax.grid(False)
    bar = fig.colorbar(image, ax=ax, fraction=0.02, pad=0.01)
    bar.ax.tick_params(colors=MUTED, labelsize=8)
    bar.set_label("share present", color=MUTED, fontsize=8)
    path = _save(cfg, "panel_missingness.png")

    imputed_cols = sorted(c for c in panel.columns if c.endswith("_imputed"))
    known = set(roles.table["variable"])
    rows = [
        {
            "column": c.removesuffix("_imputed"),
            "role": next(
                (roles.role_of(name) for name in (c.removesuffix("_imputed"), c)
                 if name in known),
                "-",
            ),
            "values_filled": int(panel[c].fillna(False).sum()),
            "pct_filled": 100 * float(panel[c].fillna(False).mean()),
        }
        for c in imputed_cols
    ]
    flags = pd.DataFrame(rows)

    pjm = panel[panel["unit_kind"].eq("pjm_zone")]
    treatment = str(cfg.get("treatment.continuous_col", "dc_load_gw"))
    n_cells = int(pjm[treatment].notna().sum())
    n_zones = int(pjm.loc[pjm[treatment].notna(), "zone"].nunique())
    if n_cells == 0:
        treatment_gap = (
            "| Treatment columns | entire window | no curated treatment series reached "
            "the panel (see §2). |"
        )
    else:
        treatment_gap = (
            f"| Realized treatment `{treatment}` | all but {n_cells:,} of {len(pjm):,} "
            f"PJM zone-months | PJM publishes realized data-center load as an annual "
            f"**July** coincident peak, for {n_zones} of {pjm['zone'].nunique()} zones "
            f"(the EDC/LSE supplied history for those alone). A July peak is not a "
            f"monthly level, so it populates July only; the other months and the "
            f"other zones are **missing, not zero** (docs/qa_report.md §5.5). The "
            f"anticipatory `forecast_dose_gw` is complete for every zone-month. |"
        )
    return "\n".join([
        "## 3. Missingness",
        "",
        f"![Missingness]({path})",
        "",
        "The structural gaps, none of them filled in:",
        "",
        "| Gap | Extent | Why |",
        "|---|---|---|",
        "| Day-ahead LMP and its components | entire window | `PJM_API_KEY` is unset, so "
        "no LMP was fetched. The wholesale outcome and the hourly panel are empty. |",
        treatment_gap,
        "| EIA-930 mediators (`sysload_*`, `gen_share_*`) | before 2019-07 | EIA-930 "
        "hourly reporting does not reach back further. These are mediators, so the gap "
        "does not touch the control set. |",
        "| Capacity price | before 2018-06 | RPM Base Residual Auction results are only "
        "resolvable at published URLs back to the 2018/2019 delivery year. |",
        "| Retail price, 2026-06 | 32 cells | EIA-861M runs about two months behind; "
        "the last month of the window has not been published. |",
        "",
        "### Values that were filled, and the rule used",
        "",
        _md_table(flags, "{:.2f}"),
        "",
        "Every filled value carries a `<col>_imputed` flag. **The outcome and the "
        "treatment are never filled** -- their flags are present and uniformly `False` "
        "so that the guarantee is visible in the data rather than only in the prose. "
        "Degree days are linearly interpolated across isolated single-month gaps only; "
        "installed-capacity shares are carried from the nearest quarterly EIA-860M "
        "snapshot; Henry Hub is left missing if absent.",
        "",
    ])


def confounder_section(cfg: Config, panel: pd.DataFrame, roles: CausalRoles) -> str:
    x_cols = [
        c for c in roles.available_control_set(panel)
        if pd.api.types.is_numeric_dtype(panel[c])
    ]
    frame = panel[x_cols].dropna()
    corr = frame.corr()

    fig, ax = plt.subplots(figsize=(8.5, 7))
    image = ax.imshow(corr.to_numpy(), cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(len(x_cols)), x_cols, rotation=45, ha="right", fontsize=8)
    ax.set_yticks(range(len(x_cols)), x_cols, fontsize=8)
    for i in range(len(x_cols)):
        for j in range(len(x_cols)):
            value = corr.iloc[i, j]
            ax.text(j, i, f"{value:.2f}", ha="center", va="center", fontsize=7,
                    color="white" if abs(value) > 0.55 else INK)
    ax.set_title("Correlation among the confounder set X", loc="left", fontsize=11)
    ax.tick_params(colors=MUTED)
    ax.grid(False)
    bar = fig.colorbar(image, ax=ax, fraction=0.03, pad=0.02)
    bar.ax.tick_params(colors=MUTED, labelsize=8)
    path = _save(cfg, "panel_confounder_correlation.png")

    # VIF from the R^2 of each confounder on the others.
    vifs = []
    matrix = frame.to_numpy(dtype=float)
    for i, col in enumerate(x_cols):
        others = np.delete(matrix, i, axis=1)
        design = np.column_stack([np.ones(len(others)), others])
        target = matrix[:, i]
        coef, *_ = np.linalg.lstsq(design, target, rcond=None)
        resid = target - design @ coef
        ss_tot = float(((target - target.mean()) ** 2).sum())
        r2 = 1 - float((resid**2).sum()) / ss_tot if ss_tot > 0 else 0.0
        vifs.append({"confounder": col, "R2_on_others": r2,
                     "VIF": float("inf") if r2 >= 1 else 1 / (1 - r2)})
    vif = pd.DataFrame(vifs).sort_values("VIF", ascending=False)
    worst = vif.iloc[0]

    high = corr.where(~np.eye(len(corr), dtype=bool)).abs().stack().sort_values(ascending=False)
    top_pairs = pd.DataFrame(
        [{"a": a, "b": b, "abs_corr": v} for (a, b), v in high.head(6).items()][::2]
    )

    return "\n".join([
        "## 4. The confounder set X, and its collinearity",
        "",
        f"`X` is **exactly** the {len(roles.control_set)} variables with "
        f"`role == confounder` in `data/reference/causal_roles.csv`. It is never "
        f"hand-assembled, and `tests/test_no_bad_controls.py` fails the build if a "
        f"mediator or collider appears in it.",
        "",
        _md_table(
            pd.DataFrame({
                "confounder": roles.control_set,
                "in panel": [c in panel.columns for c in roles.control_set],
                "rationale": [roles.rationale_of(c)[:110] for c in roles.control_set],
            })
        ),
        "",
        f"![Confounder correlations]({path})",
        "",
        "### Variance inflation",
        "",
        f"Computed over the {len(x_cols)} numeric confounders on the "
        f"{len(frame):,} complete rows. `season` is categorical and is excluded here; "
        f"it is an alternative encoding of the same calendar as `month_of_year`.",
        "",
        _md_table(vif, "{:.2f}"),
        "",
        f"Highest VIF is **{worst['confounder']}** at {worst['VIF']:.1f}. "
        "Strongest pairwise correlations:",
        "",
        _md_table(top_pairs),
        "",
        "The capacity shares carry the highest VIFs, and that is structural rather "
        "than a defect: they are **compositional**, summing to 1 with the omitted "
        "`other` category, so any three of them largely determine the fourth. The "
        "gas-coal correlation is the substantive part of it -- a decade of coal "
        "retirements replaced by gas is one movement, not two.",
        "",
        "Read this with the estimator in mind. Double machine learning tolerates "
        "correlated controls well -- the nuisance models only need to predict, not to "
        "be individually interpretable. Two-way fixed-effects DiD is the fragile one, "
        "and the calendar controls (`year`, `month_of_year`, `season`, `summer_peak`) "
        "are mechanically overlapping by construction: they are alternative encodings "
        "of the same calendar, kept so each estimator can use the encoding it needs "
        "rather than because all four belong in one linear model at once.",
        "",
    ])


def group_section(cfg: Config, panel: pd.DataFrame, roles: CausalRoles) -> str:
    headline = str(cfg.get("outcomes.retail.col", "retail_price_usd_mwh"))
    treatment = str(cfg.get("treatment.continuous_col", "dc_load_gw"))
    treatment_available = bool(panel[treatment].notna().any())

    if treatment_available:
        treated_zones = set(
            panel.loc[panel["treated_post"].fillna(0) > 0, "zone"].unique()
        )
        panel = panel.assign(
            group=np.where(panel["zone"].isin(treated_zones), "ever treated", "never treated")
        )
        caption_group = "treated vs never-treated"
    else:
        panel = panel.assign(
            group=np.where(panel["unit_kind"].eq("pjm_zone"),
                           "PJM zone (treatment population)",
                           "non-PJM donor BA")
        )
        caption_group = "PJM zone vs donor BA"

    describe_cols = [headline, *[c for c in roles.available_control_set(panel)
                                 if pd.api.types.is_numeric_dtype(panel[c])]]
    summary = (
        panel.groupby("group")[describe_cols].mean().T.reset_index()
        .rename(columns={"index": "variable"})
    )

    trend = panel.groupby(["period", "group"], as_index=False)[headline].mean()
    fig, ax = plt.subplots(figsize=(10, 4.8))
    colors = {g: c for g, c in zip(sorted(trend["group"].unique()), (BLUE, ORANGE, AQUA))}
    for group, sub in trend.groupby("group"):
        ax.plot(pd.PeriodIndex(sub["period"], freq="M").to_timestamp(), sub[headline],
                label=group, color=colors[group], linewidth=2)
    ax.set_ylabel("Residential retail price ($/MWh)", color=MUTED, fontsize=9)
    ax.set_title(f"Mean retail price, {caption_group} -- raw, not causal",
                 loc="left", fontsize=11)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK)
    _style(ax)
    path = _save(cfg, "panel_raw_group_trend.png")

    lines = [
        "## 5. Group summary and raw trends",
        "",
        NOT_CAUSAL,
        "",
    ]
    if not treatment_available:
        lines += [
            "Because the treatment is unavailable, there is no treated/never-treated "
            "split to show. The split below is the **design** split -- PJM zones (the "
            "population that can become treated) against the non-PJM donor balancing "
            "authorities. It says nothing about data centers; it is here so the panel's "
            "levels and trends can be sanity-checked at all.",
            "",
        ]
    lines += [
        _md_table(summary, "{:.3f}"),
        "",
        f"![Raw group trends]({path})",
        "",
        f"*{NOT_CAUSAL}*",
        "",
    ]
    return "\n".join(lines)


def geography_section(cfg: Config, panel: pd.DataFrame) -> str:
    weak = list(cfg.get("panel_build.retail.weak_mapping_zones", []))
    coverage = (
        panel.groupby("zone")
        .agg(
            n_states=("n_states_in_zone", "first"),
            mean_price_weight_coverage=("retail_price_usd_mwh_weight_coverage", "mean"),
        )
        .reset_index()
    )
    # Donor balancing authorities have no county map -- their generators are
    # identified by balancing_authority_code directly, which is exact.
    mapped = county_map_quality(cfg).drop(columns=["county_map", "n_states"])
    quality = coverage.merge(mapped, on="zone", how="left")
    quality["weak_price_mapping"] = quality["zone"].isin(weak)
    quality["capacity_mapping"] = np.where(
        quality["n_counties"].notna(), "county", "balancing-authority code"
    )
    quality = quality[["zone", "n_states", "capacity_mapping", "n_counties",
                       "n_shared_counties", "mean_county_weight",
                       "mean_price_weight_coverage", "weak_price_mapping"]]

    return "\n".join([
        "## 6. Geography: how state and county data became zone data",
        "",
        "Three of the panel's variables are not natively reported at zone level, and "
        "each is mapped differently. The mappings are the panel's main measurement "
        "assumption, so they are stated rather than buried.",
        "",
        "**Retail price** (EIA-861M, state x sector, monthly) is blended into zones "
        "with the crosswalk's residential-customer weights, renormalized each month "
        "over the states that actually reported. Utility-level price would nest into "
        "zones more cleanly, but it exists only in the annual EIA-861 form, which "
        "would collapse 138 months into 2 vintages.",
        "",
        "**Degree days** (NOAA GSOM, station-level) are averaged to states and blended "
        "with the same weights. The EIA STEO alternative resolves only to nine census "
        "divisions, which would hand DOM, BGE, PEPCO and DPL identical weather -- too "
        "coarse to serve as a zone-month confounder. NOAA's own limit: stations within "
        "a state are averaged unweighted, so a state's weather is its station mean "
        "rather than its load-weighted mean.",
        "",
        "**Installed capacity** (EIA-860M, generator-level) is assigned by the county "
        "each generator sits in, restricted to generators whose balancing authority is "
        "PJM. County assignment is what preserves within-state variation: without it, "
        "all five Pennsylvania zones would share one fleet mix and `gas_cost_exposure` "
        "would lose most of its identifying variation.",
        "",
        "### Per-zone mapping quality",
        "",
        _md_table(quality, "{:.3f}"),
        "",
        "How to read this. Donor balancing authorities show no county figures because "
        "they need none: their generators are identified by `balancing_authority_code` "
        "directly, which is exact. Only the PJM zones, which sit *inside* one balancing "
        "authority, need the county map at all. "
        "`n_shared_counties` counts counties claimed by more than one "
        "zone, split by the claiming zones' customer shares -- 46% of zone-county rows "
        "sit in such counties, so capacity attribution is a weighted approximation, not "
        "a measurement. `weak_price_mapping` flags zones whose state-blended price is "
        "least trustworthy: those spanning many states (AEP spans 7), those whose "
        "utility is a small slice of its state (RECO, EKPC), and PEPCO/DEOK which "
        "straddle a state line. DOM and AEP's Virginia footprint necessarily share one "
        "Virginia price series, which induces mechanical correlation between those two "
        "zones' outcomes.",
        "",
        "About 7.4% of PJM generator capacity sits in counties no zone's retail "
        "territory covers -- municipal and cooperative counties, mostly in Illinois and "
        "Ohio. Rather than dropping it, which would bias the fuel mix if those plants "
        "differ systematically, it is spread across its state's zones by customer "
        "share and flagged.",
        "",
    ])


def hourly_section(cfg: Config) -> str:
    path = REPO_ROOT / str(cfg.get("panel_build.outputs.hourly",
                                   "data/processed/panel_hourly.parquet"))
    hourly = pd.read_parquet(path) if path.exists() else pd.DataFrame()
    if len(hourly):
        body = (
            f"{len(hourly):,} zone-hours, "
            f"{hourly['datetime_ept'].min()} to {hourly['datetime_ept'].max()}, "
            f"across {hourly['zone'].nunique()} zones."
        )
    else:
        body = (
            "**Zero rows.** Zonal day-ahead LMP is the only hourly source resolved to "
            "PJM zones, and `PJM_API_KEY` is unset, so the file is written with the "
            "declared schema and no rows rather than fabricated. EIA-930 hourly demand "
            "exists but reports at balancing-authority level, which would give all 20 "
            "PJM zones one identical load series -- no zone variation, so it is not a "
            "substitute. The file fills in when the key is set and `make data` reruns."
        )
    return "\n".join([
        "## 7. The hourly panel",
        "",
        f"`data/processed/panel_hourly.parquet` -- {body}",
        "",
        "Built in Phase 3, analyzed in Phase 5: time-of-day heterogeneity needs the "
        "hours, and the monthly panel's LMP mean would hide it.",
        "",
    ])


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def build_report(cfg: Config) -> str:
    monthly = REPO_ROOT / str(cfg.get("panel_build.outputs.monthly",
                                      "data/processed/panel_monthly.parquet"))
    panel = pd.read_parquet(monthly)
    roles = CausalRoles.load(cfg)

    header = "\n".join([
        "# Panel profile",
        "",
        f"Descriptive profile of `{monthly.relative_to(REPO_ROOT)}`, generated by "
        f"`python -m src.report.panel_profile`.",
        "",
        "> **Nothing in this document is a causal estimate.** It describes what the "
        "assembled panel contains, where it is thin, and which assumptions the "
        "construction rests on. Identification checks are Phase 4; estimates are "
        "Phase 5. The variable roles this panel is built around are argued in "
        "[`docs/dag.md`](../docs/dag.md).",
        "",
    ])
    return "\n".join([
        header,
        dimensions_section(cfg, panel),
        treatment_section(cfg, panel),
        missingness_section(cfg, panel, roles),
        confounder_section(cfg, panel, roles),
        group_section(cfg, panel, roles),
        geography_section(cfg, panel),
        hourly_section(cfg),
    ])


def main() -> None:
    """CLI entry point: descriptive profile of the Phase 3 panels -- explicitly NOT causal."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 3.5 -- PANEL PROFILE")
    text = build_report(cfg)
    destination = REPO_ROOT / str(cfg.get("panel_build.outputs.profile",
                                          "reports/panel_profile.md"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text)
    LOG.info("wrote %s (%d lines)", destination, text.count("\n"))


if __name__ == "__main__":
    main()
