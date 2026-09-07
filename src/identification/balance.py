"""Sub-phase 4.2a -- pre-treatment covariate balance between treated and control zones.

Standardized mean differences on every confounder in `X`, comparing eventually-treated
zones against never-treated zones, measured **before anyone is treated**.

Two choices carry most of the weight here:

1.  **Balance is computed at the zone level, not the zone-month level.** Averaging a
    zone's covariates over the pre-period first, then comparing ~20 zone means, is the
    only honest option: 2,760 zone-months are not 2,760 independent observations, and
    an SMD computed on them would divide by a standard deviation inflated with
    within-zone variation, understating imbalance and implying a precision the design
    does not have. Treatment is assigned to *zones*, so zones are the unit.

2.  **The baseline window is the universally-untreated period** -- every month strictly
    before the earliest cohort's onset. This compares like with like: using each zone's
    own pre-onset window would give late cohorts a longer, later baseline and confound
    imbalance with calendar time.

Balance is **not** an identifying assumption for any estimator we run. DML conditions
on `X` rather than assuming it is balanced, and DiD needs parallel *trends*, not equal
*levels*. Imbalance therefore is not a failure -- it is a statement about how much work
the control strategy has to do, and about how far the comparison is extrapolating. The
`|SMD| < 0.1` bar is reported because it is conventional, with the noise caveat
attached: with roughly 20 zones, an SMD's own standard error is around 0.45, so
individual values are directional at best.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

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

LOG = get_logger("identification.balance")

BALANCE_BAR = 0.10


def baseline_window(sample: IdentificationSample) -> tuple[pd.DataFrame, int]:
    """Rows strictly before the earliest onset -- the period nobody is treated in."""
    cohorts = sample.cohorts
    if not cohorts:
        return sample.data.iloc[0:0], 0
    first_onset = min(cohorts)
    pre = sample.data[sample.data[sample.time_col] < first_onset]
    return pre, int(first_onset)


def zone_level_means(
    pre: pd.DataFrame, sample: IdentificationSample, variables: list[str]
) -> pd.DataFrame:
    """One row per zone: its pre-period mean of each covariate, plus treatment status."""
    agg = pre.groupby(sample.unit_col)[variables].mean()
    ever = pre.groupby(sample.unit_col)["ever_treated"].max()
    return agg.join(ever)


def standardized_mean_differences(
    zone_means: pd.DataFrame, variables: list[str]
) -> pd.DataFrame:
    """SMD per covariate, with the pooled-SD denominator and an honest standard error.

    SMD = (mean_treated - mean_control) / sqrt((var_treated + var_control) / 2)

    The reported `smd_se` is the large-sample standard error of an SMD,
    sqrt(1/n_t + 1/n_c + smd^2 / (2(n_t + n_c))). It is included because quoting an
    SMD against a 0.1 bar without it invites reading noise as imbalance.
    """
    treated = zone_means[zone_means["ever_treated"] == 1]
    control = zone_means[zone_means["ever_treated"] == 0]
    n_t, n_c = len(treated), len(control)

    # With a single treated zone the treated-group variance does not exist, so the
    # pooled denominator is undefined. Rather than report nothing, fall back to the
    # control group's own SD: the statistic then reads as "the treated zone sits this
    # many untreated-zone standard deviations from the average untreated zone", which
    # is exactly the quantity that matters for judging how far the comparison
    # extrapolates. It is NOT a conventional SMD and is labelled accordingly.
    single_treated = n_t < 2
    denominator = "control_sd_only" if single_treated else "pooled_sd"

    rows = []
    for v in variables:
        t_vals = treated[v].dropna()
        c_vals = control[v].dropna()
        if len(t_vals) < 1 or len(c_vals) < 2:
            continue
        mt, mc = t_vals.mean(), c_vals.mean()
        vt = t_vals.var(ddof=1) if len(t_vals) >= 2 else np.nan
        vc = c_vals.var(ddof=1)
        scale = np.sqrt(vc) if single_treated else np.sqrt((vt + vc) / 2)
        smd = (mt - mc) / scale if np.isfinite(scale) and scale > 0 else np.nan
        # The SMD standard error is only defined with variance in both groups.
        se = (
            np.sqrt(1 / n_t + 1 / n_c + smd**2 / (2 * (n_t + n_c)))
            if np.isfinite(smd) and not single_treated
            else np.nan
        )
        rows.append(
            {
                "variable": v,
                "mean_treated": float(mt),
                "mean_control": float(mc),
                "sd_treated": float(np.sqrt(vt)) if np.isfinite(vt) else np.nan,
                "sd_control": float(np.sqrt(vc)),
                "smd": float(smd),
                "abs_smd": float(abs(smd)),
                "smd_se": float(se),
                "smd_denominator": denominator,
                "balanced_at_0.1": bool(abs(smd) < BALANCE_BAR),
                "n_treated_zones": n_t,
                "n_control_zones": n_c,
            }
        )

    table = pd.DataFrame(rows)
    if table.empty:
        return table
    return table.sort_values("abs_smd", ascending=False).reset_index(drop=True)


def love_plot(table: pd.DataFrame, sample: IdentificationSample, destination) -> None:
    """Love plot of standardized mean differences before and after adjustment, one row per confounder."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    t = table.sort_values("abs_smd")
    fig, ax = plt.subplots(figsize=(9.5, max(4.0, 0.42 * len(t) + 2.4)))

    colors = ["#2e8b57" if b else "#c0392b" for b in t["balanced_at_0.1"]]
    y = np.arange(len(t))
    ax.hlines(y, 0, t["abs_smd"], color=colors, lw=1.6, alpha=0.75)
    ax.scatter(t["abs_smd"], y, color=colors, s=42, zorder=3)
    # The SE bars are the point: most of these differences are not resolvable.
    ax.errorbar(
        t["abs_smd"], y, xerr=t["smd_se"], fmt="none", ecolor="#999999", elinewidth=1, capsize=2.5
    )

    ax.axvline(BALANCE_BAR, color="#444444", ls="--", lw=1.2)
    ax.text(BALANCE_BAR, len(t) - 0.4, "  |SMD| = 0.1", fontsize=9, color="#444444", va="top")
    ax.set_yticks(y)
    ax.set_yticklabels(t["variable"], fontsize=9)
    ax.set_xlabel("|Standardized mean difference|  (zone-level, pre-treatment)")
    src = "PJM zone panel" if sample.source == "real" else "Phase 1 synthetic DGP"
    n_t = int(t["n_treated_zones"].iloc[0]) if len(t) else 0
    n_c = int(t["n_control_zones"].iloc[0]) if len(t) else 0
    ax.set_title(
        f"Covariate balance — {src}\n"
        f"{n_t} eventually-treated vs {n_c} never-treated zones · "
        f"bars are ±1 SE of the SMD",
        fontsize=11.5,
        loc="left",
    )
    ax.grid(axis="x", alpha=0.25, ls=":")
    ax.set_xlim(left=0)
    fig.tight_layout()
    fig.savefig(destination, dpi=160)
    plt.close(fig)


