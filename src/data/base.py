"""Shared ingestion infrastructure. Every source module subclasses `BaseFetcher`.

The contract each source honors:

* ``fetch(refresh=False)`` writes **immutable** raw output to ``data/raw/<source>/``
  with a sidecar ``*.manifest.json`` recording endpoint, params, UTC timestamp,
  row count, and any dtype coercion applied to make the payload storable.
* ``load()`` reads the cached raw, standardizes it, and validates it against an
  explicit ``pandera`` schema. Schema drift fails loudly rather than silently
  propagating into the panel.
* Re-running is idempotent: a cached chunk is never re-fetched unless
  ``refresh=True``, so a partially completed bulk pull resumes where it stopped.

Nothing here fabricates or imputes. A source that cannot be fetched raises
`MissingCredential` or records a gap, and the gap surfaces in
``results/tables/data_coverage.md``.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

import pandas as pd
import pandera.pandas as pa
import requests
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from src.utils.config import REPO_ROOT, Config
from src.utils.logging import get_logger

LOG = get_logger(__name__)

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class MissingCredential(RuntimeError):
    """A required API key is absent. Never degrade silently -- name the variable."""


class RetryableHTTPError(RuntimeError):
    """Transient HTTP failure (429/5xx) that tenacity should back off and retry."""


class SchemaDrift(AssertionError):
    """A source's live payload no longer matches its declared schema."""


# ---------------------------------------------------------------------------
# Logging to logs/ingest.log
# ---------------------------------------------------------------------------

_file_handler_installed = False


def ingest_logger(cfg: Config, name: str):
    """Logger that tees to stdout and to the configured ingest log file."""
    global _file_handler_installed
    log = get_logger(name)
    if not _file_handler_installed:
        import logging

        path = REPO_ROOT / cfg.get("data.log_file", "logs/ingest.log")
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(path)
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)-28s | %(message)s")
        )
        logging.getLogger().addHandler(handler)
        _file_handler_installed = True
    return log


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


def require_key(env_var: str, signup_url: str = "") -> str:
    """Return an API key or raise naming the variable and where to get one."""
    val = os.environ.get(env_var, "").strip()
    if not val:
        hint = f" Register at {signup_url}." if signup_url else ""
        raise MissingCredential(
            f"Environment variable {env_var} is not set.{hint} "
            f"Copy .env.example to .env and fill it in."
        )
    return val


def has_key(env_var: str) -> bool:
    return bool(os.environ.get(env_var, "").strip())


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


class RateLimiter:
    """Minimum wall-clock spacing between calls to one API. Thread-safe."""

    def __init__(self, min_interval_s: float) -> None:
        self.min_interval_s = float(min_interval_s)
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last
            if elapsed < self.min_interval_s:
                time.sleep(self.min_interval_s - elapsed)
            self._last = time.monotonic()


# ---------------------------------------------------------------------------
# HTTP session with retry/backoff
# ---------------------------------------------------------------------------


_SECRET_QUERY = re.compile(
    r"(?i)([?&](?:api[_-]?key|subscription[_-]?key|token)=)[^&\s\"']+"
)


def redact_secrets(value: object) -> str:
    """Remove credential-bearing query values from exception and log text."""
    return _SECRET_QUERY.sub(r"\1[REDACTED]", str(value))


def _log_retry(state: RetryCallState) -> None:
    exc = state.outcome.exception() if state.outcome else None
    LOG.warning(
        "retry attempt %d after %.1fs | %s",
        state.attempt_number,
        state.idle_for,
        redact_secrets(exc),
    )


