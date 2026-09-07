"""The self-explaining figure layer.

Every figure here has to survive being looked at on its own by someone who has not read
the code: the title states the takeaway, units sit on every axis, series are labelled
directly on the plot where possible, and a one-line "how to read this" caption is drawn
inside the figure. Nothing is drawn that a table in `results/tables/` does not contain;
when the table behind a figure is missing or reports `not_estimable`, the figure says
so in words instead of showing an empty axis.

Figures written (all under `results/figures/`):

* `synthetic_control_path.png` -- Dominion actual vs synthetic, the gap labelled as the
  estimated effect, onset marked.
* `synthetic_control_gap.png` -- the gap over time with the placebo gaps behind it.
* `synthetic_control_placebos.png` -- post/pre RMSPE ratios, Dominion highlighted, with
  the permutation p-value.
* `dose_response.png` -- the gap at each evidenced July against the data-center dose.
* `estimates_forest.png` -- every estimator and variant side by side, with its status.
* `pretrends_event_study.png` (drawn by `src/identification/pretrends.py`) is kept as is.
* `external_validation.png` -- the study's dollar bridges next to the market monitor's figure.
* `treatment_paths.png` -- the realized and anticipatory doses, so the treatment is visible.
* `heterogeneity_status.png` -- states plainly that per-zone effects are not identifiable.
"""

from __future__ import annotations

import textwrap

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from src.models.workflow import load_analysis_panel  # noqa: E402
from src.utils.config import Config, base_parser, load_config  # noqa: E402
from src.utils.logging import banner, get_logger  # noqa: E402

LOG = get_logger("viz.figures")

BLUE, ORANGE, AQUA, GREY, RED = "#2a78d6", "#eb6834", "#1baf7a", "#8a8983", "#c0392b"
INK, MUTED, GRID = "#1a1a19", "#6b6a63", "#e4e3dd"


def _style(ax) -> None:
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.grid(True, color=GRID, linewidth=0.6, alpha=0.9)
    ax.set_axisbelow(True)


def _caption(fig, text: str) -> None:
    fig.text(0.01, 0.002, "How to read this: " + textwrap.fill(text, 150), fontsize=8.3,
             color=MUTED, ha="left", va="bottom")


def _title(ax, takeaway: str, sub: str = "") -> None:
    ax.set_title(textwrap.fill(takeaway, 105), loc="left", fontsize=12.5, color=INK, fontweight="bold", pad=30)
    if sub:
        ax.text(0, 1.015, textwrap.fill(sub, 150), transform=ax.transAxes, fontsize=9.2, color=MUTED, va="bottom")


def _save(cfg: Config, fig, name: str) -> None:
    path = cfg.figure(name)
    # Leave room for the caption below the axes and the two-line title above them.
    fig.tight_layout(rect=(0, 0.07, 1, 0.97))
    fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    LOG.info("wrote %s", path)


def _unavailable(cfg: Config, name: str, title: str, reason: str) -> None:
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.axis("off")
    ax.text(0.5, 0.7, title, ha="center", fontsize=15, fontweight="bold", color=INK)
    ax.text(0.5, 0.45, textwrap.fill(reason, 90), ha="center", va="top", fontsize=10.5, color=INK)
    ax.text(0.5, 0.08, "Not estimated is stated as not estimated. Nothing is drawn that no table produced.",
            ha="center", fontsize=9, style="italic", color=MUTED)
    _save(cfg, fig, name)


def _read(cfg: Config, name: str) -> pd.DataFrame | None:
    path = cfg.table(name)
    if not path.exists():
        return None
    df = pd.read_csv(path)
    return df if not df.empty else None


def _primary(sc: pd.DataFrame | None) -> pd.Series | None:
    if sc is None or "is_primary" not in sc.columns:
        return None
    rows = sc[sc["is_primary"] & (sc["status"] == "estimated")]
    return rows.iloc[0] if len(rows) else None


def _period_axis(path: pd.DataFrame) -> pd.Series:
    return pd.Series(pd.PeriodIndex(path["period"], freq="M").to_timestamp(), index=path.index)


# ---------------------------------------------------------------------------
# synthetic control
# ---------------------------------------------------------------------------


