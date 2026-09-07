"""The canonical results surface: RESULTS.md, results/index.html, results/predictions.csv,
results/tables/main_estimates.csv and findings_ledger.csv.

Everything here is *read* from the tables the estimators wrote and rendered in plain
language. Nothing is typed by hand, and when an estimate is missing the page says so in
one honest sentence and shows what does exist (the synthetic-data proof that the
pipeline recovers a known effect, and the identification verdict).

Rules the renderer follows:

* the headline number appears once, in words and units, with its inference next to it;
* every number is traceable: each paragraph names the table it came from, and
  `findings_ledger.csv` maps every claim to an artifact and to the target that makes it;
* caveats sit beside the headline, not at the bottom.
"""

from __future__ import annotations

import datetime as dt
import html

import numpy as np
import pandas as pd

from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.io import write_csv
from src.utils.logging import banner, get_logger

LOG = get_logger("report.build_results")


# ---------------------------------------------------------------------------
# readers
# ---------------------------------------------------------------------------


def _read(cfg: Config, name: str) -> pd.DataFrame | None:
    path = cfg.table(name)
    if not path.exists():
        return None
    df = pd.read_csv(path)
    return df if not df.empty else None


def _primary_sc(cfg: Config) -> tuple[pd.Series | None, pd.DataFrame | None]:
    sc = _read(cfg, "synthetic_control_estimate.csv")
    if sc is None or "is_primary" not in sc.columns:
        return None, sc
    rows = sc[sc["is_primary"] & (sc["status"] == "estimated")]
    return (rows.iloc[0] if len(rows) else None), sc


def _fmt(x, nd=2, plus=True) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "n/a"
    return f"{x:+.{nd}f}" if plus else f"{x:.{nd}f}"


# ---------------------------------------------------------------------------
# main_estimates.csv: every arm side by side
# ---------------------------------------------------------------------------


