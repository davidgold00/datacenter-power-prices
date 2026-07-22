"""Config loading and CLI plumbing shared by every module.

Everything tunable lives in conf/config.yaml. Code reads it; code does not
hardcode dates, zones, thresholds, or learner params.
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Config:
    """Dot/bracket-accessible view of conf/config.yaml, plus path helpers."""

    raw: dict[str, Any]
    path: Path

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    def get(self, dotted: str, default: Any = None) -> Any:
        """Fetch a nested value by dotted path, e.g. cfg.get('estimation.n_folds')."""
        node: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    # --- path helpers: always absolute, always created on demand -----------
    def dir(self, name: str) -> Path:
        """Resolve a configured directory (raw/processed/tables/figures/reports)."""
        rel = self.get(f"paths.{name}")
        if rel is None:
            raise KeyError(f"paths.{name} is not defined in {self.path}")
        out = REPO_ROOT / rel
        out.mkdir(parents=True, exist_ok=True)
        return out

    def table(self, filename: str) -> Path:
        return self.dir("tables") / filename

    def figure(self, filename: str) -> Path:
        return self.dir("figures") / filename


def load_config(path: str | Path = "conf/config.yaml") -> Config:
    """Load YAML config and .env (so API keys are available to ingest modules)."""
    load_dotenv(REPO_ROOT / ".env")
    p = Path(path)
    if not p.is_absolute():
        p = REPO_ROOT / p
    with p.open() as fh:
        raw = yaml.safe_load(fh)
    return Config(raw=raw, path=p)


def require_env(var: str, *, signup_url: str = "") -> str:
    """Fetch a required API key, failing loudly rather than silently degrading.

    We never fabricate data when a key is missing -- callers catch this and fall
    back to a documented bulk CSV, logging the gap for the final report.
    """
    val = os.environ.get(var, "").strip()
    if not val:
        hint = f" Get one at {signup_url}." if signup_url else ""
        raise RuntimeError(f"Missing required environment variable {var}.{hint} See .env.example.")
    return val


def base_parser(description: str) -> argparse.ArgumentParser:
    """Standard CLI: every module takes --config."""
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--config", default="conf/config.yaml", help="path to config.yaml")
    return ap
