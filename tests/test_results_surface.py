"""The results surface must be generated, traceable, and honest about missing estimates."""

from __future__ import annotations

import pandas as pd
import pytest

from src.report.build_results import STANDING_CLAIMS, main_estimates, predictions
from src.utils.config import REPO_ROOT, load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config("conf/config.yaml")


def test_main_estimates_has_one_primary_and_reasons_for_every_non_estimate(cfg):
    me = main_estimates(cfg)
    if me.empty:
        pytest.skip("no estimate tables yet; run `make estimate`")
    assert (me["role"] == "primary").sum() <= 1
    missing = me[me["status"] == "not_estimable"]
    assert (missing["reason"].astype(str).str.len() > 20).all(), "a not_estimable row has no reason"
    est = me[me["status"].isin(["estimated", "underpowered"])]
    assert est["estimate"].notna().all()


def test_predictions_are_tidy_and_cate_is_honest(cfg):
    pred = predictions(cfg)
    assert set(["series", "zone", "period", "value", "unit", "status", "reason", "source_table"]) <= set(pred.columns)
    cate = pred[pred["series"] == "cate"]
    assert len(cate) >= 1
    if (cate["status"] == "not_estimable").any():
        assert cate.loc[cate["status"] == "not_estimable", "reason"].str.len().gt(10).all()
        assert cate.loc[cate["status"] == "not_estimable", "value"].isna().all()


def test_every_ledger_artifact_exists():
    path = REPO_ROOT / "findings_ledger.csv"
    if not path.exists():
        pytest.skip("findings_ledger.csv not built; run `make results`")
    ledger = pd.read_csv(path)
    missing = []
    for artifacts in ledger["artifact"]:
        for a in str(artifacts).split(";"):
            a = a.strip()
            if a and not (REPO_ROOT / a).exists():
                missing.append(a)
    assert not missing, f"ledger cites artifacts that do not exist: {sorted(set(missing))}"


def test_standing_claims_cite_real_files():
    for claim in STANDING_CLAIMS:
        for a in claim["artifact"].split(";"):
            assert (REPO_ROOT / a.strip()).exists(), f"{claim['claim']!r} cites missing {a.strip()}"


def test_results_md_states_the_estimate_status_up_front():
    path = REPO_ROOT / "RESULTS.md"
    if not path.exists():
        pytest.skip("RESULTS.md not built")
    text = path.read_text()
    head = text.split("## The two caveats")[0] if "## The two caveats" in text else text[:3000]
    assert ("not distinguishable from zero" in head) or ("No real-data effect is estimated yet" in head)
    assert "results/tables/" in head
