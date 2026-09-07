# Audit ledger

Full-repository audit, started 2026-09-06 on branch `Phase4` at commit `ee64250`. This file
is the running record of what was inspected, what was found, and what was done about it.
Severity: **S1** a number that looks like a result but is not, or a main-path crash;
**S2** a correctness or reproducibility defect; **S3** docs, coverage or lineage out of
step with the code; **S4** cosmetic, determinism at the last digit, readability.

Status column: `open` (found, not yet fixed), `proposed` (needs your go-ahead), `fixed`.
Every fix is logged in the "Change log" at the bottom as it lands.

---

## 0. Where the project actually stands (so the ledger reads in context)

- **Estimable today:** the Phase 1 synthetic gate (DML recovers θ = 4.0 as 3.96 ± 0.04;
  regenerates byte-identically), the Phase 4 identification verdicts on both treatment
  encodings, and the treatment layer itself (4 zones of PJM-published realized July peaks,
  20 zones of forecast dose).
- **Not yet honestly estimated:** any real-data treatment effect. `make estimate` crashes
  before the synthetic-control arm runs, and the synthetic-control module, run on its own,
  reports a failed optimization as a result (S1-3). No real-data effect appears anywhere in
  the committed results, which is correct given the state of the code.
- **The Phase 4 verdict on the realized encoding must be re-run with a valid test.** Its two RED rows come from a joint test that fires on every true-null panel with one treated zone (S1-5). The design conclusion that a one-zone binary encoding cannot carry a headline still holds, on the corrected inference grounds in S2-1, but the report must not display an invalid test's RED as a finding about Dominion.
- **The design question from the Phase 5 pause is still open** (Decision D1 below). The
  results layer this audit builds will show whatever is genuinely computable once you
  decide; until then it must say "not estimated" and show the synthetic proof and the
  identification verdict instead.

---

## 1. Ledger

