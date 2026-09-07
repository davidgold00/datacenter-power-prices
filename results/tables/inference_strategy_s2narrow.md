# Inference strategy

_Source: real · treatment encoding: binarized · treatment column: `dc_load_gw`_

## The clustering decision

Standard errors cluster by **`zone`**. Electricity prices are strongly serially correlated, and Bertrand, Duflo & Mullainathan (2004) showed that difference-in-differences standard errors which ignore serial correlation reject a true null far above their nominal rate. The zone is also the unit at which treatment is assigned, so it is the correct cluster on both counts.

## The limitation, stated up front

- Total clusters: **16**
- **Treated** clusters: **1** — this is the number that governs inference, not the total
- Distinct adoption cohorts: 1
- Distinct randomization assignments: **16** (exact randomization p-values are multiples of 0.0625; that is the floor)

> Inference rests on 1 treated cluster(s) out of 16. In this regime the cluster-robust t over-rejects (on true-null panels with one treated cluster it rejects a 5% test more than half the time) and the restricted wild cluster bootstrap has very little power (measured in inference_validation.csv). Randomization inference over which zone is treated is exact here: there are 16 distinct assignments, so its p-value is quantized to multiples of 0.0625 and can never fall below 0.0625. Read the randomization p-value as the honest one; the analytical p-value is shown for comparison only.

## Three inferences, side by side

| method | estimate | t | p |
|---|---|---|---|
| analytical CRV1 (t reference) | 0.4805 | 0.573 | 0.5752 |
| wild cluster bootstrap-t (Rademacher, null imposed, B=9999) | — | 0.571 | 0.6126 |
| randomization inference (onset permuted, exact over 16 assignments) | — | 0.573 | 1.0000 |

**Agreement:** CONSISTENT -- p ranges 0.5752 to 1.0000 across methods; the methods agree.

## How these methods behave with few treated clusters

Measured, not asserted: `results/tables/inference_validation.csv` reports the rejection rate of each method on panels whose truth is known, for one, two and four treated clusters, under the null and under a moderate effect. The pattern is the MacKinnon–Webb one: with one or two treated clusters the cluster-robust t rejects true nulls far too often, the restricted wild bootstrap almost never rejects anything, and randomization inference is exact but coarse.

## What Phase 5 must do

1. Cluster by `zone` in every specification.
2. With few treated clusters, report the exact randomization p-value as the headline and state its floor; never the analytical one.
3. State the treated-cluster count and the number of distinct assignments next to every p-value.

_Note: the point estimate above is a diagnostic for the inference comparison only. Treatment effects are Phase 5's to report._
