# Inference strategy

_Source: real · treatment encoding: binarized · treatment column: `forecast_dose_share_from2015`_

## The clustering decision

Standard errors cluster by **`zone`**. Electricity prices are strongly serially correlated, and Bertrand, Duflo & Mullainathan (2004) showed that difference-in-differences standard errors which ignore serial correlation reject a true null far above their nominal rate. The zone is also the unit at which treatment is assigned, so it is the correct cluster on both counts.

## The limitation, stated up front

- Total clusters: **20**
- **Treated** clusters: **4** — this is the number that governs inference, not the total
- Distinct adoption cohorts: 3
- Distinct randomization assignments: **116280** (exact randomization p-values are multiples of 8.6e-06; that is the floor)

> Inference rests on 4 treated cluster(s) out of 20. In this regime the cluster-robust t over-rejects (on true-null panels with one treated cluster it rejects a 5% test more than half the time) and the restricted wild cluster bootstrap has very little power (measured in inference_validation.csv). Randomization inference over which zone is treated is exact here: there are 116280 distinct assignments, so its p-value is quantized to multiples of 8.6e-06 and can never fall below 8.6e-06. Read the randomization p-value as the honest one; the analytical p-value is shown for comparison only.

## Three inferences, side by side

| method | estimate | t | p |
|---|---|---|---|
| analytical CRV1 (t reference) | -9.0459 | -3.668 | 0.0016 |
| wild cluster bootstrap-t (Rademacher, null imposed, B=9999) | — | -3.655 | 0.0151 |
| randomization inference (onset permuted, 2000 sampled draws) | — | -3.668 | 0.0005 |

**Agreement:** NOTABLE SPREAD -- p ranges 0.0005 to 0.0151 across methods; same qualitative conclusion, different confidence.

## How these methods behave with few treated clusters

Measured, not asserted: `results/tables/inference_validation.csv` reports the rejection rate of each method on panels whose truth is known, for one, two and four treated clusters, under the null and under a moderate effect. The pattern is the MacKinnon–Webb one: with one or two treated clusters the cluster-robust t rejects true nulls far too often, the restricted wild bootstrap almost never rejects anything, and randomization inference is exact but coarse.

## What Phase 5 must do

1. Cluster by `zone` in every specification.
2. With few treated clusters, report the exact randomization p-value as the headline and state its floor; never the analytical one.
3. State the treated-cluster count and the number of distinct assignments next to every p-value.

_Note: the point estimate above is a diagnostic for the inference comparison only. Treatment effects are Phase 5's to report._
