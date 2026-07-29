"""Unit and range sanity for the assembled panel.

The rule throughout: **flag extremes, do not drop them.** The 2021 winter storm
and the 2022 gas spike produced genuinely extreme prices, and a test that
rejects them would be rejecting the signal the study is about. What these tests
catch is a unit error -- cents where dollars belong, MW where GW belong, a share
that is really a percentage -- which shows up as an order-of-magnitude shift,
not as a spike in one month.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.utils.config import REPO_ROOT, load_config

# Wide bands. A real US retail price has never been outside these; a cents/kWh
# series read as $/MWh would sit near 15, and a $/kWh series near 0.15.
RETAIL_BAND = (40.0, 600.0)
LMP_BAND = (-200.0, 4000.0)
CAPACITY_PRICE_BAND = (0.0, 1000.0)


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def panel(cfg) -> pd.DataFrame:
    path = REPO_ROOT / str(cfg.get("panel_build.outputs.monthly"))
    if not path.exists():
        pytest.skip(f"{path.name} not built; run `make panel`")
    return pd.read_parquet(path)


def _series(panel: pd.DataFrame, column: str) -> pd.Series:
    if column not in panel.columns:
        pytest.skip(f"{column} not in the panel")
    values = pd.to_numeric(panel[column], errors="coerce").dropna()
    if values.empty:
        pytest.skip(f"{column} is unavailable")
    return values


def test_retail_price_is_dollars_per_mwh(panel) -> None:
    values = _series(panel, "retail_price_usd_mwh")
    lo, hi = RETAIL_BAND
    outside = values[(values < lo) | (values > hi)]
    assert outside.empty, (
        f"{len(outside)} retail prices outside ${lo}-${hi}/MWh "
        f"(min {values.min():.1f}, max {values.max():.1f}) -- suspect a unit error"
    )
    # A cents/kWh series would have a median near 15, not near 130.
    assert values.median() > 50, f"median {values.median():.1f} looks like cents/kWh"


def test_extreme_prices_are_kept_not_dropped(panel) -> None:
    """The 2021 and 2022 episodes must still be in the headline series."""
    values = _series(panel, "retail_price_usd_mwh")
    assert values.max() > values.quantile(0.99), "the upper tail has been truncated"
    if "retail_price_usd_mwh_winsor" in panel.columns:
        winsor = pd.to_numeric(panel["retail_price_usd_mwh_winsor"], errors="coerce").dropna()
        assert winsor.max() < values.max(), (
            "the winsorized column is not actually winsorized"
        )


def test_lmp_band(panel) -> None:
    values = _series(panel, "lmp_da_usd_mwh")
    lo, hi = LMP_BAND
    assert values.between(lo, hi).all()


def test_capacity_price_band(panel) -> None:
    values = _series(panel, "capacity_price_usd_mwday")
    lo, hi = CAPACITY_PRICE_BAND
    assert values.between(lo, hi).all()


def test_degree_days_are_non_negative(panel) -> None:
    for column in ("cooling_degree_days", "heating_degree_days"):
        values = _series(panel, column)
        assert (values >= 0).all(), f"{column} has negative values"
        assert values.max() < 3000, f"{column} max {values.max():.0f} is implausible"


def test_capacity_shares_are_fractions_summing_to_one(cfg, panel) -> None:
    groups = list(cfg.get("panel_build.capacity_mix.shares", []))
    columns = [f"installed_{g}_capacity_share" for g in groups]
    present = [c for c in columns if c in panel.columns]
    if not present:
        pytest.skip("installed capacity shares unavailable")

    for column in present:
        values = pd.to_numeric(panel[column], errors="coerce").dropna()
        assert values.between(0.0, 1.0).all(), f"{column} is outside [0, 1] -- percentage?"

    # The lagged shares are what enter X; the `_current` columns are the raw
    # snapshot decomposition and are the ones that must sum to exactly 1.
    current = [f"{c}_current" for c in present if f"{c}_current" in panel.columns]
    check = current or present
    complete = panel[check].notna().all(axis=1)
    if complete.any():
        sums = panel.loc[complete, check].sum(axis=1)
        tol = float(cfg.get("panel_build.capacity_mix.sum_tolerance", 1e-3))
        assert (sums - 1.0).abs().max() < tol, (
            f"capacity shares sum to {sums.min():.4f}-{sums.max():.4f}, not 1"
        )


def test_installed_capacity_is_positive(panel) -> None:
    values = _series(panel, "installed_capacity_mw")
    assert (values > 0).all(), "a zone with zero installed capacity is a mapping bug"


def test_non_positive_system_load_is_flagged_not_hidden(panel) -> None:
    """EIA-930 publishes the occasional impossible demand month.

    The policy is flag-don't-drop, so the requirement is not that no such value
    exists -- it does, LGEE 2021-05 -- but that every one of them carries the
    flag. A silently deleted value is worse than a flagged bad one.
    """
    values = _series(panel, "sysload_total_mwh")
    bad = values[values <= 0]
    if bad.empty:
        return
    assert "sysload_total_mwh_implausible" in panel.columns, (
        "non-positive system load is present with no flag column"
    )
    flagged = panel.loc[bad.index, "sysload_total_mwh_implausible"].eq(True)
    assert flagged.all(), f"{int((~flagged).sum())} non-positive load rows are unflagged"


def test_treatment_is_non_negative_gw(cfg, panel) -> None:
    column = str(cfg.get("treatment.continuous_col", "dc_load_gw"))
    if panel[column].notna().sum() == 0:
        pytest.skip("treatment unavailable")
    values = pd.to_numeric(panel[column], errors="coerce").dropna()
    assert (values >= 0).all()
    # GW, not MW: a mis-scaled series would put PJM's total in the thousands.
    assert values.max() < 100, f"max {values.max():.1f} looks like MW, not GW"


def test_henry_hub_is_dollars_per_mmbtu(panel) -> None:
    values = _series(panel, "henry_hub_usd_mmbtu")
    assert values.between(0.5, 30.0).all(), (
        f"Henry Hub outside $0.50-$30/MMBtu (min {values.min():.2f}, max {values.max():.2f})"
    )


def test_gas_cost_exposure_is_the_declared_product(panel) -> None:
    both = panel[["henry_hub_usd_mmbtu", "installed_gas_capacity_share"]].notna().all(axis=1)
    if not both.any():
        pytest.skip("inputs unavailable")
    expected = (
        panel.loc[both, "henry_hub_usd_mmbtu"] * panel.loc[both, "installed_gas_capacity_share"]
    )
    assert (panel.loc[both, "gas_cost_exposure"] - expected).abs().max() < 1e-9
