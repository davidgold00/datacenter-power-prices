"""Sub-phase 4.5 -- inference when there are barely any treated clusters.

This matters more here than in most studies, and it is the point an interviewer probes.

**Why cluster at all.** Electricity prices are strongly serially correlated. Bertrand,
Duflo & Mullainathan (2004) showed that DiD standard errors ignoring serial correlation
reject a true null far more often than their nominal rate. Clustering by `zone` is
therefore mandatory, not optional.

**Why clustering is not enough.** Cluster-robust variance estimation is justified
asymptotically in the number of clusters, and in practice by the number of *treated*
clusters. PJM has 20 zones and, on the realized encoding, one of them is treated. In
that regime (MacKinnon & Webb 2017, 2018):

* the cluster-robust `t` over-rejects badly -- on true-null panels with one treated
  cluster it rejects a nominal 5% test more than half the time;
* the restricted wild cluster bootstrap-t does not over-reject, but it has essentially
  no power: at a moderate effect it never rejects with one treated cluster and rarely
  with two. It is *not* bounded below by 2^-G: with 20 clusters there are 2^20 distinct
  Rademacher draws, and a very large effect can still produce a tiny bootstrap p. An
  earlier version of this module stated such a floor; the audit (AUDIT.md S2-1) showed
  it to be false and replaced it with the measured behaviour below;
* randomization inference over *which zone is treated* has a genuine, exact floor: with
  one treated zone among 20 there are exactly 20 assignments, so the smallest attainable
  p is 1/20 = 0.05, and the p-value is quantized to multiples of it.

**What is reported.** Three inferences side by side, with the numbers that govern them
(total clusters, treated clusters, distinct randomization assignments) printed first:

1.  **Analytical CRV1** with a `t(G-1)` reference distribution -- shown for comparison,
    never relied on.
2.  **Wild cluster bootstrap-t**, Rademacher weights, null imposed (WCR-11).
3.  **Randomization inference**: permute treatment *onset* across zones, preserving the
    within-zone time structure. Enumerated **exactly** when the number of distinct
    assignments is small (the real case); sampled otherwise.

Divergence between the three is itself the finding and is reported explicitly.

`validate()` regenerates `results/tables/inference_validation.csv`: rejection rates of all
three methods on panels whose truth is known, for one, two and four treated clusters,
under the null and under a moderate effect. That table, not this docstring, is the
evidence for the statements above.
"""

from __future__ import annotations

import itertools
import math
import warnings

import numpy as np
import pandas as pd
import pyfixest as pf
from scipy import stats

from src.identification.sample import (
    BINARY,
    IdentificationSample,
    artifact_suffix,
    make_parallel_trends_panel,
    not_estimable_row,
    sample_from_args,
    source_argument,
)
from src.utils.config import base_parser, load_config
from src.utils.io import write_csv
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.inference")

N_BOOT = 9999
N_PERMUTATIONS = 2000
# Enumerate the randomization distribution exactly up to this many assignments.
EXACT_RI_MAX_ASSIGNMENTS = 1000


def _fit(sample: IdentificationSample, treatment: str) -> tuple[object, pd.DataFrame]:
    data = sample.data.dropna(subset=[sample.outcome, treatment]).copy()
    fml = f"{sample.outcome} ~ {treatment} | {sample.unit_col} + {sample.time_col}"
    fit = pf.feols(fml, data=data, vcov={"CRV1": sample.unit_col})
    return fit, data


def analytical(fit, sample: IdentificationSample, treatment: str, n_clusters: int) -> dict:
    """Cluster-robust SE with a t(G-1) reference distribution.

    pyfixest already uses the small-sample t; the p-value is recomputed here explicitly
    so the artifact records *which* reference distribution produced it. Reading a
    cluster-robust t against a Normal is a common and consequential error when G is
    small -- and with one treated cluster even the t reference is badly anti-conservative.
    """
    row = fit.tidy().loc[treatment]
    beta, se = float(row["Estimate"]), float(row["Std. Error"])
    dof = max(n_clusters - 1, 1)
    t_stat = beta / se if se > 0 else np.nan
    p = float(2 * stats.t.sf(abs(t_stat), df=dof)) if np.isfinite(t_stat) else np.nan
    crit = float(stats.t.ppf(0.975, df=dof))
    return {
        "method": "analytical CRV1 (t reference)",
        "estimate": beta,
        "std_error": se,
        "t_stat": t_stat,
        "dof": dof,
        "p_value": p,
        "ci_low": beta - crit * se,
        "ci_high": beta + crit * se,
    }


