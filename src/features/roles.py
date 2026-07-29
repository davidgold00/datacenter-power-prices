"""The causal-role registry: the single source of truth for the control set.

`data/reference/causal_roles.csv` classifies every candidate variable as a
confounder, mediator, collider, outcome, treatment, instrument, key, or meta,
each with a written rationale. The control set `X` used by every downstream
estimator is defined here as *exactly* the variables with `role == confounder`.

Nothing downstream should ever hand-assemble a list of controls. Assembling `X`
from this file means a bad control cannot enter the model without someone first
writing down, in `causal_roles.csv`, why a mediator is a confounder --
a claim `tests/test_no_bad_controls.py` then refuses.

See docs/dag.md for the reasoning behind each classification.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.utils.config import REPO_ROOT, Config

CONFOUNDER = "confounder"
FORBIDDEN_IN_X = ("mediator", "collider", "outcome", "treatment", "instrument")
VALID_ROLES = (CONFOUNDER, *FORBIDDEN_IN_X, "key", "meta")


@dataclass(frozen=True)
class CausalRoles:
    """Read-only view over the roles table."""

    table: pd.DataFrame
    path: Path

    @classmethod
    def load(cls, cfg: Config) -> CausalRoles:
        rel = cfg.get("panel_build.causal_roles", "data/reference/causal_roles.csv")
        path = REPO_ROOT / rel
        if not path.exists():
            raise FileNotFoundError(
                f"{path} is missing. The control set cannot be derived without it; "
                f"see docs/dag.md."
            )
        table = pd.read_csv(path)
        missing = {"variable", "role", "rationale"} - set(table.columns)
        if missing:
            raise ValueError(f"{path} is missing required columns: {sorted(missing)}")

        unknown = sorted(set(table["role"]) - set(VALID_ROLES))
        if unknown:
            raise ValueError(f"{path} uses undeclared roles: {unknown}")
        dupes = table.loc[table["variable"].duplicated(), "variable"].tolist()
        if dupes:
            raise ValueError(f"{path} classifies these variables more than once: {dupes}")
        blank = table.loc[table["rationale"].isna() | (table["rationale"] == ""), "variable"]
        if len(blank):
            raise ValueError(
                f"{path}: every variable needs a rationale; missing for {blank.tolist()}"
            )

        # `in_x` is redundant with `role` by construction. It exists so the file
        # is readable on its own, and disagreement between the two means someone
        # edited one without the other.
        if "in_x" in table.columns:
            flagged = set(table.loc[table["in_x"].astype(bool), "variable"])
            derived = set(table.loc[table["role"] == CONFOUNDER, "variable"])
            if flagged != derived:
                raise ValueError(
                    f"{path}: in_x disagrees with role for "
                    f"{sorted(flagged.symmetric_difference(derived))}"
                )
        return cls(table=table, path=path)

    # -- the sets --------------------------------------------------------
    def variables(self, role: str) -> list[str]:
        return self.table.loc[self.table["role"] == role, "variable"].tolist()

    @property
    def control_set(self) -> list[str]:
        """`X`. The only legitimate way to obtain a control set in this project."""
        return self.variables(CONFOUNDER)

    @property
    def treatment(self) -> list[str]:
        return self.variables("treatment")

    @property
    def outcomes(self) -> list[str]:
        return self.variables("outcome")

    @property
    def mediators(self) -> list[str]:
        return self.variables("mediator")

    @property
    def colliders(self) -> list[str]:
        return self.variables("collider")

    @property
    def forbidden(self) -> list[str]:
        """Everything that must never appear in `X`."""
        return sorted(
            self.table.loc[self.table["role"].isin(FORBIDDEN_IN_X), "variable"].tolist()
        )

    def role_of(self, variable: str) -> str:
        row = self.table.loc[self.table["variable"] == variable, "role"]
        if row.empty:
            raise KeyError(
                f"{variable} has no entry in {self.path.name}. Classify it there "
                f"(with a rationale) before using it."
            )
        return str(row.iloc[0])

    def rationale_of(self, variable: str) -> str:
        row = self.table.loc[self.table["variable"] == variable, "rationale"]
        return str(row.iloc[0]) if len(row) else ""

    def available_control_set(self, panel: pd.DataFrame) -> list[str]:
        """`X` restricted to columns the panel actually carries.

        A confounder that failed to land upstream is a coverage gap, reported by
        the caller -- never quietly swapped for a mediator.
        """
        return [c for c in self.control_set if c in panel.columns]

    def audit(self, columns: list[str]) -> pd.DataFrame:
        """Which panel columns are unclassified, and which classified ones are absent."""
        known = set(self.table["variable"])
        rows = [
            {"variable": c, "issue": "in panel but unclassified"}
            for c in columns
            if c not in known and not c.endswith(("_imputed", "_source_vintage"))
        ]
        rows += [
            {"variable": v, "issue": "classified but absent from panel"}
            for v in self.table["variable"]
            if v not in set(columns)
        ]
        return pd.DataFrame(rows, columns=["variable", "issue"])


def control_set(cfg: Config) -> list[str]:
    """Shorthand for the one thing most callers want."""
    return CausalRoles.load(cfg).control_set
