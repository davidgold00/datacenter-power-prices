"""The estimation sample every Phase 4 check runs on, from one of two sources.

Phase 4 tests assumptions, and a test is only meaningful if it can fail. So each
check must be runnable against two things:

* ``source="real"``      -- ``panel_monthly.parquet``. The artifact of record.
* ``source="synthetic"`` -- the Phase 1 DGP (``src/validation/simulate.py``), which
  has staggered adoption, a known theta, and parallel trends true by construction.
  This is how we demonstrate a check has the power to detect what it claims to.

Both are normalised to one schema so no downstream module branches on source:

    zone, time_idx, <outcome>, <treatment>, cohort_idx, ever_treated,
    treated_post, rel_time, *controls

``cohort_idx`` follows the Callaway--Sant'Anna convention: **0 means never-treated**,
otherwise it is the ``time_idx`` of the onset month. ``rel_time`` is ``NaN`` for
never-treated units rather than a sentinel integer, so a stray never-treated row can
never be silently binned into an event-time coefficient.

The control set is never hand-assembled here either: for the real panel it comes from
``src.features.roles`` (``role == confounder``), and for the synthetic panel from
``synthetic_validation.confounders``, which is deliberately decoupled from the
production blocks (see conf/config.yaml).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from src.features.roles import CausalRoles
from src.utils.config import REPO_ROOT, Config

REAL = "real"
SYNTHETIC = "synthetic"

# Written into every artifact so a table can never be read out of context.
BINARY = "binarized"
CONTINUOUS = "continuous_dose"


@dataclass(frozen=True)
class IdentificationSample:
    """A normalised panel plus the metadata every check needs to describe itself."""

    data: pd.DataFrame
    source: str
    outcome: str
    treatment: str
    controls: list[str]
    reason: str | None = None
    meta: dict[str, object] = field(default_factory=dict)

    unit_col: str = "zone"
    time_col: str = "time_idx"
    cohort_col: str = "cohort_idx"

    @property
    def estimable(self) -> bool:
        return self.reason is None

    @property
    def treated_zones(self) -> list[str]:
        if not self.estimable:
            return []
        treated = self.data.loc[self.data[self.cohort_col] > 0, self.unit_col]
        return sorted(treated.unique().tolist())

    @property
    def n_treated_clusters(self) -> int:
        """The number that actually governs inference -- not the total cluster count."""
        return len(self.treated_zones)

    @property
    def cohorts(self) -> list[int]:
        if not self.estimable:
            return []
        cohort = self.data[self.cohort_col]
        return sorted(int(c) for c in cohort[cohort > 0].unique())

    def numeric_controls(self) -> list[str]:
        """Controls usable directly in a linear model (string factors excluded)."""
        return [
            c
            for c in self.controls
            if c in self.data.columns
            and pd.api.types.is_numeric_dtype(self.data[c])
        ]

    def categorical_controls(self) -> list[str]:
        return [c for c in self.controls if c not in set(self.numeric_controls())]

    def describe(self) -> str:
        if not self.estimable:
            return f"source={self.source}: NOT ESTIMABLE -- {self.reason}"
        truncation = ""
        if self.meta.get("sample_end"):
            truncation = (
                f", sample ends {self.meta['sample_end']} "
                f"({self.meta.get('rows_dropped_after_sample_end', 0)} rows dropped: "
                f"treatment right-censored)"
            )
        return (
            f"source={self.source}: {len(self.data):,} rows, "
            f"{self.data[self.unit_col].nunique()} zones "
            f"({self.n_treated_clusters} ever-treated), "
            f"{self.data[self.time_col].nunique()} periods, "
            f"{len(self.controls)} controls{truncation}"
        )


# ---------------------------------------------------------------------------
# real panel
# ---------------------------------------------------------------------------


def _panel_path(cfg: Config):
    return REPO_ROOT / str(
        cfg.get("panel_build.outputs.monthly", "data/processed/panel_monthly.parquet")
    )


def _derive_cohort_idx(panel: pd.DataFrame, threshold_gw: float) -> pd.Series:
    """Onset ``time_idx`` per zone; 0 for never-treated.

    Phase 3 writes a `cohort` timestamp, but deriving it here from the dose keeps the
    threshold a Phase 4 knob (the config carries `threshold_sensitivities`) and means
    the event study and the Bacon decomposition cannot drift apart.
    """
    dose = panel["dc_load_gw"]
    if not dose.notna().any():
        return pd.Series(0, index=panel.index, dtype=int)
    crossed = panel.loc[dose >= threshold_gw]
    onset = crossed.groupby("zone")["time_idx"].min()
    return panel["zone"].map(onset).fillna(0).astype(int)


def load_real(
    cfg: Config,
    *,
    outcome: str = "retail_price_usd_mwh",
    treatment: str = "dc_load_gw",
    threshold_gw: float | None = None,
    include_donors: bool = False,
) -> IdentificationSample:
    """The Phase 3 monthly panel, normalised.

    `include_donors=False` by default: the non-PJM donor balancing authorities are the
    synthetic-control donor pool, and mixing them into the staggered-DiD comparison set
    would compare zones that do not share a capacity auction, a transmission planning
    process, or a market monitor. They are available for the sensitivity, not the
    headline comparison.
    """
    path = _panel_path(cfg)
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing; run `make panel` first")
    panel = pd.read_parquet(path)

    controls = CausalRoles.load(cfg).available_control_set(panel)
    threshold = (
        float(cfg.get("treatment.threshold_gw", 1.0)) if threshold_gw is None else threshold_gw
    )

    work = panel if include_donors else panel[panel["unit_kind"].eq("pjm_zone")]
    work = work.copy()

    # Truncate to the last month the treatment is actually OBSERVED rather than
    # forecast. Keeping later months would feed every check a flat, knowingly
    # understated dose, which attenuates estimates and would make the pre-trends and
    # dose-response checks read cleaner than the data warrants. The panel keeps the
    # full window; only the estimation sample stops here.
    sample_end = cfg.get("estimation.sample_end")
    n_dropped = 0
    if sample_end:
        keep = work["period"].astype(str) <= str(sample_end)
        n_dropped = int((~keep).sum())
        work = work[keep]
    work["cohort_idx"] = _derive_cohort_idx(work, threshold)
    work["ever_treated"] = (work["cohort_idx"] > 0).astype(int)
    work["treated_post"] = (
        (work["cohort_idx"] > 0) & (work["time_idx"] >= work["cohort_idx"])
    ).astype(int)
    work["rel_time"] = np.where(
        work["cohort_idx"] > 0, work["time_idx"] - work["cohort_idx"], np.nan
    )

    meta: dict[str, object] = {
        "panel_path": str(path.relative_to(REPO_ROOT)),
        "threshold_gw": threshold,
        "include_donors": include_donors,
        "n_zones": int(work["zone"].nunique()),
        "sample_end": str(sample_end) if sample_end else "",
        "rows_dropped_after_sample_end": n_dropped,
        "sample_end_reason": str(cfg.get("estimation.sample_end_reason", "")).strip(),
    }

    reason = _real_estimability(work, outcome=outcome, treatment=treatment)
    return IdentificationSample(
        data=work.sort_values(["zone", "time_idx"]).reset_index(drop=True),
        source=REAL,
        outcome=outcome,
        treatment=treatment,
        controls=controls,
        reason=reason,
        meta=meta,
    )


def _real_estimability(panel: pd.DataFrame, *, outcome: str, treatment: str) -> str | None:
    if outcome not in panel or not panel[outcome].notna().any():
        return f"outcome `{outcome}` is unavailable in the panel"
    if treatment not in panel or not panel[treatment].notna().any():
        return (
            f"treatment `{treatment}` is entirely missing: data/reference/"
            "dc_load_events.csv holds no curated events, so Phase 3 wrote the "
            "treatment columns as missing rather than zero. Curate cited events "
            "and rerun `make data panel`."
        )
    if panel[treatment].nunique(dropna=True) < 2:
        return f"treatment `{treatment}` has no variation"
    if not (panel["cohort_idx"] > 0).any():
        return "no zone crosses the configured treatment threshold"
    return None


# ---------------------------------------------------------------------------
# synthetic panel (Phase 1 DGP)
# ---------------------------------------------------------------------------


CONFOUNDED_TIMING = "confounded"
RANDOM_TIMING = "random"


def _reassign_timing_at_random(
    df: pd.DataFrame, spec, rng: np.random.Generator
) -> pd.DataFrame:
    """Rebuild the panel with energization timing independent of the confounder.

    The Phase 1 DGP deliberately makes onset endogenous -- "zones booming early
    energize earlier" -- so unconditional parallel trends is FALSE in it by design.
    That makes it the right panel for testing a check's *power*, and the wrong one for
    testing its *size*.

    This reconstructs a companion panel in which parallel trends is true. It uses the
    DGP's own decomposition: the simulator emits `_true_effect` = theta x dose, so

        Y(0) = price - _true_effect

    is the untreated potential outcome, and it still carries the demand boom, the
    nonlinear gas term and the zone/time effects. Re-drawing each treated zone's onset
    month uniformly -- independent of `_boom` -- and re-adding theta x new dose gives a
    panel with the same confounding in levels but no confounding in *timing*. That is
    exactly the null the pre-trends test should fail to reject.
    """
    df = df.copy()
    theta = spec.true_theta
    y0 = df["retail_price_usd_mwh"] - df["_true_effect"]

    lo, hi = spec.first_treat_range
    treated_zones = sorted(df.loc[df["_dose_gw"] > 0, "zone"].unique())
    new_onset = {z: int(rng.integers(lo, hi + 1)) for z in treated_zones}

    onset = df["zone"].map(new_onset)
    dose = df["_dose_gw"]
    k = df["time_idx"] - onset
    # Same step-then-grow path the simulator uses (5%/month campus fill-out).
    load = np.where(k.notna() & (k >= 0), dose * (1.0 + 0.05 * k.fillna(0)), 0.0)

    df["dc_load_gw"] = load
    df["_energize_month"] = onset.fillna(-1).astype(int)
    df["_true_effect"] = theta * df["dc_load_gw"]
    df["retail_price_usd_mwh"] = y0 + df["_true_effect"]

    from src.validation.simulate import add_binary_treatment

    return add_binary_treatment(
        df.drop(columns=["treatment_cohort", "ever_treated", "treated_post", "rel_time"]),
        spec.threshold_gw,
    )


def load_synthetic(
    cfg: Config,
    *,
    seed: int | None = None,
    timing: str = CONFOUNDED_TIMING,
    trend_strength: float = 0.0,
) -> IdentificationSample:
    """The Phase 1 DGP, normalised to the same schema.

    `timing`:
      * ``"confounded"`` (default) -- the Phase 1 DGP unmodified. Onset correlates with
        the regional demand boom, so parallel trends is **false** and a working
        pre-trends test *should* fire. This is the power case.
      * ``"random"`` -- onset re-drawn independently of the confounder, so parallel
        trends is **true**. This is the size case: a working test should not fire.

    `trend_strength` adds a treated-group-specific linear drift in $/MWh per month on
    top of either, for a violation of known magnitude.
    """
    from src.validation.simulate import SimSpec, simulate_panel

    rng = np.random.default_rng(int(cfg.get("seed", 0)) if seed is None else seed)
    spec = SimSpec.from_config(cfg)
    df = simulate_panel(spec, rng)

    if timing == RANDOM_TIMING:
        df = _reassign_timing_at_random(df, spec, rng)
    elif timing != CONFOUNDED_TIMING:
        raise ValueError(f"unknown timing {timing!r}")

    if trend_strength:
        df["retail_price_usd_mwh"] = df["retail_price_usd_mwh"] + (
            trend_strength * df["ever_treated"] * df["time_idx"]
        )

    df = df.rename(columns={"treatment_cohort": "cohort_idx"})
    df["rel_time"] = np.where(df["cohort_idx"] > 0, df["time_idx"] - df["cohort_idx"], np.nan)
    controls = [c for c in cfg.get("synthetic_validation.confounders", []) if c in df.columns]

    return IdentificationSample(
        data=df.sort_values(["zone", "time_idx"]).reset_index(drop=True),
        source=SYNTHETIC,
        outcome="retail_price_usd_mwh",
        treatment="dc_load_gw",
        controls=controls,
        reason=None,
        meta={
            "true_theta": spec.true_theta,
            "threshold_gw": spec.threshold_gw,
            "timing": timing,
            # Deliberately NOT claimed to be a parallel-trends world. Randomising
            # onset removes endogenous *timing*, but selection into *who builds*
            # remains: the DGP gives the biggest campuses to the structurally
            # cheapest zones, and those zones carry a different realised path of the
            # persistent demand-boom factor. Measured on the shipped seed, the
            # treated group's untreated potential outcome still drifts about
            # +0.03 $/MWh per month relative to the never-treated. Use
            # `make_parallel_trends_panel` when a true null is required.
            "trend_strength": trend_strength,
            "n_zones": spec.n_units,
        },
    )


def make_parallel_trends_panel(
    *,
    n_units: int = 30,
    n_periods: int = 60,
    n_treated: int = 10,
    effect: float = 5.0,
    trend_strength: float = 0.0,
    unit_fe_sd: float = 8.0,
    time_fe_sd: float = 2.0,
    noise_sd: float = 2.0,
    first_treat_range: tuple[int, int] = (20, 45),
    seed: int = 0,
) -> IdentificationSample:
    """A minimal staggered-adoption panel where parallel trends is exactly true.

    The Phase 1 DGP is deliberately a world where parallel trends *fails* -- data
    centers are sited in structurally cheap zones that also ride a different demand
    path. That makes it the right panel for asking whether a check has power, and the
    wrong one for asking whether it has correct size.

    This builds the complementary panel:

        Y_it = alpha_i + gamma_t + effect * treated_post_it
                       + trend_strength * ever_treated_i * t + eps_it

    With `trend_strength = 0` the treated and control groups share `gamma_t` exactly,
    so the leads are zero in population and a correctly-sized test rejects at its
    nominal rate. With `trend_strength > 0` the violation is of known magnitude, so a
    test with power must detect it. These are the two panels `tests/` assert on.

    Treatment is a step of `effect` at onset. Dose is the indicator itself, so the
    binarized and continuous encodings coincide here by construction.
    """
    rng = np.random.default_rng(seed)
    unit_fe = rng.normal(0, unit_fe_sd, n_units)
    time_fe = np.cumsum(rng.normal(0, time_fe_sd / np.sqrt(n_periods), n_periods))

    lo, hi = first_treat_range
    onset = np.zeros(n_units, dtype=int)
    treated_units = rng.choice(n_units, size=n_treated, replace=False)
    onset[treated_units] = rng.integers(lo, hi + 1, size=n_treated)

    rows = []
    for i in range(n_units):
        for t in range(n_periods):
            g = int(onset[i])
            ever = int(g > 0)
            post = int(ever and t >= g)
            y = (
                unit_fe[i]
                + time_fe[t]
                + effect * post
                + trend_strength * ever * t
                + rng.normal(0, noise_sd)
            )
            rows.append(
                {
                    "zone": f"Z{i:02d}",
                    "time_idx": t,
                    "retail_price_usd_mwh": y,
                    "dc_load_gw": float(post),
                    "cohort_idx": g,
                    "ever_treated": ever,
                    "treated_post": post,
                    "rel_time": (t - g) if ever else np.nan,
                    # One exogenous covariate so control-taking code paths are exercised.
                    "henry_hub_usd_mmbtu": 3.0 + 0.4 * np.sin(t / 6.0) + rng.normal(0, 0.1),
                }
            )

    df = pd.DataFrame(rows)
    return IdentificationSample(
        data=df,
        source=SYNTHETIC,
        outcome="retail_price_usd_mwh",
        treatment="dc_load_gw",
        controls=["henry_hub_usd_mmbtu"],
        reason=None,
        meta={
            "parallel_trends_true": trend_strength == 0.0,
            "trend_strength": trend_strength,
            "true_effect": effect,
            "threshold_gw": 1.0,
            "n_zones": n_units,
        },
    )


def load_sample(cfg: Config, source: str = REAL, **kwargs) -> IdentificationSample:
    if source == REAL:
        return load_real(cfg, **kwargs)
    if source == SYNTHETIC:
        return load_synthetic(cfg, **kwargs)
    raise ValueError(f"unknown source {source!r}; expected {REAL!r} or {SYNTHETIC!r}")


# ---------------------------------------------------------------------------
# shared artifact conventions
# ---------------------------------------------------------------------------


def not_estimable_row(check: str, sample: IdentificationSample, **extra) -> pd.DataFrame:
    """The single row every check writes when its inputs are not there.

    Phase 4 never emits an empty file and never emits a fabricated number; it emits a
    row that names the missing input, so `make identify` is reproducible and the gap
    is visible in the artifact rather than only in a log line.
    """
    return pd.DataFrame(
        [
            {
                "check": check,
                "source": sample.source,
                "status": "not_estimable",
                "reason": sample.reason,
                **extra,
            }
        ]
    )


def source_argument(parser):
    """`--source real|synthetic`, shared by every Phase 4 entry point."""
    parser.add_argument(
        "--source",
        default=REAL,
        choices=[REAL, SYNTHETIC],
        help="run against the real panel (default) or the Phase 1 synthetic DGP",
    )
    parser.add_argument(
        "--timing",
        default=CONFOUNDED_TIMING,
        choices=[CONFOUNDED_TIMING, RANDOM_TIMING],
        help=(
            "synthetic source only: 'confounded' keeps the Phase 1 DGP's endogenous "
            "onset (parallel trends FALSE); 'random' re-draws onset independently "
            "(parallel trends TRUE)"
        ),
    )
    return parser


def sample_from_args(cfg: Config, args) -> IdentificationSample:
    """Build the sample a CLI asked for, passing synthetic-only options through."""
    if args.source == SYNTHETIC:
        return load_synthetic(cfg, timing=getattr(args, "timing", CONFOUNDED_TIMING))
    return load_real(cfg)
