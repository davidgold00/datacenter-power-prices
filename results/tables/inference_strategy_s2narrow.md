# Inference strategy

_Source: real · treatment encoding: binarized_

## The clustering decision

Standard errors cluster by **`zone`**. Electricity prices are strongly serially correlated, and Bertrand, Duflo & Mullainathan (2004) showed that difference-in-differences standard errors which ignore serial correlation reject a true null far above their nominal rate. The zone is also the unit at which treatment is assigned, so it is the correct cluster on both counts.

## The limitation, stated up front

- Total clusters: **16**
- **Treated** clusters: **1** — this is the number that governs inference, not the total
- Distinct adoption cohorts: 1
- Smallest attainable wild-bootstrap p-value: **0.5**

> Inference rests on 1 treated clusters. With Rademacher weights there are 2^1 distinct bootstrap draws, so no wild-bootstrap p-value below 0.5 is attainable regardless of effect size. Cluster-robust asymptotics are not credible at this G; the wild cluster bootstrap and randomization inference are the reported basis, and the analytical CRV1 p-value is shown only for comparison.

## Three inferences, side by side

| method | estimate | t | p |
|---|---|---|---|
| analytical CRV1 (t reference) | 3.4810 | 3.685 | 0.0022 |
| wild cluster bootstrap-t (Rademacher, null imposed, B=9999) | — | 3.669 | 0.4032 |
| randomization inference (onset permuted, 2000 draws) | — | 3.685 | 0.1844 |

**Agreement:** DIVERGENT -- p ranges 0.0022 to 0.4032 across methods, straddling 0.05. The methods disagree about significance; the wild cluster bootstrap and randomization inference are the ones to believe at this cluster count.

## What Phase 5 must do

1. Cluster by `zone` in every specification.
2. Report the wild cluster bootstrap p-value as the headline, not the analytical one.
3. Carry randomization inference for the event-study leads, where the small-G problem is worst.
4. State the treated-cluster count next to every p-value. A p-value that cannot go below a floor set by the design should never be presented without that floor.

_Note: the point estimate above is a diagnostic for the inference comparison only. Treatment effects are Phase 5's to report._