def wild_cluster_bootstrap(
    data: pd.DataFrame,
    sample: IdentificationSample,
    treatment: str,
    *,
    seed: int,
    n_boot: int = N_BOOT,
) -> dict:
    """Wild cluster bootstrap-t, Rademacher weights, null imposed (WCR-11).

    Uses the `wildboottest` package against an equivalent OLS design with zone and time
    dummies (the package needs an explicit `statsmodels` design matrix rather than
    absorbed fixed effects). Imposing the null is what keeps the size honest at small G;
    the price, measured in `validate()`, is very low power when few clusters are treated.
    """
    import statsmodels.api as sm
    from wildboottest.wildboottest import wildboottest

    y = data[sample.outcome].to_numpy(dtype=float)
    design = pd.concat(
        [
            data[[treatment]].astype(float),
            pd.get_dummies(data[sample.unit_col], prefix="u", drop_first=True).astype(float),
            pd.get_dummies(data[sample.time_col], prefix="t", drop_first=True).astype(float),
        ],
        axis=1,
    )
    design = sm.add_constant(design, has_constant="add")
    model = sm.OLS(y, design)
    # `wildboottest` JIT-compiles its inner loop with numba, which cannot type an
    # object-dtype array. Zone codes must therefore be integers, not the string zone
    # names -- passing the names raises an opaque TypingError from inside numba.
    codes = pd.factorize(data[sample.unit_col])[0].astype(np.int64)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = wildboottest(
            model,
            B=n_boot,
            cluster=codes,
            param=treatment,
            weights_type="rademacher",
            impose_null=True,
            bootstrap_type="11",
            seed=seed,
            show=False,
        )
    row = res.iloc[0]
    p = float(row["p-value"])
    # A bootstrap p-value of exactly 0 means "no draw exceeded the observed statistic",
    # i.e. below 1/(B+1) -- not zero. Reporting it as 0 would claim more precision than
    # B draws can deliver.
    floor = 1.0 / (n_boot + 1)
    return {
        "method": f"wild cluster bootstrap-t (Rademacher, null imposed, B={n_boot})",
        "t_stat": float(row["statistic"]),
        "p_value": max(p, floor),
        "p_at_bootstrap_floor": bool(p < floor),
    }


def _assignment_count(n_units: int, n_treated: int, n_distinct_onsets: int) -> int:
    """How many distinct ways the observed onsets can be handed to the units.

    Choosing which units are treated gives C(n, G); if the treated units carry
    different onset months, the onsets can also be permuted among them.
    """
    if n_treated <= 0:
        return 0
    base = math.comb(n_units, n_treated)
    return base * (math.factorial(n_treated) if n_distinct_onsets > 1 else 1)