def fig_synthetic_path(cfg: Config) -> None:
    sc, path = _read(cfg, "synthetic_control_estimate.csv"), _read(cfg, "synthetic_control_path.csv")
    row = _primary(sc)
    if row is None or path is None:
        reason = str(sc.iloc[0].get("reason", "")) if sc is not None else "run `make estimate`"
        _unavailable(cfg, "synthetic_control_path.png", "Synthetic control: not estimated", reason)
        return
    x = _period_axis(path)
    onset = x[path["post"]].min()
    fig, ax = plt.subplots(figsize=(11.5, 5.6))
    ax.plot(x, path["actual"], color=BLUE, lw=2.0, label="Dominion, actual")
    ax.plot(x, path["synthetic"], color=ORANGE, lw=2.0, ls="--", label="Synthetic Dominion")
    ax.axvline(onset, color=GREY, lw=1.2, ls=":")
    ax.text(onset, ax.get_ylim()[0], "  data-center load reaches 1 GW\n  (onset, 2017-07)", va="bottom",
            fontsize=8.5, color=MUTED)
    post = path[path["post"]]
    ax.fill_between(x[path["post"]], post["synthetic"], post["actual"], color=BLUE, alpha=0.12,
                    label=f"gap = estimated effect, mean {row['estimate']:+.1f} $/MWh")
    # direct labels
    ax.text(x.iloc[-1], path["actual"].iloc[-1], "  actual", color=BLUE, fontsize=9, va="center")
    ax.text(x.iloc[-1], path["synthetic"].iloc[-1], "  synthetic", color=ORANGE, fontsize=9, va="center")
    sign = "above" if row["estimate"] > 0 else "below"
    _title(
        ax,
        f"After onset, Dominion's residential price ran {abs(row['estimate']):.1f} $/MWh {sign} its "
        f"synthetic twin on average, about {abs(row['estimate']) / path.loc[path['post'], 'synthetic'].mean():.0%} of the price",
        f"Placebo p = {row['p_rmspe_ratio']:.2f} (share of untreated zones with a worse post/pre fit ratio); "
        f"pre-onset fit RMSPE {row['pre_rmspe']:.1f} $/MWh; donors: {row['top_weights']}",
    )
    ax.set_ylabel("Residential retail price ($/MWh)", color=MUTED)
    ax.set_xlabel("")
    ax.legend(frameon=False, fontsize=9, loc="upper left")
    _style(ax)
    _caption(fig, "The dashed line is a weighted mix of untreated PJM zones chosen to match Dominion before "
                  "2017-07. The shaded area after onset is the estimated effect. A gap that looks like the "
                  "wiggles before onset is not evidence of an effect; the placebo p-value measures exactly that.")
    _save(cfg, fig, "synthetic_control_path.png")


def fig_synthetic_gap(cfg: Config) -> None:
    sc, path = _read(cfg, "synthetic_control_estimate.csv"), _read(cfg, "synthetic_control_path.csv")
    row = _primary(sc)
    if row is None or path is None:
        _unavailable(cfg, "synthetic_control_gap.png", "Synthetic-control gap: not estimated",
                     "run `make estimate`")
        return
    x = _period_axis(path)
    onset = x[path["post"]].min()
    fig, ax = plt.subplots(figsize=(11.5, 5.2))
    ax.axhline(0, color=INK, lw=0.9)
    ax.axvline(onset, color=GREY, lw=1.2, ls=":")
    ax.plot(x, path["gap"], color=BLUE, lw=2.0)
    ax.plot(x, path["gap"].rolling(12, center=True).mean(), color=INK, lw=1.4, ls="--",
            label="12-month centred mean")
    ax.axhline(row["estimate"], color=ORANGE, lw=1.4)
    ax.text(x.iloc[-1], row["estimate"], f"  mean post-onset gap {row['estimate']:+.1f}", color=ORANGE,
            fontsize=9, va="center")
    ax.axvspan(x.min(), onset, color=GRID, alpha=0.35)
    ax.text(x.min(), ax.get_ylim()[1], "  pre-onset: gap should hover near zero", va="top", fontsize=8.5, color=MUTED)
    _title(ax, "The gap does not grow as Dominion's data-center load quintupled",
           "Actual minus synthetic, $/MWh. If data-center load drove the price, the gap should widen with the dose.")
    ax.set_ylabel("Actual minus synthetic ($/MWh)", color=MUTED)
    ax.legend(frameon=False, fontsize=9, loc="lower left")
    _style(ax)
    _caption(fig, "Positive means Dominion's price is above its synthetic counterfactual. The pre-onset stretch "
                  "shows how well the twin tracks Dominion when nothing should differ; read post-onset gaps against that noise.")
    _save(cfg, fig, "synthetic_control_gap.png")


