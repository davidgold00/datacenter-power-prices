# Identification: is this design credible?

_Phase 4. This report contains **no treatment-effect estimates** — that is Phase 5. Its job is to say, in advance, whether a Phase 5 number would be worth believing._

## Bottom line

3 GREEN, 4 AMBER, 2 RED across 9 assumptions — but the tally is not the headline. What the treatment actually is, and how many clusters carry it, governs everything below.

**Treatment: realized data-center load (`dc_load_gw`).** PJM's own zonal "Historical July Peak" of data-center load, evidenced for **4 of 20 zones** and at **July resolution only** (32 zone-months carry a value in the estimation sample). The other zones are *missing*, not untreated -- PJM shows history only where the utility supplied it -- and are used as comparisons on the strength of PJM's forecast revisions showing no data-center markup for them, not on a measured zero.

**Binary encoding for the event-study checks:** onset = first month the dose reaches **1 GW**. That yields **1 treated zone(s)**: DOM. With G = 1 the wild cluster bootstrap admits 2^1 distinct draws, so no p-value below **0.5** is attainable from any clustered panel design on this encoding, whatever the effect size.

Dose path, DOM: 0.662 GW at 2015-07 → 4.53 GW at 2024-07, over 10 evidenced observations. Onset under this encoding: **2017-07**.

**Dose-path caveat.** The treated zone already carries a material dose at its first evidenced observation, so the threshold crossing is a point on a ramp, not an event, and the 'pre-period' is partly treated by construction. The pre-trends and anticipation checks below are therefore **partly mechanical**: an event study asked to find a discontinuity in a ramp reports the ramp. That is a misspecification of the binarized design for this treatment, not independent evidence against parallel trends, and it argues for a dose-response or synthetic-control framing over an event study.

**What that implies for the estimator set:**

- **Binary staggered DiD / event study on this encoding:** G = 1. One cohort means no staggering and an inference floor of 0.5; the arm cannot carry a headline and its leads are read as a diagnostic only.
- **Continuous-dose DML:** identified off within-zone, over-time variation (zone and period effects partialled out). Whether that variation is rich enough is what the overlap and nuisance rows below measure, and the number of zones with any dose variation is the effective cluster count for it.
- **Synthetic control on the flagship treated zone:** inference from donor permutation, which does not need many treated clusters -- provided the donor pool is measured clean (see the donor-pool row).

## Verdict by assumption

| Assumption | Estimator it protects | Verdict | Evidence |
|---|---|---|---|
| Parallel trends | Staggered DiD / event study | 🔴 RED | Sun–Abraham leads: bootstrap sup-t p = 0.005, precision-weighted lead slope p = 0.000 (11 pre-treatment leads, 1 treated zone(s)). The statistic is a maximum, and it is driven by k = -7 (2016-12) at -6.4 $/MWh (|t| = 13.2); 8 of 11 leads exceed |t| = 2. Read the dose-path caveat in the Bottom line before reading this as a parallel-trends failure. |
| No anticipation | Staggered DiD / event study | 🔴 RED | Near-onset leads (reference pushed back to k = −4) jointly test p = 0.000. |
| Staggered-timing handling | Staggered DiD | 🟢 GREEN | 0.0% of a naive TWFE estimand would rest on forbidden already-treated-as-control comparisons. The headline estimators use clean controls only, so this is diagnosed rather than suffered. GREEN here is trivially true with a single cohort, not reassuring. |
| Overlap / positivity | Double ML | 🟡 AMBER | Cross-fit R² of m(X) = -0.582; 158% of dose variance survives X; 81.2% of observations in thin-support bins (n = 32 dose cells). |
| Conditional ignorability | Double ML | 🟢 GREEN | Oster δ = 3.88 at R²max = 0.642 (β moves -3.508 → -2.127 as controls enter). |
| Well-fit nuisances | Double ML | 🟡 AMBER | g(X) = E[Y|X] R² = -0.425, m(X) = E[D|X] R² = -0.582. Cross-fitting leakage-free: True. |
| No bad controls (mediators/colliders excluded from X) | All estimators | 🟢 GREEN | X is exactly the 12 variables tagged `confounder` in causal_roles.csv; 52 mediators/colliders/outcomes are excluded by construction. Overlap between X and the forbidden set: none. Enforced by tests/test_no_bad_controls.py. |
| Valid donor pool | Synthetic control | 🟡 AMBER | 12 non-PJM donor balancing authorities, 99.3% outcome coverage; their data-center exposure is UNMEASURED (no equivalent forecast archive was retrieved), so they are assumed clean, not shown clean. Within PJM, 4 zone(s) carry a realized data-center series (AEP, COMED, DOM, PSEG) and 2 were marked up by more than 5% of base peak in PJM's own forecast by the sample end (AEP, DOM). Any of these outside the treated set (AEP, COMED, PSEG) must be dropped from a within-PJM donor pool: a synthetic treated zone built partly from an exposed donor subtracts part of the shock being measured. |
| Inference valid at this cluster count | All estimators | 🟡 AMBER | 1 treated cluster(s); smallest attainable wild-bootstrap p = 0.5. DIVERGENT -- p ranges 0.0007 to 0.4149 across methods, straddling 0.05. The methods disagree about significance; the wild cluster bootstrap and randomization inference are the ones to believe at this cluster count. |

