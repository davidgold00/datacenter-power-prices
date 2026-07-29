"""The no-bad-controls guard. This is the point of Phase 3.

Controlling for a mediator blocks the causal path being measured and biases the
effect toward zero; controlling for a collider manufactures an association from
nothing. Both are easy to do by accident and invisible in the output -- a
mediator-contaminated estimate looks *better* than the honest one, with tighter
standard errors and a tidier story.

So the control set is not a list anyone types. It is derived from
`data/reference/causal_roles.csv`, and these tests refuse the derivation if a
mediator, collider, outcome or treatment has found its way in.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.features.roles import CONFOUNDER, FORBIDDEN_IN_X, CausalRoles
from src.utils.config import REPO_ROOT, load_config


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


# --- the guard itself ------------------------------------------------------


def test_control_set_contains_no_mediator_or_collider(roles) -> None:
    """THE test this phase exists for."""
    forbidden = set(roles.forbidden)
    offenders = sorted(set(roles.control_set) & forbidden)
    assert not offenders, (
        f"{offenders} are tagged mediator/collider/outcome/treatment but appear in X. "
        f"Controlling for them changes the estimand -- see docs/dag.md."
    )


def test_control_set_is_exactly_the_confounder_role(roles) -> None:
    derived = roles.table.loc[roles.table["role"] == CONFOUNDER, "variable"].tolist()
    assert roles.control_set == derived


def test_system_load_is_a_mediator_at_every_lag(roles) -> None:
    """The single most consequential classification in the study.

    A data center *is* load, so conditioning on realized load blocks the channel
    being measured. Cumulative treatment makes lagged load post-treatment too,
    which is why no lag of it may be rehabilitated as a control.
    """
    assert roles.role_of("sysload_total_mwh") == "mediator"
    assert roles.role_of("sysload_peak_mw") == "mediator"
    lagged = [c for c in roles.control_set if "sysload" in c or "total_system_load" in c]
    assert not lagged, f"a lag of system load entered X: {lagged}"


def test_realized_generation_shares_are_mediators(roles) -> None:
    """Dispatch responds to load, and load contains the treatment."""
    for share in ("gen_share_gas", "gen_share_coal", "gen_share_nuclear", "gen_share_renewable"):
        assert roles.role_of(share) == "mediator"


def test_wholesale_price_is_never_a_control(roles) -> None:
    """LMP is the channel carrying data-center load into retail bills."""
    for column in ("lmp_da_usd_mwh", "capacity_price_usd_mwday", "congestion_price_da"):
        assert column not in roles.control_set
        assert roles.role_of(column) in ("outcome", "mediator")


def test_installed_capacity_is_a_confounder_but_realized_is_not(roles) -> None:
    """The distinction the whole capacity-mix ingestion exists to make."""
    assert roles.role_of("installed_gas_capacity_share") == CONFOUNDER
    assert roles.role_of("gen_share_gas") == "mediator"


def test_every_forbidden_role_is_rejected_by_name(roles) -> None:
    for role in FORBIDDEN_IN_X:
        for variable in roles.variables(role):
            assert variable not in roles.control_set


# --- the registry stays honest --------------------------------------------


def test_every_variable_has_a_rationale(roles) -> None:
    blank = roles.table[roles.table["rationale"].fillna("").str.len() < 20]
    assert blank.empty, f"rationales too thin to be arguments: {blank['variable'].tolist()}"


def test_known_colliders_are_recorded(roles) -> None:
    """Concrete colliders in this dataset, not hypothetical ones."""
    assert roles.role_of("n_events_cumulative") == "collider"
    assert roles.role_of("retail_sales_mwh") == "collider"


def test_a_mediator_cannot_be_smuggled_in(cfg, tmp_path) -> None:
    """Editing the CSV to relabel a mediator must fail the guard, not pass it."""
    roles = CausalRoles.load(cfg)
    tampered = roles.table.copy()
    tampered.loc[tampered["variable"] == "sysload_total_mwh", "role"] = CONFOUNDER
    smuggled = CausalRoles(table=tampered, path=tmp_path / "tampered.csv")
    assert "sysload_total_mwh" in smuggled.control_set
    # ...and the guard above is what catches it:
    assert set(smuggled.control_set) & set(roles.forbidden)


# --- the panel agrees with the registry -----------------------------------


def test_panel_columns_are_all_classified(roles, panel) -> None:
    audit = roles.audit(list(panel.columns))
    unclassified = audit[audit["issue"] == "in panel but unclassified"]["variable"].tolist()
    assert not unclassified, (
        f"{unclassified} are in the panel with no entry in causal_roles.csv. "
        f"Classify them (with a rationale) before anything can use them."
    )


def test_available_control_set_is_a_subset_of_the_declared_one(roles, panel) -> None:
    available = roles.available_control_set(panel)
    assert set(available) <= set(roles.control_set)
    assert all(column in panel.columns for column in available)
