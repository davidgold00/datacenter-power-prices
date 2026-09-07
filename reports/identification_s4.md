# Identification: is this design credible? (run: s4)

_Phase 4. This report contains **no treatment-effect estimates** — that is Phase 5. Its job is to say, in advance, whether a Phase 5 number would be worth believing._

## Bottom line

5 GREEN, 4 AMBER, 0 RED across 9 assumptions — but the tally is not the headline. What the treatment actually is, and how many clusters carry it, governs everything below.

**Treatment: anticipatory forecast dose (`forecast_dose_share_from2015`).** The cumulative like-for-like revision to PJM's three-year-ahead zonal summer-peak forecast, complete for **all 20 zones** (2740 zone-months), stepped at each January vintage. RPM capacity auctions clear against this forecast, so for the capacity outcome it is the priced quantity itself; for retail price it is a leading indicator of load that has not necessarily energized.

**Binary encoding for the event-study checks:** onset = first month the dose reaches **0.05 of forecast_dose_share_from2015**. That yields **4 treated zone(s)**: AEP, DOM, EKPC, PPL. With 4 treated cluster(s) the cluster-robust t is not credible and the wild bootstrap has little power (measured in `inference_validation.csv`); exact randomization inference over which zones are treated is the honest test, with 116280 distinct assignments and a floor of **8.6e-06**.

Dose path, AEP: -0.0168  at 2015-01 → 0.113  at 2026-05, over 137 evidenced observations.

Dose path, DOM: -0.0446  at 2015-01 → -0.0318  at 2026-05, over 137 evidenced observations.

Dose path, EKPC: 0.0432  at 2015-01 → 0.0137  at 2026-05, over 137 evidenced observations.

Dose path, PPL: -0.0457  at 2015-01 → -0.0125  at 2026-05, over 137 evidenced observations.

**Dose-path caveat.** The treated zone already carries a material dose at its first evidenced observation, so the threshold crossing is a point on a ramp, not an event, and the 'pre-period' is partly treated by construction. The pre-trends and anticipation checks below are therefore **partly mechanical**: an event study asked to find a discontinuity in a ramp reports the ramp. That is a misspecification of the binarized design for this treatment, not independent evidence against parallel trends, and it argues for a dose-response or synthetic-control framing over an event study.

**What that implies for the estimator set:**

- **Binary staggered DiD / event study on this encoding:** G = 4. Below five treated zones the cluster-robust interval is not credible and the wild bootstrap has little power, so the arm is a diagnostic with exact randomization inference, not a headline.
- **Continuous-dose DML:** identified off within-zone, over-time variation (zone and period effects partialled out). Whether that variation is rich enough is what the overlap and nuisance rows below measure, and the number of zones with any dose variation is the effective cluster count for it.
- **Synthetic control on the flagship treated zone:** inference from donor permutation, which does not need many treated clusters -- provided the donor pool is measured clean (see the donor-pool row).

## Verdict by assumption

| Assumption | Estimator it protects | Verdict | Evidence |
|---|---|---|---|
| Parallel trends | Staggered DiD / event study | 🟢 GREEN | Randomization across zones (the valid test at 4 treated cluster(s)): the largest pre-onset lead, 2.8 $/MWh, is matched or exceeded in 94% of 1000 placebo assignments (p = 0.940; \|lead slope\| p = 0.970; floor 0.001). The cluster-bootstrap sup-t (p = 0.490) is reported but not used: it is uncalibrated below five treated zones (pretrends_validation.csv). |
| No anticipation | Staggered DiD / event study | 🟢 GREEN | Near-onset leads (k = -3..−1, reference k = -4): the largest is matched or exceeded in 46% of 1000 placebo zone assignments (randomization p = 0.458). The bootstrap Wald test is reported alongside but not used at this cluster count. |
| Staggered-timing handling | Staggered DiD | 🟢 GREEN | 2.0% of a naive TWFE estimand would rest on forbidden already-treated-as-control comparisons. The headline estimators use clean controls only, so this is diagnosed rather than suffered. |
| Overlap / positivity | Double ML | 🟡 AMBER | Cross-fit R² of m(X) = -0.045; 104% of dose variance survives X; 0.0% of observations in thin-support bins (n = 2,740 dose cells). |
| Conditional ignorability | Double ML | 🟢 GREEN | Oster δ = 5.33 at R²max = 0.085 (β moves -13.891 → -8.855 as controls enter). |
| Well-fit nuisances | Double ML | 🟡 AMBER | g(X) = E[Y\|X] R² = 0.492, m(X) = E[D\|X] R² = -0.045. Cross-fitting leakage-free: True. |
| No bad controls (mediators/colliders excluded from X) | All estimators | 🟢 GREEN | X is exactly the 12 variables tagged `confounder` in causal_roles.csv; 52 mediators/colliders/outcomes are excluded by construction. Overlap between X and the forbidden set: none. Enforced by tests/test_no_bad_controls.py. |
| Valid donor pool | Synthetic control | 🟡 AMBER | 12 non-PJM donor balancing authorities, 99.3% outcome coverage; their data-center exposure is UNMEASURED (no equivalent forecast archive was retrieved), so they are assumed clean, not shown clean. Within PJM, 4 zone(s) carry a realized data-center series (AEP, COMED, DOM, PSEG) and 4 were marked up by more than 5% of base peak in PJM's own forecast by the sample end (AEP, COMED, DAY, DOM). Any of these outside the treated set (COMED, DAY, PSEG) must be dropped from a within-PJM donor pool: a synthetic treated zone built partly from an exposed donor subtracts part of the shock being measured. |
| Inference valid at this cluster count | All estimators | 🟡 AMBER | 4 treated cluster(s) of 20. Exact randomization inference has 116280 distinct assignments (floor 8.6e-06); the cluster-robust t over-rejects and the wild bootstrap under-rejects at this count (inference_validation.csv). NOTABLE SPREAD -- p ranges 0.0005 to 0.0151 across methods; same qualitative conclusion, different confidence. |

