# Identification: is this design credible?

_Phase 4. This report contains **no treatment-effect estimates** — that is Phase 5. Its job is to say, in advance, whether a Phase 5 number would be worth believing._

## Bottom line

2 GREEN, 4 AMBER, 3 RED across 9 assumptions — but the tally is not the headline.

**Only 1 of 20 PJM zones has a documented treatment series.** The curated events file covers Dominion (DOM) alone, because it is the only zone for which a realised, citable data-center load history could be found; `docs/treatment_coverage.md` records what was searched and rejected. That single fact governs everything below:

- **Inference is bounded by design, not by data.** With 1 treated cluster the wild cluster bootstrap admits only 2^1 distinct draws, so no p-value below **0.5** is attainable at any effect size. Nothing in a clustered panel design can be significant here.
- **The staggered-DiD arm is not viable.** One cohort means no staggering: the Goodman–Bacon decomposition finds 0% forbidden weight because there are no two-cohort comparisons to make. GREEN there is trivially true, not reassuring.
- **The DML arm is barely identified.** A dose that is nonzero in one zone is close to collinear with that zone's fixed effect; what remains is within-DOM variation over time, which is exactly what the pre-trends check flags below.
- **Synthetic control on DOM is the credible arm**, and the one `conf/config.yaml` already names. Its inference comes from donor-permutation RMSPE ratios, which do not need many treated clusters.

### One caveat that changes how the two REDs should be read

The DOM treatment is a **smooth ten-year ramp** (0.54 GW in 2015-01 to 3.58 GW in 2024-12), not an event. The 1.0 GW threshold crossing at 2018-05 is an arbitrary point on that ramp, and the published series is annual, interpolated to months — so onset timing is resolved to roughly ±6 months at best.

This means the pre-trends and anticipation REDs are **partly mechanical**: the "pre-period" already carries 0.54–1.0 GW of treatment. An event study asked to find a discontinuity in a smooth ramp will detect the ramp and report it as a pre-trend. That is a misspecification of the binarized design for this treatment, not independent evidence that parallel trends fails — and it is a further argument for a dose-response or synthetic-control framing over an event study.

## Verdict by assumption

| Assumption | Estimator it protects | Verdict | Evidence |
|---|---|---|---|
| Parallel trends | Staggered DiD / event study | 🔴 RED | Sun–Abraham leads: bootstrap sup-t p = 0.005, precision-weighted lead slope p = 0.184 (11 pre-treatment leads, 1 treated zone(s)). The statistic is a maximum, and it is driven by k = -5 (2017-12) at -8.9 $/MWh (|t| = 13.7); 8 of 11 leads exceed |t| = 2. See the smooth-ramp caveat in the Bottom line before reading this as a parallel-trends failure. |
| No anticipation | Staggered DiD / event study | 🔴 RED | Near-onset leads (reference pushed back to k = −4) jointly test p = 0.000. |
| Staggered-timing handling | Staggered DiD | 🟢 GREEN | 0.0% of a naive TWFE estimand would rest on forbidden already-treated-as-control comparisons. The headline estimators use clean controls only, so this is diagnosed rather than suffered. |
| Overlap / positivity | Double ML | 🟡 AMBER | Cross-fit R² of m(X) = -0.322; 131% of dose variance survives X; 70.0% of observations in thin-support bins. |
| Conditional ignorability | Double ML | 🔴 RED | Oster δ = -0.13 at R²max = 0.081 (β moves -1.500 → 0.067 as controls enter). |
| Well-fit nuisances | Double ML | 🟡 AMBER | g(X) = E[Y|X] R² = 0.228, m(X) = E[D|X] R² = -0.322. Cross-fitting leakage-free: True. |
| No bad controls (mediators/colliders excluded from X) | All estimators | 🟢 GREEN | X is exactly the 12 variables tagged `confounder` in causal_roles.csv; 42 mediators/colliders/outcomes are excluded by construction. Overlap between X and the forbidden set: none. Enforced by tests/test_no_bad_controls.py. |
| Valid donor pool | Synthetic control | 🟡 AMBER | 12 non-PJM donor balancing authorities, 99.3% outcome coverage, 0 with any recorded data-center load. Donors were selected for minimal data-center growth, but that selection remains an assumption rather than a measurement. The zero is uninformative: the curated events file only covers DOM, so no donor could have shown load even if it hosts data centers (see docs/treatment_coverage.md). |
| Inference valid at this cluster count | All estimators | 🟡 AMBER | 1 treated cluster(s); smallest attainable wild-bootstrap p = 0.5. DIVERGENT -- p ranges 0.0004 to 0.4130 across methods, straddling 0.05. The methods disagree about significance; the wild cluster bootstrap and randomization inference are the ones to believe at this cluster count. |