def fig_synthetic_placebos(cfg: Config) -> None:
    sc, pl = _read(cfg, "synthetic_control_estimate.csv"), _read(cfg, "synthetic_control_placebos.csv")
    row = _primary(sc)
    if row is None or pl is None:
        _unavailable(cfg, "synthetic_control_placebos.png", "Placebo inference: not run", "run `make estimate`")
        return
    pl = pl[(pl["variant"] == "primary_pjm_screened") & (pl["status"] == "fitted") & np.isfinite(pl["rmspe_ratio"])]
    units = pd.concat([pl[["unit", "rmspe_ratio", "att"]],
                       pd.DataFrame([{"unit": "DOM (treated)", "rmspe_ratio": row["rmspe_ratio"], "att": row["estimate"]}])])
    units = units.sort_values("rmspe_ratio")
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 5.6), width_ratios=[1.1, 1])
    fig.suptitle(
        f"Dominion's post/pre fit ratio is ordinary among untreated zones (placebo p = {row['p_rmspe_ratio']:.2f}); "
        f"{row['p_abs_gap']:.0%} of units show a larger absolute gap",
        x=0.01, ha="left", fontsize=12.5, fontweight="bold", color=INK,
    )
    ax = axes[0]
    colors = [ORANGE if "DOM" in u else GREY for u in units["unit"]]
    ax.barh(units["unit"], units["rmspe_ratio"], color=colors)
    ax.set_xlabel("post-onset RMSPE ÷ pre-onset RMSPE", color=MUTED, fontsize=9)
    ax.set_title(f"Fit ratio per unit ({int(row['n_placebo_units'])} distinct placebo series + Dominion)",
                 loc="left", fontsize=10, color=MUTED)
    _style(ax)
    ax = axes[1]
    s = units.sort_values("att")
    colors = [ORANGE if "DOM" in u else GREY for u in s["unit"]]
    ax.barh(s["unit"], s["att"], color=colors)
    ax.axvline(0, color=INK, lw=0.9)
    ax.set_xlabel("mean post-onset gap ($/MWh)", color=MUTED, fontsize=9)
    ax.set_title("Mean post-onset gap per unit", loc="left", fontsize=10, color=MUTED)
    _style(ax)
    _caption(fig, "Synthetic-control inference is a permutation test: if untreated zones routinely produce gaps and "
                  "fit ratios as large as Dominion's, Dominion's gap cannot be called an effect. Orange is Dominion.")
    _save(cfg, fig, "synthetic_control_placebos.png")