## Recommended adaptations for Phase 5

- **Overlap / positivity** (🟡 AMBER) — AMBER -- m(X) is uninformative out-of-fold (R² = -0.05); residual spread reflects an unpredictive treatment model, not demonstrated overlap. Identification rests on within-zone dose variation; see sub-phase 4.6
- **Well-fit nuisances** (🟡 AMBER) — AMBER -- weak out-of-fold fit for m(X) = E[D|X].
- **Valid donor pool** (🟡 AMBER) — Prefer the within-PJM donor pool screened on PJM's forecast revisions (docs/donor_pool_assessment.md); report the non-PJM pool as a sensitivity of unverified cleanliness, and say so.
- **Inference valid at this cluster count** (🟡 AMBER) — Report the exact randomization p-value and its floor next to every estimate from this encoding; treat the analytical p-value as a comparison only.

## Do the checks themselves work?

A check that has never been shown to fail is not evidence. Every module runs against two sources: the real panel, and panels whose truth is known by construction. The tables below are regenerated by `make identify-validate`; the sentences are computed from them, not typed.

**Pre-trends tests, false-positive rate on true-null panels** (target about 0.05):

| test | 1 treated unit | 2 treated | 10 treated |
|---|---|---|---|
| cluster_bootstrap_sup_t | 100% | 100% | 10% |
| randomization | 10% | 10% | 0% |
| unclustered_wald | 100% | 100% | 90% |

Detection of a 0.6 $/MWh-per-month pre-trend: cluster_bootstrap_sup_t: 1 treated 100%, 2 treated 100%, 10 treated 100%; randomization: 1 treated 90%, 2 treated 80%, 10 treated 100%. This is why the verdict basis switches to randomization inference below 5 treated zones, and why the unclustered Wald test is kept only as the record of a defect.

**Inference methods, rejection rate at the 5% level** (true null / 1.5-SD effect):

| method | 1 treated | 2 treated | 4 treated |
|---|---|---|---|
| analytical CRV1 (t reference) | 50% / 100% | 17% / 100% | 17% / 100% |
| randomization inference (onset permuted) | 0% / 0% | 0% / 92% | 0% / 100% |
| wild cluster bootstrap-t (WCR-11) | 0% / 17% | 0% / 100% | 0% / 100% |

The cluster-robust t rejects true nulls far too often with one or two treated clusters; the restricted wild bootstrap holds size but has little power there; randomization inference holds size exactly and is coarse (its floor is one over the number of assignments). Earlier text in this repository claimed a wild-bootstrap floor of 2^-G; that claim was false and is retracted (AUDIT.md S2-1).

## Design decisions recorded in `conf/config.yaml`

1. **Primary arm: `synthetic_control`.** `did, dml, causal_forest` are listed as underpowered on the realized binary encoding — they still triangulate, but their p-values are read against the exact randomization floor, never as headline evidence.
2. **Estimation sample ends `2026-05`** (20 zone-months after it dropped). This truncates the estimation sample, not the panel — one config key reverses it.

## What Phase 5 must carry forward

- **Two treatment encodings, never conflated.** The event study and Bacon diagnostics use the binarized onset; the DML checks use the continuous dose. Every table in this phase records which, in a `treatment_encoding` column.
- **Realized and anticipatory doses are separate estimands.** The realized July peak speaks to energized load and the retail outcome; the forecast dose speaks to what the capacity auction priced. They are never merged into one column.
- **Cluster by zone, and do not trust the analytical p-value.** With ~20 zones and fewer treated, cluster-robust asymptotics over-reject. Wild cluster bootstrap and randomization inference are the reported basis.
- **X is not hand-assembled.** It is exactly `role == confounder` in `causal_roles.csv`. The mediators — system load, realized generation shares, LMP, capacity price — stay out at every lag.

_Generated by `src/report/identification.py`. Panel: 20 PJM zones, 137 months, treatment `forecast_dose_share_from2015`, 4 ever-treated._