## Recommended adaptations for Phase 5

- **Parallel trends** (🔴 RED) — Leads are not flat. But read the smooth-ramp caveat first: with a continuously ramping dose and an arbitrary threshold crossing, an event study will report the ramp itself as a pre-trend. The indicated response is to drop the binarized event-study framing for this treatment in favour of dose-response or synthetic control, NOT to patch the event study with zone-specific trends.
- **No anticipation** (🔴 RED) — RED -- anticipation detected (near-onset joint p = 0.000) and no tested onset shift resolves it. The pre-period is contaminated; a design that separates announcement from energization is needed before the leads can be read as a parallel-trends test.
- **Overlap / positivity** (🟡 AMBER) — AMBER -- m(X) is uninformative out-of-fold (R² = -0.32); residual spread reflects an unpredictive treatment model, not demonstrated overlap. Identification rests on within-zone dose variation; see sub-phase 4.6
- **Conditional ignorability** (🔴 RED) — RED -- |delta| = 0.13 < 1: unobservables weaker than observables would suffice to null the effect
- **Well-fit nuisances** (🟡 AMBER) — AMBER -- weak out-of-fold fit for m(X) = E[D|X]. A weak m(X) is the less damaging of the two here: it means the dose is not predictable from X, which leaves identifying variation intact, but it also means X is doing little to correct siting selection.
- **Valid donor pool** (🟡 AMBER) — Screen donors for data-center growth from an independent source before the synthetic control is run. A donor that quietly hosts data centers biases the estimate toward zero, and this is now the study's primary arm.
- **Inference valid at this cluster count** (🟡 AMBER) — Headline the wild cluster bootstrap p-value, not the analytical one.

## Do the checks themselves work?

A check that has never been shown to fail is not evidence. Every module runs against two sources: the real panel, and panels whose truth is known by construction. That validation caught two defects that would each have produced a confident, wrong verdict:

1. **Unclustered standard errors.** `pyfixest`'s saturated (Sun–Abraham) event study returns iid standard errors unless `cluster=` is passed. Left unclustered, the pre-trends check flagged **80% of true-null panels**.
2. **Miscalibrated joint test.** Even clustered, the aggregated Sun–Abraham standard errors are about **2.5× too small** (measured against 60 draws from a known null; the point estimates are unbiased). The joint test now uses a zone-level cluster bootstrap and a sup-t statistic, which inverts no covariance matrix and so avoids the small-sample inflation a bootstrap Wald form suffers.

Current calibration on purpose-built panels is in `results/tables/pretrends_validation.csv`.

## Design decisions taken as a result of this phase

Both are recorded in `conf/config.yaml` under `estimation`, so the reasoning travels with the number.

1. **Primary arm: `synthetic_control`.** With 1 treated zone the panel arms cannot carry a headline. `did, dml, causal_forest` are reported as explicitly underpowered cross-checks — they still triangulate, but their p-values must never be read as evidence when the attainable floor is 0.5.
2. **Estimation sample ends `2024-12`.** The treatment is observed only through then; later months would carry a knowingly flat dose. This truncates the estimation sample, not the panel — one config key reverses it.

## What Phase 5 must carry forward

- **Two treatment encodings, never conflated.** The event study and Bacon diagnostics use the binarized onset; DML uses the continuous dose. Every table in this phase records which, in a `treatment_encoding` column.
- **Cluster by zone, and do not trust the analytical p-value.** With ~20 zones and fewer treated, cluster-robust asymptotics over-reject. Wild cluster bootstrap and randomization inference are the reported basis.
- **X is not hand-assembled.** It is exactly `role == confounder` in `causal_roles.csv`. The mediators — system load, realized generation shares, LMP, capacity price — stay out at every lag.

_Generated by `src/report/identification.py`. Panel: 20 PJM zones, 120 months, 1 ever-treated._
