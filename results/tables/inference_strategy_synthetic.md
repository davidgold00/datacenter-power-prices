# Inference strategy

_Source: synthetic · treatment encoding: binarized · treatment column: `dc_load_gw`_

## The clustering decision

Standard errors cluster by **`zone`**. Electricity prices are strongly serially correlated, and Bertrand, Duflo & Mullainathan (2004) showed that difference-in-differences standard errors which ignore serial correlation reject a true null far above their nominal rate. The zone is also the unit at which treatment is assigned, so it is the correct cluster on both counts.

## The limitation, stated up front

- Total clusters: **40**
- **Treated** clusters: **12** — this is the number that governs inference, not the total
- Distinct adoption cohorts: 11
- Distinct randomization assignments: **2676111755885568000** (exact randomization p-values are multiples of 3.74e-19; that is the floor)

> Inference rests on 12 treated clusters out of 40. Cluster-robust asymptotics remain optimistic at this count; the wild cluster bootstrap and randomization inference (2676111755885568000 distinct assignments, floor 3.74e-19) are the reported basis.

## Three inferences, side by side

| method | estimate | t | p |
|---|---|---|---|
| analytical CRV1 (t reference) | 26.2635 | 12.106 | 0.0000 |
| wild cluster bootstrap-t (Rademacher, null imposed, B=9999) | — | 12.022 | 0.0001 |
| randomization inference (onset permuted, 2000 sampled draws) | — | 12.106 | 0.0005 |

**Agreement:** NOTABLE SPREAD -- p ranges 0.0000 to 0.0005 across methods; same qualitative conclusion, different confidence.

## How these methods behave with few treated clusters

Measured, not asserted: `results/tables/inference_validation.csv` reports the rejection rate of each method on panels whose truth is known, for one, two and four treated clusters, under the null and under a moderate effect. The pattern is the MacKinnon–Webb one: with one or two treated clusters the cluster-robust t rejects true nulls far too often, the restricted wild bootstrap almost never rejects anything, and randomization inference is exact but coarse.

## What Phase 5 must do

1. Cluster by `zone` in every specification.
2. With few treated clusters, report the exact randomization p-value as the headline and state its floor; never the analytical one.
3. State the treated-cluster count and the number of distinct assignments next to every p-value.

_Note: the point estimate above is a diagnostic for the inference comparison only. Treatment effects are Phase 5's to report._
