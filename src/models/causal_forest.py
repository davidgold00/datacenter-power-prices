"""Heterogeneous-effect sensitivity using EconML's causal forest.

**Estimand.** Conditional average marginal effects of one GW of data-center load on
price, in $/MWh per GW, as a function of the confounders X (season, weather, fuel
exposure, fleet mix), averaged to per-zone and per-season CATEs.

**Where it stands on the real panel.** Heterogeneity across zones cannot be learned
from a dose that is evidenced in four zones at annual resolution; the entry point
writes `not_estimable` with that reason and an empty effects file carrying the schema.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from econml.dml import CausalForestDML
from lightgbm import LGBMRegressor

from src.models.dml import configured_confounders
from src.models.workflow import (
    admissible_real_data_confounders,
    available_complete_cases,
    estimability_reason,
    load_analysis_panel,
    status_table,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger
from src.utils.seeds import set_seeds
from src.utils.io import write_csv

LOG = get_logger("models.causal_forest")


def main() -> None:
    """CLI entry point: heterogeneous-effect sensitivity using EconML's causal forest."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 5 -- CAUSAL FOREST SENSITIVITY")
    panel = load_analysis_panel(cfg)
    outcome, treatment = "retail_price_usd_mwh", "dc_load_gw"
    reason = estimability_reason(panel, outcome=outcome)
    confounders = admissible_real_data_confounders(panel, configured_confounders(cfg))
    columns = [outcome, treatment, "zone", "time_idx", *confounders]
    work = available_complete_cases(panel, columns)
    n_zones = int(work["zone"].nunique()) if len(work) else 0
    few = int(cfg.get("estimation.few_treated_clusters", 5))
    if reason is None and (len(work) < 100 or n_zones < few):
        reason = (
            f"the realized dose is evidenced in {len(work)} zone-months across {n_zones} "
            f"zones (annual July peaks); per-zone and per-season heterogeneity is not "
            f"identifiable from that. Reported as not estimable, not as a number."
        )

    if reason:
        table = status_table("CausalForestDML", reason)
        write_csv(
            pd.DataFrame(columns=["zone", "time_idx", "season", "cate", "cate_ci_low",
                                  "cate_ci_high", "status", "reason"]).assign(
                status=pd.Series(dtype=str), reason=pd.Series(dtype=str)
            ),
            cfg.table("causal_forest_effects.csv"),
        )
    else:
        seed = int(cfg["seed"])
        set_seeds(seed)
        learner_params = dict(cfg.get("estimation.learner.lightgbm"))
        learner_params.update(random_state=seed, n_jobs=1)
        forest_params = dict(cfg.get("estimation.causal_forest"))
        forest_params.update(random_state=seed, n_jobs=1)
        model = CausalForestDML(
            model_y=LGBMRegressor(**learner_params),
            model_t=LGBMRegressor(**learner_params),
            discrete_treatment=False,
            cv=int(cfg.get("estimation.n_folds")),
            **forest_params,
        )
        x = work[confounders].to_numpy()
        model.fit(
            work[outcome].to_numpy(),
            work[treatment].to_numpy(),
            X=x,
            groups=work["zone"].to_numpy(),
        )
        effects = np.asarray(model.effect(x)).reshape(-1)
        inference = model.effect_inference(x)
        interval = inference.conf_int_mean(alpha=float(cfg.get("estimation.alpha")))
        table = pd.DataFrame(
            [
                {
                    "estimator": "CausalForestDML",
                    "estimand": "mean conditional effect ($/MWh per GW)",
                    "estimate": float(effects.mean()),
                    "std_error": float(effects.std(ddof=1) / np.sqrt(len(effects))),
                    "ci_low": float(np.asarray(interval[0]).reshape(-1)[0]),
                    "ci_high": float(np.asarray(interval[1]).reshape(-1)[0]),
                    "status": "estimated",
                    "reason": "",
                }
            ]
        )
        write_csv(
            pd.DataFrame(
                {"zone": work["zone"].to_numpy(), "time_idx": work["time_idx"],
                 "season": work["season"].to_numpy() if "season" in work else "",
                 "cate": effects,
                 "cate_ci_low": np.asarray(inference.conf_int(alpha=float(cfg.get("estimation.alpha")))[0]).reshape(-1),
                 "cate_ci_high": np.asarray(inference.conf_int(alpha=float(cfg.get("estimation.alpha")))[1]).reshape(-1),
                 "status": "estimated", "reason": ""}
            ),
            cfg.table("causal_forest_effects.csv"),
        )
    destination = cfg.table("causal_forest_estimate.csv")
    write_csv(table, destination)
    LOG.warning(reason) if reason else LOG.info("\n%s", table.to_string(index=False))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
