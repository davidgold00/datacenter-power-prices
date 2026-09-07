"""The curated treatment layer reaches the analysis panel unchanged.

Phase 4 was once run against a retired series (Dominion's utility deck, annual and
interpolated to months, measuring a sub-zonal footprint) that still sat in the
panel after the curated layer replaced it. These tests pin the panel to the two
reconciliation-gated curated files so that cannot recur: every realized cell in the
panel must equal the curated cell, every forecast-dose cell must equal the published
revision series, and nothing may be interpolated in between.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.data.treatment import (
    CURATED_PANEL_CSV,
    CURATED_TREATMENT_SCHEMA,
    FORECAST_DOSE_CSV,
    build_treatment_panel_from_curated,
)
from src.utils.config import REPO_ROOT, load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def curated(cfg) -> pd.DataFrame:
    if not (CURATED_PANEL_CSV.exists() and FORECAST_DOSE_CSV.exists()):
        pytest.skip("curated treatment inputs not built; run `make treatment`")
    return build_treatment_panel_from_curated(cfg)


@pytest.fixture(scope="module")
def panel(cfg) -> pd.DataFrame:
    path = REPO_ROOT / str(cfg.get("panel_build.outputs.monthly"))
    if not path.exists():
        pytest.skip(f"{path.name} not built; run `make panel`")
    return pd.read_parquet(path)


@pytest.fixture(scope="module")
def realized_source() -> pd.DataFrame:
    if not CURATED_PANEL_CSV.exists():
        pytest.skip("dc_zone_month_panel.csv not built")
    return pd.read_csv(CURATED_PANEL_CSV, dtype={"month": str})


# --- the builder -----------------------------------------------------------


def test_curated_panel_validates_and_spans_the_window(cfg, curated) -> None:
    CURATED_TREATMENT_SCHEMA.validate(curated, lazy=True)
    months = pd.period_range(
        str(cfg.get("data.window.start")), str(cfg.get("data.window.end")), freq="M"
    )
    assert curated["zone"].nunique() == len(cfg.get("markets.pjm_zones", []))
    assert curated["month"].nunique() == len(months)


def test_realized_dose_is_evidenced_values_only(curated, realized_source) -> None:
    """July peaks land in July; lower bounds never enter dc_load_gw."""
    evidenced = realized_source[realized_source["value_status"] == "evidenced_value"]
    merged = curated.merge(
        evidenced[["zone", "month", "dc_load_gw"]].rename(columns={"dc_load_gw": "src"}),
        on=["zone", "month"], how="left",
    )
    has_src = merged["src"].notna()
    assert has_src.sum() == len(evidenced)
    assert np.allclose(merged.loc[has_src, "dc_load_gw"], merged.loc[has_src, "src"])
    assert merged.loc[~has_src, "dc_load_gw"].isna().all(), (
        "dc_load_gw carries values where the curated panel has no evidenced level -- "
        "a lower bound or an interpolation leaked into the realized dose"
    )
    # Every evidenced realized cell is a July observation (PJM's metric).
    assert merged.loc[has_src, "month"].str.endswith("-07").all()


def test_lower_bounds_are_kept_apart(curated, realized_source) -> None:
    bounds = realized_source[realized_source["value_status"] == "lower_bound"]
    merged = curated.merge(
        bounds[["zone", "month", "dc_load_gw"]].rename(columns={"dc_load_gw": "src"}),
        on=["zone", "month"], how="inner",
    )
    assert len(merged) == len(bounds)
    assert np.allclose(merged["dc_load_gw_lower_bound"], merged["src"])
    assert merged["dc_load_gw"].isna().all()


def test_no_evidenced_zero_and_no_fabricated_zero(curated) -> None:
    assert (curated["value_status"] == "evidenced_zero").sum() == 0
    assert (curated["dc_load_gw"].fillna(-1) == 0).sum() == 0
    missing = curated["value_status"] == "missing"
    assert curated.loc[missing, "dc_load_gw"].isna().all()
    # A missing cell never establishes 0. It may still be 1: treatment is absorbing
    # (docs/decisions.md A5), so a zone that has crossed stays treated through the
    # right-censored months even though no level is measured there.
    not_yet_crossed = missing & ~(
        curated["treatment_cohort"].notna()
        & (curated["month"] >= curated["treatment_cohort"].fillna("9999-99"))
    )
    assert curated.loc[not_yet_crossed, "treated_post"].isna().all()
    assert (curated.loc[missing, "treated_post"].fillna(1.0) == 1.0).all()


def test_dom_cohort_is_the_first_july_at_or_above_one_gw(cfg, curated) -> None:
    threshold = float(cfg.get("treatment.threshold_gw", 1.0))
    dom = curated[curated["zone"] == "DOM"].sort_values("month")
    crossing = dom.loc[dom["dc_load_gw"] >= threshold, "month"].min()
    assert dom["treatment_cohort"].dropna().unique().tolist() == [crossing]
    assert crossing == "2017-07"
    assert dom.loc[dom["month"] >= crossing, "treated_post"].eq(1.0).all()
    # Before the crossing DOM has evidenced Julys BELOW the threshold (0 established)
    # and lower-bound months in between (undetermined, null) -- never a fabricated 0.
    before = dom[dom["month"] < crossing]
    assert before.loc[before["value_status"] == "evidenced_value", "treated_post"].eq(0).all()
    assert before.loc[before["value_status"] == "lower_bound", "treated_post"].isna().all()


def test_two_zones_cross_the_threshold_in_window(curated) -> None:
    """The design fact that governs Phase 5: two treated clusters on the realized encoding.

    DOM crosses 1 GW at 2017-07; AEP crosses at 2025-07 once the curation window was
    extended to the last published July (decision D2, 2026-09-06).
    """
    cohorts = curated.groupby("zone")["treatment_cohort"].first().dropna().to_dict()
    assert cohorts == {"AEP": "2025-07", "DOM": "2017-07"}


def test_forecast_dose_matches_the_published_revision_series(curated) -> None:
    src = pd.read_csv(FORECAST_DOSE_CSV, dtype={"month": str})
    merged = curated.merge(
        src[["zone", "month", "forecast_dose_mw_from2015", "forecast_dose_mw_from2021"]],
        on=["zone", "month"], how="left",
    )
    assert merged["forecast_dose_mw_from2015"].notna().all()
    assert np.allclose(merged["forecast_dose_gw"] * 1000, merged["forecast_dose_mw_from2015"])
    assert np.allclose(
        merged["forecast_dose_gw_from2021"] * 1000, merged["forecast_dose_mw_from2021"]
    )
    # Twenty zones with variation: this is the encoding with a real cross-section.
    varying = curated.groupby("zone")["forecast_dose_gw"].nunique()
    assert (varying > 1).sum() == curated["zone"].nunique()


def test_forecast_dose_is_a_step_function_at_january_vintages(curated) -> None:
    """Between publications the level holds; it only changes in a publication month."""
    for zone, grp in curated.sort_values("month").groupby("zone"):
        change = grp["forecast_dose_gw"].diff().fillna(0).abs() > 1e-9
        months_with_change = grp.loc[change, "month"]
        assert months_with_change.str.endswith("-01").all(), (
            f"{zone}: forecast dose moves outside a January vintage month: "
            f"{months_with_change.tolist()[:5]}"
        )


# --- the shipped panel -----------------------------------------------------


def test_shipped_panel_carries_the_curated_realized_series(panel, curated) -> None:
    pjm = panel[panel["unit_kind"].eq("pjm_zone")]
    merged = pjm.merge(
        curated[["zone", "month", "dc_load_gw"]].rename(columns={"dc_load_gw": "curated"}),
        left_on=["zone", "period"], right_on=["zone", "month"], how="left",
    )
    both = merged["curated"].notna()
    assert both.sum() == curated["dc_load_gw"].notna().sum()
    assert np.allclose(merged.loc[both, "dc_load_gw"], merged.loc[both, "curated"])
    assert merged.loc[~both, "dc_load_gw"].isna().all()
    assert "dc_load_value_status" in panel.columns
    assert "forecast_dose_gw" in panel.columns


def test_shipped_panel_forecast_dose_is_complete_for_pjm_and_absent_for_donors(panel) -> None:
    pjm = panel[panel["unit_kind"].eq("pjm_zone")]
    donors = panel[panel["unit_kind"].eq("donor_ba")]
    assert pjm["forecast_dose_gw"].notna().all()
    # Donor exposure is UNMEASURED (docs/donor_pool_assessment.md), so it stays missing.
    assert donors["forecast_dose_gw"].isna().all()


def test_retired_dominion_deck_series_is_gone(panel) -> None:
    """The interpolated 0.54 -> 3.58 GW ramp must not be in the panel anywhere."""
    dom = panel[(panel["zone"] == "DOM")]
    jan_2015 = dom.loc[dom["period"] == "2015-01", "dc_load_gw"]
    assert jan_2015.isna().all(), "DOM 2015-01 carries a value: the retired deck series is back"
    non_july = dom[~dom["period"].str.endswith("-07")]["dc_load_gw"]
    assert non_july.isna().all()