@dataclass
class ApiSession:
    """Requests session with polite rate limiting and exponential backoff.

    Retries only on the configured transient statuses. A 4xx that is not
    rate limiting (e.g. 401/403 bad key, 404 wrong route) fails immediately --
    those are bugs or credential problems, not congestion.
    """

    name: str
    timeout_s: float = 60.0
    max_attempts: int = 5
    backoff_initial_s: float = 2.0
    backoff_multiplier: float = 2.0
    backoff_max_s: float = 60.0
    retry_status: tuple[int, ...] = (408, 425, 429, 500, 502, 503, 504)
    user_agent: str = "datacenter-power-prices/0.1"
    min_interval_s: float = 0.0
    headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": self.user_agent, **self.headers})
        self._limiter = RateLimiter(self.min_interval_s)

    @classmethod
    def from_config(cls, cfg: Config, name: str, **overrides: Any) -> ApiSession:
        http = cfg.get("data.http", {}) or {}
        return cls(
            name=name,
            timeout_s=http.get("timeout_s", 60),
            max_attempts=http.get("max_attempts", 5),
            backoff_initial_s=http.get("backoff_initial_s", 2.0),
            backoff_multiplier=http.get("backoff_multiplier", 2.0),
            backoff_max_s=http.get("backoff_max_s", 60.0),
            retry_status=tuple(http.get("retry_status", (408, 425, 429, 500, 502, 503, 504))),
            user_agent=http.get("user_agent", "datacenter-power-prices/0.1"),
            **overrides,
        )

    def get(self, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        """GET with rate limiting and backoff. Raises on non-retryable errors."""

        @retry(
            retry=retry_if_exception_type(
                (RetryableHTTPError, requests.exceptions.ConnectionError, requests.exceptions.Timeout)
            ),
            stop=stop_after_attempt(self.max_attempts),
            wait=wait_exponential(
                multiplier=self.backoff_initial_s,
                exp_base=self.backoff_multiplier,
                max=self.backoff_max_s,
            ),
            before_sleep=_log_retry,
            reraise=True,
        )
        def _do() -> requests.Response:
            self._limiter.wait()
            try:
                resp = self._session.get(url, params=params, timeout=self.timeout_s)
            except requests.exceptions.Timeout as exc:
                raise requests.exceptions.Timeout(redact_secrets(exc)) from None
            except requests.exceptions.ConnectionError as exc:
                raise requests.exceptions.ConnectionError(redact_secrets(exc)) from None
            if resp.status_code in self.retry_status:
                raise RetryableHTTPError(
                    f"{self.name} {resp.status_code} on {resp.url.split('?')[0]}: "
                    f"{resp.text[:200]}"
                )
            try:
                resp.raise_for_status()
            except requests.exceptions.HTTPError:
                raise requests.exceptions.HTTPError(
                    f"{self.name} HTTP {resp.status_code} on {resp.url.split('?')[0]}"
                ) from None
            return resp

        return _do()

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.get(url, params=params).json()


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------


def paginate_offset(
    page_fn: Callable[[int, int], tuple[list[dict[str, Any]], int | None]],
    page_size: int,
    max_pages: int = 10_000,
) -> Iterator[list[dict[str, Any]]]:
    """Loop offset windows until the API's reported total is reached.

    `page_fn(offset, length)` returns `(rows, total)`. `total` may be None when
    an API does not report it, in which case pagination stops on a short page.
    Yields one page of rows at a time so callers can stream to disk.
    """
    offset = 0
    total: int | None = None
    for page in range(max_pages):
        rows, reported = page_fn(offset, page_size)
        if reported is not None:
            total = reported
        if not rows:
            return
        yield rows
        offset += len(rows)
        if total is not None and offset >= total:
            return
        if len(rows) < page_size:
            return
    raise RuntimeError(f"pagination exceeded {max_pages} pages at offset {offset}")


# ---------------------------------------------------------------------------
# Raw cache + manifests
# ---------------------------------------------------------------------------


@dataclass
class FetchManifest:
    """Provenance written beside every raw file. Raw is never modified in place."""

    source: str
    table: str
    endpoint: str
    params: dict[str, Any]
    fetched_at_utc: str
    n_rows: int
    columns: list[str]
    api_version: str | None = None
    coerced_columns: list[str] = field(default_factory=list)
    notes: str = ""

    @classmethod
    def now(cls, **kwargs: Any) -> FetchManifest:
        return cls(fetched_at_utc=datetime.now(UTC).isoformat(timespec="seconds"), **kwargs)

    def write(self, data_path: Path, suffix: str = ".manifest.json") -> Path:
        p = data_path.with_suffix(data_path.suffix + suffix)
        p.write_text(json.dumps(asdict(self), indent=2, default=str))
        return p


def manifest_for(data_path: Path, suffix: str = ".manifest.json") -> dict[str, Any] | None:
    p = data_path.with_suffix(data_path.suffix + suffix)
    if not p.exists():
        return None
    return json.loads(p.read_text())


def is_cached(data_path: Path, suffix: str = ".manifest.json") -> bool:
    """A chunk counts as cached only when both the data and its manifest exist.

    Requiring the manifest means a run interrupted mid-write is re-fetched
    rather than silently treated as complete.
    """
    return data_path.exists() and data_path.with_suffix(data_path.suffix + suffix).exists()


def write_raw(
    df: pd.DataFrame,
    path: Path,
    *,
    source: str,
    table: str,
    endpoint: str,
    params: dict[str, Any],
    api_version: str | None = None,
    notes: str = "",
    manifest_suffix: str = ".manifest.json",
) -> Path:
    """Persist a raw payload exactly as received, plus its manifest.

    Parquet cannot store ragged object columns. When a column will not serialize
    we cast that column to string and record it in `coerced_columns` -- the
    coercion is disclosed, never silent.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    coerced: list[str] = []

    if path.suffix == ".parquet":
        try:
            df.to_parquet(path, index=False)
        except Exception:
            safe = df.copy()
            for col in safe.columns:
                if safe[col].dtype == object:
                    safe[col] = safe[col].astype("string")
                    coerced.append(str(col))
            safe.to_parquet(path, index=False)
            LOG.warning("%s/%s: cast %d object columns to string for parquet", source, table, len(coerced))
    else:
        df.to_csv(path, index=False)

    FetchManifest.now(
        source=source,
        table=table,
        endpoint=endpoint,
        params=params,
        n_rows=int(len(df)),
        columns=[str(c) for c in df.columns],
        api_version=api_version,
        coerced_columns=coerced,
        notes=notes,
    ).write(path, manifest_suffix)
    return path


def read_raw(path: Path) -> pd.DataFrame:
    if path.suffix == ".parquet":
        return pd.read_parquet(path)
    return pd.read_csv(path)


# ---------------------------------------------------------------------------
# Coverage accounting
# ---------------------------------------------------------------------------


@dataclass
class CoverageRow:
    """One line of results/tables/data_coverage.md."""

    source: str
    table: str
    rows: int
    date_min: str
    date_max: str
    n_units: int
    unit_kind: str
    pct_missing_key: float
    key_column: str
    fetch_timestamp: str
    flags: str = ""
    notes: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Base fetcher
# ---------------------------------------------------------------------------


class BaseFetcher(ABC):
    """Interface every source module implements.

    Subclasses set `SOURCE_NAME`, `TABLE_NAME`, `SCHEMA`, and implement
    `fetch()` and `_read_cached()`.
    """

    SOURCE_NAME: str = "base"
    TABLE_NAME: str = "base"
    SCHEMA: pa.DataFrameSchema | None = None
    KEY_COLUMNS: tuple[str, ...] = ()
    VALUE_COLUMN: str = ""
    TIME_COLUMN: str = "period"
    UNIT_COLUMN: str = ""
    UNIT_KIND: str = ""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.log = ingest_logger(cfg, f"data.{self.SOURCE_NAME}")
        self.manifest_suffix = cfg.get("data.cache.manifest_suffix", ".manifest.json")

    # --- paths -----------------------------------------------------------
    @property
    def raw_dir(self) -> Path:
        rel = self.cfg.get(f"data.{self.SOURCE_NAME}.raw_dir", f"data/raw/{self.SOURCE_NAME}")
        p = REPO_ROOT / rel
        p.mkdir(parents=True, exist_ok=True)
        return p

    def chunk_path(self, name: str, ext: str = ".parquet") -> Path:
        return self.raw_dir / f"{name}{ext}"

    def cached_chunks(self, pattern: str = "*.parquet") -> list[Path]:
        return sorted(p for p in self.raw_dir.glob(pattern) if is_cached(p, self.manifest_suffix))

    # --- required by subclasses -----------------------------------------
    @abstractmethod
    def fetch(self, refresh: bool = False) -> list[Path]:
        """Populate the raw cache. Returns the chunk paths that now exist."""

    @abstractmethod
    def _read_cached(self) -> pd.DataFrame:
        """Concatenate cached raw chunks and standardize columns/dtypes."""

    # --- shared ----------------------------------------------------------
    def load(self, validate: bool = True) -> pd.DataFrame:
        """Read cached raw, standardize, and schema-validate."""
        df = self._read_cached()
        if validate and self.SCHEMA is not None:
            try:
                df = self.SCHEMA.validate(df, lazy=True)
            except pa.errors.SchemaErrors as exc:
                raise SchemaDrift(
                    f"{self.SOURCE_NAME}/{self.TABLE_NAME} failed schema validation:\n"
                    f"{exc.failure_cases.head(25).to_string()}"
                ) from exc
        self.log.info(
            "load | source=%s table=%s rows=%d cols=%d",
            self.SOURCE_NAME,
            self.TABLE_NAME,
            len(df),
            df.shape[1],
        )
        return df

    def log_fetch(
        self,
        *,
        params: Any,
        rows: int,
        duration_s: float,
        cache_hit: bool,
        chunk: str = "",
    ) -> None:
        """One structured line per fetch, per the Phase 2 logging contract."""
        self.log.info(
            "fetch | source=%s table=%s chunk=%s params=%s rows=%d dur=%.2fs cache=%s",
            self.SOURCE_NAME,
            self.TABLE_NAME,
            chunk or "-",
            params,
            rows,
            duration_s,
            "HIT" if cache_hit else "MISS",
        )

    def coverage(self) -> CoverageRow:
        """Summarize what actually landed. Used by src/report/coverage.py."""
        df = self.load(validate=False)
        return self.coverage_from(df)

    def coverage_from(self, df: pd.DataFrame, flags: str = "", notes: str = "") -> CoverageRow:
        tcol = self.TIME_COLUMN if self.TIME_COLUMN in df.columns else None
        ucol = self.UNIT_COLUMN if self.UNIT_COLUMN in df.columns else None
        vcol = self.VALUE_COLUMN if self.VALUE_COLUMN in df.columns else None

        if tcol is not None and len(df):
            tmin, tmax = str(df[tcol].min()), str(df[tcol].max())
        else:
            tmin = tmax = ""
        n_units = int(df[ucol].nunique()) if ucol is not None else 0
        pct_missing = float(df[vcol].isna().mean() * 100) if vcol is not None and len(df) else 0.0

        stamps = [
            m.get("fetched_at_utc", "")
            for p in self.cached_chunks("*")
            if (m := manifest_for(p, self.manifest_suffix))
        ]
        return CoverageRow(
            source=self.SOURCE_NAME,
            table=self.TABLE_NAME,
            rows=int(len(df)),
            date_min=tmin,
            date_max=tmax,
            n_units=n_units,
            unit_kind=self.UNIT_KIND,
            pct_missing_key=round(pct_missing, 3),
            key_column=self.VALUE_COLUMN,
            fetch_timestamp=max(stamps) if stamps else "",
            flags=flags,
            notes=notes,
        )


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def month_bounds(cfg: Config) -> tuple[str, str]:
    """The configured study window as (YYYY-MM, YYYY-MM)."""
    return str(cfg.get("data.window.start")), str(cfg.get("data.window.end"))


def year_chunks(start: str, end: str) -> list[tuple[int, str, str]]:
    """Split a YYYY-MM window into calendar-year chunks for resumable pulls."""
    s = pd.Period(start, freq="M")
    e = pd.Period(end, freq="M")
    out: list[tuple[int, str, str]] = []
    for year in range(s.year, e.year + 1):
        lo = max(s, pd.Period(f"{year}-01", freq="M"))
        hi = min(e, pd.Period(f"{year}-12", freq="M"))
        out.append((year, str(lo), str(hi)))
    return out


def expected_months(cfg: Config) -> pd.PeriodIndex:
    start, end = month_bounds(cfg)
    return pd.period_range(start, end, freq="M")


def dedupe_key_check(df: pd.DataFrame, keys: Iterable[str], label: str) -> None:
    """Fail loudly on duplicate primary keys rather than silently aggregating."""
    keys = [k for k in keys if k in df.columns]
    if not keys:
        return
    dup = df.duplicated(keys, keep=False)
    if dup.any():
        sample = df.loc[dup, keys].head(10).to_string()
        raise SchemaDrift(f"{label}: {int(dup.sum())} duplicate rows on {keys}\n{sample}")
