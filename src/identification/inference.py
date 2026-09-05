"""Sub-phase 4.5 -- inference when there are barely any clusters.

This matters more here than in most studies, and it is the point an interviewer probes.

**Why cluster at all.** Electricity prices are strongly serially correlated. Bertrand,
Duflo & Mullainathan (2004) showed that DiD standard errors ignoring serial correlation
reject a true null far more often than their nominal rate -- they found rejection rates
near 45% for a 5% test. Clustering by `zone` is therefore mandatory, not optional.

**Why clustering is not enough.** Cluster-robust variance estimation is justified
asymptotically *in the number of clusters*. PJM has ~20 zones, and only a subset ever
cross the treatment threshold. In that regime the cluster-robust `t` is
anti-conservative: the CRVE is biased downward and the reference distribution is not
Normal. Reporting a clustered p-value alone would overstate confidence.

**What is reported instead.** Three inferences side by side:

1.  **Analytical CRV1** with a `t(G-1)` reference distribution, not Normal.
2.  **Wild cluster bootstrap-t**, Rademacher weights, null imposed (WCR). This is the
    recommended small-G procedure (Cameron, Gelbach & Miller 2008; Roodman et al. 2019).
3.  **Randomization inference**: permute treatment *onset* across zones, preserving the
    within-zone time structure, and compare the observed statistic to its permutation
    distribution. This makes no asymptotic-in-G appeal whatsoever.

Divergence between the three is itself the finding and is reported explicitly.

**The hard limit, stated up front.** With `G` treated clusters and Rademacher weights
there are only `2^G` distinct bootstrap draws, so the smallest attainable p-value is
`2^-G`. With 4 treated zones no result can be significant below p = 0.0625 no matter
how large the effect. `min_attainable_p` is computed and reported for exactly this
reason: it is a property of the design, not of the data, and hiding it would be the
single most misleading thing this phase could do.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pyfixest as pf
from scipy import stats

from src.identification.sample import (
    BINARY,
    IdentificationSample,
    not_estimable_row,
    sample_from_args,
    source_argument,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.inference")

N_BOOT = 9999
N_PERMUTATIONS = 2000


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
    small.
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
    data: pd.DataFrame, sample: IdentificationSample, treatment: str, *, seed: int
) -> dict:
    """Wild cluster bootstrap-t, Rademacher weights, null imposed.

    Uses the `wildboottest` package against an equivalent OLS design with zone and time
    dummies (the package needs an explicit `statsmodels` design matrix rather than
    absorbed fixed effects). Imposing the null is what makes the procedure reliable at
    small G -- the unrestricted variant is known to under-reject badly.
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
            B=N_BOOT,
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
    floor = 1.0 / (N_BOOT + 1)
    return {
        "method": f"wild cluster bootstrap-t (Rademacher, null imposed, B={N_BOOT})",
        "t_stat": float(row["statistic"]),
        "p_value": max(p, floor),
        "p_at_bootstrap_floor": bool(p < floor),
    }


def randomization_inference(
    data: pd.DataFrame,
    sample: IdentificationSample,
    *,
    seed: int,
    n_permutations: int = N_PERMUTATIONS,
) -> dict:
    """Permute treatment ONSET across zones; compare observed t to its null distribution.

    The permutation reassigns each zone's *onset month* among the zones, keeping the
    staggered structure and each zone's own time path intact. That is the sharp null
    "onset timing was arbitrary", which is the relevant one for a staggered design --
    permuting the treatment indicator cell-by-cell would instead destroy the absorbing
    structure and test a null nobody believes.

    Makes no appeal to asymptotics in the number of clusters, which is why it is here.
    """
    rng = np.random.default_rng(seed)
    unit, time, cohort = sample.unit_col, sample.time_col, sample.cohort_col

    cohort_by_unit = data.groupby(unit)[cohort].first()
    units = cohort_by_unit.index.to_numpy()
    observed_cohorts = cohort_by_unit.to_numpy()

    def _t_stat(frame: pd.DataFrame) -> float:
        fml = f"{sample.outcome} ~ treated_post | {unit} + {time}"
        try:
            fit = pf.feols(fml, data=frame, vcov={"CRV1": unit})
            row = fit.tidy().loc["treated_post"]
            return float(row["Estimate"]) / float(row["Std. Error"])
        except Exception:
            return np.nan

    work = data.copy()
    work["treated_post"] = (
        (work[cohort] > 0) & (work[time] >= work[cohort])
    ).astype(int)
    observed = _t_stat(work)

    draws = []
    for _ in range(n_permutations):
        permuted = pd.Series(rng.permutation(observed_cohorts), index=units)
        w = data.copy()
        mapped = w[unit].map(permuted)
        w["treated_post"] = ((mapped > 0) & (w[time] >= mapped)).astype(int)
        if w["treated_post"].nunique() < 2:
            continue
        draws.append(_t_stat(w))

    draws = np.array([d for d in draws if np.isfinite(d)])
    if draws.size == 0 or not np.isfinite(observed):
        return {"method": "randomization inference (onset permuted)", "p_value": np.nan}
    # +1 in numerator and denominator: the observed assignment is itself one of the
    # equally likely draws under the null, so excluding it biases p downward.
    p = float((1 + np.sum(np.abs(draws) >= abs(observed))) / (1 + draws.size))
    return {
        "method": f"randomization inference (onset permuted, {draws.size} draws)",
        "t_stat": float(observed),
        "p_value": p,
        "n_permutations": int(draws.size),
    }


