# Identification: is this design credible? (run: s4)

_Phase 4. This report contains **no treatment-effect estimates** — that is Phase 5. Its job is to say, in advance, whether a Phase 5 number would be worth believing._

## Bottom line

5 GREEN, 3 AMBER, 1 RED across 9 assumptions — but the tally is not the headline. What the treatment actually is, and how many clusters carry it, governs everything below.

**Treatment: anticipatory forecast dose (`forecast_dose_share_from2015`).** The cumulative like-for-like revision to PJM's three-year-ahead zonal summer-peak forecast, complete for **all 20 zones** (2400 zone-months), stepped at each January vintage. RPM capacity auctions clear against this forecast, so for the capacity outcome it is the priced quantity itself; for retail price it is a leading indicator of load that has not necessarily energized.

**Binary encoding for the event-study checks:** onset = first month the dose reaches **0.05 of forecast_dose_share_from2015**. That yields **2 treated zone(s)**: DOM, EKPC. With G = 2 the wild cluster bootstrap admits 2^2 distinct draws, so no p-value below **0.25** is attainable from any clustered panel design on this encoding, whatever the effect size.

Dose path, DOM: -0.0446  at 2015-01 → 0.0789  at 2024-12, over 120 evidenced observations.

Dose path, EKPC: 0.0432  at 2015-01 → 0.0211  at 2024-12, over 120 evidenced observations.

**Dose-path caveat.** The treated zone already carries a material dose at its first evidenced observation, so the threshold crossing is a point on a ramp, not an event, and the 'pre-period' is partly treated by construction. The pre-trends and anticipation checks below are therefore **partly mechanical**: an event study asked to find a discontinuity in a ramp reports the ramp. That is a misspecification of the binarized design for this treatment, not independent evidence against parallel trends, and it argues for a dose-response or synthetic-control framing over an event study.

**What that implies for the estimator set:**

- **Binary staggered DiD / event study on this encoding:** G = 2. Inference floor 0.25; above the conventional 0.05 bar, so no result on this arm can be called significant.
- **Continuous-dose DML:** identified off within-zone, over-time variation (zone and period effects partialled out). Whether that variation is rich enough is what the overlap and nuisance rows below measure, and the number of zones with any dose variation is the effective cluster count for it.
- **Synthetic control on the flagship treated zone:** inference from donor permutation, which does not need many treated clusters -- provided the donor pool is measured clean (see the donor-pool row).

## Verdict by assumption

| Assumption | Estimator it protects | Verdict | Evidence |
|---|---|---|---|
| Parallel trends | Staggered DiD / event study | 🟢 GREEN | Sun–Abraham leads: bootstrap sup-t p = 0.637, precision-weighted lead slope p = 0.142 (11 pre-treatment leads, 2 treated zone(s)). The statistic is a maximum, and it is driven by k = -2 at +2.3 $/MWh (|t| = 1.2); 0 of 11 leads exceed |t| = 2. Read the dose-path caveat in the Bottom line before reading this as a parallel-trends failure. |
| No anticipation | Staggered DiD / event study | 🟢 GREEN | Near-onset leads (reference pushed back to k = −4) jointly test p = 0.661. |
| Staggered-timing handling | Staggered DiD | 🟢 GREEN | 0.8% of a naive TWFE estimand would rest on forbidden already-treated-as-control comparisons. The headline estimators use clean controls only, so this is diagnosed rather than suffered. |
| Overlap / positivity | Double ML | 🟢 GREEN | Cross-fit R² of m(X) = 0.015; 98% of dose variance survives X; 0.0% of observations in thin-support bins (n = 2,400 dose cells). |
| Conditional ignorability | Double ML | 🔴 RED | Oster δ = -0.42 at R²max = 0.081 (β moves -5.407 → 0.803 as controls enter). |
| Well-fit nuisances | Double ML | 🟡 AMBER | g(X) = E[Y|X] R² = 0.228, m(X) = E[D|X] R² = 0.015. Cross-fitting leakage-free: True. |
| No bad controls (mediators/colliders excluded from X) | All estimators | 🟢 GREEN | X is exactly the 12 variables tagged `confounder` in causal_roles.csv; 52 mediators/colliders/outcomes are excluded by construction. Overlap between X and the forbidden set: none. Enforced by tests/test_no_bad_controls.py. |
| Valid donor pool | Synthetic control | 🟡 AMBER | 12 non-PJM donor balancing authorities, 99.3% outcome coverage; their data-center exposure is UNMEASURED (no equivalent forecast archive was retrieved), so they are assumed clean, not shown clean. Within PJM, 4 zone(s) carry a realized data-center series (AEP, COMED, DOM, PSEG) and 2 were marked up by more than 5% of base peak in PJM's own forecast by the sample end (AEP, DOM). Any of these outside the treated set (AEP, COMED, PSEG) must be dropped from a within-PJM donor pool: a synthetic treated zone built partly from an exposed donor subtracts part of the shock being measured. |
| Inference valid at this cluster count | All estimators | 🟡 AMBER | 2 treated cluster(s); smallest attainable wild-bootstrap p = 0.25. CONSISTENT -- p ranges 0.1812 to 0.4353 across methods; the methods agree. |