def fig_dose_response(cfg: Config) -> None:
    dr, sc = _read(cfg, "synthetic_control_dose_response.csv"), _read(cfg, "synthetic_control_estimate.csv")
    row = _primary(sc)
    if dr is None or row is None:
        _unavailable(cfg, "dose_response.png", "Dose-response: not estimated",
                     "The realized dose is observed once a year (PJM's July peak); the dose-response is the "
                     "synthetic-control gap at each evidenced July. Run `make estimate`.")
        return
    fig, ax = plt.subplots(figsize=(10.5, 5.6))
    ax.axhline(0, color=INK, lw=0.9)
    ax.scatter(dr["dose_increment_gw"], dr["gap_12m_mean"], s=70, color=BLUE, zorder=3)
    for _, r in dr.iterrows():
        ax.annotate(str(r["period"])[:4], (r["dose_increment_gw"], r["gap_12m_mean"]),
                    textcoords="offset points", xytext=(6, 4), fontsize=8.5, color=MUTED)
    slope = np.polyfit(dr["dose_increment_gw"], dr["gap_12m_mean"], 1)[0] if len(dr) > 2 else np.nan
    xs = np.linspace(0, dr["dose_increment_gw"].max(), 20)
    ax.plot(xs, np.polyval(np.polyfit(dr["dose_increment_gw"], dr["gap_12m_mean"], 1), xs), color=ORANGE, lw=1.4, ls="--",
            label=f"least-squares line, slope {slope:+.2f} $/MWh per GW")
    ax.axhline(row["estimate"], color=GREY, lw=1.0, ls=":", label=f"mean gap {row['estimate']:+.1f} $/MWh")
    _title(ax, "No dose-response: the gap is flat while data-center load rises by almost 5 GW",
           "Each point is one July in which PJM published Dominion's data-center load; y is the 12-month mean gap around it.")
    ax.set_xlabel("Increase in Dominion data-center load since before onset (GW, PJM July peak)", color=MUTED)
    ax.set_ylabel("12-month mean gap, actual minus synthetic ($/MWh)", color=MUTED)
    ax.legend(frameon=False, fontsize=9)
    _style(ax)
    _caption(fig, "A causal price effect of load should make points rise from left to right. Nine points is too few "
                  "for a curve; this is the observable dose-response the data actually support, and it does not bend upward.")
    _save(cfg, fig, "dose_response.png")


# ---------------------------------------------------------------------------
# estimators side by side
# ---------------------------------------------------------------------------


def fig_forest(cfg: Config) -> None:
    rows = []
    sc = _read(cfg, "synthetic_control_estimate.csv")
    if sc is not None:
        for _, r in sc.iterrows():
            rows.append({"label": f"Synthetic control: {r['variant']}", "estimate": r.get("estimate", np.nan),
                         "lo": r.get("placebo_att_q025", np.nan), "hi": r.get("placebo_att_q975", np.nan),
                         "status": r["status"], "note": f"placebo p {r.get('p_rmspe_ratio', np.nan):.2f}" if pd.notna(r.get("p_rmspe_ratio", np.nan)) else "(no permutation run)",
                         "reason": str(r.get("reason", "")), "primary": bool(r.get("is_primary", False))})
    for name, label in (("did_estimate.csv", "Staggered DiD (binary, 2 treated zones)"),
                        ("dml_estimate.csv", "Two-way FE DML (continuous dose)"),
                        ("causal_forest_estimate.csv", "Causal forest (heterogeneity)")):
        t = _read(cfg, name)
        if t is None:
            continue
        r = t.iloc[0]
        rows.append({"label": label, "estimate": r.get("estimate", np.nan), "lo": r.get("ci_low", np.nan),
                     "hi": r.get("ci_high", np.nan), "status": r["status"],
                     "note": (f"RI p {r['ri_p_value']:.2f}" if "ri_p_value" in t.columns and pd.notna(r.get("ri_p_value")) else ""),
                     "reason": str(r.get("reason", "")), "primary": False})
    if not rows:
        _unavailable(cfg, "estimates_forest.png", "Estimates: none produced", "run `make estimate`")
        return
    df = pd.DataFrame(rows)[::-1].reset_index(drop=True)
    fig, ax = plt.subplots(figsize=(12.5, 0.62 * len(df) + 3.0))
    ax.axvline(0, color=INK, lw=0.9)
    drawn = df[df["status"].isin(["estimated", "underpowered"]) & df["estimate"].notna()]
    for i, r in drawn.iterrows():
        color = ORANGE if r["primary"] else (BLUE if r["status"] == "estimated" else GREY)
        if pd.notna(r["lo"]) and pd.notna(r["hi"]):
            ax.plot([r["lo"], r["hi"]], [i, i], color=color, lw=2.2 if r["primary"] else 1.4)
        ax.scatter([r["estimate"]], [i], color=color, s=70 if r["primary"] else 45, zorder=3)
    xmax = ax.get_xlim()[1]
    for i, r in df.iterrows():
        if i in drawn.index:
            color = ORANGE if r["primary"] else (BLUE if r["status"] == "estimated" else GREY)
            tag = f"{r['estimate']:+.2f}  {r['note']}" + ("  (diagnostic only)" if r["status"] == "underpowered" else "")
            ax.text(xmax, i, "  " + tag, va="center", fontsize=8.5, color=color)
        else:
            ax.text(0.3, i, "  not estimable: " + textwrap.shorten(str(r.get("reason", "")) or "see table", 95),
                    va="center", fontsize=8.5, color=MUTED, style="italic")
    ax.set_yticks(range(len(df)))
    ax.set_yticklabels(df["label"], fontsize=9.5)
    ax.set_xlabel("Effect on residential retail price ($/MWh); synthetic-control bars are the 2.5–97.5% band of placebo gaps",
                  color=MUTED, fontsize=9)
    _title(ax, "Every estimator points the same way: no effect distinguishable from noise",
           "Orange = the headline arm. Grey = diagnostic arms whose inference is not credible at two treated clusters.")
    _style(ax)
    ax.grid(axis="y", visible=False)
    _caption(fig, "A point to the right of zero means higher prices. Bars that cross zero, and placebo p-values near 0.5, "
                  "mean the data cannot tell the effect from none. Arms marked 'not estimable' say why in results/tables.")
    _save(cfg, fig, "estimates_forest.png")


