"""Sub-phase 4.4a -- Goodman-Bacon decomposition of the naive TWFE estimand.

Goodman-Bacon (2021) showed that with staggered adoption, the two-way fixed-effects
DiD coefficient is a *weighted average of every possible 2x2 DiD* in the panel. Three
kinds of comparison appear:

1.  **treated vs never-treated** -- clean.
2.  **earlier-treated vs later-treated** (later group still untreated) -- clean; the
    later group is a not-yet-treated control.
3.  **later-treated vs earlier-treated** (earlier group *already treated*) -- **forbidden.**
    The "control" group's outcome already contains a treatment effect. If effects grow
    over time, this comparison subtracts that growth and can flip the sign of the whole
    estimate even when every unit's true effect is positive.

The weight sitting on comparison (3) is the diagnostic. **A large bad-comparison weight
is not a flaw in our design -- it is the justification for the design.** It is precisely
why sub-phase 4.1 reports Sun-Abraham and Callaway-Sant'Anna, which use only clean
controls, and why naive TWFE appears in this project solely as a foil. This module
quantifies how wrong TWFE would have been had we used it.

No maintained Python package implements the decomposition (the R `bacondecomp` package
has no equivalent here), so it is implemented directly from the paper's variance-weight
formulas and unit-tested against the identity that the weighted average of the 2x2
estimates reproduces the TWFE coefficient. That identity is the correctness proof, and
it is asserted in `tests/test_bacon_identity.py`.
"""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
import pyfixest as pf

