"""Panel key integrity and spine completeness.

A duplicate (zone, period) turns every downstream mean into a weighted average
of an arbitrary number of copies, and a hole in the spine turns a missing value
into an absent row -- which reads as "nothing to see" rather than "no data".
Both must fail here.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.utils.config import REPO_ROOT, load_config

pytestmark = pytest.mark.usefixtures("panel")


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def panel(cfg) -> pd.DataFrame:
    path = REPO_ROOT / str(cfg.get("panel_build.outputs.monthly"))
    if not path.exists():
        pytest.skip(f"{path.name} not built; run `make panel`")
    return pd.read_parquet(path)


def test_zone_period_is_unique(panel) -> None:
    dupes = panel[panel.duplicated(["zone", "period"], keep=False)]
    assert dupes.empty, f"{len(dupes)} duplicate (zone, period) rows:\n{dupes.head()}"


def test_spine_is_complete(cfg, panel) -> None:
    """Every configured unit exists in every configured month."""
    months = pd.period_range(
        str(cfg.get("data.window.start")), str(cfg.get("data.window.end")), freq="M"
    ).astype(str)
    zones = sorted(panel["zone"].unique())
    expected = {(z, m) for z in zones for m in months}
    actual = set(zip(panel["zone"], panel["period"]))
    missing = expected - actual
    assert not missing, f"{len(missing)} spine cells absent, e.g. {sorted(missing)[:5]}"
    assert len(panel) == len(expected)


def test_every_configured_unit_is_present(cfg, panel) -> None:
    configured = set(cfg.get("markets.pjm_zones", [])) | set(cfg.get("markets.donor_bas", []))
    present = set(panel["zone"])
    assert not configured - present, f"units missing from the panel: {configured - present}"


def test_period_is_month_start_strings(panel) -> None:
    assert panel["period"].str.match(r"^\d{4}-\d{2}$").all()


def test_time_index_is_dense_and_ordered_within_zone(panel) -> None:
    """time_idx must step by exactly 1 -- lags depend on it having no gaps."""
    for zone, group in panel.sort_values("time_idx").groupby("zone"):
        steps = group["time_idx"].diff().dropna().unique()
        assert set(steps) <= {1}, f"{zone} has non-unit steps in time_idx: {steps}"
