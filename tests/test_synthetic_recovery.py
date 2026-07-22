"""Acceptance test for the Phase 1 known-effect recovery gate."""

from __future__ import annotations

import pytest

from src.utils.config import load_config
from src.validation.synthetic_data_check import run_validation


@pytest.mark.slow
def test_estimators_recover_their_known_targets() -> None:
    run = run_validation(load_config())
    required = run.table[run.table["acceptance_role"] == "required"]

    assert set(required["estimator"]) == {
        "DoubleMLPLR (LightGBM)",
        "Gardner DID2S",
        "Classic synthetic control",
    }
    assert required["covered_95"].all()
