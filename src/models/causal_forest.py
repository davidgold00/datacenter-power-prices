"""Heterogeneous-effect sensitivity using EconML's causal forest."""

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

LOG = get_logger("models.causal_forest")


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 5 -- CAUSAL FOREST SENSITIVITY")
    panel = load_analysis_panel(cfg)
    outcome, treatment = "retail_price_usd_mwh", "dc_load_gw"
    reason = estimability_reason(panel, outcome=outcome)
    confounders = admissible_real_data_confounders(panel, configured_confounders(cfg))
    columns = [outcome, treatment, "zone", "time_idx", *confounders]
    work = available_complete_cases(panel, columns)
    if reason is None and len(work) < 100:
        reason = f"only {len(work)} complete observations are available"

    if reason:
        table = status_table("CausalForestDML", reason)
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
        pd.DataFrame(
            {"zone": work["zone"].to_numpy(), "time_idx": work["time_idx"], "cate": effects}
        ).to_csv(cfg.table("causal_forest_effects.csv"), index=False)
    destination = cfg.table("causal_forest_estimate.csv")
    table.to_csv(destination, index=False)
    LOG.warning(reason) if reason else LOG.info("\n%s", table.to_string(index=False))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