| ID | Sev | Area | Finding | Evidence | Proposed fix | Status |
|---|---|---|---|---|---|---|
| S1-1 | S1 | `make estimate` | Crashes in `src/models/did.py`: it selects a `treatment_cohort` column, but the panel carries `cohort` (a `YYYY-MM` string, missing for never-treated). Nothing after it in the target runs. | `make estimate` → `KeyError: ['treatment_cohort']` | Derive the numeric cohort through the shared identification sample loader; write a `not_estimable`/`underpowered` row with the reason when there is one treated cluster, per `estimation.underpowered_arms`. | fixed (see §5) |
| S1-2 | S1 | `make report` | Crashes: `build_memo.py` reads `summary['units']`, `month_min`, `month_max`; the summary has `zones`, `period_min`, `period_max`. The committed memo also states the event table is empty, which is false. | `make report` → `KeyError: 'units'`; `reports/memo.md` line 5 | Rebuild the memo on the new results layer (Part B/D). | fixed (see §5) |
| S1-3 | S1 | Synthetic control | Run alone, `src/models/synth.py` writes **−13.13 ± 0.41 $/MWh, status `estimated`** with all twelve donor weights equal to 1/12 after pysyncon's objective hit NaN (`RuntimeWarning: invalid value encountered in matmul`). It also uses the full 2015–2026 window (ignores `estimation.sample_end`), the 12 non-PJM donors whose data-center exposure is unmeasured, no pre-period fit gate, and no permutation inference. This is the primary arm named in `conf/config.yaml`. | run of `python -m src.models.synth`; artifact restored to HEAD afterwards | Rewrite the module: within-PJM donor pool screened per `docs/donor_pool_assessment.md` (drop AEP, COMED, PSEG, DAY; report drop-PPL/PECO and non-PJM variants), truncate to the estimation sample, treat NaN or a non-converged optimizer as a hard failure, gate on pre-period RMSPE, donor-permutation and RMSPE-ratio inference, SDID cross-check, and a per-GW conversion using the evidenced dose path. | fixed (see §5) |
| S1-4 | S1 | `make robustness` | The legacy `src/identification/placebo.py` runs a 32-row OLS with 32 fixed-effect dummies on the July-only dose and writes result-looking numbers: "fake treatment 24 months early" = 0.0 ± 0.0 and leave-one-zone-out estimates down to −15.5 $/MWh. | `results/tables/placebo_and_leave_one_out.csv` after `make robustness` (restored to HEAD) | Retire the module; implement leave-one-out, winsorized-outcome and negative-control placebos inside `placebo_harness` (Phase 6 stubs already registered) so they inherit the harness's construction rules. | fixed (see §5) |
| S2-1 | S2 | Inference claim | The repo states, in eight documents and two modules, that "with G treated clusters and Rademacher weights only 2^G distinct bootstrap draws exist, so no p-value below 2^−G is attainable regardless of effect size." **This is false.** The distinct-draw count is 2^(total clusters) = 2^20 here. Simulation (20 clusters, 1 treated, effect 15 vs noise SD 2, `wildboottest` WCR-11 Rademacher, B = 1999, 8 seeds): minimum p 0.0005, median 0.006; with 2 treated, ≤ 0.0005. The genuine limitations are (a) MacKinnon–Webb few-treated-clusters distortion: the restricted wild bootstrap under-rejects and CRV1 over-rejects, and (b) a real floor for **randomization inference**: with 1 treated zone among 20 there are exactly 20 onset assignments, so the exact RI p is quantized to k/20 with floor 0.05. Companion simulation at a moderate effect (3 vs noise SD 2, 12 seeds): with 1 treated cluster the restricted wild bootstrap rejects 0 % under the null and **0 % under the effect** (median p 0.27), and CRV1 rejects **58 % under the null**; with 2 treated: WCB 0 %/33 %, CRV1 25 %/83 %; with 4 treated: WCB 0 %/83 %, CRV1 0 %/100 %. Real panel, enumerated exactly: 5 of 20 zones produce a larger |t| than DOM's 4.06 (DPL −11.7, BGE −10.8, COMED +5.6, PEPCO −4.1), so exact RI p = 0.25, matching the sampled 0.249. | simulation and enumeration this session (to be shipped as `inference_validate`); occurrences: `docs/methodology.md`, `docs/identification.md` §4, `docs/phase5_readiness.md`, `docs/treatment_coverage.md`, `conf/config.yaml` comment, `src/identification/inference.py`, `src/report/identification.py`, `results/tables/inference_strategy*.md`, `reports/identification*.md` | Replace the sentence everywhere with the correct statement; report the exact RI floor (1/20) and the MacKinnon–Webb caveat next to every p-value; enumerate RI exactly when the assignment count is small; ship a regenerable `results/tables/inference_validation.csv` demonstrating both facts. The design conclusion (one treated cluster cannot carry a binary panel headline) survives on the corrected grounds. | fixed (see §5) |
| S2-2 | S2 | DML estimator | `prepare_dml_data` removes fixed effects with one-pass additive demeaning (x − unit mean − time mean + grand mean), which is exact only on a balanced panel. Measured against pyfixest's exact residualization: 2.8e−14 on the balanced Phase 1 panel; up to 0.69 $/MWh on an unbalanced 1,440-row subset; up to **10.3 $/MWh on the real 32-cell dose panel, whose residual SD is 5.2**. No wrong number has been published (the real DML reports `not_estimable` at n < 100), but the estimator is incorrect for any unbalanced real design and the Phase 1 gate cannot catch it because the gate is balanced. | probe this session | Exact two-way residualization (alternating projections or pyfixest demean) in `prepare_dml_data`; an unbalanced-panel recovery test in the gate. | fixed (see §5) |
| S1-5 | S1 | Pre-trends and anticipation verdicts | The RED verdicts on the realized encoding (`reports/identification.md`, and the earlier committed report) rest on a joint test that is **uncalibrated at one treated cluster**. On true-null panels (parallel trends exactly true, 20 units, 10 seeds, same code path as the report) the sup-t joint test flags **100 % at n_treated = 1, 80 % at n_treated = 2, 10 % at n_treated = 10**. The shipped calibration table only covers n_treated = 10 of 30. Mechanism: a zone-level cluster bootstrap cannot resample the treated side when there is one treated zone, so the lead standard errors omit that zone's own noise and the studentized statistic sits at the bootstrap floor (p ≈ 1/(B+1) in every seed). The near-onset anticipation Wald test uses the same standard errors and inherits the defect. The identification report currently displays these as findings about DOM. | size probe this session (to be shipped in `pretrends_validation.csv` with n_treated ∈ {1, 2, 10}) | (1) Extend `identify-validate` to n_treated ∈ {1, 2}; (2) for few treated clusters, run the pre-trends and anticipation tests by **randomization inference across zones** (each zone in turn as the pseudo-treated unit; p = share of placebo zones whose lead statistic is at least as extreme; exact floor 1/20), which is valid at G = 1; (3) re-run Phase 4 and report the realized-encoding pre-trends as whatever the valid test says, or as "untested at this cluster count" if no valid test exists, never as RED from the invalid one. | fixed (see §5) |
| S2-4 | S2 | Placebo scorer | `placebo_harness.fixed_effects_estimate` judges "null" by a CRV1 confidence interval. With 1–2 fake-treated clusters CRV1 is anti-conservative, so the S4 placebo RED (in-time +4.7 ± 1.0, in-space +3.2 ± 0.8) is partly an artifact of the scorer. The substantive point (DOM's realized ramp sits inside the forecast encoding's "pre-period") stands. | `results/tables/placebo_checks_s4.csv` | Score placebos with the same randomization inference the main specification reports, and print both. | fixed (see §5) |
| S2-5 | S2 | `make all` / `make clean` | `clean` deletes `results/tables/*` and `results/figures/*`, which are committed, but `all` never runs `identify-synthetic`, `identify-validate`, `identify-forecast` or the narrowed-comparison run, so `make clean && make all` cannot regenerate the committed tree. `all` also depends on `setup` and `data` (network, API keys, hand-downloaded files). | Makefile lines 142–145 | Add `make reproduce` that regenerates every committed artifact from the cached raw layer; make `all` cover them; state plainly in the README what needs network or a key. | fixed (see §5) |
| S2-6 | S2 | Data lineage | Manifests exist for `data/raw/eia` (262/262) and `data/raw/noaa` (504/504) but for none of the hand-fetched sources: `pjm/bra` (11 BRA workbooks), `pjm/rpm` (schedule + 10 BRA PDFs), `treatment/pjm_forecast` (10 files, including two copies of the vintage archive), `treatment/dominion`, `census`, `eia861`. The coverage report's provenance section claims a manifest beside every raw pull. The curated realized and forecast panels do not appear in the coverage report at all. | `find data/raw -name '*.manifest.json'` counts | A `src/data/manifests.py` that writes sha256 + URL + retrieval date for hand-fetched files (the URLs are already recorded in the reference CSVs); add the two curated panels to `SOURCES` in the coverage report. | fixed (see §5) |
| S2-7 | S2 | Test coverage | No truth-recovery or size test exists for: wild cluster bootstrap and randomization inference, anticipation, covariate balance, coefficient stability / Oster δ, nuisance diagnostics, causal forest, dose-response, external-validation arithmetic. Synthetic-control recovery is tested only on a balanced synthetic panel with a healthy optimizer. | `tests/` inventory | Add one focused test per check/estimator (fixtures with known truth; Oster δ against a hand-computed example; WCB/RI size on a null panel; synthetic control must fail loudly on a NaN objective). | fixed (see §5) |
| S2-8 (new, Part B) | S2 | Phase 1 gate | The gate's `covered` column is one seeded draw. Across 8 seeded panels the DML estimate is biased −0.056 $/MWh (−1.4% of θ = 4.0) and its nominal 95% interval contains the truth 62% of the time on balanced panels and 50% on unbalanced ones. The bias does not move with `n_rep` 5, `n_folds` 10 or three times slower learning, and worsens (−0.137) with more flexible trees, so it is a property of the estimator on this DGP, not a setting. Found when `tests/test_dml_unbalanced.py`'s single-seed coverage assertion failed on seed 3. | audit-time sweep (verification log) and `results/tables/dml_calibration_summary.csv` | Report it: `src/validation/dml_calibration.py` in `make validate` writes bias and coverage across seeds; RESULTS.md states them under the gate table; the test asserts the gate's declared criteria (tolerance, closer than naive OLS) and says why coverage is not asserted. No headline impact: DML is not estimable on the real data. | reported (not fixable by settings) |
| S3-1 | S3 | Docs vs code | Stale statements: `reports/memo.md` ("event table is empty"); `docs/identification.md` §6 (`row_estimable` is 0) and §3 (refers to `donor_validity.csv` and `anticipation.csv`, which do not exist; the real files are `anticipation_near_onset.csv` / `anticipation_onset_shift.csv`); `docs/data_dictionary.md` §7 ("71 columns", `row_estimable` 0, flag counts); `results/tables/data_coverage.md` (events row shows the retired series: 121 rows, 1 zone; regenerates as 13 rows, 2 zones); README (no finding on the front door; presents DML as the headline); `docs/methodology.md` ("the same pipeline is applied to day-ahead LMP" while LMP is pending a key); `conf/config.yaml` (`pjm_annual_load_twh` "refreshed from EIA-930 at runtime" is not implemented; `threshold_sensitivities` never run; `event_study.reference_period: -1` while the anticipation check and the Phase 5 brief use k = −4). | greps this session | Reconcile each in Part A; regenerate the coverage report; make the reference period a single config key used by both checks. | fixed (see §5) |
| S3-2 | S3 | Sample flags | `row_estimable` = 1,676 in the summary and profile, of which 1,644 are non-PJM donors' structural zeros; only 32 PJM cells carry a realized dose. The number invites misreading. | `panel_build_summary.json` | Add `rows_with_realized_dose` (PJM only) and say what `row_estimable` counts. | fixed (see §5) |
| S3-3 | S3 | Placebo suite | Four Phase 6 placebos are registered as stubs that return `None` (leave-one-zone-out, donor permutation, winsorized outcome, negative-control outcome). | `placebo_harness.REGISTRY` | Implement them (ties to S1-4). | fixed (see §5) |
| S3-4 | S3 | Traceability | Two claims in `reports/identification.md` ("unclustered, the check flagged 80% of true-null panels"; "aggregated SEs about 2.5× too small") are historical findings from Phase 4 development with no regenerable artifact behind them. | `src/report/identification.py` text | Add an unclustered-SE size run to `identify-validate` so the first claim regenerates; label the second as a recorded development finding or regenerate it the same way. | fixed (see §5) |
| S3-5 | S3 | Figures | No figure states its takeaway in the title, most rely on legends, and `src/viz/figures.py` still produces four legacy plots (`retail_price_trend`, `dom_donor_trends`, `treatment_by_zone`, `data_coverage`) superseded by the panel-profile figures. | `results/figures/` | Part B: one figure layer with takeaway titles, direct labels, units, and a "how to read this" line; retire the legacy plots (D3). | fixed (see §5) |
| S3-6 | S3 | Coverage report | `dc_load_events` regenerates as 13 rows over 2013-01..2020-07 (flagged short span). Correct, but the report needs rows for `dc_zone_month_panel.csv` and `pjm_forecast_dose_panel.csv`, which are the actual treatment inputs. | regeneration preview | Ties to S2-6. | fixed (see §5) |
| S4-1 | S4 | Determinism | Two consecutive `make panel` builds are content-identical but not byte-identical: the order of the `*_imputed` columns varies (iteration over a `set` in `apply_missing_policy`) and `gen_share_renewable` differs at 1e−16 (set-ordered summation in `fuel_shares`). Re-running Bacon changes `twfe_coefficient` in the 16th digit. Treatment panel, Phase 1 gate and inference tables regenerate byte-identically. | hash comparison this session | Iterate sorted containers; round floats to 10 decimals when writing tables. | fixed (see §5) |
| S4-2 | S4 | Readability | 168 public functions/classes have no docstring (mostly `fetch`, `main`, properties); `causal_forest.py` states no estimand. | AST scan | Docstring pass on public entry points and estimators. | fixed (see §5) |
| S4-3 | S4 | Raw duplicates | `data/raw/treatment/pjm_forecast/` holds two copies of the forecast archive (`pjm-previous-load-forecast-reports.zip` and `fresh.zip`, the re-download used for the sha check). | listing | Both files hash to sha256 954b3ed0…; delete `fresh.zip` (D3). | fixed (see §5) |
| S4-4 | S4 | Makefile | `make events` is a retired target that prints an explanation and exits 1. | Makefile | Remove the target; the explanation lives in `docs/qa_report.md` §5.2. | fixed (see §5) |
| S4-5 (new, reproduction) | S4 | Reproducibility | `make reproduce` regenerated 121 of 145 artifacts byte-identically; the base and forecast-dose pre-trends tables (and the anticipation onset-shift tables built on the same estimator) did not. Diagnosis: point estimates and bootstrap SEs agree to 1e−9; the *analytical* Sun–Abraham SEs, and the t/p columns derived from them, differ at 1e−4 relative. Two separate processes with the same `PYTHONHASHSEED` agree to the byte; hash seeds 0 and 3 give one answer, 1 and 2 another. An iteration order inside pyfixest's saturated event study follows Python's per-process hash randomization and reorders an ill-conditioned design. `src/utils/seeds.set_seeds` set `PYTHONHASHSEED` in `os.environ`, which cannot affect the running interpreter, so nothing was ever pinned. | `make reproduce` pass 2 sha256 diff; `scratchpad/se_probe.py` under PYTHONHASHSEED 0–3 | Makefile exports `PYTHONHASHSEED := 0` for every recipe; `set_seeds` now warns when the process is unpinned; artifacts regenerated under the pin. The verdict-bearing numbers (bootstrap SEs, randomization p-values, the identification report) were unaffected: `reports/identification*.md` were byte-identical throughout. | fixed (see §5) |

