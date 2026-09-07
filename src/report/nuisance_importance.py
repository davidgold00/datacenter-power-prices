"""What the nuisance models learned: drivers of price and of the forecast dose.

For the model-interpretability layer. Two cross-fitted LightGBM models are refitted on
the real panel with the same controls and folds the estimators use, and their split-gain
importances written to `results/tables/nuisance_feature_importance.csv` with a figure.

**These are predictive, not causal.** g(X) = E[Y | X] says which controls *predict* the
residential price; m(X) = E[D | X] says which controls predict the anticipatory dose.
Neither is an effect of anything on anything; they are the machinery the orthogonalized
estimator uses to remove what else moves prices before it looks at load. The realized
dose has 35 cells, too few for a model of m(X), so the forecast dose is used for that
panel and labelled as such.
"""

from __future__ import annotations

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from sklearn.model_selection import GroupKFold  # noqa: E402

from src.features.roles import CausalRoles  # noqa: E402
from src.identification.overlap import design_matrix, make_learner  # noqa: E402
from src.models.workflow import load_analysis_panel  # noqa: E402
from src.utils.config import base_parser, load_config  # noqa: E402
from src.utils.io import write_csv  # noqa: E402
from src.utils.logging import banner, get_logger  # noqa: E402

LOG = get_logger("report.nuisance_importance")


def importances(cfg, data: pd.DataFrame, controls: list[str], target: str) -> tuple[pd.DataFrame, float]:
    """Mean split-gain importance across zone-grouped folds, plus out-of-fold R²."""
    X = design_matrix(data, controls)
    y = data[target]
    groups = data["zone"]
    splitter = GroupKFold(n_splits=min(int(cfg.get("estimation.n_folds", 5)), groups.nunique()))
    gains = np.zeros(X.shape[1])
    preds = pd.Series(np.nan, index=data.index)
    for train, test in splitter.split(X, y, groups=groups):
        model = make_learner(cfg, seed=int(cfg.get("seed", 0)))
        model.fit(X.iloc[train], y.iloc[train])
        booster = model.booster_
        gains += np.asarray(booster.feature_importance(importance_type="gain"), dtype=float)
        preds.iloc[test] = model.predict(X.iloc[test])
    r2 = 1 - float(((y - preds) ** 2).sum()) / float(((y - y.mean()) ** 2).sum())
    table = pd.DataFrame({"feature": X.columns, "gain_share": gains / gains.sum() if gains.sum() > 0 else gains})
    return table.sort_values("gain_share", ascending=False).reset_index(drop=True), r2


def main() -> None:
    """CLI entry point: what the nuisance models learned: drivers of price and of the forecast dose."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "MODEL INTERPRETABILITY -- NUISANCE FEATURE IMPORTANCE")
    panel = load_analysis_panel(cfg)
    pjm = panel[panel["unit_kind"] == "pjm_zone"]
    sample_end = cfg.get("estimation.sample_end")
    if sample_end:
        pjm = pjm[pjm["period"].astype(str) <= str(sample_end)]
    controls = CausalRoles.load(cfg).available_control_set(pjm)

    rows = []
    frames = []
    specs = [
        ("g(X) = E[price | X]", "retail_price_usd_mwh", "what predicts the residential price"),
        ("m(X) = E[forecast dose | X]", "forecast_dose_gw", "what predicts PJM's forecast revisions (anticipatory dose)"),
    ]
    for label, target, meaning in specs:
        data = pjm.dropna(subset=[target, *controls]).copy()
        table, r2 = importances(cfg, data, controls, target)
        table["model"] = label
        table["target"] = target
        table["meaning"] = meaning
        table["out_of_fold_r2"] = r2
        table["n_obs"] = len(data)
        table["interpretation"] = "PREDICTIVE importance: which controls the nuisance model leans on. Not a causal effect."
        frames.append(table)
        rows.append((label, table.head(8), r2, meaning))
    out = pd.concat(frames, ignore_index=True)
    write_csv(out, cfg.table("nuisance_feature_importance.csv"))

    fig, axes = plt.subplots(1, 2, figsize=(13, 5.4))
    for ax, (label, top, r2, meaning) in zip(axes, rows):
        ax.barh(top["feature"][::-1], top["gain_share"][::-1], color="#2a78d6")
        ax.set_title(f"{label}\n{meaning} (out-of-fold R² {r2:.2f})", loc="left", fontsize=10.5)
        ax.set_xlabel("share of split gain", color="#6b6a63", fontsize=9)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.grid(axis="x", color="#e4e3dd")
    fig.suptitle("What the nuisance models use to predict price and dose. Predictive, not causal.",
                 x=0.01, ha="left", fontsize=12.5, fontweight="bold")
    fig.text(0.01, 0.005, "How to read this: these bars say which controls help forecast the outcome and the treatment; the "
             "causal estimate is computed from what these models CANNOT predict (the residuals).", fontsize=8.3, color="#6b6a63")
    fig.tight_layout(rect=(0, 0.03, 1, 0.95))
    fig.savefig(cfg.figure("nuisance_importance.png"), dpi=170, bbox_inches="tight", facecolor="white")
    LOG.info("\n%s", out.groupby("model").head(5)[["model", "feature", "gain_share", "out_of_fold_r2"]].to_string(index=False))
    LOG.info("wrote %s", cfg.table("nuisance_feature_importance.csv"))


if __name__ == "__main__":
    main()