def run(cfg, sample: IdentificationSample) -> pd.DataFrame:
    """Compute SMD balance across dose groups on the configured sample and write balance{suffix}.csv and the Love plot."""
    if not sample.estimable:
        return not_estimable_row("covariate_balance", sample)

    pre, first_onset = baseline_window(sample)
    variables = [v for v in sample.numeric_controls() if v in pre.columns]
    if pre.empty or not variables:
        return not_estimable_row("covariate_balance", sample)

    zone_means = zone_level_means(pre, sample, variables)
    if zone_means["ever_treated"].nunique() < 2:
        return pd.DataFrame(
            [
                {
                    "check": "covariate_balance",
                    "source": sample.source,
                    "status": "not_estimable",
                    "reason": "no never-treated zones in the baseline window",
                }
            ]
        )

    table = standardized_mean_differences(zone_means, variables)
    if table.empty:
        return pd.DataFrame(
            [
                {
                    "check": "covariate_balance",
                    "source": sample.source,
                    "status": "not_estimable",
                    "reason": (
                        "no covariate had usable variation in the baseline window "
                        f"(treated zones: {int(zone_means['ever_treated'].sum())}, "
                        f"control zones: {int((zone_means['ever_treated'] == 0).sum())})"
                    ),
                }
            ]
        )
    table["source"] = sample.source
    table["treatment_encoding"] = BINARY
    table["baseline_window_months"] = first_onset
    table["baseline_window_note"] = (
        f"months with time_idx < {first_onset} (before any zone's onset)"
    )
    return table


def main() -> None:
    """CLI entry point: sub-phase 4.2a -- pre-treatment covariate balance between treated and control zones."""
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, f"PHASE 4.2a -- COVARIATE BALANCE  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    table = run(cfg, sample)

    suffix = artifact_suffix(sample)
    path = cfg.table(f"covariate_balance{suffix}.csv")
    write_csv(table, path)

    fig_path = cfg.figure(f"covariate_balance_love{suffix}.png")
    if "smd" in table.columns:
        love_plot(table, sample, fig_path)
        n_bad = int((~table["balanced_at_0.1"]).sum())
        LOG.info(
            "%d of %d confounders exceed |SMD| = 0.1 (largest: %s at %.2f)",
            n_bad,
            len(table),
            table.iloc[0]["variable"],
            table.iloc[0]["abs_smd"],
        )
        n_t = int(table["n_treated_zones"].iloc[0])
        if table["smd_denominator"].iloc[0] == "control_sd_only":
            LOG.warning(
                "only %d treated zone: the treated-group variance does not exist, so "
                "these are differences scaled by the CONTROL group's SD, not "
                "conventional SMDs, and no SMD standard error is defined",
                n_t,
            )
        else:
            LOG.info(
                "with %d treated / %d control zones an SMD's own SE is ~%.2f -- read "
                "these as directional, not decisive",
                n_t,
                int(table["n_control_zones"].iloc[0]),
                float(table["smd_se"].median()),
            )
    else:
        from src.identification.pretrends import plot_unavailable

        plot_unavailable(sample, fig_path, "Covariate balance")
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)

    LOG.info("wrote %s", path)
    LOG.info("wrote %s", fig_path)


if __name__ == "__main__":
    main()
