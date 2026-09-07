# What this project found, for a non-technical reader

## Why the question matters

Data centers are the fastest-growing source of new electricity demand in the United
States, and Northern Virginia hosts more of them than anywhere else. When demand grows
faster than supply, prices rise, and everyone on the same grid pays. PJM's own market
monitor has said that data-center demand added about $6 billion a year to what the
region pays generators to be available. The open question is whether that shows up on
households' bills, and by how much per gigawatt of new load. That number decides whether
regulators should redesign residential rates now or treat the cost as a wholesale-market
problem to be fixed at the auction.

## How it was measured

Prices move for many reasons, so the study does not compare prices before and after
data centers arrived. Instead it builds a stand-in for the region without them.

1. **Find the treatment.** The study uses PJM's own published accounting of
   data-center load by zone, which exists for four zones and once a year. Dominion, the
   Northern Virginia utility zone, is the only one with a long history above one
   gigawatt; it crossed that line in July 2017 and reached 5.6 GW by July 2025.
2. **Build a twin.** Fifteen PJM zones without measured data-center exposure are combined,
   with weights chosen so the combination matched Dominion's residential price, weather
   and power-plant mix in the years before 2017. The result is a "synthetic Dominion" that
   shows what Dominion's price would have done without the data-center boom.
3. **Read the gap.** After 2017 the difference between real Dominion and its twin is the
   estimated effect. Dividing by the gigawatts added turns it into the study's unit.
4. **Ask whether the gap is unusual.** The same twin-building is done for every donor
   zone as if it had been the treated one. If untreated zones routinely show gaps as big
   as Dominion's, the gap is noise, not an effect.

## What was found

Dominion's residential price ran about **2.6 dollars per megawatt-hour above its twin**
on average after 2017, roughly 2% of the price, or about $2.60 a month for a household
using 1,000 kWh. Per gigawatt of added data-center load that is about $1.25 per MWh.

**That gap cannot be told apart from zero.** Untreated zones fitted the same way show
gaps from about −16 to +5 dollars; Dominion's fit ratio sits in the middle of the pack
(p = 0.64); removing a single donor zone can flip the sign; and the gap did not grow as
the load quintupled, which a real price effect would have done. The honest conclusion is:
**no detectable effect on residential prices through May 2026.**

## How we know the method is credible

- On invented data with a known answer, designed to fool simpler methods, the pipeline
  lands within about 1% of the answer and the simple method misses by 12%. Repeating that
  on eight invented datasets shows the pipeline's stated margin of error is somewhat too
  narrow; the report says so next to the number.
- Before onset, Dominion's price did not drift away from its comparison zones, tested by
  a method that is valid when only one region is treated (an earlier test in this project
  fired on every true-null dataset in that situation; the audit caught it, and the report
  says so).
- Three "placebo" experiments, where no effect can exist (a fake start date, fake treated
  zones, and the weather as the outcome), all come back empty.
- The estimate, scaled up to every gigawatt of data-center load in PJM, lands at about
  1.2 times the market monitor's independent figure. That agreement is reported, and then
  discounted: an estimate that cannot be told from zero does not confirm anything.

## Where it could be wrong

- There is one treated region, and residential prices are published by state, so the
  comparison rests on ten distinct price paths. The test is exact but coarse.
- The data-center effect on wholesale prices arrived through the 2025/26 capacity
  auction, which reached bills only from mid-2025. The study holds one year of it, and
  that year shows the largest gap since 2020. If a retail effect is coming, it may be
  arriving just after the window closes.
- The treatment is measured once a year, so timing within the year is unknown.

## What to do with it

Act on the capacity-market evidence, which is large and independently measured, rather
than on a retail-price effect this study cannot find. Re-run the study when the next two
delivery years are in the bills; the pipeline is built and will update the number itself.

## Where the numbers are

`RESULTS.md` (the summary), `results/index.html` (the figures, each with a reading),
`results/predictions.csv` (every number behind every figure), and
`findings_ledger.csv` (every claim mapped to the file that produces it).
