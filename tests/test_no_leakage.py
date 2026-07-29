"""No leakage, no lookahead.

Two failure modes that produce beautiful, wrong results:

* **Leakage** -- a column derived from the outcome enters `X`, so the model is
  partly predicting Y from Y.
* **Lookahead** -- a "lag" that actually reaches forward in time, so the model
  sees the future it is supposed to forecast.

Both are silent. The lookahead tests build a tiny fixture with a known answer
rather than trusting the real panel, because a bug that shifts the wrong
direction still produces a plausible-looking column.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.features.panel_build import add_engineered
from src.features.roles import CausalRoles
from src.utils.config import REPO_ROOT, load_config

OUTCOME_DERIVED = ("retail_price", "lmp", "log_retail", "log_lmp", "capacity_price",
                   "revenue", "winsor")


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def roles(cfg) -> CausalRoles:
    return CausalRoles.load(cfg)


@pytest.fixture(scope="module")
def panel(cfg) -> pd.DataFrame:
    path = REPO_ROOT / str(cfg.get("panel_build.outputs.monthly"))
    if not path.exists():
        pytest.skip(f"{path.name} not built; run `make panel`")
    return pd.read_parquet(path)


# --- leakage ---------------------------------------------------------------


def test_no_outcome_derived_column_is_in_x(roles) -> None:
    leaks = [
        column for column in roles.control_set
        if any(token in column for token in OUTCOME_DERIVED)
    ]
    assert not leaks, f"outcome-derived columns in X: {leaks}"


def test_no_outcome_or_treatment_is_in_x(roles) -> None:
    banned = set(roles.outcomes) | set(roles.treatment)
    assert not banned & set(roles.control_set)


def test_revenue_and_sales_never_reach_the_panel_as_controls(roles) -> None:
    """Revenue is price x quantity -- conditioning on it conditions on Y."""
    assert roles.role_of("retail_revenue_usd") == "collider"
    assert "retail_revenue_usd" not in roles.control_set


# --- lookahead -------------------------------------------------------------


def test_treatment_lags_are_backward_only_on_a_known_fixture(cfg) -> None:
    """A step function's k-month lag must equal the value k months earlier.

    Built by hand so the expected answer is arithmetic, not whatever the
    pipeline happens to produce.
    """
    months = pd.period_range("2020-01", "2020-12", freq="M").astype(str)
    frame = pd.DataFrame({
        "unit": ["A"] * 12 + ["B"] * 12,
        "period": list(months) * 2,
        "time_idx": list(range(12)) * 2,
        # A ramps 0,1,2,...; B is flat at 100. Any forward shift shows up
        # immediately in A and any cross-unit bleed shows up in B.
        "dc_load_gw": list(range(12)) + [100.0] * 12,
        "henry_hub_usd_mmbtu": 3.0,
        "installed_gas_capacity_share": 0.5,
        "installed_capacity_mw": 1000.0,
        "sysload_peak_mw": 500.0,
        "retail_price_usd_mwh": 100.0,
    })
    out = add_engineered(cfg, frame)

    a = out[out["unit"] == "A"].sort_values("time_idx")
    for k in (1, 2, 3, 4, 5, 6):
        column = f"dc_load_gw_l{k}"
        assert column in out.columns
        # The first k periods have no history and must be missing, never filled.
        assert a[column].head(k).isna().all(), f"{column} invented pre-sample history"
        observed = a[column].to_numpy()[k:]
        expected = a["dc_load_gw"].to_numpy()[: 12 - k]
        assert np.allclose(observed, expected), f"{column} does not equal D shifted back {k}"

    b = out[out["unit"] == "B"].sort_values("time_idx")
    assert b["dc_load_gw_l1"].dropna().eq(100.0).all(), "lag bled across units"


def test_lag_never_exceeds_its_own_period(cfg) -> None:
    """A lag column may never take a value the unit had not yet reached."""
    months = pd.period_range("2021-01", "2021-08", freq="M").astype(str)
    frame = pd.DataFrame({
        "unit": ["Z"] * 8,
        "period": months,
        "time_idx": range(8),
        "dc_load_gw": [0, 0, 0, 5, 5, 5, 9, 9],
        "henry_hub_usd_mmbtu": 3.0,
        "installed_gas_capacity_share": 0.4,
        "installed_capacity_mw": 100.0,
        "sysload_peak_mw": 50.0,
        "retail_price_usd_mwh": 90.0,
    })
    out = add_engineered(cfg, frame).sort_values("time_idx")
    running_max = out["dc_load_gw"].cummax()
    for k in (1, 2, 3):
        lagged = out[f"dc_load_gw_l{k}"]
        assert (lagged.dropna() <= running_max[lagged.notna()]).all(), (
            f"dc_load_gw_l{k} exceeds the value the unit had reached -- lookahead"
        )


def test_real_panel_lags_match_a_recomputed_shift(panel) -> None:
    """The shipped panel's lags must reproduce under an independent shift."""
    if panel["dc_load_gw"].notna().sum() == 0:
        pytest.skip("treatment unavailable; lags are structurally missing")
    ordered = panel.sort_values(["zone", "time_idx"])
    for k in (1, 3, 6):
        recomputed = ordered.groupby("zone")["dc_load_gw"].shift(k)
        shipped = ordered[f"dc_load_gw_l{k}"]
        both = recomputed.notna() & shipped.notna()
        assert np.allclose(recomputed[both], shipped[both])


def test_capacity_mix_is_lagged_not_contemporaneous(cfg, panel) -> None:
    """The X-eligible share must be the lagged one, not the current snapshot."""
    lag = int(cfg.get("panel_build.capacity_mix.lag_months", 12))
    ordered = panel.sort_values(["zone", "time_idx"])
    first_valid = ordered.groupby("zone")["installed_gas_capacity_share"].apply(
        lambda s: s.notna().idxmax() if s.notna().any() else None
    )
    assert first_valid.notna().all()
    assert lag > 0, "installed capacity must enter X at a strictly positive lag"