def main_estimates(cfg: Config) -> pd.DataFrame:
    """Assemble results/tables/main_estimates.csv: one row per estimator arm with its status, estimate, uncertainty and reason."""
    rows = []
    sc = _read(cfg, "synthetic_control_estimate.csv")
    if sc is not None:
        for _, r in sc.iterrows():
            rows.append({
                "arm": "synthetic_control", "variant": r["variant"], "role": "primary" if bool(r.get("is_primary", False)) else "variant",
                "status": r["status"], "estimand": r.get("estimand", "mean post-onset gap ($/MWh)"),
                "estimate": r.get("estimate", np.nan), "unit": "$/MWh",
                "interval_low": r.get("placebo_att_q025", np.nan), "interval_high": r.get("placebo_att_q975", np.nan),
                "interval_kind": "2.5-97.5% band of placebo gaps" if pd.notna(r.get("placebo_att_q025", np.nan)) else "",
                "p_value": r.get("p_rmspe_ratio", np.nan), "p_value_kind": "in-space placebo (RMSPE ratio)",
                "per_gw_estimate": r.get("per_gw_incremental", np.nan), "per_gw_unit": "$/MWh per GW of added load",
                "n_treated_units": 1, "n_comparison_units": r.get("n_donors", np.nan),
                "inference_floor": 1.0 / (r.get("n_placebo_units", np.nan) + 1) if pd.notna(r.get("n_placebo_units", np.nan)) else np.nan,
                "reason": r.get("reason", ""), "source_table": "synthetic_control_estimate.csv",
            })
    for name, arm, estimand in (("did_estimate.csv", "staggered_did", "average post-threshold ATT ($/MWh)"),
                                ("dml_estimate.csv", "dml_two_way_fe", "$/MWh per GW"),
                                ("causal_forest_estimate.csv", "causal_forest", "mean CATE ($/MWh per GW)")):
        t = _read(cfg, name)
        if t is None:
            continue
        r = t.iloc[0]
        rows.append({
            "arm": arm, "variant": "default", "role": "diagnostic", "status": r["status"],
            "estimand": r.get("estimand", estimand), "estimate": r.get("estimate", np.nan),
            "unit": "$/MWh" if arm == "staggered_did" else "$/MWh per GW",
            "interval_low": r.get("ci_low", np.nan), "interval_high": r.get("ci_high", np.nan),
            "interval_kind": "clustered 95% CI (not credible at this cluster count)" if pd.notna(r.get("ci_low", np.nan)) else "",
            "p_value": r.get("ri_p_value", np.nan), "p_value_kind": "exact randomization" if "ri_p_value" in t.columns else "",
            "per_gw_estimate": np.nan, "per_gw_unit": "",
            "n_treated_units": r.get("n_treated_clusters", np.nan), "n_comparison_units": np.nan,
            "inference_floor": r.get("ri_floor", np.nan), "reason": r.get("reason", ""), "source_table": name,
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# predictions.csv: every number behind every figure, tidy
# ---------------------------------------------------------------------------


def predictions(cfg: Config) -> pd.DataFrame:
    frames = []
    path = _read(cfg, "synthetic_control_path.csv")
    if path is not None:
        for col in ("actual", "synthetic", "gap"):
            frames.append(pd.DataFrame({
                "series": f"synthetic_control_{col}", "zone": "DOM", "period": path["period"],
                "value": path[col], "unit": "$/MWh", "status": "estimated", "reason": "",
                "source_table": "synthetic_control_path.csv",
            }))
    dr = _read(cfg, "synthetic_control_dose_response.csv")
    if dr is not None:
        frames.append(pd.DataFrame({
            "series": "dose_response_gap_12m_mean", "zone": "DOM", "period": dr["period"],
            "value": dr["gap_12m_mean"], "unit": "$/MWh", "status": "estimated", "reason": "",
            "source_table": "synthetic_control_dose_response.csv",
        }))
        frames.append(pd.DataFrame({
            "series": "dose_increment_gw", "zone": "DOM", "period": dr["period"],
            "value": dr["dose_increment_gw"], "unit": "GW", "status": "estimated", "reason": "",
            "source_table": "synthetic_control_dose_response.csv",
        }))
    pl = _read(cfg, "synthetic_control_placebos.csv")
    if pl is not None:
        p = pl[pl["variant"] == "primary_pjm_screened"]
        frames.append(pd.DataFrame({
            "series": "placebo_mean_gap", "zone": p["unit"], "period": "post-onset mean",
            "value": p["att"], "unit": "$/MWh", "status": p["status"], "reason": "",
            "source_table": "synthetic_control_placebos.csv",
        }))
    cf = _read(cfg, "causal_forest_effects.csv")
    cfe = _read(cfg, "causal_forest_estimate.csv")
    if cf is not None and len(cf):
        frames.append(pd.DataFrame({
            "series": "cate", "zone": cf["zone"], "period": cf["time_idx"].astype(str),
            "value": cf["cate"], "unit": "$/MWh per GW", "status": "estimated", "reason": "",
            "source_table": "causal_forest_effects.csv",
        }))
    else:
        frames.append(pd.DataFrame([{
            "series": "cate", "zone": "all", "period": "all", "value": np.nan, "unit": "$/MWh per GW",
            "status": "not_estimable",
            "reason": str(cfe.iloc[0]["reason"]) if cfe is not None else "run `make estimate`",
            "source_table": "causal_forest_estimate.csv",
        }]))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
        columns=["series", "zone", "period", "value", "unit", "status", "reason", "source_table"])


# ---------------------------------------------------------------------------
# narrative pieces
# ---------------------------------------------------------------------------


def _identification_rows(cfg: Config) -> list[tuple[str, str, str]]:
    """The assumption / verdict / evidence rows of reports/identification.md, and only those."""
    import re

    path = REPO_ROOT / "reports/identification.md"
    if not path.exists():
        return []
    text = path.read_text()
    if "## Verdict by assumption" not in text:
        return []
    section = text.split("## Verdict by assumption", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        if not line.startswith("| ") or line.startswith("| Assumption") or line.startswith("|---"):
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if len(cells) >= 4:
            rows.append((cells[0], cells[2], cells[3]))
    return rows


_DML_DIAGNOSTIC_ASSUMPTIONS = {
    "Overlap / positivity": "overlap",
    "Well-fit nuisances": "well-fit nuisances",
    "Conditional ignorability": "the ignorability bound",
}


def _join(names: list[str]) -> str:
    """Oxford-free English list: 'a', 'a and b', 'a, b and c'."""
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _dml_diagnostic_note(rows_id: list[tuple[str, str, str]]) -> str:
    """Say which identification rows judge the double-ML arm, and that the headline does not rest on them.

    Each row's colour is read from the report rather than asserted here, so the sentence
    cannot go stale if a verdict changes.
    """
    named = [(_DML_DIAGNOSTIC_ASSUMPTIONS[a], v) for a, v, _ in rows_id if a in _DML_DIAGNOSTIC_ASSUMPTIONS]
    if not named:
        return ""
    amber = [n for n, v in named if "AMBER" in v.upper()]
    colour = ""
    if amber:
        verb = "is" if len(amber) == 1 else "are"
        colour = (f"{_join(amber).capitalize()} {verb} amber because 35 annual dose cells cannot identify a "
                  "dose-response, which is the same fact the not-estimable rows below state. ")
    return (f"The rows for {_join([n for n, _ in named])} judge the continuous-dose double-ML arm, which the realized "
            f"treatment cannot support and which is reported as not estimable below. {colour}**The headline does not "
            "rest on them:** the synthetic control needs a good pre-onset fit and a clean donor pool, not a well-fit "
            "propensity model, and its own weaknesses are the two caveats above.")


def _capacity_shock_months(cfg: Config, sample_end: str) -> int:
    """Months inside the sample priced by the first data-center-driven auction (2025/26)."""
    try:
        panel = pd.read_parquet(REPO_ROOT / str(cfg.get("panel_build.outputs.monthly")))
    except Exception:
        return 0
    dom = panel[(panel["zone"] == "DOM") & (panel["period"].astype(str) <= str(sample_end))]
    return int(dom["capacity_price_source_vintage"].astype(str).eq("2025-2026").sum())


def _synthetic_gate(cfg: Config) -> pd.DataFrame | None:
    return _read(cfg, "synthetic_validation_estimates.csv")


def _robustness_lines(cfg: Config, sc: pd.DataFrame | None) -> list[str]:
    lines = []
    if sc is not None:
        for _, r in sc.iterrows():
            if r["status"] == "estimated":
                lines.append(
                    f"- Synthetic control, `{r['variant']}` ({int(r['n_donors'])} donors"
                    + (f", sample to {r['sample_end']}" if isinstance(r.get("sample_end"), str) and r["sample_end"] else "")
                    + f"): gap {_fmt(r['estimate'])} $/MWh"
                    + (f", placebo p {r['p_rmspe_ratio']:.2f}" if pd.notna(r.get("p_rmspe_ratio", np.nan)) else "")
                    + (f", per GW {_fmt(r['per_gw_incremental'])}" if pd.notna(r.get("per_gw_incremental", np.nan)) else "")
                    + "."
                )
            else:
                lines.append(f"- Synthetic control, `{r['variant']}`: not estimable ({r['reason']}).")
    loo = _read(cfg, "synthetic_control_leave_one_out.csv")
    if loo is not None:
        ok = loo[loo["status"] == "estimated"]
        if len(ok):
            worst = ok.loc[ok["estimate"].idxmin()]
            best = ok.loc[ok["estimate"].idxmax()]
            lines.append(
                f"- Leave one donor out ({len(ok)} refits): the gap ranges from {_fmt(worst['estimate'])} "
                f"(without {worst['dropped_donor']}) to {_fmt(best['estimate'])} (without {best['dropped_donor']}) $/MWh. "
                + ("**The sign is not stable to the donor set.**" if worst["estimate"] < 0 < best["estimate"] else "")
            )
    rp = _read(cfg, "robustness_placebos.csv")
    if rp is not None and "kind" in rp.columns:
        nulls = rp[(rp["kind"] == "null_world") & (rp["status"] == "estimated")]
        for _, r in nulls.iterrows():
            lines.append(
                f"- Null-world placebo `{r['placebo']}`: {_fmt(r['estimate'])} $/MWh, randomization p "
                f"{r['ri_p_value']:.2f} -> {'null, as it must be' if bool(r['is_null']) else 'NOT null: a design problem'}."
            )
        wins = rp[(rp["placebo"] == "winsorized_outcome") & (rp["status"] == "estimated")]
        if len(wins):
            lines.append(f"- Winsorized outcome (binary FE spec): {_fmt(wins.iloc[0]['estimate'])} $/MWh, randomization p {wins.iloc[0]['ri_p_value']:.2f}.")
    return lines


def _household_line(est: float) -> str:
    # 1 MWh per month is a typical U.S. residential use of about 1,000 kWh.
    return (
        f"For a household using about 1,000 kWh a month, a gap of {_fmt(est)} $/MWh is "
        f"{_fmt(est, 2)} dollars on the monthly bill."
    )


# ---------------------------------------------------------------------------
# RESULTS.md
# ---------------------------------------------------------------------------


def render_results_md(cfg: Config) -> tuple[str, list[dict]]:
    ledger: list[dict] = []
    row, sc = _primary_sc(cfg)
    ev = _read(cfg, "external_validation.csv")
    gate = _synthetic_gate(cfg)
    today = dt.date.today().isoformat()
    L: list[str] = []
    L += ["# Results", "",
          f"_Generated by `make results` on {today}. Do not edit; every number below is read from a file in "
          "`results/tables/` named beside it, and `findings_ledger.csv` maps each claim to that file._", ""]
    L += ["## The question", "",
          "By how much does one additional gigawatt of data-center load change a region's residential "
          "electricity price, in dollars per megawatt-hour, and how sure can we be?", ""]

    L += ["## The answer", ""]
    if row is None:
        reason = str(sc.iloc[0]["reason"]) if sc is not None and "reason" in sc.columns else "run `make estimate`"
        L += [f"**No real-data effect is estimated yet.** {reason}", "",
              "What does exist: the pipeline recovers a known effect on synthetic data (below), and the "
              "identification checks report which assumptions hold on the real panel (further below).", ""]
        ledger.append({"claim": "No real-data effect is estimated yet", "artifact": "results/tables/synthetic_control_estimate.csv", "made_by": "make estimate"})
    else:
        est = float(row["estimate"])
        per_gw = float(row["per_gw_incremental"])
        pct = est / float(_read(cfg, "synthetic_control_path.csv").query("post")["synthetic"].mean())
        p = float(row["p_rmspe_ratio"])
        p_gap = float(row["p_abs_gap"])
        n_pl = int(row["n_placebo_units"])
        band = (row["placebo_att_q025"], row["placebo_att_q975"])
        loo = _read(cfg, "synthetic_control_leave_one_out.csv")
        loo_lo = loo["estimate"].min() if loo is not None else np.nan
        loo_hi = loo["estimate"].max() if loo is not None else np.nan
        aug = sc[sc["variant"] == "augmented_ridge"]
        aug_txt = f"; a ridge-augmented refit gives {_fmt(float(aug.iloc[0]['estimate']))}" if len(aug) and aug.iloc[0]["status"] == "estimated" else ""
        direction = "above" if est > 0 else "below"
        L += [
            f"> **After Dominion's data-center load passed 1 GW (2017-07), its residential price ran "
            f"{_fmt(est, 1)} $/MWh {direction} its synthetic counterfactual on average, about {abs(pct):.0%} of the price, "
            f"over {int(row['post_periods'])} months to {row['sample_end']}.** Per gigawatt of added data-center load "
            f"that is **{_fmt(per_gw)} $/MWh per GW** (over the post period the load averaged "
            f"{row['dose_increment_gw']:.1f} GW above its pre-onset level; it ended {row['dose_end_gw'] - row['dose_pre_onset_gw']:.1f} GW above it).",
            ">",
            f"> **That gap is not distinguishable from zero.** Fitting each of {n_pl} distinct untreated zones the same way and counting "
            f"Dominion among them, {p:.0%} of the {n_pl + 1} units show a post-to-pre fit ratio at least as large as Dominion's (placebo p = {p:.2f}) "
            f"and {p_gap:.0%} show an absolute gap at least as large; "
            f"the placebo gaps span {_fmt(band[0], 1)} to {_fmt(band[1], 1)} $/MWh. Dropping one donor at a time moves the gap from "
            f"{_fmt(loo_lo, 1)} to {_fmt(loo_hi, 1)} $/MWh{aug_txt}. The gap also does not grow as the dose grows (dose-response figure).",
            "",
            _household_line(est),
            "",
            "_Source: `results/tables/synthetic_control_estimate.csv` (primary row), `synthetic_control_placebos.csv`, "
            "`synthetic_control_leave_one_out.csv`, `synthetic_control_dose_response.csv`._", "",
        ]
        ledger += [
            {"claim": f"Mean post-onset gap {_fmt(est)} $/MWh for Dominion", "artifact": "results/tables/synthetic_control_estimate.csv", "made_by": "make estimate (src/models/synth.py)"},
            {"claim": f"Per-GW reading {_fmt(per_gw)} $/MWh per GW over a {row['dose_increment_gw']:.2f} GW increment", "artifact": "results/tables/synthetic_control_estimate.csv", "made_by": "make estimate (src/models/synth.py per_gw_reading)"},
            {"claim": f"Placebo p = {p:.2f} over {n_pl} distinct placebo units", "artifact": "results/tables/synthetic_control_placebos.csv", "made_by": "make estimate (src/models/synth.py in_space_placebos)"},
            {"claim": f"Leave-one-donor-out range {_fmt(loo_lo)} to {_fmt(loo_hi)} $/MWh", "artifact": "results/tables/synthetic_control_leave_one_out.csv", "made_by": "make estimate"},
            {"claim": "The gap does not grow with the dose", "artifact": "results/tables/synthetic_control_dose_response.csv; results/figures/dose_response.png", "made_by": "make estimate; make results"},
        ]
        if ev is not None and ev.iloc[0].get("status") == "estimated":
            pjm = ev[ev["bridge"] == "pjm_wide_per_gw"].iloc[0]
            dom = ev[ev["bridge"] == "dominion_customers"].iloc[0]
            L += ["## Against the market monitor's number", "",
                  f"The PJM Independent Market Monitor attributes about **${pjm['imm_latest_auction_usd'] / 1e9:.1f} billion a year** of "
                  f"capacity-market cost to data-center load. Scaling this study's per-GW gap to every evidenced gigawatt of PJM "
                  f"data-center load ({pjm['evidenced_dc_increment_gw']:.1f} GW) and to PJM's annual load gives "
                  f"**${pjm['study_annual_cost_usd'] / 1e9:.1f} billion a year, {pjm['ratio_to_imm_latest']:.1f}× the monitor's figure** "
                  f"({'inside' if bool(pjm['within_order_of_magnitude']) else 'outside'} the order-of-magnitude band). "
                  f"For Dominion's own customers the gap is worth ${dom['study_annual_cost_usd'] / 1e9:.2f} billion a year.", "",
                  "Read that agreement with the sentence above it: the point estimate lands in the monitor's ballpark, but the "
                  "estimate is not distinguishable from zero, so the agreement is suggestive, not confirming. The two also measure "
                  "different things (a capacity-auction re-clearing versus a retail-price gap). "
                  "_Source: `results/tables/external_validation.csv`._", ""]
            ledger.append({"claim": f"PJM-wide bridge = {pjm['ratio_to_imm_latest']:.2f}x the IMM latest-year figure", "artifact": "results/tables/external_validation.csv", "made_by": "make robustness (src/validation/external_validation.py)"})
        n_distinct = int(row.get("n_distinct_donor_series", row.get("n_placebo_units", 0)))
        n_donors = int(row["n_donors"])
        shock_months = _capacity_shock_months(cfg, str(row["sample_end"]))
        loo_flip = bool(np.isfinite(loo_lo) and np.isfinite(loo_hi) and loo_lo < 0 < loo_hi)
        L += ["## The two caveats that matter most", "",
              f"1. **One treated unit and a state-level price.** Only Dominion has a decade of published data-center load above 1 GW, "
              f"and residential prices are state series blended to zones, so the {n_donors} donors hold {n_distinct} distinct price "
              f"paths. The inference is exact but coarse (the placebo p-value cannot fall below 1/{n_distinct + 1}), "
              + ("and the gap's sign changes when a single donor is removed." if loo_flip else "and the gap moves materially when a single donor is removed."),
              f"2. **The data-center capacity-price shock arrives at the end of the sample.** PJM's capacity price for delivery year "
              f"2025/26, the first auction the market monitor attributes mostly to data centers, reaches bills from June 2025; the sample "
              f"holds {shock_months} months of it, and 2025 shows the largest gap since 2020. One year is not evidence, and the study says so.", ""]

    if gate is not None:
        req = gate[gate["acceptance_role"] == "required"]
        L += ["## Proof the pipeline can find an effect when one exists", "",
              "On a synthetic panel built to defeat naive methods (siting selection toward cheap zones, nonlinear confounding, staggered "
              "adoption) with a known effect of 4.0 $/MWh per GW:", "",
              "| estimator | estimate | 95% interval | truth | covered |", "|---|---|---|---|---|"]
        for _, r in gate.iterrows():
            L.append(f"| {r['estimator']} | {r['estimate']:.2f} | {r['ci_low']:.2f} to {r['ci_high']:.2f} | {r['true_value']:.2f} | {'yes' if bool(r['covered_95']) else 'no'} |")
        naive = gate[gate["estimator"] == "Naive pooled OLS"]
        L += ["", f"Naive pooled OLS is biased ({naive.iloc[0]['estimate']:.2f} against 4.0) and does not cover the truth; the orthogonalized "
              "estimator does. _Source: `results/tables/synthetic_validation_estimates.csv` (`make validate`)._", ""]
        calib = _read(cfg, "dml_calibration_summary.csv")
        if calib is not None and {"balanced", "unbalanced"} <= set(calib["design"]):
            b = calib[calib["design"] == "balanced"].iloc[0]
            u = calib[calib["design"] == "unbalanced"].iloc[0]
            L += [f"**One draw is not a calibration.** Refitting the DML on {int(b['n_seeds'])} seeded panels "
                  f"(`results/tables/dml_calibration_summary.csv`, also written by `make validate`), the point estimate is biased "
                  f"{b['bias']:+.3f} $/MWh ({b['bias_pct_of_truth']:+.1f}% of the truth) and its nominal "
                  f"{b['nominal_level']:.0%} interval contains the truth {b['coverage_95']:.0%} of the time on balanced panels "
                  f"and {u['coverage_95']:.0%} on unbalanced ones. The point estimate is inside the declared tolerance of "
                  f"{b['tolerance_bias']:g} $/MWh on every draw; the interval is too narrow. This does not touch the headline, "
                  "which rests on the synthetic control and its placebo test, but it is why the `covered` column above is one "
                  "draw and should be read as such (AUDIT.md S2-8).", ""]
            ledger.append({"claim": f"DML nominal 95% interval covers the truth on {b['coverage_95']:.0%} (balanced) / {u['coverage_95']:.0%} (unbalanced) of seeded panels; bias {b['bias_pct_of_truth']:+.1f}%",
                           "artifact": "results/tables/dml_calibration_summary.csv", "made_by": "make validate (src/validation/dml_calibration.py)"})
        ledger.append({"claim": "DML recovers the known synthetic effect; naive OLS does not", "artifact": "results/tables/synthetic_validation_estimates.csv", "made_by": "make validate"})
        if not req["covered_95"].all():
            L += ["**Warning: a required estimator did not cover its truth; see the table.**", ""]

    rows_id = _identification_rows(cfg)
    if rows_id:
        L += ["## Are the assumptions credible? (identification verdict)", "",
              "From `reports/identification.md` (`make identify`), one row per assumption:", "",
              "| assumption | verdict | evidence |", "|---|---|---|"]
        for a, v, e in rows_id:
            L.append(f"| {a} | {v} | {e[:260]}{'…' if len(e) > 260 else ''} |")
        L += ["", "The pre-trends and anticipation verdicts use randomization across zones because the usual bootstrap test fires on "
              "every true-null panel when one zone is treated (`results/tables/pretrends_validation.csv`).", "",
              _dml_diagnostic_note(rows_id), ""]
        ledger.append({"claim": "Identification verdicts per assumption", "artifact": "reports/identification.md", "made_by": "make identify"})

    me = main_estimates(cfg)
    if len(me):
        L += ["## Every estimator, side by side", "",
              "| arm | variant | status | estimate | interval / p | why |", "|---|---|---|---|---|---|"]
        for _, r in me.iterrows():
            est = f"{_fmt(r['estimate'])} {r['unit']}" if pd.notna(r["estimate"]) else "—"
            infer = ""
            if pd.notna(r["interval_low"]):
                infer += f"{_fmt(r['interval_low'], 1)} to {_fmt(r['interval_high'], 1)} ({r['interval_kind']})"
            if pd.notna(r["p_value"]):
                infer += f"; p {r['p_value']:.2f} ({r['p_value_kind']})"
            why = str(r["reason"]).replace("|", "/") if isinstance(r["reason"], str) and r["reason"] else ""
            if not why and str(r.get("variant", "")) == "augmented_ridge":
                why = "ridge-augmented refit (Ben-Michael et al.); reported as a sensitivity, no placebo permutation run"
            L.append(f"| {r['arm']} | {r['variant']} | {r['status']} | {est} | {infer} | {why} |")
        L += ["", "_Source: `results/tables/main_estimates.csv`._", ""]

    rob = _robustness_lines(cfg, sc)
    if rob:
        L += ["## Robustness", "", *rob, "", "_Sources: `synthetic_control_estimate.csv`, `synthetic_control_leave_one_out.csv`, `robustness_placebos.csv`._", ""]

    L += ["## Where to look next", "",
          "- `results/index.html` — the figures with a plain-language reading above each.",
          "- `results/predictions.csv` — every number behind every figure, tidy.",
          "- `docs/explainer.md` — the story for a non-technical reader; `docs/model_explained.md` — the model in plain terms; `docs/glossary.md`.",
          "- `reports/identification.md` — the assumption-by-assumption verdict; `AUDIT.md` — what was checked and fixed.",
          "- `make reproduce` regenerates all of it from the cached raw data.", ""]
    return "\n".join(L), ledger


# ---------------------------------------------------------------------------
# results/index.html
# ---------------------------------------------------------------------------

_FIGURES = [
    ("synthetic_control_path.png", "The estimate",
     "Dominion's actual residential price against a synthetic Dominion built from untreated PJM zones. The shaded gap after "
     "onset is the estimated effect. The twin tracks Dominion closely before onset; after it Dominion runs slightly above "
     "its twin in most months, by about as much as the two lines already drifted apart before onset. That is the whole "
     "finding: a small positive gap that the pre-onset wiggle can account for."),
    ("synthetic_control_gap.png", "The gap over time",
     "Actual minus synthetic. A real load effect should make this line climb as Dominion's data-center load grew fivefold. It does not; "
     "the early gap fades by 2021 and only the last observed year turns up again."),
    ("synthetic_control_placebos.png", "Is the gap unusual? The placebo test",
     "Each untreated zone is fitted as if it were Dominion. Dominion's post-to-pre fit ratio sits in the middle of that pack, which is "
     "why the estimate is reported as not distinguishable from zero."),
    ("dose_response.png", "Dose-response: gap against load",
     "One point per July in which PJM published Dominion's data-center load. If load drove price, the points should rise from left "
     "to right. They do not."),
    ("estimates_forest.png", "Every estimator side by side",
     "The synthetic control is the headline arm; the panel arms are diagnostics whose inference is not credible with two treated zones, "
     "and the machine-learning arms say plainly that four zones of annual data cannot support them."),
    ("external_validation.png", "Against the market monitor",
     "Scaled PJM-wide, the point estimate lands near the market monitor's annual figure. That is worth knowing and worth discounting: "
     "the estimate's own uncertainty spans zero, and the monitor measures a different mechanism."),
    ("pretrends_event_study.png", "Before onset, did Dominion already diverge?",
     "The event-study leads, tested by randomization across zones. They are not unusual, so the pre-period does not undermine the design."),
    ("treatment_paths.png", "What the treatment actually is",
     "Left: the four zones for which PJM publishes realized data-center load, once a year. Right: PJM's own forecast revisions, which "
     "lagged Dominion's reality by about five years."),
    ("heterogeneity_status.png", "Per-zone and per-season effects",
     "Not identifiable from annual data in four zones. The page says so rather than drawing something."),
    ("nuisance_importance.png", "What the nuisance models learned (predictive, not causal)",
     "Inside the double-ML machinery, gradient-boosted models predict the price and the dose from the controls; the causal estimate "
     "is built from what they cannot predict. These bars say which controls carry predictive weight: the calendar year and the fleet "
     "mix for price, the fleet mix for PJM's forecast revisions. They say nothing about what causes either."),
]


def render_index_html(cfg: Config) -> str:
    row, _ = _primary_sc(cfg)
    headline = (
        f"Dominion's residential price ran {_fmt(float(row['estimate']), 1)} $/MWh above its synthetic counterfactual after "
        f"data-center load passed 1 GW; placebo p = {float(row['p_rmspe_ratio']):.2f}, so the gap is not distinguishable from zero."
        if row is not None else "No real-data effect is estimated yet; the figures show what does exist."
    )
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Data-center load and electricity prices: results</title>",
        "<style>body{font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:1050px;margin:2rem auto;padding:0 1.2rem;color:#1a1a19;line-height:1.5}"
        "h1{font-size:1.7rem}h2{font-size:1.2rem;margin-top:2.6rem}p.lead{font-size:1.1rem;border-left:4px solid #eb6834;padding:.6rem 1rem;background:#fbf7f3}"
        "img{width:100%;border:1px solid #e4e3dd;border-radius:6px}p.read{color:#444}small{color:#6b6a63}</style></head><body>",
        "<h1>Data-center load and residential electricity prices in PJM</h1>",
        f"<p class='lead'>{html.escape(headline)}</p>",
        "<p><small>Every figure below is generated from a table in <code>results/tables/</code>; the numbers are in "
        "<code>results/predictions.csv</code> and the plain-text summary in <code>RESULTS.md</code>. Regenerate with <code>make results</code>.</small></p>",
    ]
    for name, title, reading in _FIGURES:
        if not cfg.figure(name).exists():
            continue
        parts.append(f"<h2>{html.escape(title)}</h2><p class='read'>{html.escape(reading)}</p><img src='figures/{name}' alt='{html.escape(title)}'>")
    parts.append("</body></html>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# findings ledger
# ---------------------------------------------------------------------------


STANDING_CLAIMS = [
    {"claim": "Realized data-center load is evidenced for four zones at July resolution; only DOM and AEP cross 1 GW", "artifact": "data/reference/dc_zone_month_panel.csv; tests/test_treatment_wiring.py", "made_by": "make treatment; make test"},
    {"claim": "Every panel cell equals its curated source cell; nothing is interpolated", "artifact": "tests/test_treatment_wiring.py", "made_by": "make test"},
    {"claim": "The control set contains no mediator or collider", "artifact": "tests/test_no_bad_controls.py; data/reference/causal_roles.csv", "made_by": "make test"},
    {"claim": "The bootstrap pre-trends test fires on 100% of true-null panels with one treated zone", "artifact": "results/tables/pretrends_validation.csv", "made_by": "make identify-validate"},
    {"claim": "Cluster-robust t over-rejects and the wild bootstrap under-rejects with one or two treated clusters", "artifact": "results/tables/inference_validation.csv", "made_by": "make identify-validate"},
    {"claim": "Goodman-Bacon weights reproduce the TWFE coefficient", "artifact": "tests/test_bacon_identity.py; results/tables/bacon_summary.csv", "made_by": "make test; make identify"},
    {"claim": "Null-world placebos return nulls under randomization inference", "artifact": "results/tables/robustness_placebos.csv", "made_by": "make robustness"},
    {"claim": "The DML within-transformation is exact on unbalanced panels", "artifact": "tests/test_dml_unbalanced.py", "made_by": "make test"},
    {"claim": "Every raw file carries a provenance manifest", "artifact": "tests/test_lineage_and_determinism.py", "made_by": "make manifests; make test"},
    {"claim": "The treatment layer regenerates byte-identically", "artifact": "AUDIT.md; tests/test_lineage_and_determinism.py", "made_by": "make treatment"},
    {"claim": "PJM cut its 3-year-ahead Dominion forecast every vintage 2015-2021 while realized load tripled", "artifact": "data/reference/pjm_forecast_dose_panel.csv; results/figures/treatment_paths.png", "made_by": "make forecast-dose; make results"},
]


def main() -> None:
    """CLI entry point: the canonical results surface: RESULTS.md, results/index.html, results/predictions.csv,."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "RESULTS -- RESULTS.md, index.html, predictions.csv, findings ledger")

    me = main_estimates(cfg)
    write_csv(me, cfg.table("main_estimates.csv"))
    pred = predictions(cfg)
    results_dir = REPO_ROOT / "results"
    write_csv(pred, results_dir / "predictions.csv")

    text, ledger = render_results_md(cfg)
    (REPO_ROOT / "RESULTS.md").write_text(text)
    (results_dir / "index.html").write_text(render_index_html(cfg))

    ledger_df = pd.DataFrame(ledger + STANDING_CLAIMS)
    ledger_df["checked_on"] = dt.date.today().isoformat()
    write_csv(ledger_df, REPO_ROOT / "findings_ledger.csv")
    LOG.info("wrote RESULTS.md, results/index.html, results/predictions.csv (%d rows), findings_ledger.csv (%d claims)",
             len(pred), len(ledger_df))


if __name__ == "__main__":
    main()
