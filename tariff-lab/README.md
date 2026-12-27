# Tariff Exposure Lab

A utility may need to start paying for a data center's grid connection before the customer reaches full load. **A utility capital planner uses this tool to screen whether the proposed investment is supported by the contract's minimum charges, or whether to stage the build, seek better terms, or escalate for review.**

For a specific contract scenario, enter the tariff, contracted capacity and ramp, an assumed charge schedule, the investment at risk, and the period to screen. The calculator shows:

- **What the customer would owe at minimum in the model:** the month's demand floors and the corresponding charge estimate, based on the rates entered.
- **How much of the investment those charges could cover:** their present value, the shortfall against the amount at risk, and whether a flat 85% shortcut would change the result.
- **What security the customer would post:** an initial collateral figure reported separately. Collateral secures payment; it is not added to the amount available to cover the investment.

The tool models selected terms from two real filings: Dominion Virginia GS-5 and AEP Ohio Schedule DCT. Scenario inputs and worked examples are illustrative. This is not a billing tool, a forecast of collections, or evidence of household savings. It complements the [historical retail-price study](../RESULTS.md), which asks a different question.

## Worked example: one planning decision

A new Dominion customer contracts for **100 MVA (100,000 kVA)**. For this one-month teaching example, the planner is screening **$1.10M of at-risk investment**, with no discounting and assumed monthly rates of $3 for distribution, $2 for transmission, and $10 for generation per unit of the respective floor. These are example rates, not quoted electric rates.

| What the planner checks | Filed demand floors | Flat 85% shortcut |
|---|---:|---:|
| Distribution and transmission, each | 85,000 kVA | 85,000 kVA |
| Generation | 60,000 kVA | 85,000 kVA |
| Estimated minimum charge | $1,025,000 | $1,275,000 |
| Compared with the $1.10M hurdle | **$75,000 short** | **$175,000 above** |

The shortcut assumes a generation charge on 25,000 more kVA and overstates the modeled minimum by **$250,000**. It would clear a hurdle that the filed floors do not. That is a reason to revisit the plan, not an instruction to reject the connection. A real planner would run the contract horizon and verify rates, expenses, and what can actually be collected.

**Separate credit check:** the same illustrative contract has **$150M** of initial collateral at the full requirement (100 MVA × $1.5M/MVA), or **$45M** if qualification for the 70% reduction is confirmed. Neither changes the $75,000 shortfall above.

## Walk through the calculator

Requires Node.js 22 or later, with no dependencies, account, or API key.

1. From the repository root, run the included example:

   ```sh
   node tariff-lab/calculator.mjs tariff-lab/example-dominion.json --summary
   ```

2. Compare `break_even_investment_proxy` with `flat_break_even_investment_proxy`: these are the maximum investments that each modeled charge stream could cover under the stated assumptions. Then read `residual_investment_proxy` for the uncovered amount and `recommendation_changes` to see whether the shortcut flips the screen. The `initial_collateral_usd` field is a separate credit result.
3. Remove `--summary` to see the demand floor and charge estimate month by month. Copy the example JSON to run different assumptions, using the field guide below. For Ohio, also supply the projected monthly peaks and get utility-confirmed totals where indicated.
4. Run `node tariff-lab/calculator.test.mjs` to reproduce the 12 hand-worked checks.

## Rules and assumptions

| Selected tariff | Rules modeled | Source and vintage |
|---|---|---|
| Dominion Virginia GS-5 / Section XXVII | Keep 85% distribution and transmission floors separate from 60% generation. Compute initial collateral at $1.5M/MVA, 70% relief if qualified, and scheduled release in annual fourteenths. Use the capacity agreed in the electric service agreement (ESA) for each month; for unreduced post-ramp exit, replace the remaining recurring charges with their nominal fee proxy at termination. | [SCC stamped filing, accepted October 14, 2026](https://www.scc.virginia.gov/docketsearch/DOCS/8f5h01%21.PDF#page=2), §XXVII C–E, effective January 1, 2027. [Commission summary](https://www.scc.virginia.gov/about-the-scc/newsreleases/release/scc-issues-order-on-dev-biennial-review-2025/scc-rules-in-dev-biennial-review-case.html). |
| AEP Ohio Schedule DCT | New single-location load above 25 MW. During a ramp, 85% of agreed ramp kW. Afterward, use the larger of the capped tier formula and 85% of the highest preceding 11 monthly billed peaks. Scenario metered peaks feed the billing history used by later months. Failed energization uses full contract kW only where the filed no-alternative-agreement rule applies. Separate collateral and conditional exit inputs use utility-confirmed totals, not this screen's proxy. | [PUCO tariff book 22](https://dam.assets.ohio.gov/image/upload/puco.ohio.gov/empliibrary/files/docketing/tariffs/Electric/Ohio%20Power%20dba%20AEP%20Ohio/PUCO%2022.pdf#page=116), Schedule DCT sheets 223-1 to 223-7, including revised sheets effective August 28, 2026. [Utility tariff portal](https://www.aepohio.com/company/about/rates/data-center-tariff/). |

1. Convert applicable terms to a monthly **demand floor** in the tariff's native unit: Virginia facility kVA or Ohio demand kW. Do not treat kW (real power) and kVA (apparent power) as interchangeable.
2. Apply explicit analyst-supplied unit-charge assumptions to create a **minimum-charge proxy**, then discount the selected contractual cash-flow scenario to today. In an exit scenario use the lump-sum proxy at exit, not that fee plus the future recurring charges. For Ohio the tool allows this option only after five full post-ramp years, with a separately confirmed 36-month charge amount.
3. Subtract the resulting present value from the stated at-risk investment, with a floor of zero. The PV is an illustrative break-even investment **if** every modeled dollar is collectible and available for capital recovery. It is not net cash flow after O&M, taxes, sharing, or financing constraints. The flat-rule baseline is 85% of final contract capacity every modeled month and every priced component, with identical rate/discount assumptions. It is intentionally a shorthand, not an alternative tariff.
4. Report initial collateral outside both investment calculations. Credit relief is a user-confirmed status; the tool does not assess a credit rating, parent guarantee, or liquidity. If default risk and ability to draw collateral matter, analyze those separately. Do not add collateral to the same guaranteed charges it secures.

## Input fields and limits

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

## Research extension: tariff clause review

The separate [source-backed review prototype](agent/README.md) compares historical Indiana, Kentucky and Missouri filings, adds a source-ID evidence gate and runs narrow demand-component scenarios only after explicit review. The frozen keyword baseline was incomplete on all three cases. Optional local model uplift and reviewer time have not been measured; the original calculator and retail-price findings are unchanged.