### Verified correct (no change needed)

| Check | How verified | Result |
|---|---|---|
| Phase 1 gate (`make validate`) | regenerated and diffed against the committed table | byte-identical; DML 3.962 ± 0.037 vs θ = 4.0; naive OLS 3.51 (biased); modern DiD closer to truth than TWFE |
| Goodman–Bacon identity | `tests/test_bacon_identity.py`; real-panel `implied_twfe` vs `twfe_coefficient` | identical to 1e−8 on synthetic; equal on the real panel (S4 run: −3.2899 both) |
| Oster δ and β* formulas | read against Oster (2019) eq. 4 | correct; undefined case handled as undefined, not infinite |
| Wild cluster bootstrap mechanics | `wildboottest` WCR-11 with integer cluster codes, null imposed | correct usage; the *claim about its floor* is wrong (S2-1) |
| Sup-t joint test | `+1` p-value convention, centred null statistics, studentized by bootstrap SE | construction correct; **uncalibrated at 1–2 treated zones** (S1-5) |
| Randomization inference | exact enumeration reproduces the sampled p (0.25 vs 0.249) | correct; can be made exact when assignments are few |
| Curated treatment wiring | `tests/test_treatment_wiring.py` (11 tests) | every panel cell equals its curated source; no interpolation; no fabricated zero |
| Lockfile and environment | `uv lock --check` | coherent (106 packages) |
| Pre-trends calibration regeneration | `make identify-validate` re-run (27 min) | byte-identical to the committed table (false-positive 0.10, detection 0.8 / 1.0 at n_treated = 10); the table's gap is the missing n_treated = 1, 2 rows (S1-5) |
| Treatment-layer regeneration | `make forecast-vintages forecast-dose dc-levels dc-panel` re-run (7 min) and diffed | byte-identical: all eight reference CSVs unchanged; 246 panel cells reconcile |
| Full test suite including slow tests | `uv run pytest` (21 min) | all passed, 5 skipped (live-API tests need keys) |

