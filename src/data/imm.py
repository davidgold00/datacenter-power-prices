"""Independent Market Monitor attribution figures, for Phase 6 external validation.

A tiny curated table, not a scraping job. These are the published Monitoring
Analytics numbers our own estimate will be checked against, so each row carries
its source document, resolvable URL, and a verification status.

`verification_status` is deliberately explicit:

* ``primary_verified``   -- read directly out of the Monitoring Analytics
                            document, with a page number.
* ``secondary_reported`` -- taken from reputable trade press reporting the IMM's
                            figure; the primary page reference is still open.

Nothing here is paraphrased from memory. A figure without a resolvable
source_url fails validation rather than entering the study.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from src.data.base import BaseFetcher, CoverageRow
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner

IMM_SCHEMA = pa.DataFrameSchema(
    {
        "metric": pa.Column(str, nullable=False),
        "value_usd": pa.Column(float, pa.Check.gt(0), nullable=False),
        "period": pa.Column(str, nullable=False),
        "source_document": pa.Column(str, nullable=False),
        "source_url": pa.Column(str, pa.Check.str_matches(r"^https?://\S+$"), nullable=False),
        "page": pa.Column(str, nullable=True),
        "verification_status": pa.Column(
            str, pa.Check.isin(["primary_verified", "secondary_reported"]), nullable=False
        ),
        "note": pa.Column(str, nullable=True),
    },
    strict=False,
    unique=["metric", "period"],
    name="imm_attribution",
)


class ImmAttributionLoader(BaseFetcher):
    """Curated IMM figures used as the external-validation benchmark."""

    SOURCE_NAME = "imm"
    TABLE_NAME = "attribution"
    SCHEMA = IMM_SCHEMA
    KEY_COLUMNS = ("metric", "period")
    VALUE_COLUMN = "value_usd"
    TIME_COLUMN = "period"
    UNIT_COLUMN = "metric"
    UNIT_KIND = "published figure"

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.spec = cfg.get("data.imm", {})

    @property
    def csv_path(self) -> Path:
        p = REPO_ROOT / self.spec.get("reference_csv", "data/reference/imm_attribution.csv")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def fetch(self, refresh: bool = False) -> list[Path]:
        """Curated by hand; nothing to fetch. Presence is the contract."""
        if not self.csv_path.exists():
            raise FileNotFoundError(
                f"{self.csv_path} is missing. It is curated by hand -- see src/data/imm.py."
            )
        self.log_fetch(params={"file": self.csv_path.name}, rows=0, duration_s=0.0,
                       cache_hit=True, chunk="imm_attribution")
        return [self.csv_path]

    def _read_cached(self) -> pd.DataFrame:
        df = pd.read_csv(self.csv_path, dtype=str)
        df["value_usd"] = pd.to_numeric(df["value_usd"], errors="coerce").astype(float)
        return df

    def coverage(self) -> CoverageRow:
        df = self._read_cached()
        n_secondary = int((df["verification_status"] == "secondary_reported").sum())
        flags = f"{n_secondary} figure(s) secondary-sourced" if n_secondary else ""
        return self.coverage_from(
            df, flags=flags,
            notes="benchmark for Phase 6 external validation; page refs pending primary confirmation"
            if n_secondary else "all figures verified against the primary document",
        )


def main() -> None:
    """CLI entry point: independent Market Monitor attribution figures, for Phase 6 external validation."""
    ap = base_parser("Validate the curated IMM attribution figures.")
    args = ap.parse_args()
    cfg = load_config(args.config)
    loader = ImmAttributionLoader(cfg)
    banner(loader.log, "PHASE 2.6 -- IMM external-validation figures")
    loader.fetch()
    df = loader.load()
    print(df.to_string(index=False, max_colwidth=44))
    loader.log.info("coverage | %s", loader.coverage().as_dict())


if __name__ == "__main__":
    main()