def randomization_inference(
    data: pd.DataFrame,
    sample: IdentificationSample,
    *,
    seed: int,
    n_permutations: int = N_PERMUTATIONS,
    treatment_col: str = "treated_post",
) -> dict:
    """Permute treatment ONSET across zones; compare the observed t to its null distribution.

    The permutation reassigns the treated zones' *onset months* among the zones, keeping
    the staggered structure and each zone's own time path intact. That is the sharp null
    "which zone got treated, and when, was arbitrary" -- the relevant one for a staggered
    design. Permuting the treatment indicator cell-by-cell would destroy the absorbing
    structure and test a null nobody believes.

    When the number of distinct assignments is small the distribution is **enumerated
    exactly**, so the p-value is exact and its floor (1 / assignments) is reported. This
    makes no appeal to asymptotics in the number of clusters, which is why it is here.
    """
    rng = np.random.default_rng(seed)
    unit, time, cohort = sample.unit_col, sample.time_col, sample.cohort_col

    cohort_by_unit = data.groupby(unit)[cohort].first()
    units = cohort_by_unit.index.to_numpy()
    observed_cohorts = cohort_by_unit.to_numpy()
    treated_onsets = [int(c) for c in observed_cohorts if c > 0]
    n_treated = len(treated_onsets)
    n_units = len(units)
    n_assign = _assignment_count(n_units, n_treated, len(set(treated_onsets)))

    def _t_stat(frame: pd.DataFrame) -> float:
        fml = f"{sample.outcome} ~ {treatment_col} | {unit} + {time}"
        try:
            fit = pf.feols(fml, data=frame, vcov={"CRV1": unit})
            row = fit.tidy().loc[treatment_col]
            return float(row["Estimate"]) / float(row["Std. Error"])
        except Exception:
            return np.nan

    def _with_assignment(assigned: dict) -> pd.DataFrame:
        w = data.copy()
        mapped = w[unit].map(assigned).fillna(0).astype(int)
        w[treatment_col] = ((mapped > 0) & (w[time] >= mapped)).astype(int)
        return w

    observed = _t_stat(_with_assignment(dict(zip(units, observed_cohorts))))
    if n_treated == 0 or not np.isfinite(observed):
        return {"method": "randomization inference (onset permuted)", "p_value": np.nan}

    exact = n_assign <= EXACT_RI_MAX_ASSIGNMENTS
    draws: list[float] = []
    if exact:
        for chosen in itertools.combinations(range(n_units), n_treated):
            onset_orders = (
                itertools.permutations(treated_onsets)
                if len(set(treated_onsets)) > 1
                else [tuple(treated_onsets)]
            )
            for order in onset_orders:
                assigned = {units[i]: o for i, o in zip(chosen, order)}
                draws.append(_t_stat(_with_assignment(assigned)))
    else:
        for _ in range(n_permutations):
            permuted = dict(zip(units, rng.permutation(observed_cohorts)))
            w = _with_assignment(permuted)
            if w[treatment_col].nunique() < 2:
                continue
            draws.append(_t_stat(w))

    arr = np.array([d for d in draws if np.isfinite(d)])
    if arr.size == 0:
        return {"method": "randomization inference (onset permuted)", "p_value": np.nan}
    if exact:
        # The observed assignment is one of the enumerated ones, so it is already counted.
        p = float(np.sum(np.abs(arr) >= abs(observed) - 1e-12) / arr.size)
        method = f"randomization inference (onset permuted, exact over {arr.size} assignments)"
    else:
        # +1 in numerator and denominator: the observed assignment is itself one of the
        # equally likely draws under the null, so excluding it biases p downward.
        p = float((1 + np.sum(np.abs(arr) >= abs(observed))) / (1 + arr.size))
        method = f"randomization inference (onset permuted, {arr.size} sampled draws)"
    return {
        "method": method,
        "t_stat": float(observed),
        "p_value": p,
        "n_permutations": int(arr.size),
        "ri_exact": bool(exact),
        "ri_floor": 1.0 / n_assign if n_assign else np.nan,
    }


def cluster_census(sample: IdentificationSample) -> dict:
    """The numbers that actually govern inference, stated up front."""
    n_treated = sample.n_treated_clusters
    n_total = int(sample.data[sample.unit_col].nunique())
    n_assign = _assignment_count(n_total, n_treated, len(sample.cohorts))
    ri_floor = 1.0 / n_assign if n_assign else np.nan
    if n_treated == 0:
        limitation = "no treated clusters"
    elif n_treated < 5:
        limitation = (
            f"Inference rests on {n_treated} treated cluster(s) out of {n_total}. In this "
            "regime the cluster-robust t over-rejects (on true-null panels with one treated "
            "cluster it rejects a 5% test more than half the time) and the restricted wild "
            "cluster bootstrap has very little power (measured in inference_validation.csv). "
            f"Randomization inference over which zone is treated is exact here: there are "
            f"{n_assign} distinct assignments, so its p-value is quantized to multiples of "
            f"{ri_floor:.3g} and can never fall below {ri_floor:.3g}. Read the randomization "
            "p-value as the honest one; the analytical p-value is shown for comparison only."
        )
    else:
        limitation = (
            f"Inference rests on {n_treated} treated clusters out of {n_total}. Cluster-robust "
            "asymptotics remain optimistic at this count; the wild cluster bootstrap and "
            f"randomization inference ({n_assign} distinct assignments, floor {ri_floor:.3g}) "
            "are the reported basis."
        )
    return {
        "n_clusters_total": n_total,
        "n_treated_clusters": n_treated,
        "n_never_treated_clusters": n_total - n_treated,
        "n_cohorts": len(sample.cohorts),
        "n_distinct_assignments": n_assign,
        "min_attainable_ri_p": ri_floor,
        "limitation": limitation,
    }


