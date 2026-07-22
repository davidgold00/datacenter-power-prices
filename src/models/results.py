"""Typed result containers shared by estimators and validation code."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Estimate:
    """One scalar estimate with a two-sided 95% confidence interval."""

    estimator: str
    estimand: str
    estimate: float
    std_error: float
    ci_low: float
    ci_high: float

    def covers(self, value: float) -> bool:
        """Return whether the reported interval contains ``value``."""
        return self.ci_low <= value <= self.ci_high

    def as_dict(self) -> dict[str, str | float]:
        """Return a serialization-friendly representation."""
        return asdict(self)