from src.identification.sample import (
    artifact_suffix,
    BINARY,
    IdentificationSample,
    not_estimable_row,
    sample_from_args,
    source_argument,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger
from src.utils.io import write_csv

LOG = get_logger("identification.bacon")

TREATED_VS_NEVER = "treated vs never-treated"
EARLY_VS_LATE = "earlier vs later-treated (control not yet treated)"
LATE_VS_EARLY = "later vs earlier-treated (control ALREADY treated)"
FORBIDDEN = LATE_VS_EARLY


def _balanced_wide(sample: IdentificationSample) -> tuple[pd.DataFrame, pd.Series]:
    """Balanced unit x time outcome matrix; Bacon's weights assume a balanced panel."""
    data = sample.data.dropna(subset=[sample.outcome])
    wide = data.pivot_table(
        index=sample.unit_col, columns=sample.time_col, values=sample.outcome, aggfunc="mean"
    )
    wide = wide.dropna(axis=0, how="any")
    cohort = data.groupby(sample.unit_col)[sample.cohort_col].first().reindex(wide.index)
    return wide, cohort


def _twoby2(
    wide: pd.DataFrame,
    treat_units: pd.Index,
    control_units: pd.Index,
    pre: list[int],
    post: list[int],
) -> float:
    """The classic 2x2 difference-in-differences on the given cells."""
    t_post = wide.loc[treat_units, post].mean(axis=1).mean()
    t_pre = wide.loc[treat_units, pre].mean(axis=1).mean()
    c_post = wide.loc[control_units, post].mean(axis=1).mean()
    c_pre = wide.loc[control_units, pre].mean(axis=1).mean()
    return float((t_post - t_pre) - (c_post - c_pre))


def decompose(sample: IdentificationSample) -> pd.DataFrame:
    """Every 2x2 comparison the TWFE estimand averages over, with its Bacon weight.

    Weights are Goodman-Bacon (2021) Theorem 1 verbatim. Writing `n_k` for the share of
    units in timing group k and `Dbar_k` for the share of periods group k spends
    treated, with `n_kl = n_k / (n_k + n_l)`:

        timed k vs never-treated U:
            s_kU  =  (n_k + n_U)^2 * n_kU (1 - n_kU) * Dbar_k (1 - Dbar_k)

        timed k (earlier) treated, timed l (later) as not-yet-treated control:
            s_kl^k = [(n_k + n_l)(1 - Dbar_l)]^2 * n_kl (1 - n_kl)
                     * [(Dbar_k - Dbar_l)/(1 - Dbar_l)] * [(1 - Dbar_k)/(1 - Dbar_l)]

        timed l (later) treated, timed k (earlier) as ALREADY-treated control:
            s_kl^l = [(n_k + n_l) Dbar_k]^2 * n_kl (1 - n_kl)
                     * [Dbar_l / Dbar_k] * [(Dbar_k - Dbar_l) / Dbar_k]

    The weights sum to one over all comparisons, and the weighted average of the 2x2
    estimates reproduces the TWFE coefficient exactly on a balanced panel. That identity
    is the correctness proof and `tests/test_bacon_identity.py` asserts it.
    """
    wide, cohort = _balanced_wide(sample)
    periods = list(wide.columns)
    T = len(periods)
    if T < 2:
        return pd.DataFrame()

    never = cohort.index[cohort == 0]
    timed = sorted(int(c) for c in cohort.unique() if c > 0)
    n_total = len(wide)
    if n_total == 0:
        return pd.DataFrame()

    def unit_share(units: pd.Index) -> float:
        return len(units) / n_total

    def treated_share(g: int) -> float:
        """Dbar_g: fraction of the window group g spends treated."""
        return sum(1 for p in periods if p >= g) / T

    rows: list[dict[str, object]] = []

    # --- (1) each timed cohort against the never-treated ---------------------
    n_u = unit_share(never)
    for g in timed:
        treat = cohort.index[cohort == g]
        pre = [p for p in periods if p < g]
        post = [p for p in periods if p >= g]
        if not (len(never) and pre and post):
            continue
        n_k = unit_share(treat)
        d_k = treated_share(g)
        n_ku = n_k / (n_k + n_u)
        weight = (n_k + n_u) ** 2 * n_ku * (1 - n_ku) * d_k * (1 - d_k)
        rows.append(
            {
                "comparison": TREATED_VS_NEVER,
                "treated_group": g,
                "control_group": 0,
                "estimate": _twoby2(wide, treat, never, pre, post),
                "raw_weight": float(weight),
                "n_treated_units": len(treat),
                "n_control_units": len(never),
                "forbidden": False,
            }
        )

    # --- (2) and (3) each pair of timed cohorts, in BOTH roles ---------------
    for g_early, g_late in itertools.combinations(timed, 2):
        early = cohort.index[cohort == g_early]
        late = cohort.index[cohort == g_late]
        if not (len(early) and len(late)):
            continue
        pre_e = [p for p in periods if p < g_early]
        mid = [p for p in periods if g_early <= p < g_late]
        post_l = [p for p in periods if p >= g_late]
        if not (pre_e and mid and post_l):
            continue

        n_k, n_l = unit_share(early), unit_share(late)
        d_k, d_l = treated_share(g_early), treated_share(g_late)
        n_kl = n_k / (n_k + n_l)

        # (2) early treated, late still untreated -- a CLEAN not-yet-treated control.
        w_clean = (
            ((n_k + n_l) * (1 - d_l)) ** 2
            * n_kl
            * (1 - n_kl)
            * ((d_k - d_l) / (1 - d_l))
            * ((1 - d_k) / (1 - d_l))
        )
        rows.append(
            {
                "comparison": EARLY_VS_LATE,
                "treated_group": g_early,
                "control_group": g_late,
                "estimate": _twoby2(wide, early, late, pre_e, mid),
                "raw_weight": float(w_clean),
                "n_treated_units": len(early),
                "n_control_units": len(late),
                "forbidden": False,
            }
        )

        # (3) late treated, early used as control while ALREADY TREATED -- forbidden.
        w_bad = (
            ((n_k + n_l) * d_k) ** 2
            * n_kl
            * (1 - n_kl)
            * (d_l / d_k)
            * ((d_k - d_l) / d_k)
        )
        rows.append(
            {
                "comparison": LATE_VS_EARLY,
                "treated_group": g_late,
                "control_group": g_early,
                "estimate": _twoby2(wide, late, early, mid, post_l),
                "raw_weight": float(w_bad),
                "n_treated_units": len(late),
                "n_control_units": len(early),
                "forbidden": True,
            }
        )

    table = pd.DataFrame(rows)
    if table.empty:
        return table
    total = table["raw_weight"].sum()
    table["weight"] = table["raw_weight"] / total if total > 0 else np.nan
    table["contribution"] = table["weight"] * table["estimate"]
    return table.sort_values("weight", ascending=False).reset_index(drop=True)


def twfe_coefficient(sample: IdentificationSample) -> float:
    """The naive TWFE DiD the decomposition is decomposing."""
    data = sample.data.dropna(subset=[sample.outcome])
    fml = f"{sample.outcome} ~ treated_post | {sample.unit_col} + {sample.time_col}"
    fit = pf.feols(fml, data=data, vcov={"CRV1": sample.unit_col})
    return float(fit.tidy().loc["treated_post", "Estimate"])


def summarise(table: pd.DataFrame, twfe: float) -> pd.DataFrame:
    """Collapse the Goodman-Bacon 2x2 comparisons into weight shares by comparison type (clean vs forbidden)."""
    grouped = (
        table.groupby("comparison")
        .agg(
            weight=("weight", "sum"),
            n_comparisons=("weight", "size"),
            weighted_estimate=("contribution", "sum"),
        )
        .reset_index()
    )
    grouped["avg_estimate"] = grouped["weighted_estimate"] / grouped["weight"].replace(0, np.nan)
    grouped["forbidden"] = grouped["comparison"] == FORBIDDEN
    grouped["twfe_coefficient"] = twfe
    grouped["implied_twfe"] = table["contribution"].sum()
    return grouped.sort_values("weight", ascending=False).reset_index(drop=True)


def verdict(summary: pd.DataFrame) -> str:
    """Translate the forbidden-comparison weight share into the GREEN/AMBER/RED badge and its evidence sentence."""
    bad = float(summary.loc[summary["forbidden"], "weight"].sum())
    if bad <= 0:
        return (
            "GREEN for TWFE -- no already-treated-as-control comparisons arise "
            "(no variation in timing, or a single cohort)"
        )
    if bad < 0.10:
        return (
            f"{bad:.1%} of the naive TWFE estimand rests on forbidden comparisons. "
            "Small, but the heterogeneity-robust estimators remain the headline."
        )
    return (
        f"{bad:.1%} of the naive TWFE estimand rests on already-treated-as-control "
        "comparisons. This is why the design uses Sun-Abraham / Callaway-Sant'Anna: "
        "TWFE is not a credible estimator on this panel."
    )


def plot_bacon(
    table: pd.DataFrame, summary: pd.DataFrame, sample: IdentificationSample, destination
) -> None:
    """Scatter of 2x2 estimates against their TWFE weights, forbidden comparisons highlighted."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colors = {TREATED_VS_NEVER: "#1f4e79", EARLY_VS_LATE: "#2e8b57", LATE_VS_EARLY: "#c0392b"}
    fig, axes = plt.subplots(1, 2, figsize=(14.5, 5.6), width_ratios=[1.35, 1])

    # (a) the classic Bacon scatter: each 2x2's estimate against its weight
    ax = axes[0]
    for name, sub in table.groupby("comparison"):
        ax.scatter(
            sub["weight"], sub["estimate"], s=68, alpha=0.82, color=colors.get(name, "#888"),
            label=name, edgecolors="white", linewidth=0.6,
        )
    twfe = summary["twfe_coefficient"].iloc[0]
    ax.axhline(twfe, color="black", ls="--", lw=1.3, label=f"TWFE estimand = {twfe:.2f}")
    ax.set_xlabel("Goodman–Bacon weight")
    ax.set_ylabel("2×2 DiD estimate  ($/MWh)")
    ax.set_title("Every 2×2 comparison TWFE averages over", fontsize=11, loc="left")
    ax.legend(fontsize=7.6, loc="best")
    ax.grid(alpha=0.22, ls=":")

    # (b) weight by comparison type -- the number that justifies the estimator choice
    ax = axes[1]
    s = summary.sort_values("weight")
    bars = ax.barh(
        s["comparison"].str.replace(" (", "\n(", regex=False),
        s["weight"],
        color=[colors.get(c, "#888") for c in s["comparison"]],
        alpha=0.88,
    )
    for bar, w in zip(bars, s["weight"]):
        ax.text(w + 0.012, bar.get_y() + bar.get_height() / 2, f"{w:.1%}", va="center", fontsize=9.5)
    bad = float(summary.loc[summary["forbidden"], "weight"].sum())
    ax.set_xlabel("Share of the naive TWFE estimand")
    ax.set_xlim(0, min(1.0, max(s["weight"]) * 1.28))
    ax.set_title(
        f"{bad:.1%} of TWFE rests on FORBIDDEN comparisons\n"
        f"→ the reason the headline uses Sun–Abraham / Callaway–Sant'Anna",
        fontsize=11,
        loc="left",
    )
    ax.grid(axis="x", alpha=0.22, ls=":")

    src = "PJM zone × month panel" if sample.source == "real" else "Phase 1 synthetic DGP"
    fig.suptitle(
        f"Goodman–Bacon decomposition — {src}   ·   treatment = {BINARY}",
        fontsize=12.5, x=0.01, ha="left",
    )
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(destination, dpi=160)
    plt.close(fig)


def run(cfg, sample: IdentificationSample) -> dict[str, pd.DataFrame]:
    """Run the Goodman-Bacon decomposition on the configured sample and write bacon_summary{suffix}.csv and the figure."""
    if not sample.estimable:
        return {
            "detail": not_estimable_row("bacon_decomposition", sample),
            "summary": not_estimable_row("bacon_summary", sample),
        }
    table = decompose(sample)
    if table.empty:
        return {
            "detail": not_estimable_row("bacon_decomposition", sample),
            "summary": not_estimable_row("bacon_summary", sample),
        }
    twfe = twfe_coefficient(sample)
    summary = summarise(table, twfe)
    for frame in (table, summary):
        frame["source"] = sample.source
        frame["treatment_encoding"] = BINARY
    summary["verdict"] = verdict(summary)
    return {"detail": table, "summary": summary}


def main() -> None:
    """CLI entry point: sub-phase 4.4a -- Goodman-Bacon decomposition of the naive TWFE estimand."""
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, f"PHASE 4.4a -- GOODMAN-BACON DECOMPOSITION  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    out = run(cfg, sample)

    suffix = artifact_suffix(sample)
    detail_path = cfg.table(f"bacon_decomposition{suffix}.csv")
    summary_path = cfg.table(f"bacon_summary{suffix}.csv")
    fig_path = cfg.figure(f"bacon_decomposition{suffix}.png")
    write_csv(out["detail"], detail_path)
    write_csv(out["summary"], summary_path)

    if "weight" in out["summary"].columns:
        LOG.info(
            "\n%s",
            out["summary"][
                ["comparison", "n_comparisons", "weight", "avg_estimate", "forbidden"]
            ].to_string(index=False),
        )
        LOG.info(
            "TWFE coefficient = %.4f; weighted sum of 2x2s = %.4f",
            out["summary"]["twfe_coefficient"].iloc[0],
            out["summary"]["implied_twfe"].iloc[0],
        )
        LOG.info("VERDICT: %s", out["summary"]["verdict"].iloc[0])
        plot_bacon(out["detail"], out["summary"], sample, fig_path)
    else:
        from src.identification.pretrends import plot_unavailable

        plot_unavailable(sample, fig_path, "Goodman–Bacon decomposition")
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)

    for p in (detail_path, summary_path, fig_path):
        LOG.info("wrote %s", p)


if __name__ == "__main__":
    main()