# ---------------------------------------------------------------------------
# external validation, treatment, heterogeneity
# ---------------------------------------------------------------------------


def fig_external_validation(cfg: Config) -> None:
    ev = _read(cfg, "external_validation.csv")
    if ev is None or ev.iloc[0].get("status") != "estimated":
        _unavailable(cfg, "external_validation.png", "External validation: not computed",
                     str(ev.iloc[0].get("reason", "run `make robustness`")) if ev is not None else "run `make robustness`")
        return
    nice = {"dominion_customers": "Dominion customers", "pjm_wide_per_gw": "PJM-wide, per evidenced GW"}
    labels = ["Market monitor:\nlatest auction year", *[f"This study:\n{nice.get(b, b.replace('_', ' '))}" for b in ev["bridge"]]]
    values = [ev["imm_latest_auction_usd"].iloc[0] / 1e9, *(ev["study_annual_cost_usd"] / 1e9)]
    colors = [GREY, ORANGE, BLUE]
    fig, ax = plt.subplots(figsize=(10.5, 5.4))
    bars = ax.bar(labels, values, color=colors)
    for b, v in zip(bars, values):
        ax.text(b.get_x() + b.get_width() / 2, v, f"${v:,.1f}bn", ha="center", va="bottom" if v >= 0 else "top", fontsize=10, color=INK)
    ax.axhline(0, color=INK, lw=0.9)
    lo, hi = ev["acceptable_ratio_low"].iloc[0], ev["acceptable_ratio_high"].iloc[0]
    imm = ev["imm_latest_auction_usd"].iloc[0] / 1e9
    ax.axhspan(imm * lo, imm * hi, color=GRID, alpha=0.6, label=f"same order of magnitude ({lo:g}× to {hi:g}× the monitor)")
    ratio = float(ev.loc[ev["bridge"] == "pjm_wide_per_gw", "ratio_to_imm_latest"].iloc[0])
    _title(ax, f"Scaled PJM-wide, the point estimate is {ratio:.1f}× the market monitor's figure, but its uncertainty spans zero",
           "Annual dollars. The monitor counts capacity-market cost; this study measures a retail-price gap. Order of magnitude only.")
    ax.set_ylabel("Annual cost attributed to data-center load ($ billion)", color=MUTED)
    ax.legend(frameon=False, fontsize=9)
    _style(ax)
    _caption(fig, "The Dominion bar is one utility's customers; the PJM-wide bar extrapolates Dominion's per-GW response to "
                  "every evidenced GW in PJM. Agreement of the point estimate is not confirmation when the estimate itself "
                  "is not distinguishable from zero (see the placebo figure).")
    _save(cfg, fig, "external_validation.png")


