"""Shared I/O and estimability checks for real-data model entry points."""

from __future__ import annotations

from collections.abc import Iterable

import pandas as pd

from src.utils.config import REPO_ROOT, Config

_KNOWN_MEDIATORS = {
    "total_system_load_mwh",
    "gas_share",
    "coal_share",
    "renewable_share",
    "reserve_margin",
}


def load_analysis_panel(cfg: Config) -> pd.DataFrame:
    """The Phase 3 monthly panel, for every downstream phase.

    Phase 3 replaced `analysis_panel.parquet` with `panel_monthly.parquet`,
    whose control set is derived from `data/reference/causal_roles.csv` rather
    than hand-listed. Reading the superseded file would silently reintroduce the
    mediators that panel carried, so it is not used as a fallback.
    """
    path = REPO_ROOT / str(
        cfg.get("panel_build.outputs.monthly", "data/processed/panel_monthly.parquet")
    )
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing; run `make panel` first")
    return pd.read_parquet(path)


def estimability_reason(
    panel: pd.DataFrame,
    *,
    outcome: str,
    treatment: str = "dc_load_gw",
    require_cohorts: bool = False,
) -> str | None:
    """Return None when the estimator can run on this frame, otherwise the plain-language reason it cannot (written to the status table verbatim)."""
    if outcome not in panel or not panel[outcome].notna().any():
        return f"outcome {outcome} is unavailable"
    if treatment not in panel or panel[treatment].fillna(0).nunique() < 2:
        return (
            "realized treatment has no variation; curate cited events in "
            "data/reference/dc_load_events.csv and rerun `make data panel`"
        )
    if require_cohorts and not panel["treated_post"].fillna(0).astype(bool).any():
        return "no zone crosses the configured treatment threshold"
    return None


def available_complete_cases(
    panel: pd.DataFrame,
    columns: Iterable[str],
    *,
    pjm_only: bool = True,
) -> pd.DataFrame:
    """Rows with the outcome, the dose and every confounder present, which is what an estimator actually fits on."""
    work = panel.loc[panel["unit_kind"].eq("pjm_zone")] if pjm_only else panel
    return work.dropna(subset=list(columns)).copy()


def admissible_real_data_confounders(
    panel: pd.DataFrame, candidates: Iterable[str]
) -> list[str]:
    """Keep only available controls classified as confounders by the causal audit."""
    candidates = list(candidates)
    roles_path = REPO_ROOT / "data/reference/causal_roles.csv"
    if roles_path.exists():
        roles = pd.read_csv(roles_path)
        allowed = set(
            roles.loc[
                roles["role"].eq("confounder")
                & roles["in_x"].astype(str).str.lower().eq("true")
                & ~roles["availability"].eq("planned"),
                "variable",
            ]
        )
        return [column for column in candidates if column in panel and column in allowed]
    return [
        column
        for column in candidates
        if column in panel and column not in _KNOWN_MEDIATORS
    ]


def status_table(estimator: str, reason: str) -> pd.DataFrame:
    """One-row table stating an estimator's status (estimated / underpowered / not_estimable) and reason, in the shared schema."""
    return pd.DataFrame(
        [
            {
                "estimator": estimator,
                "status": "not_estimable",
                "reason": reason,
                "estimate": float("nan"),
                "std_error": float("nan"),
                "ci_low": float("nan"),
                "ci_high": float("nan"),
            }
        ]
    )


def estimate_table(result: object) -> pd.DataFrame:
    """One-row estimate table in the shared schema (estimate, ci_low, ci_high, se, p, n, status, reason)."""
    row = result.as_dict()  # type: ignore[attr-defined]
    return pd.DataFrame([{**row, "status": "estimated", "reason": ""}])
