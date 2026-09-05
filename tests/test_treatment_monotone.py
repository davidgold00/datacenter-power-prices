"""Treatment monotonicity and cohort consistency.

`dc_load_gw_energized` is a **cumulative** stock of energized capacity, so it can
never fall within a zone: a data center that has energized does not un-energize.
A dip means an event was double-counted, a date was parsed wrong, or the
cumulative sum was taken over an unsorted frame.

`dc_load_gw_request` is explicitly **exempt**: interconnection requests are
withdrawn, so the request-based stock legitimately dips. That is why the
energized variant is the primary one and the request variant is a sensitivity.

These tests exercise the construction directly with fixtures, so they hold even
while `dc_load_events.csv` is empty and the shipped panel has no treatment.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.treatment import build_treatment_panel
from src.utils.config import REPO_ROOT, load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def panel(cfg) -> pd.DataFrame:
    path = REPO_ROOT / str(cfg.get("panel_build.outputs.monthly"))
    if not path.exists():
        pytest.skip(f"{path.name} not built; run `make panel`")
    return pd.read_parquet(path)


def _events(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["zone", "project_name", "event_date", "mw",
                                       "status", "source_url", "source_note"])


# --- the construction ------------------------------------------------------


def test_energized_treatment_is_non_decreasing_within_zone(cfg) -> None:
    events = _events([
        {"zone": "DOM", "project_name": "alpha", "event_date": "2019-03", "mw": 400.0,
         "status": "energized", "source_url": "https://example.test/a", "source_note": "t"},
        {"zone": "DOM", "project_name": "beta", "event_date": "2021-07", "mw": 900.0,
         "status": "energized", "source_url": "https://example.test/b", "source_note": "t"},
        {"zone": "COMED", "project_name": "gamma", "event_date": "2022-01", "mw": 250.0,
         "status": "energized", "source_url": "https://example.test/c", "source_note": "t"},
    ])
    built = build_treatment_panel(cfg, events).sort_values(["zone", "month"])
    for zone, group in built.groupby("zone"):
        diffs = group["dc_load_gw_energized"].diff().dropna()
        assert (diffs >= -1e-12).all(), f"{zone} energized load decreases: min diff {diffs.min()}"


def test_energized_stock_holds_its_level_between_events(cfg) -> None:
    """A month with no event inherits the running total -- but only after evidence starts.

    Two different questions get the same answer under a naive `fillna(0)` and
    must not: *after* the first event, an eventless month genuinely adds nothing,
    so the stock holds. *Before* it, we have no evidence either way, so the cell
    is missing. Only the first is a zero increment.
    """
    events = _events([
        {"zone": "DOM", "project_name": "alpha", "event_date": "2019-03", "mw": 1500.0,
         "status": "energized", "source_url": "https://example.test/a", "source_note": "t"},
    ])
    built = build_treatment_panel(cfg, events)
    dom = built[built["zone"] == "DOM"].sort_values("month")
    after = dom[dom["month"] >= "2019-03"]["dc_load_gw_energized"]
    assert after.notna().all()
    assert after.to_numpy() == pytest.approx(1.5)
    before = dom[dom["month"] < "2019-03"]["dc_load_gw_energized"]
    assert before.isna().all()


def test_request_variant_may_dip_and_is_exempt(cfg) -> None:
    """Documented asymmetry: withdrawals make the request stock non-monotone.

    The builder cumulates positive events only, so a withdrawal is expressed as
    a negative-MW row. The test asserts the exemption is real rather than
    accidental: the energized series must still hold.
    """
    events = _events([
        {"zone": "DOM", "project_name": "alpha", "event_date": "2019-03", "mw": 800.0,
         "status": "queued", "source_url": "https://example.test/a", "source_note": "t"},
        {"zone": "DOM", "project_name": "alpha-withdrawn", "event_date": "2020-05",
         "mw": -300.0, "status": "queued", "source_url": "https://example.test/b",
         "source_note": "withdrawal"},
    ])
    built = build_treatment_panel(cfg, events).sort_values(["zone", "month"])
    dom = built[built["zone"] == "DOM"]
    assert dom["dc_load_gw_request"].diff().dropna().min() < 0, (
        "the fixture did not produce the withdrawal it is testing for"
    )
    assert (dom["dc_load_gw_energized"].diff().dropna() >= -1e-12).all()


def test_cohort_is_the_first_month_over_the_threshold(cfg) -> None:
    threshold = float(cfg.get("treatment.threshold_gw", 1.0))
    events = _events([
        {"zone": "DOM", "project_name": "a", "event_date": "2019-03",
         "mw": threshold * 1000 / 2, "status": "energized",
         "source_url": "https://example.test/a", "source_note": "t"},
        {"zone": "DOM", "project_name": "b", "event_date": "2020-08",
         "mw": threshold * 1000 / 2, "status": "energized",
         "source_url": "https://example.test/b", "source_note": "t"},
    ])
    built = build_treatment_panel(cfg, events)
    dom = built[built["zone"] == "DOM"]
    assert dom["treatment_cohort"].dropna().unique().tolist() == ["2020-08"]
    assert dom.loc[dom["month"] >= "2020-08", "treated_post"].eq(1).all()
    # Before the crossing the cumulative sum of named facilities is a lower
    # bound below the threshold, which rules treatment out in neither direction,
    # so treated_post is null rather than 0. Asserting 0 here would re-encode
    # the claim that an unfound remainder is a found zero.
    pre = dom.loc[dom["month"] < "2020-08", "treated_post"]
    assert pre.isna().all()


def test_never_treated_zones_have_no_cohort(cfg) -> None:
    events = _events([
        {"zone": "DOM", "project_name": "a", "event_date": "2019-03", "mw": 2000.0,
         "status": "energized", "source_url": "https://example.test/a", "source_note": "t"},
    ])
    built = build_treatment_panel(cfg, events)
    others = built[built["zone"] != "DOM"]
    assert others["treatment_cohort"].isna().all()
    # "Never treated" is not established for these zones -- nothing was looked
    # for and nothing was found, so their status is unknown, not untreated.
    assert others["treated_post"].isna().all()
    assert (others["value_status"] == "missing").all()


# --- the shipped panel -----------------------------------------------------


def test_shipped_panel_treatment_is_monotone(panel) -> None:
    if panel["dc_load_gw_energized"].notna().sum() == 0:
        pytest.skip(
            "treatment unavailable: dc_load_events.csv holds no curated events, so the "
            "panel's treatment columns are missing by design"
        )
    ordered = panel.sort_values(["zone", "time_idx"])
    diffs = ordered.groupby("zone")["dc_load_gw_energized"].diff().dropna()
    assert (diffs >= -1e-9).all()


def test_treatment_is_missing_not_zero_when_unavailable(panel) -> None:
    """Zero would assert no data center energized in PJM in eleven years."""
    if panel["dc_load_gw"].notna().any():
        pytest.skip("treatment is available")
    assert panel["dc_load_gw"].isna().all()
    assert panel["treated_post"].isna().all()
    assert not panel["row_estimable"].any()