## Recommended adaptations for Phase 5

- **Conditional ignorability** (🔴 RED) — RED -- |delta| = 0.42 < 1: unobservables weaker than observables would suffice to null the effect
- **Well-fit nuisances** (🟡 AMBER) — AMBER -- weak out-of-fold fit for m(X) = E[D|X].
- **Valid donor pool** (🟡 AMBER) — Prefer the within-PJM donor pool screened on PJM's forecast revisions (docs/donor_pool_assessment.md); report the non-PJM pool as a sensitivity of unverified cleanliness, and say so.
- **Inference valid at this cluster count** (🟡 AMBER) — Headline the wild cluster bootstrap p-value, not the analytical one.

## Do the checks themselves work?

A check that has never been shown to fail is not evidence. Every module runs against two sources: the real panel, and panels whose truth is known by construction. That validation caught two defects that would each have produced a confident, wrong verdict:

1. **Unclustered standard errors.** `pyfixest`'s saturated (Sun–Abraham) event study returns iid standard errors unless `cluster=` is passed. Left unclustered, the pre-trends check flagged **80% of true-null panels**.
2. **Miscalibrated joint test.** Even clustered, the aggregated Sun–Abraham standard errors are about **2.5× too small** (measured against 60 draws from a known null; the point estimates are unbiased). The joint test now uses a zone-level cluster bootstrap and a sup-t statistic, which inverts no covariance matrix and so avoids the small-sample inflation a bootstrap Wald form suffers.

Current calibration on purpose-built panels is in `results/tables/pretrends_validation.csv`.

## Design decisions recorded in `conf/config.yaml`

1. **Primary arm: `synthetic_control`.** `did, dml, causal_forest` are listed as underpowered on the realized binary encoding — they still triangulate, but a p-value floored at 0.25 is never read as evidence.
2. **Estimation sample ends `2024-12`** (360 zone-months after it dropped). This truncates the estimation sample, not the panel — one config key reverses it.

## What Phase 5 must carry forward

- **Two treatment encodings, never conflated.** The event study and Bacon diagnostics use the binarized onset; the DML checks use the continuous dose. Every table in this phase records which, in a `treatment_encoding` column.
- **Realized and anticipatory doses are separate estimands.** The realized July peak speaks to energized load and the retail outcome; the forecast dose speaks to what the capacity auction priced. They are never merged into one column.
- **Cluster by zone, and do not trust the analytical p-value.** With ~20 zones and fewer treated, cluster-robust asymptotics over-reject. Wild cluster bootstrap and randomization inference are the reported basis.
- **X is not hand-assembled.** It is exactly `role == confounder` in `causal_roles.csv`. The mediators — system load, realized generation shares, LMP, capacity price — stay out at every lag.

_Generated by `src/report/identification.py`. Panel: 20 PJM zones, 120 months, treatment `forecast_dose_share_from2015`, 2 ever-treated._