---

## 2. Proposed deletions and retirements (need your go-ahead)

1. `src/identification/placebo.py` and `results/tables/placebo_and_leave_one_out.csv` (S1-4): superseded by `placebo_harness`; the CSV contains numbers from a 32-row regression that should not be visible anywhere.
2. The four legacy figures from `src/viz/figures.py` (`retail_price_trend.png`, `dom_donor_trends.png`, `treatment_by_zone.png`, `data_coverage.png`): to be replaced by the self-explaining figure layer, not left beside it.
3. `data/raw/treatment/pjm_forecast/fresh.zip` (S4-3): duplicate raw archive (git-ignored; still asking).
4. The retired `make events` target (S4-4).
5. Stale estimate tables (`dml_estimate.csv`, `did_estimate.csv`, `synthetic_control_estimate.csv`, `causal_forest_estimate.csv`, `external_validation.csv`): not deletions, but they will be overwritten by the fixed `make estimate`; listing them so nothing changes silently.

**Dependency changes proposed: none.** Everything needed is already in `pyproject.toml`; `uv lock --check` passes.

---

## 3. Decisions I need from you

- **D1 — What may the results layer show as "the estimate"?** The config's primary arm is the synthetic control on DOM. Once S1-3 is fixed it produces a real, traceable number (mean post-period gap in $/MWh, with donor-permutation inference and a per-GW reading off DOM's evidenced dose path). I recommend running it as part of `make estimate` so `RESULTS.md` leads with a genuine estimate, with DML, DiD and causal forest reported as `not_estimable` / `underpowered` with their reasons. If you would rather not estimate yet, `RESULTS.md` will lead with the honest "not yet estimated" sentence and show the synthetic proof and the identification verdict.
- **D2 — Sample window.** Keep the pre-registered 2024-12 estimation end, or extend to 2026-05 (retail outcome end) with the realized curation window to 2025-12 (adds the 2025-07 PJM observations; AEP crosses 1 GW, so G becomes 2). I recommend extending and keeping 2024-12 as the pre-registered robustness window; it changes the sample, so it is your call.
- **D3 — Approve the deletions in §2.**
- **D4 — The false floor sentence in the historical design documents** (`docs/phase5_readiness.md`, `docs/treatment_coverage.md`). I recommend correcting them in place with a dated erratum line rather than rewriting the reasoning they record.