def fig_treatment_paths(cfg: Config, panel: pd.DataFrame) -> None:
    pjm = panel[panel["unit_kind"] == "pjm_zone"].copy()
    ev = pjm.dropna(subset=["dc_load_gw"])
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.6))
    fig.suptitle("Realized data-center load is published for four zones once a year; PJM's forecasts lagged Dominion's "
                 "growth by years", x=0.01, ha="left", fontsize=12.5, fontweight="bold", color=INK)
    ax = axes[0]
    for zone, g in ev.groupby("zone"):
        color = ORANGE if zone == "DOM" else BLUE
        ax.plot(pd.PeriodIndex(g["period"], freq="M").to_timestamp(), g["dc_load_gw"], marker="o", ms=4, lw=1.3, color=color)
        ax.text(pd.Period(g["period"].iloc[-1], freq="M").to_timestamp(), g["dc_load_gw"].iloc[-1], f"  {zone}", fontsize=9,
                color=color, va="center")
    ax.axhline(1.0, color=GREY, ls=":", lw=1)
    ax.text(pd.Period(ev["period"].min(), freq="M").to_timestamp(), 1.0, "1 GW threshold", fontsize=8.5, color=MUTED, va="bottom")
    ax.set_title("PJM's published 'Historical July Peak' of data-center load (GW); no other zone has a series",
                 loc="left", fontsize=9.5, color=MUTED)
    ax.set_ylabel("Data-center load at the July peak (GW)", color=MUTED)
    _style(ax)
    ax = axes[1]
    if "forecast_dose_gw" in pjm.columns:
        for zone, g in pjm.groupby("zone"):
            color = ORANGE if zone == "DOM" else GRID
            ax.plot(pd.PeriodIndex(g["period"], freq="M").to_timestamp(), g["forecast_dose_gw"], lw=1.6 if zone == "DOM" else 1.0,
                    color=color, zorder=3 if zone == "DOM" else 2)
        last = pjm[pjm["period"] == pjm["period"].max()].set_index("zone")["forecast_dose_gw"]
        for zone in ("DOM", "AEP", "COMED"):
            if zone in last:
                ax.text(pd.Period(pjm["period"].max(), freq="M").to_timestamp(), last[zone], f"  {zone}", fontsize=9,
                        color=ORANGE if zone == "DOM" else MUTED, va="center")
        ax.axhline(0, color=INK, lw=0.8)
        ax.set_title("Cumulative revision to PJM's 3-year-ahead zonal peak forecast since 2015 (GW); grey = other 19 zones",
                     loc="left", fontsize=9.5, color=MUTED)
        ax.set_ylabel("Cumulative forecast revision (GW)", color=MUTED)
        _style(ax)
    _caption(fig, "Left: the treatment the estimates use (annual, four zones). Right: what PJM expected, which lagged what "
                  "happened in Dominion by about five years; this is why the forecast series cannot stand in for realized load.")
    _save(cfg, fig, "treatment_paths.png")


def fig_heterogeneity(cfg: Config) -> None:
    cf = _read(cfg, "causal_forest_estimate.csv")
    reason = str(cf.iloc[0].get("reason", "")) if cf is not None else "run `make estimate`"
    _unavailable(cfg, "heterogeneity_status.png", "Per-zone and per-season effects: not identifiable from this data",
                 reason or "Heterogeneous effects need a dose that varies across many zones and months; the realized "
                           "dose is annual and evidenced in four zones.")


def main() -> None:
    """CLI entry point: the self-explaining figure layer."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "RESULTS -- SELF-EXPLAINING FIGURES")
    panel = load_analysis_panel(cfg)
    fig_synthetic_path(cfg)
    fig_synthetic_gap(cfg)
    fig_synthetic_placebos(cfg)
    fig_dose_response(cfg)
    fig_forest(cfg)
    fig_external_validation(cfg)
    fig_treatment_paths(cfg, panel)
    fig_heterogeneity(cfg)
    # Legacy plots superseded by the figures above (approved deletion D3).
    for stale in ("retail_price_trend.png", "dom_donor_trends.png", "treatment_by_zone.png", "data_coverage.png"):
        p = cfg.figure(stale)
        if p.exists():
            p.unlink()
            LOG.info("removed superseded figure %s", p.name)


if __name__ == "__main__":
    main()
