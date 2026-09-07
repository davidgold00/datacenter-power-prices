"""Phase 1 gate: recover known effects before any real-data ingestion.

The estimators have different targets, so each is compared with its own
DGP-implied truth:

* DML: the structural marginal effect, $/MWh per GW.
* DiD: the average treatment effect in treated zone-months after threshold.
* Synthetic control: the selected treated zone's average post-period effect.

Synthetic-control candidate selection uses pre-treatment MSPE only. It never
looks at post-treatment fit or the oracle treatment effect.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm

from src.models.did import fit_staggered_att
from src.models.dml import fit_dml
from src.models.results import Estimate
from src.models.synth import SyntheticFit, fit_synthetic_control
from src.utils.config import Config, base_parser, load_config
from src.utils.logging import banner, get_logger
from src.utils.seeds import set_seeds
from src.utils.io import write_csv
from src.validation.simulate import SimSpec, simulate_panel

def synthetic_confounders(cfg) -> list[str]:
    """The DGP's own confounder names.

    Deliberately NOT `configured_confounders(cfg)`: the Phase 1 gate validates
    the estimators against a known theta in a self-contained simulated world,
    and must not break or silently change when Phase 3 revises the real panel's
    control set. The simulated variables are clean by construction -- notably
    `total_system_load_mwh`, which the simulator generates as load EXCLUDING
    data centers and which is therefore a confounder there and a mediator in
    the real panel.
    """
    return list(cfg.get("synthetic_validation.confounders", []))


LOG = get_logger(__name__)


class RecoveryFailure(AssertionError):
    """Raised when a Phase 1 acceptance criterion fails."""


@dataclass(frozen=True)
class ValidationRun:
    """In-memory outputs of one known-effect recovery exercise."""

    panel: pd.DataFrame
    table: pd.DataFrame
    selected_synthetic: SyntheticFit


def _naive_pooled_ols(df: pd.DataFrame, outcome: str, treatment: str) -> Estimate:
    """Pooled association, intentionally omitting confounders and fixed effects."""
    design = sm.add_constant(df[[treatment]], has_constant="add")
    model = sm.OLS(df[outcome], design).fit(
        cov_type="cluster", cov_kwds={"groups": df["zone"]}
    )
    bounds = model.conf_int().loc[treatment]
    return Estimate(
        estimator="Naive pooled OLS",
        estimand="unadjusted $/MWh per GW association",
        estimate=float(model.params[treatment]),
        std_error=float(model.bse[treatment]),
        ci_low=float(bounds.iloc[0]),
        ci_high=float(bounds.iloc[1]),
    )


def _best_prefit_synthetic(df: pd.DataFrame, cfg: Config) -> SyntheticFit:
    """Select the treated candidate with lowest pre-MSPE, using only pre data."""
    unit_col = cfg.get("panel.unit_col")
    cohort = df.groupby(unit_col, observed=True)["treatment_cohort"].first()
    donors = cohort[cohort == 0].index.astype(str).tolist()
    if len(donors) < 2:
        raise RecoveryFailure("Synthetic validation needs at least two never-treated donors")

    min_pre = int(cfg.get("synthetic_validation.synth_min_pre_periods"))
    min_post = int(cfg.get("synthetic_validation.synth_min_post_periods"))
    last_period = int(df["time_idx"].max())
    candidates = cohort[
        (cohort >= min_pre) & (cohort <= last_period - min_post + 1)
    ].sort_index()
    if candidates.empty:
        raise RecoveryFailure("No synthetic-control candidate has adequate pre/post coverage")

    fits: list[SyntheticFit] = []
    for unit, period in candidates.items():
        fits.append(
            fit_synthetic_control(
                df,
                treated_unit=str(unit),
                donor_units=donors,
                treatment_period=int(period),
                predictors=synthetic_confounders(cfg),
                n_outcome_predictors=int(
                    cfg.get("synthetic_validation.synth_outcome_predictors")
                ),
                optimizer_maxiter=int(
                    cfg.get("synthetic_validation.synth_optimizer_maxiter")
                ),
            )
        )
    return min(fits, key=lambda fit: (fit.pre_mspe, fit.treated_unit))


def _row(result: Estimate, truth: float, acceptance: str) -> dict[str, object]:
    return {
        **result.as_dict(),
        "true_value": truth,
        "absolute_bias": abs(result.estimate - truth),
        "covered_95": result.covers(truth),
        "acceptance_role": acceptance,
    }


def run_validation(cfg: Config) -> ValidationRun:
    """Simulate one fixed-seed panel, fit all estimators, and enforce the gate."""
    seed = int(cfg["seed"])
    rng = set_seeds(seed)
    spec = SimSpec.from_config(cfg)
    panel = simulate_panel(spec, rng)

    dml = fit_dml(panel, cfg, confounders=synthetic_confounders(cfg))
    naive_ols = _naive_pooled_ols(panel, "retail_price_usd_mwh", "dc_load_gw")

    true_did_att = float(panel.loc[panel["treated_post"] == 1, "_true_effect"].mean())
    modern_did = fit_staggered_att(panel, estimator="did2s")
    naive_twfe = fit_staggered_att(panel, estimator="twfe")

    selected_synth = _best_prefit_synthetic(panel, cfg)
    synth_rows = panel[
        (panel["zone"] == selected_synth.treated_unit)
        & (panel["time_idx"] >= selected_synth.treatment_period)
    ]
    true_synth_att = float(synth_rows["_true_effect"].mean())

    table = pd.DataFrame(
        [
            _row(dml, spec.true_theta, "required"),
            _row(modern_did, true_did_att, "required"),
            _row(selected_synth.result, true_synth_att, "required"),
            _row(naive_ols, spec.true_theta, "diagnostic only"),
            _row(naive_twfe, true_did_att, "diagnostic only"),
        ]
    )
    table["selected_unit"] = ""
    synth_index = table["estimator"] == selected_synth.result.estimator
    table.loc[synth_index, "selected_unit"] = selected_synth.treated_unit
    table["pre_mspe"] = np.nan
    table.loc[synth_index, "pre_mspe"] = selected_synth.pre_mspe

    failures: list[str] = []
    tolerance = float(cfg.get("synthetic_validation.tolerance_bias"))
    if not dml.covers(spec.true_theta):
        failures.append("DML 95% CI does not contain the known marginal effect")
    if abs(dml.estimate - spec.true_theta) > tolerance:
        failures.append(f"DML absolute bias exceeds configured tolerance {tolerance:.3f}")
    if not modern_did.covers(true_did_att):
        failures.append("modern DiD 95% CI does not contain its DGP-implied ATT")
    if abs(modern_did.estimate - true_did_att) >= abs(naive_twfe.estimate - true_did_att):
        failures.append("modern DiD is not closer to truth than naive TWFE")
    if not selected_synth.result.covers(true_synth_att):
        failures.append("synthetic-control interval does not contain its DGP-implied ATT")
    if abs(dml.estimate - spec.true_theta) >= abs(naive_ols.estimate - spec.true_theta):
        failures.append("DML is not closer to truth than naive pooled OLS")
    if failures:
        raise RecoveryFailure("; ".join(failures))
    return ValidationRun(panel=panel, table=table, selected_synthetic=selected_synth)


def main() -> None:
    """CLI entry point used by ``make validate``."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 1 — KNOWN-EFFECT SYNTHETIC VALIDATION")
    LOG.info("seed=%s; no external or real data are accessed", cfg["seed"])
    run = run_validation(cfg)
    destination = cfg.table("synthetic_validation_estimates.csv")
    write_csv(run.table, destination)
    display = run.table[
        [
            "estimator",
            "estimand",
            "estimate",
            "std_error",
            "ci_low",
            "ci_high",
            "true_value",
            "covered_95",
            "absolute_bias",
        ]
    ].copy()
    LOG.info("\n%s", display.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    LOG.info(
        "synthetic unit=%s selected by pre-MSPE=%.3f; nonzero donor weights=%s",
        run.selected_synthetic.treated_unit,
        run.selected_synthetic.pre_mspe,
        {
            unit: round(weight, 3)
            for unit, weight in run.selected_synthetic.weights.items()
            if weight > 0.001
        },
    )
    LOG.info("PASS — Phase 1 gate satisfied; wrote %s", destination)


if __name__ == "__main__":
    main()
