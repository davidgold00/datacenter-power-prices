"""Staggered-adoption difference-in-differences: the binary cross-check arm.

**Estimand.** The average post-onset ATT in $/MWh for zones that cross the configured
threshold (1 GW of realized data-center load), estimated with Gardner's two-stage
DID2S so already-treated zones never serve as controls. Inference by exact
randomization over which zones carry the observed onsets.

**Where it stands on the real panel.** Two zones cross the threshold (DOM in 2017-07,
AEP in 2025-07). With so few treated clusters the cluster-robust standard error is not
credible and the randomization p-value is coarse (`results/tables/inference_validation.csv`);
the estimate is written with status `underpowered` and is a diagnostic, never a
headline. `conf/config.yaml` lists this arm under `estimation.underpowered_arms`.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pyfixest as pf

from src.identification.inference import randomization_inference
from src.identification.sample import load_real
from src.models.results import Estimate
from src.models.workflow import estimate_table, status_table
from src.utils.config import base_parser, load_config
from src.utils.io import write_csv
from src.utils.logging import banner, get_logger

LOG = get_logger("models.did")


def fit_staggered_att(
    df: pd.DataFrame,
    *,
    outcome: str = "retail_price_usd_mwh",
    unit_col: str = "zone",
    time_col: str = "time_idx",
    cohort_col: str = "treatment_cohort",
    estimator: str = "did2s",
) -> Estimate:
    """Estimate the average post-threshold ATT with zone-clustered inference.

    ``did2s`` is Gardner's two-stage estimator and avoids already-treated units
    contaminating the first-stage counterfactual. ``twfe`` is exposed only as a
    deliberately naive diagnostic for the synthetic validation. `cohort_col` must be
    numeric: the onset `time_idx`, with 0 for never-treated units.
    """
    required = [outcome, unit_col, time_col, cohort_col]
    missing = sorted(set(required) - set(df.columns))
    if missing:
        raise KeyError(f"DiD input is missing required columns: {missing}")
    fit = pf.did.event_study(
        data=df,
        yname=outcome,
        idname=unit_col,
        tname=time_col,
        gname=cohort_col,
        cluster=unit_col,
        estimator=estimator,
        att=True,
    )
    row = fit.tidy().loc["is_treated"]
    label = "Gardner DID2S" if estimator == "did2s" else "Naive TWFE DiD"
    return Estimate(
        estimator=label,
        estimand="average post-threshold ATT ($/MWh)",
        estimate=float(row["Estimate"]),
        std_error=float(row["Std. Error"]),
        ci_low=float(row["2.5%"]),
        ci_high=float(row["97.5%"]),
    )


def main() -> None:
    """CLI entry point: staggered-adoption difference-in-differences: the binary cross-check arm."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 5 -- STAGGERED DIFFERENCE-IN-DIFFERENCES (diagnostic arm)")
    sample = load_real(cfg)
    if not sample.estimable:
        table = status_table("Gardner DID2S", sample.reason or "not estimable")
    else:
        work = sample.data.dropna(subset=[sample.outcome]).copy()
        work["treatment_cohort"] = work[sample.cohort_col].astype(int)
        estimate = fit_staggered_att(work, outcome=sample.outcome)
        table = estimate_table(estimate)
        data = work.copy()
        data["treated_post"] = (
            (data[sample.cohort_col] > 0) & (data[sample.time_col] >= data[sample.cohort_col])
        ).astype(int)
        ri = randomization_inference(data, sample, seed=int(cfg.get("seed", 0)))
        few = int(cfg.get("estimation.few_treated_clusters", 5))
        n_treated = sample.n_treated_clusters
        table["n_treated_clusters"] = n_treated
        table["treated_zones"] = ", ".join(sample.treated_zones)
        table["ri_p_value"] = ri.get("p_value", np.nan)
        table["ri_n_assignments"] = ri.get("n_permutations", np.nan)
        table["ri_floor"] = ri.get("ri_floor", np.nan)
        if n_treated < few:
            table["status"] = "underpowered"
            table["reason"] = (
                f"{n_treated} treated zone(s) ({', '.join(sample.treated_zones)}); the "
                "clustered CI is not credible at this count and the exact randomization "
                f"p-value ({ri.get('p_value', float('nan')):.3f}, floor "
                f"{ri.get('ri_floor', float('nan')):.3g}) is the inference to read. "
                "Diagnostic cross-check only; see estimation.underpowered_arms."
            )
    destination = write_csv(table, cfg.table("did_estimate.csv"))
    LOG.info("\n%s", table.to_string(index=False))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
