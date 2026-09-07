# External validation against the PJM market monitor

The Independent Market Monitor attributes **$6.3 billion** of capacity-market cost in the latest auction year, and **$29.4 billion** over four auctions, to data-center load (sources in `data/reference/imm_attribution.csv`). Those numbers come from re-clearing the capacity auctions without that load; this study measures a retail price. The check below asks only whether the two are the same order of magnitude (acceptable ratio 0.33 to 3).

Study input: synthetic-control gap for Dominion = **+2.60 $/MWh** (mean over 107 post-onset months; in-space placebo p = 0.64), which is **+1.25 $/MWh per GW** over the 2.08 GW increase in Dominion's data-center load.

| bridge | study quantity | value | scaled by | annual cost ($bn) | ratio to IMM latest | in range |
|---|---|---|---|---|---|---|
| dominion_customers | mean post-onset retail gap ($/MWh) | +2.60 | Dominion annual retail sales (MWh) = 9.67e+07 | +0.25 | +0.04 | no |
| pjm_wide_per_gw | gap per GW of added data-center load ($/MWh per GW) | +1.25 | evidenced PJM data-center load increment (GW) x PJM annual load (MWh) = 6.04e+09 | +7.54 | +1.20 | yes |

## How to read this

- The **Dominion-only** bridge is what Dominion's customers pay per year if the whole gap flows into bills. It is one utility, so it should be smaller than a PJM-wide figure.
- The **PJM-wide** bridge extrapolates Dominion's per-GW response to every evidenced GW of data-center load in PJM. The load increment is a lower bound (only four zones publish a series) and the extrapolation is the strongest assumption in the study.
- A negative gap means Dominion's retail price ran *below* its synthetic counterpart; the sign is reported as found, never flipped.

Inputs: EIA-861 2023 Sales_Ult_Cust, utility 19876, TOTAL sales MWh, all states; sum over 4 zones with a PJM-published series of (latest July peak - mean pre-2017-07 July peak); zones without a series contribute 0; EIA-930 PJM demand, calendar 2025.