## Recommended adaptations for Phase 5

- **Parallel trends** (🔴 RED) — Leads are not flat. With a dose that ramps continuously through an arbitrary threshold crossing, an event study reports the ramp itself as a pre-trend; the indicated response is to drop the binarized framing for this treatment in favour of dose-response or synthetic control, NOT to patch the event study with zone-specific trends.
- **No anticipation** (🔴 RED) — RED -- anticipation detected (near-onset joint p = 0.000) and no tested onset shift resolves it. The pre-period is contaminated; a design that separates announcement from energization is needed before the leads can be read as a parallel-trends test.
- **Overlap / positivity** (🟡 AMBER) — AMBER -- m(X) is uninformative out-of-fold (R² = -0.58); residual spread reflects an unpredictive treatment model, not demonstrated overlap. Identification rests on within-zone dose variation; see sub-phase 4.6
- **Well-fit nuisances** (🟡 AMBER) — AMBER -- both nuisances fit poorly out-of-fold. Neyman orthogonality tolerates slow convergence, not arbitrarily bad nuisances; the DML estimate should be read with a wide margin and cross-checked against DiD.
- **Valid donor pool** (🟡 AMBER) — Prefer the within-PJM donor pool screened on PJM's forecast revisions (docs/donor_pool_assessment.md); report the non-PJM pool as a sensitivity of unverified cleanliness, and say so.
- **Inference valid at this cluster count** (🟡 AMBER) — Headline the wild cluster bootstrap p-value, not the analytical one.

## Do the checks themselves work?

A check that has never been shown to fail is not evidence. Every module runs against two sources: the real panel, and panels whose truth is known by construction. That validation caught two defects that would each have produced a confident, wrong verdict:

1. **Unclustered standard errors.** `pyfixest`'s saturated (Sun–Abraham) event study returns iid standard errors unless `cluster=` is passed. Left unclustered, the pre-trends check flagged **80% of true-null panels**.
2. **Miscalibrated joint test.** Even clustered, the aggregated Sun–Abraham standard errors are about **2.5× too small** (measured against 60 draws from a known null; the point estimates are unbiased). The joint test now uses a zone-level cluster bootstrap and a sup-t statistic, which inverts no covariance matrix and so avoids the small-sample inflation a bootstrap Wald form suffers.

Current calibration on purpose-built panels is in `results/tables/pretrends_validation.csv`.

## Design decisions recorded in `conf/config.yaml`

1. **Primary arm: `synthetic_control`.** `did, dml, causal_forest` are listed as underpowered on the realized binary encoding — they still triangulate, but a p-value floored at 0.5 is never read as evidence.
2. **Estimation sample ends `2024-12`** (360 zone-months after it dropped). This truncates the estimation sample, not the panel — one config key reverses it.

## What Phase 5 must carry forward

- **Two treatment encodings, never conflated.** The event study and Bacon diagnostics use the binarized onset; the DML checks use the continuous dose. Every table in this phase records which, in a `treatment_encoding` column.
- **Realized and anticipatory doses are separate estimands.** The realized July peak speaks to energized load and the retail outcome; the forecast dose speaks to what the capacity auction priced. They are never merged into one column.
- **Cluster by zone, and do not trust the analytical p-value.** With ~20 zones and fewer treated, cluster-robust asymptotics over-reject. Wild cluster bootstrap and randomization inference are the reported basis.
- **X is not hand-assembled.** It is exactly `role == confounder` in `causal_roles.csv`. The mediators — system load, realized generation shares, LMP, capacity price — stay out at every lag.

_Generated by `src/report/identification.py`. Panel: 20 PJM zones, 120 months, treatment `dc_load_gw`, 1 ever-treated._