def cluster_census(sample: IdentificationSample) -> dict:
    """The numbers that actually govern inference, stated up front."""
    n_treated = sample.n_treated_clusters
    n_total = int(sample.data[sample.unit_col].nunique())
    min_p = float(2.0**-n_treated) if 0 < n_treated < 60 else np.nan
    return {
        "n_clusters_total": n_total,
        "n_treated_clusters": n_treated,
        "n_never_treated_clusters": n_total - n_treated,
        "n_cohorts": len(sample.cohorts),
        "min_attainable_wcb_p": min_p,
        "limitation": (
            f"Inference rests on {n_treated} treated clusters. With Rademacher weights "
            f"there are 2^{n_treated} distinct bootstrap draws, so no wild-bootstrap "
            f"p-value below {min_p:.4g} is attainable regardless of effect size. "
            "Cluster-robust asymptotics are not credible at this G; the wild cluster "
            "bootstrap and randomization inference are the reported basis, and the "
            "analytical CRV1 p-value is shown only for comparison."
        )
        if np.isfinite(min_p)
        else "no treated clusters",
    }


def divergence_note(rows: list[dict]) -> str:
    ps = {r["method"]: r.get("p_value") for r in rows if np.isfinite(r.get("p_value", np.nan))}
    if len(ps) < 2:
        return "insufficient methods to compare"
    lo, hi = min(ps.values()), max(ps.values())
    crosses = lo <= 0.05 < hi
    spread = f"p ranges {lo:.4f} to {hi:.4f} across methods"
    if crosses:
        return (
            f"DIVERGENT -- {spread}, straddling 0.05. The methods disagree about "
            "significance; the wild cluster bootstrap and randomization inference are "
            "the ones to believe at this cluster count."
        )
    if hi > 0 and hi / max(lo, 1e-12) > 5:
        return f"NOTABLE SPREAD -- {spread}; same qualitative conclusion, different confidence."
    return f"CONSISTENT -- {spread}; the methods agree."


def run(cfg, sample: IdentificationSample) -> pd.DataFrame:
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
        f"_Source: {sample.source} · treatment encoding: {BINARY}_",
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
        f"- Smallest attainable wild-bootstrap p-value: **{census['min_attainable_wcb_p']:.4g}**",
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
        "## What Phase 5 must do",
        "",
        "1. Cluster by `zone` in every specification.",
        "2. Report the wild cluster bootstrap p-value as the headline, not the analytical one.",
        "3. Carry randomization inference for the event-study leads, where the small-G "
        "problem is worst.",
        "4. State the treated-cluster count next to every p-value. A p-value that cannot "
        "go below a floor set by the design should never be presented without that floor.",
        "",
        "_Note: the point estimate above is a diagnostic for the inference comparison "
        "only. Treatment effects are Phase 5's to report._",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, f"PHASE 4.5 -- INFERENCE STRATEGY  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    table = run(cfg, sample)

    suffix = "" if sample.source == "real" else f"_{sample.source}"
    csv_path = cfg.table(f"inference_strategy{suffix}.csv")
    md_path = cfg.table(f"inference_strategy{suffix}.md")
    table.to_csv(csv_path, index=False)
    md_path.write_text(to_markdown(table, sample))

    if "method" in table.columns:
        LOG.info(
            "\n%s",
            table[["method", "estimate", "t_stat", "p_value"]].to_string(index=False),
        )
        LOG.info("treated clusters: %d; min attainable WCB p = %.4g",
                 table["n_treated_clusters"].iloc[0], table["min_attainable_wcb_p"].iloc[0])
        LOG.info("%s", table["divergence"].iloc[0])
    else:
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)

    for p in (csv_path, md_path):
        LOG.info("wrote %s", p)


if __name__ == "__main__":
    main()