---

## 4. Verification log (what was run during the audit)

| Run | Outcome |
|---|---|
| `uv lock --check` | coherent |
| `uv run pytest -m "not slow"` | 162 passed, 6 skipped (fast suite) |
| `make validate` | PASS, byte-identical to committed table |
| `make identify-validate` | byte-identical to committed |
| full `uv run pytest` (incl. slow) | green, 21 min |
| `make panel` × 2, cell-wise diff | content-identical; column order and 1e−16 differences (S4-1) |
| `make estimate` | crash in DiD (S1-1) |
| `python -m src.models.synth` alone | failed optimizer reported as an estimate (S1-3); artifact restored |
| `make robustness` | legacy placebo wrote result-looking numbers (S1-4); artifact restored |
| `make figures` | legacy plots regenerated; restored |
| `make report` | crash (S1-2) |
| `make forecast-vintages forecast-dose dc-levels dc-panel` | byte-identical to committed CSVs |
| Wild-bootstrap floor simulation | claim falsified (S2-1) |
| Exact RI enumeration on the real panel | p = 0.25, floor 0.05 (S2-1) |
| DML demeaning probe | exact on balanced, wrong on unbalanced (S2-2) |
| Pre-trends size at n_treated = 1 / 2 / 10 (true-null panels) | false-positive rate 1.0 / 0.8 / 0.1 (S1-5) |
| Wild-bootstrap power and CRV1 size, few treated clusters | WCB conservative and powerless at G ≤ 2, CRV1 invalid (S2-1) |
| `make panel` after Part B (S3-2 summary keys) | parquet outputs byte-identical to the pre-rebuild sha256 (S4-1 closed) |
| full `uv run pytest` after Parts B–D, first pass | 1 failure: `test_dml_covers_the_true_effect_on_an_unbalanced_panel`, 3.916 [3.848, 3.985] vs 4.0 (→ S2-8) |
| DML seed sweep, 8 seeds × {balanced, unbalanced} | bias −0.056 / −0.048, coverage 0.62 / 0.50 (S2-8) |
| DML settings sweep, balanced, 8 seeds | n_rep 5: bias −0.056 cov 0.62; n_folds 10: −0.058 / 0.62; 3000 trees lr 0.0067: −0.055 / 0.75; num_leaves 31 min_child 5: −0.137 / 0.25 |
| `make reproduce`, first pass (after Parts B–D) | stopped at `manifests`: the entry point indexed an empty frame when 0 manifests were new (fixed, guard added); `validate` and `treatment` stages ran |
| `synthetic_validation_estimates.csv` vs committed (2026-07-22) | differs in two ways: float format (S4-1 `%.10g`) and the DML row, 3.962 → 3.955 (SE 0.037 → 0.034); the other four estimators are identical to the last digit |
| DML determinism probe | same input twice: identical to 9 decimals; `make validate` twice: identical sha256. Rows shuffled: 3.949 (−0.006, inside the SE). One-pass vs alternating demeaning on the balanced gate panel: max difference 3e−14. So the shift from the committed number comes from S2-2's exact within-transformation changing LightGBM's inputs at the 1e−14 level; the estimator is deterministic given the data's row order and the committed table was stale, not the pipeline non-deterministic |
| DML row-order hardening | `prepare_dml_data` now sorts rows by (unit, time) before fitting; shuffled input gives the identical estimate to 9 decimals. Gate and calibration numbers unchanged (3.9546; bias −0.056; coverage 0.62 / 0.50) because the simulated panel was already in canonical order |
| `make reproduce`, second pass (after the manifests fix) | exit 0, no tracebacks, 44 min; 121/145 artifacts byte-identical. Of the 24 that changed: 16 are synthetic-source tables and one figure last written in July by pre-audit code (new columns, `%.10g` floats, numeric agreement ≤ 5e−9; the synthetic balance table moved 3e−4 with the SMD-denominator change); RESULTS.md moved because the gate table it reads was regenerated after it (re-rendering gives the reproduction's bytes); 7 real-data tables from today's pre-compaction job differed from the reproduction (see S4-5) |
| Determinism reruns after pass 2 | anticipation (narrow run) and RESULTS.md: identical to the reproduction's bytes. Base pre-trends: DIFFERENT (analytical SE columns; estimates to 1e−9) → S4-5 |
| Hash-seed probe (`se_probe.py`, Sun–Abraham on the real sample) | PYTHONHASHSEED 0 → 9c8a…, 1 → 1f3a…, 2 → 1f3a…, 3 → 9c8a…; same seed twice → identical; NUMBA_NUM_THREADS=1 → deterministic but a third value. Thread count is not the cause; hash randomization is |
| `make reproduce`, third pass, under `PYTHONHASHSEED=0` | exit 0, no tracebacks, 47 min. 136/145 artifacts byte-identical to the pre-run snapshot; the 9 that changed are exactly the hash-sensitive tables (pre-trends base/s4/synthetic-confounded, their joint tests, the three onset-shift tables), now written under the fixed seed |
| Spot check under the pin | base pre-trends and joint-test tables, and both forecast-dose anticipation tables, regenerated after the run: sha256 identical to the run's output. The previously unstable case is byte-stable |
| fast `uv run pytest -m "not slow"` after the pin and the seeds rewrite | all passed (6 skipped) |
| full `uv run pytest` after Parts B–D, incl. slow, with the single-seed coverage assertion deselected | 189 passed, 5 skipped, 1 deselected; the deselected test was then rewritten to the gate's declared criteria and passes (see §5) |

---

## 5. Change log

_(fixes are appended here as they land, with the ledger ID they close)_

### Change log entries, Part A (2026-09-06)

| Closes | Change |
|---|---|
| S1-1 | `src/models/did.py` rewritten: numeric cohorts from the shared sample loader, exact randomization p-value, status `underpowered` with the reason when treated clusters are few. `make estimate` no longer crashes. |
| S1-2 | `src/report/build_memo.py` to be rebuilt on the results layer in Part B (crash cause: stale summary keys). |
| S1-3 | `src/models/synth.py` rewritten: within-PJM screened donor pool, estimation-sample truncation, hard failure on NaN or non-improvement over uniform weights, in-space placebo inference, per-GW reading off the evidenced dose path, dose-response table, leave-one-donor-out, pre-registered-window and non-PJM variants. |
| S1-4 | `src/identification/placebo.py` and `results/tables/placebo_and_leave_one_out.csv` deleted (D3); Phase 6 placebos (negative-control outcome, leave-one-zone-out, winsorized outcome) implemented in `placebo_harness`. |
| S1-5 | Randomization-inference pre-trends and anticipation tests added (`pretrends.randomization_joint_test`, `anticipation.near_onset_test`); verdict basis switches below `estimation.few_treated_clusters`; calibration extended to 1, 2 and 10 treated units plus the unclustered-Wald foil. On the real panel the realized encoding's leads are unremarkable among placebo zones (p = 0.56) and there is no detectable anticipation (p = 0.50). |
| S2-1 | Floor sentence corrected in `inference.py`, `report/identification.py`, `config.yaml`, `docs/methodology.md`, `docs/identification.md`; errata added to `docs/phase5_readiness.md` and `docs/treatment_coverage.md` (D4). Exact randomization inference enumerated when assignments are few; `inference_validation.csv` regenerable via `--validate`. |
| S2-2 | `dml._two_way_demean` replaced by alternating projections (exact on unbalanced panels; residual error 7e−15 balanced, 6e−8 on the real dose panel). |
| S2-4 | Placebo harness scores every world with exact randomization inference; the null verdict uses it. |
| S2-5 | Makefile restructured: `reproduce` (no network) regenerates every committed artifact; `all` = `setup data reproduce`; `clean` limited to what `reproduce` regenerates; retired `events` target removed (D3). |
| S2-6 | `src/data/manifests.py` writes sha256/URL/retrieval-time manifests for hand-fetched raw files (121 written; 889/889 raw files now carry one); curated treatment tables added to the coverage report. Duplicate `fresh.zip` deleted (D3). |
| S2-7 | Tests added: `test_inference.py`, `test_pretrends_ri.py`, `test_check_arithmetic.py`, `test_synth_gate.py`, `test_external_validation_math.py`, `test_lineage_and_determinism.py`, `test_dml_unbalanced.py`; wiring test updated for two treated zones. |
| S3-7 (new) | `dc_levels.py`: PSEG's July 2024 value, which PJM's report says is an estimate, was included despite the evidence log saying it was excluded; now `use_in_panel=False` with the reason. |
| S4-1 | Deterministic iteration in `apply_missing_policy` and `fuel_shares`; results tables written through `src/utils/io.write_csv` with ten-significant-digit floats. |
| D2 | `estimation.sample_end` 2026-05, `treatment.curation_window.end` 2025-12, `estimation.robustness_sample_end` 2024-12; AEP now crosses 1 GW at 2025-07 (two treated clusters). |

### Change log entries, Parts B–D (2026-09-06)

| Closes | Change |
|---|---|
| S1-2, S3-1 | `src/report/build_memo.py` rewritten to render the one-page memo from the results tables only; no stale summary keys, no typed numbers. `reports/memo.md` regenerated. |
| S3-5 | `src/viz/figures.py` rewritten: eight self-explaining figures (`synthetic_control_path`, `synthetic_control_gap`, `synthetic_control_placebos`, `dose_response`, `estimates_forest`, `external_validation`, `treatment_paths`, `heterogeneity_status`), each with a takeaway title, a one-line subtitle, direct labels and a "How to read this" caption; the four legacy plots are deleted on regeneration (D3). Not-estimable arms appear in the forest plot with their reason rather than an empty row. |
| Part B | `src/report/build_results.py` (new): `results/tables/main_estimates.csv` (one row per arm with status and reason), `results/predictions.csv` (every number behind every figure, tidy), `RESULTS.md` (headline, uncertainty, calibration proof, identification verdicts, every estimator, external validation, caveats, provenance) and `results/index.html` (figures with readings). All regenerated by `make results`. `findings_ledger.csv` (19 claims → artifact → make target) is written by the same module. |
| Part B | `src/report/identification.py`: verdict-table cells escape pipes; runs with blocked assumptions name them in the bottom line instead of printing `None`. |
| Part C | `src/report/nuisance_importance.py` (new, in `make results`): LightGBM split-gain importances for g(X) and m(X) with out-of-fold R², labelled predictive-not-causal; `results/tables/nuisance_feature_importance.csv`, `results/figures/nuisance_importance.png`. `docs/model_explained.md` (new) explains the two designs, controls vs mediators, the estimand, what the nuisance models learned, and why heterogeneity is not identifiable. `docs/glossary.md` (new). |
| Part D | `README.md` rewritten as the front door (question, finding with its caveat, method in a line, where to start, reproduce, honest-inference standard). `docs/explainer.md` (new) for a non-technical reader. `tests/test_results_surface.py` (new) asserts that every ledger artifact exists, every not-estimable row carries a reason, the CATE row is honest, and RESULTS.md states the estimate's status up front. |
| S3-2 | `panel_build._summary` adds `rows_with_realized_dose` (35) and `zones_with_realized_dose` (4); `reports/panel_profile.md` says what `row_estimable` counts and that 1,644 of its 1,679 cells are donors' structural zeros. `docs/data_dictionary.md` §7 counts corrected (87 columns). |
| S3-4 | The two Phase 4 development anecdotes without artifacts were removed from the identification report in the Part A rewrite; the report's validation section is now computed from `pretrends_validation.csv` and `inference_validation.csv`. |
| S4-2 | Docstring pass: 61 public entry points (every `main`, every identification `run`, the synthetic-control and workflow helpers) now state what they do; `causal_forest.py` states its estimand and why it is not estimable. |
| D1/D2 (docs) | `docs/treatment_coverage.md` and `docs/phase5_readiness.md` carry a dated superseding note for the window extension, the two treated clusters and the primary arm; historical text left in place. |
| Figures | Title/subtitle collisions fixed (wrapped titles, suptitle on two-panel figures, captions given their own margin); external-validation bars labelled in words. |
| S2-8 | `src/validation/dml_calibration.py` (new, in `make validate`) writes `dml_calibration.csv` and `dml_calibration_summary.csv`; RESULTS.md reports the bias and coverage under the gate table and the ledger carries the claim; `tests/test_dml_unbalanced.py` asserts the declared tolerance and the naive-OLS comparison and documents why coverage is not asserted; `docs/model_explained.md` states the calibration next to the recovery claim. |
| S4-1 (follow-up) | `src/models/dml.py`: canonical (unit, time) row order inside `prepare_dml_data`, so the DML estimate is a function of the data and not of the caller's row order. `src/data/manifests.py`: no longer crashes when every raw file already has a manifest. `results/tables/synthetic_validation_estimates.csv` regenerated (DML 3.962 → 3.955 after S2-2's exact within-transformation; other rows identical). |
| S4-5 | Makefile: `export PYTHONHASHSEED := 0`. `src/utils/seeds.py`: `hash_randomization_pinned()`; `set_seeds` warns instead of pretending to pin. README notes that direct module runs need the variable set. All identification artifacts regenerated under the pin by a third `make reproduce`; a fourth-pass spot check (pre-trends and anticipation reruns) confirms byte-identity. |
