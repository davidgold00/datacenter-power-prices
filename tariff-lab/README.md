# Tariff Exposure Lab

**Should a utility fund the full connection now, or stage the investment until contracted load materializes?** This screen isolates a mechanism the historical retail-price study does not measure: what minimum revenue a large-load contract might support, and how much investment remains exposed if the customer ramps slowly, draws less than contracted, or exits.

The two options are compared against the same illustrative investment hurdle. The output is a **screening proxy**, not an approved bill, an investment recommendation, an estimate of avoided cost, or a claim about household rates. Minimum charges are contractual obligations where applicable, not receipts that have been collected.

## Try the worked example

Requires Node.js 22 or later, with no dependencies, account, or API key. From the repository root:

```sh
node tariff-lab/calculator.mjs tariff-lab/example-dominion.json --summary
node tariff-lab/calculator.test.mjs
```

Remove `--summary` for a month-by-month trace. The input can also be piped on stdin. The Dominion example compares a hypothetical $1.10M investment hurdle against one month of assumed credits to isolate the billing mechanism, not to make a realistic one-month capital plan. It produces a $1.025M tariff-based minimum-charge proxy versus $1.275M if a planner applies 85% to every component. That changes the screen's answer. The same 100 MVA hypothetical agreement has $150M of initial collateral at the full requirement, or $45M when the 70% relief is externally confirmed. Neither amount is treated as recurring cash or added to the investment threshold.

## How it works

| Selected tariff | Rules modeled | Source and vintage |
|---|---|---|
| Dominion Virginia GS-5 / Section XXVII | Keep 85% distribution and transmission floors separate from 60% generation. Compute initial collateral at $1.5M/MVA, 70% relief if qualified, and scheduled release in annual fourteenths. Use the agreed ESA capacity by month as input; for unreduced post-ramp exit, replace the remaining recurring charges with their nominal fee proxy at termination. | [SCC stamped filing, accepted October 14, 2026](https://www.scc.virginia.gov/docketsearch/DOCS/8f5h01%21.PDF#page=2), §XXVII C–E, effective January 1, 2027. [Commission summary](https://www.scc.virginia.gov/about-the-scc/newsreleases/release/scc-issues-order-on-dev-biennial-review-2025/scc-rules-in-dev-biennial-review-case.html). |
| AEP Ohio Schedule DCT | New single-location load above 25 MW. During a ramp, 85% of agreed ramp kW. Afterward, use the larger of the capped tier formula and 85% of the highest preceding 11 monthly billed peaks. Actual metered demand participates in each month's billed history. Failed energization uses full contract kW only where the filed no-alternative-agreement rule applies. Separate collateral and conditional exit inputs use utility-confirmed totals, not this screen's proxy. | [PUCO tariff book 22](https://dam.assets.ohio.gov/image/upload/puco.ohio.gov/empliibrary/files/docketing/tariffs/Electric/Ohio%20Power%20dba%20AEP%20Ohio/PUCO%2022.pdf#page=116), Schedule DCT sheets 223-1 to 223-7, including revised sheets effective August 28, 2026. [Utility tariff portal](https://www.aepohio.com/company/about/rates/data-center-tariff/). |

1. Convert applicable terms to a monthly **demand floor** in the tariff's native unit: Virginia facility kVA or Ohio demand kW. Do not equate the two systems or compare nominal kW/kVA numerically.
2. Apply explicit analyst-supplied unit-charge assumptions to create a **minimum-charge proxy**, then discount the selected contractual cash-flow scenario to today. In an exit scenario use the lump-sum proxy at exit, not that fee plus the future recurring charges. For Ohio the option is not used until the fifth year after the ramp is complete.
3. Subtract the resulting present value from the stated at-risk investment, with a floor of zero. The PV is an illustrative break-even investment **if** every modeled dollar is collectible and available for capital recovery. It is not net cash flow after O&M, taxes, sharing, or financing constraints. The flat-rule baseline is 85% of final contract capacity every modeled month and every priced component, with identical rate/discount assumptions. It is intentionally a shorthand, not an alternative tariff.
4. Report initial collateral outside both investment calculations. Credit relief is a user-confirmed status; the tool does not assess a credit rating, parent guarantee, or liquidity. If default risk and ability to draw collateral matter, analyze those separately. Do not add collateral to the same guaranteed charges it secures.

## Input contract and limits

| Input | Meaning |
|---|---|
| `tariff`, `eligible_new_service`, `capacity` | Dominion or Ohio; explicit external confirmation that the selected vintage and new-service scope apply; final ESA facility capacity in kVA or Ohio contract capacity in kW. |
| `term_months`, `decision_months`, `agreed_ramp_capacities` | Initial term (168 months for Dominion; no less than ramp plus 96 for Ohio); number of months counted in the screen absent exit; optional sequence of positive agreed ramp capacities in native units, up to 48 months. The tool does not determine whether a proposed ramp would be approved. |
| `net_investment`, `annual_discount_rate`, `assumed_unit_rates` | Capital at risk today after independently assessed contributions, annual decimal discount rate, and modeled monthly unit rates. Virginia uses `distribution`, `transmission`, `generation`; set an inapplicable component to zero only after verification. Ohio uses `demand` and `fixed`. The hypothetical rates in fixtures are not filed charge schedules. |
| `monthly_metered_kw` | Ohio only: one assumed peak per term month, used to propagate the ratchet from the start of a new contract, not to bill actual kWh. Omit for the failed-energization scenario. |
| `credit_relief_qualifies`, `utility_confirmed_full_term_minimum_total` | Explicit qualification flag; for Ohio provide the independently determined full-term minimum charges including applicable riders at collateral calculation, even when modeling an exemption. Virginia relief and the Ohio credit-and-liquidity waiver are different. |
| `exit_after_month`, `utility_confirmed_exit_minimum_total` | Optional qualifying exit after completed months in the initial term. For Ohio provide the independently determined 36-month charge amount after notice. For Dominion assume current modeled rates at exit apply to the entire unreduced remainder; the example approximates settlement as a lump sum at exit. Verify notice, eligibility, rates, and payment schedule independently. |
| `failed_to_energize`, `confirm_ohio_no_alternative_agreement` | Optional Ohio failure to energize; explicitly confirm no alternative utility agreement. Mutually exclusive with supplied ramp or in-service exit scenarios. |

Out of scope: multi-site/affiliate stacking, existing or incremental ESA vintages, competitive supply and exemptions, reassignment or prior capacity reductions, force majeure, penalties, riders' full mechanics, actual bill computation, pre-service Virginia cancellation, and nonpayment enforcement. The screen intentionally avoids inference when a qualifying scenario has missing fields. It does not automatically update when a tariff changes.

## Verification

Twelve hand-worked checks in the companion test cover both Ohio tier boundaries, ramp and ratchet, collateral qualification and Virginia release, non-energization, exit, and investment-hurdle flips. Three constructed cases produce opposite screen results under the flat shortcut. These are diagnostic counterexamples, not an estimate of the frequency of wrong decisions in practice. The tests compare implementation to hand arithmetic from the cited rules. No utility has validated the results or supplied confidential contracts. A clause-finding agent and human time/accuracy benchmark are not part of this release.