def divergence_note(rows: list[dict]) -> str:
    """One sentence saying whether the three inference methods (CRV1 t, wild cluster bootstrap, randomization) agree and, if not, which one to believe."""
    ps = {r["method"]: r.get("p_value") for r in rows if np.isfinite(r.get("p_value", np.nan))}
    if len(ps) < 2:
        return "insufficient methods to compare"
    lo, hi = min(ps.values()), max(ps.values())
    crosses = lo <= 0.05 < hi
    spread = f"p ranges {lo:.4f} to {hi:.4f} across methods"
    if crosses:
        return (
            f"DIVERGENT -- {spread}, straddling 0.05. The methods disagree about "
            "significance; with few treated clusters the randomization p-value is the one "
            "to believe, the cluster-robust one is known to over-reject."
        )
    if hi > 0 and hi / max(lo, 1e-12) > 5:
        return f"NOTABLE SPREAD -- {spread}; same qualitative conclusion, different confidence."
    return f"CONSISTENT -- {spread}; the methods agree."


def run(cfg, sample: IdentificationSample) -> pd.DataFrame:
    """Run all three inference methods on the configured sample's TWFE estimate and write inference_comparison{suffix}.csv plus the strategy note."""
    if not sample.estimable:
        return not_estimable_row("inference_strategy", sample, **cluster_census(sample))

    census = cluster_census(sample)
    seed = int(cfg.get("seed", 0))
    # Inference is demonstrated on the binarized treatment, matching the event-study
    # and Bacon diagnostics; Phase 5 applies the same three methods to its own estimand.
    data = sample.data.dropna(subset=[sample.outcome]).copy()
    data["treated_post"] = (
        (data[sample.cohort_col] > 0) & (data[sample.time_col] >= data[sample.cohort_col])
    ).astype(int)
    treatment = "treated_post"

    rows: list[dict] = []
    try:
        fit = pf.feols(
            f"{sample.outcome} ~ {treatment} | {sample.unit_col} + {sample.time_col}",
            data=data,
            vcov={"CRV1": sample.unit_col},
        )
        rows.append(analytical(fit, sample, treatment, census["n_clusters_total"]))
    except Exception as exc:
        LOG.warning("analytical inference failed: %s: %s", type(exc).__name__, exc)

    for name, fn in [
        ("wild cluster bootstrap", lambda: wild_cluster_bootstrap(data, sample, treatment, seed=seed)),
        ("randomization inference", lambda: randomization_inference(data, sample, seed=seed)),
    ]:
        try:
            rows.append(fn())
        except Exception as exc:
            LOG.warning("%s failed: %s: %s", name, type(exc).__name__, exc)
            rows.append({"method": name, "p_value": np.nan, "error": f"{type(exc).__name__}: {exc}"})

    table = pd.DataFrame(rows)
    for k, v in census.items():
        table[k] = v
    table["source"] = sample.source
    table["treatment_encoding"] = BINARY
    table["divergence"] = divergence_note(rows)
    return table


# ---------------------------------------------------------------------------
# validation: does each method have the size and power we claim?
# ---------------------------------------------------------------------------


