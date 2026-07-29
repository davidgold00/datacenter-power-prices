"""Unit tests for Phase 3 panel joins and downstream estimability gates."""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.base import redact_secrets
from src.features.panel_build import PanelJoinError, safe_join, weighted_to_units
from src.models.dml import configured_confounders
from src.models.workflow import estimability_reason
from src.utils.config import load_config


def _crosswalk() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "unit": ["DOM", "DOM"],
            "state": ["VA", "NC"],
            "pop_weight": [0.75, 0.25],
        }
    )


def test_state_values_are_aggregated_with_crosswalk_weights() -> None:
    values = pd.DataFrame(
        {
            "period": ["2020-01", "2020-01"],
            "stateid": ["VA", "NC"],
            "price": [100.0, 200.0],
        }
    )
    result = weighted_to_units(
        values,
        _crosswalk(),
        value_keys=["stateid"],
        value_columns=["price"],
        crosswalk_keys=["state"],
    )
    assert result.loc[0, "price"] == pytest.approx(125.0)


def test_weights_are_renormalized_over_reporting_states() -> None:
    """A state that did not report must not silently shrink the blend.

    Without renormalization, a month where North Carolina is missing would
    return 0.75 x 100 = 75 -- a 25% understatement dressed up as a real price.
    """
    values = pd.DataFrame({"period": ["2020-01"], "stateid": ["VA"], "price": [100.0]})
    result = weighted_to_units(
        values,
        _crosswalk(),
        value_keys=["stateid"],
        value_columns=["price"],
        crosswalk_keys=["state"],
        coverage_name="weight_coverage",
    )
    assert result.loc[0, "price"] == pytest.approx(100.0)
    # ...and the partial coverage is reported rather than hidden.
    assert result.loc[0, "weight_coverage"] == pytest.approx(0.75)


def test_a_duplicated_join_key_fails_loudly() -> None:
    """A many-to-many merge multiplies rows and corrupts every later mean."""
    spine = pd.DataFrame({"unit": ["DOM"], "period": ["2020-01"], "x": [1.0]})
    duplicated = pd.DataFrame(
        {"unit": ["DOM", "DOM"], "period": ["2020-01", "2020-01"], "y": [1.0, 2.0]}
    )
    with pytest.raises(PanelJoinError, match="duplicate rows"):
        safe_join(spine, duplicated, on=["unit", "period"], label="test")


def test_a_clean_join_preserves_the_spine() -> None:
    spine = pd.DataFrame({"unit": ["DOM"], "period": ["2020-01"]})
    right = pd.DataFrame({"unit": ["DOM"], "period": ["2020-01"], "y": [1.0]})
    joined = safe_join(spine, right, on=["unit", "period"], label="ok")
    assert len(joined) == len(spine)
    assert joined.loc[0, "y"] == 1.0


def test_configured_confounder_blocks_agree_with_the_roles_file() -> None:
    """conf/config.yaml must not be able to smuggle a control past causal_roles."""
    from src.features.roles import CausalRoles

    cfg = load_config()
    names = configured_confounders(cfg)
    assert names, "the confounder blocks are empty"
    assert set(names) <= set(CausalRoles.load(cfg).control_set)


def test_empty_realized_treatment_is_reported_not_estimated() -> None:
    panel = pd.DataFrame(
        {
            "retail_price_usd_mwh": [100.0, 110.0],
            "dc_load_gw": [0.0, 0.0],
            "treated_post": [0, 0],
        }
    )
    reason = estimability_reason(panel, outcome="retail_price_usd_mwh")
    assert reason is not None
    assert "no variation" in reason


def test_missing_outcome_is_reported() -> None:
    panel = pd.DataFrame(
        {
            "retail_price_usd_mwh": [float("nan"), float("nan")],
            "dc_load_gw": [0.0, 1.0],
            "treated_post": [0, 1],
        }
    )
    assert estimability_reason(panel, outcome="retail_price_usd_mwh") == (
        "outcome retail_price_usd_mwh is unavailable"
    )


def test_api_credentials_are_redacted_from_log_text() -> None:
    message = (
        "failed https://example.test/data?api_key=secret-value&offset=0 "
        "and https://example.test/data?subscription-key=other-secret"
    )
    redacted = redact_secrets(message)
    assert "secret-value" not in redacted
    assert "other-secret" not in redacted
    assert redacted.count("[REDACTED]") == 2