def validate(
    cfg,
    *,
    treated_counts=(1, 2, 4),
    effects=(0.0, 3.0),
    seeds=(7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47),
    n_units: int = 20,
    n_periods: int = 60,
    n_boot: int = 999,
    ri_permutations: int = 300,
) -> pd.DataFrame:
    """Rejection rates of CRV1, the wild cluster bootstrap and randomization inference.

    Panels have unit and time effects, AR(1) errors, `n_units` clusters and the given
    number of treated clusters with a common onset. `effect = 0` measures size (a valid
    5% test rejects about 5% of the time); `effect = 3` (1.5 noise SDs) measures power.
    The table this writes is the evidence behind every few-treated-clusters sentence in
    the reports. The panel generator is the same one the pre-trends validation uses.
    """
    rows = []
    for n_treated in treated_counts:
        for effect in effects:
            outcomes: dict[str, list[float]] = {"crv1": [], "wcb": [], "ri": []}
            for seed in seeds:
                sample = make_parallel_trends_panel(
                    n_units=n_units, n_periods=n_periods, n_treated=n_treated,
                    effect=effect, trend_strength=0.0, first_treat_range=(30, 30), seed=seed,
                )
                data = sample.data.copy()
                data["treated_post"] = (
                    (data["cohort_idx"] > 0) & (data["time_idx"] >= data["cohort_idx"])
                ).astype(int)
                fit = pf.feols(
                    "retail_price_usd_mwh ~ treated_post | zone + time_idx",
                    data=data, vcov={"CRV1": "zone"},
                )
                outcomes["crv1"].append(analytical(fit, sample, "treated_post", n_units)["p_value"])
                outcomes["wcb"].append(
                    wild_cluster_bootstrap(data, sample, "treated_post", seed=seed, n_boot=n_boot)["p_value"]
                )
                outcomes["ri"].append(
                    randomization_inference(
                        data, sample, seed=seed, n_permutations=ri_permutations
                    )["p_value"]
                )
            for method, ps in outcomes.items():
                arr = np.array(ps, dtype=float)
                rows.append(
                    {
                        "n_treated_clusters": n_treated,
                        "n_clusters_total": n_units,
                        "true_effect": effect,
                        "method": {"crv1": "analytical CRV1 (t reference)",
                                   "wcb": "wild cluster bootstrap-t (WCR-11)",
                                   "ri": "randomization inference (onset permuted)"}[method],
                        "n_runs": int(np.isfinite(arr).sum()),
                        "reject_rate_5pct": float(np.nanmean(arr < 0.05)),
                        "median_p": float(np.nanmedian(arr)),
                        "min_p": float(np.nanmin(arr)),
                        "interpretation": (
                            "size: false-positive rate (target ~0.05)" if effect == 0
                            else "power: detection rate of a 1.5-SD effect"
                        ),
                    }
                )
    return pd.DataFrame(rows)


def to_markdown(table: pd.DataFrame, sample: IdentificationSample) -> str:
    """The `inference_strategy.md` the brief asks for: the decision, plainly stated."""
    if "method" not in table.columns:
        reason = table["reason"].iloc[0] if "reason" in table.columns else "unknown"
        return (
            "# Inference strategy\n\n"
            "**Status: not estimable.**\n\n"
            f"{reason}\n\n"
            "The clustering decision below still stands and is what Phase 5 will apply "
            "once a treatment series exists.\n\n"
            "## The decision\n\n"
            "- Cluster by `zone`. Electricity prices are serially correlated; ignoring "
            "that inflates rejection rates severalfold (Bertrand-Duflo-Mullainathan 2004).\n"
            "- Do **not** rely on cluster-robust standard errors alone. With ~20 PJM "
            "zones -- fewer still treated -- the cluster-robust t over-rejects.\n"
            "- Report wild cluster bootstrap-t (Rademacher, null imposed) and "
            "randomization inference alongside, and flag any divergence.\n"
        )

    census = table.iloc[0]
    lines = [
        "# Inference strategy",
        "",
        f"_Source: {sample.source} · treatment encoding: {BINARY} · treatment column: "
        f"`{sample.treatment}`_",
        "",
        "## The clustering decision",
        "",
        "Standard errors cluster by **`zone`**. Electricity prices are strongly serially "
        "correlated, and Bertrand, Duflo & Mullainathan (2004) showed that difference-in-"
        "differences standard errors which ignore serial correlation reject a true null "
        "far above their nominal rate. The zone is also the unit at which treatment is "
        "assigned, so it is the correct cluster on both counts.",
        "",
        "## The limitation, stated up front",
        "",
        f"- Total clusters: **{census['n_clusters_total']}**",
        f"- **Treated** clusters: **{census['n_treated_clusters']}** — this is the number "
        "that governs inference, not the total",
        f"- Distinct adoption cohorts: {census['n_cohorts']}",
        f"- Distinct randomization assignments: **{census['n_distinct_assignments']}** "
        f"(exact randomization p-values are multiples of "
        f"{census['min_attainable_ri_p']:.3g}; that is the floor)",
        "",
        f"> {census['limitation']}",
        "",
        "## Three inferences, side by side",
        "",
        "| method | estimate | t | p |",
        "|---|---|---|---|",
    ]
    for _, r in table.iterrows():
        est = f"{r['estimate']:.4f}" if pd.notna(r.get("estimate")) else "—"
        t = f"{r['t_stat']:.3f}" if pd.notna(r.get("t_stat")) else "—"
        p = f"{r['p_value']:.4f}" if pd.notna(r.get("p_value")) else "—"
        lines.append(f"| {r['method']} | {est} | {t} | {p} |")

    lines += [
        "",
        f"**Agreement:** {census['divergence']}",
        "",
        "## How these methods behave with few treated clusters",
        "",
        "Measured, not asserted: `results/tables/inference_validation.csv` reports the "
        "rejection rate of each method on panels whose truth is known, for one, two and "
        "four treated clusters, under the null and under a moderate effect. The pattern "
        "is the MacKinnon–Webb one: with one or two treated clusters the cluster-robust "
        "t rejects true nulls far too often, the restricted wild bootstrap almost never "
        "rejects anything, and randomization inference is exact but coarse.",
        "",
        "## What Phase 5 must do",
        "",
        "1. Cluster by `zone` in every specification.",
        "2. With few treated clusters, report the exact randomization p-value as the "
        "headline and state its floor; never the analytical one.",
        "3. State the treated-cluster count and the number of distinct assignments next "
        "to every p-value.",
        "",
        "_Note: the point estimate above is a diagnostic for the inference comparison "
        "only. Treatment effects are Phase 5's to report._",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    """CLI entry point: sub-phase 4.5 -- inference when there are barely any treated clusters."""
    parser = source_argument(base_parser(__doc__))
    parser.add_argument(
        "--validate",
        action="store_true",
        help="measure size and power of the three methods on known-truth panels and exit",
    )
    args = parser.parse_args()
    cfg = load_config(args.config)

    if args.validate:
        banner(LOG, "PHASE 4.5 -- INFERENCE: SIZE AND POWER WITH FEW TREATED CLUSTERS")
        table = validate(cfg)
        path = write_csv(table, cfg.table("inference_validation.csv"))
        LOG.info("\n%s", table.to_string(index=False))
        LOG.info("wrote %s", path)
        return

    banner(LOG, f"PHASE 4.5 -- INFERENCE STRATEGY  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    table = run(cfg, sample)

    suffix = artifact_suffix(sample)
    csv_path = cfg.table(f"inference_strategy{suffix}.csv")
    md_path = cfg.table(f"inference_strategy{suffix}.md")
    write_csv(table, csv_path)
    md_path.write_text(to_markdown(table, sample))

    if "method" in table.columns:
        LOG.info(
            "\n%s",
            table[["method", "estimate", "t_stat", "p_value"]].to_string(index=False),
        )
        LOG.info("treated clusters: %d; distinct assignments: %d; exact RI floor = %.4g",
                 table["n_treated_clusters"].iloc[0], table["n_distinct_assignments"].iloc[0],
                 table["min_attainable_ri_p"].iloc[0])
        LOG.info("%s", table["divergence"].iloc[0])
    else:
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)

    for p in (csv_path, md_path):
        LOG.info("wrote %s", p)


if __name__ == "__main__":
    main()
