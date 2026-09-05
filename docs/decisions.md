# Treatment curation: definitional decisions (Part A)

Written before any curation, because these definitions determine what the study
estimates rather than emerging from whatever the sources happen to contain.

Each decision states what was chosen, the alternatives, and why the alternative was
rejected. Where a decision conflicts with something already in the repo, the conflict is
named rather than quietly resolved.

Facts used below that come from the repo or from a source I opened are cited inline.
Zone summer peaks are PJM's own, from the cached 2026 Load Report
(`data/raw/treatment/pjm_forecast/2026-load-report-data.xlsx`, one sheet per zone,
`PEAK_MW` for target year 2026):

| zone | peak MW | zone | peak MW | zone | peak MW | zone | peak MW |
|---|---|---|---|---|---|---|---|
| DOM | 25,193 | APS | 9,114 | DEOK | 5,323 | PENELEC | 2,820 |
| AEP | 24,635 | PECO | 8,539 | DPL | 4,008 | EKPC | 2,802 |
| COMED | 20,847 | PPL | 7,408 | DAY | 3,357 | DUQ (DLCO) | 2,674 |
| ATSI | 12,770 | BGE | 6,471 | METED | 3,013 | AECO (AE) | 2,563 |
| PSEG (PS) | 10,046 | PEPCO | 6,003 | | | RECO | 406 |

The 62× spread between DOM and RECO is what makes A3 and A4 substantive rather than
bookkeeping.

---

## A1. What event constitutes treatment onset

**Decision. Onset is the first month in which a facility (or an individually evidenced
phase of it) begins drawing load from the grid under a permanent service arrangement.**

Recognized in a document by any of, in descending preference:

1. A utility or ISO statement that the facility/phase is *in service*, *energized*, or
   *taking service* — including a billing-demand series that begins in that month.
2. A local-government **certificate of occupancy** or final electrical inspection sign-off
   for the specific building. This is usually the closest public proxy to energization
   that exists.
3. An operator statement that the facility/phase is *live*, *operational*, *commissioned*,
   or *serving customers* — but only where the statement is dated and building-specific.

Explicitly **not** onset: announcement, land acquisition, groundbreaking, permit
issuance, interconnection-agreement execution, or "opening" language that refers to a
leasing milestone.

**Alternatives rejected.**
- *Announcement date* — rejected outright. Announcement-to-energization runs two to five
  years, so an announcement-dated series shifts the entire event-time axis and silently
  destroys the alignment every dynamic estimator depends on. This is the single failure
  mode with the largest consequence, hence the brief's hard constraint.
- *Interconnection-agreement execution* — a real, dated, often-public milestone, and
  tempting for exactly that reason. Rejected as *onset* because the load is not yet
  drawing; an executed ISA can precede energization by years or be abandoned. It is
  retained separately as the **anticipation** instrument (Part D), which is where its
  value actually lies: it dates when a forward-looking market could have learned.
- *Commercial operation of first phase* — often later than energization (commissioning
  and burn-in draw real load), so it biases onset late. Recorded in its own column, not
  used as onset.
- *Full-campus commercial operation* — rejected; it discards the phased ramp that is most
  of the identifying variation.

**Consequence to accept:** certificates of occupancy exist per building, not per campus,
so this definition pushes curation to the building/phase level. That is more work and it
is the reason Deliverable 1 is phase-level.

---

## A2. Capacity metric

**Decision. Canonical metric is `MW_gross` — total facility demand at the revenue meter,
including cooling, UPS losses, and lighting.** That is the quantity that appears on the
grid, and the grid is what the outcome prices.

Recording policy, which matters more than the choice:

- `capacity_as_reported` holds the source's verbatim string, always.
- `capacity_value` + `capacity_unit` hold the source's own metric, unconverted.
- A separate `capacity_mw_gross_canonical` column holds the converted value, populated
  **only** where a conversion is defensible, alongside `conversion_factor` and
  `conversion_basis`. Never overwrite the native value.
- The derived zone-month series is produced **twice**: a conversion-free variant using
  only rows already reported as gross/metered, and an all-rows variant. If the two
  disagree materially the conversion-free one is the headline.

**Conversion policy.** `MW_critical` (or "IT load") → gross requires a PUE assumption.
PUE is facility-specific, changes over a facility's life, and is exactly the kind of
plausible-looking multiplier that manufactures false precision. So: convert only where the
source states a PUE or a gross figure elsewhere; otherwise leave
`capacity_mw_gross_canonical` **missing** and let the row appear only in the native-metric
column. No default PUE is applied anywhere.

`MW_nameplate` (transformer or switchgear rating) → **never converted.** Nameplate can
exceed sustained draw by a factor of two or more and the ratio is not recoverable from
public sources. Nameplate rows are leads.

`MWh_annual` → **never converted** to MW. Requires a load factor, which is unobserved.

**Alternatives rejected.**
- *MW_critical as canonical* — it is the most commonly reported figure and would maximize
  coverage. Rejected because it systematically understates grid load by 10–60% depending
  on facility vintage and cooling design, and the study's outcome is a grid price.
- *Metered MWh as canonical* — the most truthful measure, and unavailable at facility
  level in any public source I have found. Retained as the ideal that regulatory
  billing-demand series approximate.

**Note on the one series already in the repo.** Dominion's published figure is
*data-center billing demand*, which is metered at the revenue meter and therefore close
to `MW_gross` in kind — but it is a billing basis (a contracted/ratcheted maximum), not a
coincident or average draw, and Dominion's own deck derives coincident demand from it via
historical ratios. It will be recorded with `capacity_unit = MW_contracted` and flagged,
not silently treated as gross.

---

## A3. Dose definition

**Decision. Produce both. Recommend the normalized column as the headline.**

- `dc_load_gw` — absolute cumulative gross load, GW.
- `dc_load_share_zone_peak` — the same divided by a **fixed base-period** zone peak.

**Recommendation: normalized, because absolute levels are economically wrong here.** A
300 MW campus is 1.2% of DOM's peak and 11.2% of DUQ's. Treating those as the same
treatment asserts that a zonal price responds to megawatts rather than to tightness, which
is the opposite of how scarcity pricing works.

**The denominator is the trap, and it decides whether this column is usable.** It must
*not* be the contemporaneous zone peak: data-center load is *in* the contemporaneous peak,
so dividing by it puts a post-treatment quantity in the denominator of the treatment. That
makes the dose a function of a mediator and biases toward zero — precisely the error the
Phase 3 DAG work excluded `sysload_*` from `X` to avoid. The denominator will therefore be
each zone's peak in a **fixed pre-window base period**, held constant across all months.

Separately: `sysload_peak_mw` in the current panel **cannot** supply that denominator. It
is contaminated — 23 of 2,880 rows exceed 10⁶ MW (values up to 2.147×10⁹), and even the
surviving rows are implausible at zone level (RECO shows 417,669 MW against a true peak of
406 MW), indicating a balancing-authority quantity broadcast to zones rather than a zonal
peak. It is classified `mediator` so it never enters `X`, but it is listed as *available*
in the panel profile and it is wrong. **Flagged as a data-quality defect to report.**

**The denominator now exists and is sourced.** PJM's Table B-1 leads each vintage with the
prior year's *metered* and *weather-normalized unrestricted* zone summer peak. Extracting
Table B-1 across all twenty archived vintages therefore yields a realized zone summer-peak
series for 2006–2025, complete for all 20 zones. The dose denominator is fixed at each
zone's **2014 metered summer peak** — the last full year before the panel opens, so it is
predetermined with respect to every in-window treatment path — recorded in
`conf/config.yaml` under `treatment.dose_denominator` and built by
[src/data/pjm_forecast.py](../src/data/pjm_forecast.py) into
`data/reference/pjm_zone_summer_peak_actual.csv`.

This also independently confirms the contamination: PJM reports RECO's 2014 metered summer
peak as **389 MW**, against the panel's 417,669 MW for that zone — a factor of 1,074.

---

## A4. Materiality threshold

**Decision. Materiality = max(25 MW, 1% of the zone's fixed base-period summer peak).**

Rationale for each limb:

- **The 25 MW floor** is not mine: it is the threshold AEP Ohio's proposed data-center
  tariff used to define which new facilities fall under large-load rules
  ([Data Center Frontier, 2024-11-15](https://www.datacenterfrontier.com/energy/article/55242706/aep-hyperscalers-data-center-coalition-mull-energy-tariff-plan-for-ohio-cloud-cluster),
  opened; trade press, tier C, so it anchors a definition rather than a datum). Borrowing a
  regulator-facing threshold beats inventing one.
- **The 1%-of-peak limb** is what makes the threshold comparable across a 62× size range.
  At 1%: DOM 252 MW, AEP 246, COMED 208, ATSI 128, PSEG 100, … DUQ 27, AECO 26, RECO 4.
  The floor binds for the small zones (RECO, DUQ, AECO, EKPC, PENELEC), the percentage
  binds for the large ones.

**Alternatives rejected.**
- *A single absolute MW threshold* (e.g. the repo's current `threshold_gw: 1.0`) — rejected
  for A3's reason: it makes 1 GW simultaneously 4% of DOM and 37% of DUQ, so "treated"
  means something different in every zone.
- *Pure share-of-peak with no floor* — rejected because 1% of RECO is 4 MW, which is a
  single mid-size building and well inside the noise of that zone's price series.

**Sensitivity — and it is not a formality.** The threshold determines whether DOM is a
*cohort* or an *always-treated* unit, which is the difference between having a
staggered-DiD design and not having one:

| threshold | DOM implied cohort | consequence |
|---|---|---|
| 1.0 GW absolute (repo's current) | 2018-05 | DOM is a treated cohort inside the window |
| 1% of DOM peak ≈ 252 MW | **already exceeded at 2013-01** (462 MW) | DOM is **always-treated**; no clean pre-period |
| 0.5 GW (half of current) | ~2015 | cohort near the panel's left edge, short pre-period |
| 2.0 GW (double) | ~2021 | cohort late, short post-period |

**Resolved (2026-07-29): no threshold is the primary estimand.** The threshold question was
escalated because it looked like a choice between an economically correct definition and a
workable design. That framing was the error — it makes the cutoff answerable to the design
rather than to the economics. The primary estimand is therefore the **continuous dose**, and
DOM being always-treated under the economically correct definition is *reported as a result*,
not thresholded away. The binary constructions survive only as secondary specifications,
pre-registered in A10 below so that neither cutoff can be chosen after seeing an estimate.

Consequently the 25 MW / 1%-of-peak rule above is retained **only** as the materiality
filter for *which facilities enter the registry* — a curation-scope rule, deciding what is
worth chasing — and no longer defines treatment.

The "which zones' cohort changes under halving/doubling" table is computable only after
curation and will be produced in `qa_report.md` §9, for S2 and S3 only.

---

## A5. Cohort assignment rule

**Decision.** Cohort = the **first** month a zone's evidenced cumulative dose crosses
materiality, and it is **never reassigned**.

- **Fall-back and re-crossing.** If a zone crosses, drops below (documented
  decommissioning or reclassification), and re-crosses, the cohort stays at the *first*
  crossing. Sun–Abraham and Callaway–Sant'Anna both assume absorbing treatment; letting a
  cohort move would make event time non-monotone and the estimators would be silently
  misapplied. The subsequent history is recorded in `cohort_recross_month` and
  `dose_decrease_reason` so a reader can see it, and any zone with a decrease is named in
  `qa_report.md` §2.
- **Zones already treated at panel start.** Marked `always_treated = yes` and excluded from
  **both** the treated cohorts and the never-treated control pool. An always-treated unit
  has no clean pre-period, so it cannot anchor an event study; and it is emphatically not
  a valid never-treated control, because it is treated. Coding it either way is a
  substantive error. In Callaway–Sant'Anna terms it is simply not in the estimation set —
  it is reported, and its exclusion is stated in the coverage table rather than achieved
  by dropping rows quietly.

**Alternatives rejected.**
- *Reassign the cohort to the most recent crossing* — rejected; breaks the absorbing-
  treatment assumption both headline estimators rely on.
- *Treat always-treated zones as never-treated controls* — rejected; it is the same class
  of error as a fabricated zero, and worse, because it puts treated units in the control
  group and biases the estimate toward zero.
- *Drop always-treated zones silently* — rejected; the count and identity of excluded
  zones is itself a headline finding about what the design can support.

---

## A6. Stock versus flow — and the flow-level zero problem

**Decision.** `dc_load_gw` is the **cumulative stock** in the zone as of that month.
Evidence arrives as increments, so the stock is accumulated — but **not** by a naive
cumulative sum, for a reason that is the flow-level twin of the zero protocol.

> **A cumulative sum over evidenced events silently asserts a zero increment in every
> month that has no event.** For a zone assembled from a handful of scattered facility
> findings, `cumsum` therefore claims to know the level between and after those findings,
> when in fact it knows only a lower bound.

So every zone-month carries exactly one of **four mutually exclusive states** — the
authoritative vocabulary, enforced by the pandera check on `value_status` in
[src/data/treatment.py](../src/data/treatment.py):

| `value_status` | meaning | downstream use |
|---|---|---|
| `evidenced_value` | full accounting believed complete: a census-quality source attests the zone's total | usable as a level |
| `lower_bound` | named facilities sum to ≥ X; the remainder is unknown | a bound, never a level — but analytically usable (below) |
| `evidenced_zero` | the zero protocol is satisfied and logged | usable as a level of zero |
| `missing` | not established | missing |

The distinction that decides a zone's usability: a **census-quality** source enumerates
*all* data-center load in the zone (a utility billing-demand series by customer class, an
IRP large-load table). Only such a zone gets `evidenced_value`. A zone built from named
facilities gets `lower_bound`, because I cannot show I found every facility. Promotion to
census quality requires an explicit entry in `treatment.census_quality_zones` in
`conf/config.yaml`, which is empty by default — coverage can never improve by accident.

**`lower_bound` is a first-class state, not missing with extra steps.** Zonal load is
monotone in the facilities composing it, so a bound is genuinely informative in one
direction:

- A bound **at or above** the treatment threshold *establishes* treatment: whatever the
  unfound remainder adds, the zone is over the line. `treated_post = 1`.
- A bound **below** the threshold establishes nothing, because the remainder is unknown.
  `treated_post` is null — not 0.

That asymmetry is why `treated_post` is nullable and why these cells support
monotone/partial-identification bounds rather than being discarded. Dominion's aggregate is
census-quality for DOM; every other zone will realistically be `lower_bound` at best.

**Alternative rejected.** *Plain `cumsum` with `fillna(0)` on the event grid* — this is
what the repo does today, and it is the mechanism behind the defect in the covering note.

---

## A7. Ramp policy

**Decision. Step at each *evidenced* phase date. Missing between evidenced dates. Never a
linear spread.** A campus with three evidenced phase energizations produces three steps; a
campus with one evidenced date and a known eventual total produces one step at that date
and nothing further until the next evidenced date.

**This decision invalidates part of what is already in the repo, and I am flagging it
rather than leaving it.** The existing DOM series takes each published *annual* increment
and spreads it as twelve equal monthly events. That is interpolation, which this brief
forbids, and it is the mechanism by which the current onset month (2018-05) acquired a
false monthly precision — the underlying evidence resolves the year only.

Two honest ways to record an annual series, both of which I can implement:

- **(a) Annual step.** One event per year at a stated month, `energization_precision =
  year`. No interpolation. Cost: reintroduces a January discontinuity, and an event study
  can mistake a step for onset.
- **(b) Keep the spread, label it.** `energization_precision = year` plus
  `interpolated = yes`, and the derived series carries the flag so downstream can exclude
  it.

**Recommendation: (a).** The brief's constraint is explicit and interpolation is the thing
it most wants to avoid; a visible step artifact is preferable to invisible false precision.
The cost is real and is stated. Not applied unilaterally — it changes an existing series.

---

## A8. Behind-the-meter and on-site generation

**Decision.** Record gross facility load and on-site generation **separately, never
netted silently**:

- `capacity_mw_gross_canonical` — total facility demand.
- `onsite_gen_mw` — nameplate of dedicated on-site or co-located generation.
- `behind_meter_flag` ∈ {yes, no, unknown}, defaulting to **unknown**, never to `no`.
  Absence of evidence of on-site generation is not evidence of its absence.

The derived series reports a `grid_drawn_mw` column = gross − on-site **only where both are
evidenced**, and leaves it missing otherwise. Every behind-the-meter facility is listed by
name in the evidence log, because a co-located nuclear PPA imposes a materially different
grid load than the facility's IT load implies, and these arrangements are concentrated in
exactly the zones (DOM, PPL, ATSI) that matter most.

**Alternative rejected.** *Ignoring behind-the-meter and using gross throughout* —
rejected; it overstates grid load for the fastest-growing, most-publicized subset of
facilities, and it would do so in the treated zone.

---

## A9. Zone boundary versus utility service territory

**Decision.** Assign by **street address → county → zone**, using the repo's existing
`data/reference/zone_county_map.csv` (built in Phase 2 from EIA-861 service territory), with
this tie-break order:

1. If the county maps to exactly one PJM zone, assign it.
2. If the county is claimed by more than one zone, resolve by which utility actually serves
   that *address*, from the serving utility's own tariff or service-territory map.
3. If step 2 cannot be resolved from a document, `pjm_zone` is **missing**. The facility
   stays in the registry as a lead and contributes to no zone-month.

`zone_assignment_basis` records which step was used.

**A facility is never apportioned across zones.** Splitting one discrete facility's
megawatts by customer share — which is the right method for blending *state-level* prices
or weather into zones, and is what Phase 2 does for those — is wrong for a discrete
physical object that sits at one address on one utility's wires.

Municipal and cooperative enclaves are a known failure mode: a facility inside a muni
inside a zone's geographic footprint may not be on the zone's transmission system at all.
Where an address falls in a muni/co-op, `pjm_zone` is missing unless a document places the
load on the zone. EKPC is the live case — it is a generation-and-transmission cooperative
whose footprint Phase 2 had to reconstruct from member systems.

---

## A10. Pre-registered specifications

**Decided and fixed 2026-07-29, before any estimate exists.** Recording these now is the
whole point: a cutoff chosen after seeing a coefficient is not a cutoff, it is a result.

| spec | role | treatment variable | estimator |
|---|---|---|---|
| **S1** | **primary** | continuous dose = data-center load ÷ fixed 2014 zone summer peak | Callaway–Sant'Anna with continuous treatment |
| **S2** | secondary | binary, 1.0 GW absolute crossing | staggered DiD / event study |
| **S3** | secondary | binary, dose **growth** crossing a threshold (§A10.1) | staggered DiD / event study |

Both the absolute-level (`dc_load_gw`) and share-normalized (`dc_load_share_zone_peak`)
columns are built regardless of spec, so S1 can be read either way and the choice is
visible rather than baked in.

### A10.1 Justifying S3's growth threshold

S3 exists because a *level* threshold conflates two different zones: one that has hosted
400 MW of data centers for a decade, and one that added 400 MW in eighteen months. Only the
second is a shock. A growth-based definition targets the second directly, and it is also
the construction most likely to make more than one zone treated, since it does not require
a zone to be large in absolute terms.

The threshold is pinned to a quantity the study already has to defend rather than to a
round number: **onset is the first month in which the trailing-12-month increase in dose
exceeds 1 percentage point of the fixed 2014 zone peak.** Rationale — 1 pp of zone peak over
one year is roughly the point at which added load stops being absorbable by the normal
planning cycle: PJM's own zonal peak forecasts grow around 0.5–1.0%/yr in the vintages
extracted here (Table B-1 ten-year growth rates cluster at 0.7–1.4% in the 2013 vintage and
turn *negative* in several zones by 2023), so a one-year data-center increment of 1 pp is
comparable to or larger than a zone's entire expected annual growth. That is a defensible
economic meaning for "shock", and it is derived from a source in this repository rather than
asserted.

**Sensitivities, also fixed now:** 0.5 pp and 2.0 pp, reported alongside, and a 24-month
trailing window as a timing variant.

### A10.1a S4 — forecast dose, and the role swap

**Added 2026-07-29 after Part D was built.** The realized-load series and the forecast
series have swapped roles, on evidence rather than preference:

| | realized load | PJM forecast revisions |
|---|---|---|
| zones with any evidence | **2 of 20** | **20 of 20** |
| zone-months populated | **9.8%** | **100%** |
| treated clusters, binary | **1** | 4 above +5% of base peak |
| dated by | our reconstruction | PJM's own published cover date |

**S4 (candidate primary): continuous forecast dose.** For zone *z* and vintage *v*,

  `revision[z,v] = F_v(z, v+3) − F_{v−1}(z, v+3)`,  accumulated, ÷ fixed 2014 peak,

stepped at each vintage's published month. `H = 3` matches RPM's three-year-forward
procurement, so the revision is news at the horizon the auction actually prices — and RPM
clears against forecast load, so for the capacity outcome the forecast is not a proxy for
the treatment, it *is* the priced quantity.

**Two baselines, both reported, neither chosen on a result.** The revision series contains a
regime break that is a fact about PJM, not an artefact: vintages 2015–2021 revise nearly
every zone *down* (the documented post-2010 load-growth slowdown), and 2022 onward revise
the data-center zones sharply up. Cumulating from 2015 nets those eras against each other
and partly cancels the signal; cumulating from 2021 isolates the second. Choosing a baseline
by inspecting where the treatment turns is a judgment that must be declared, so
`forecast_dose_share_from2015` **and** `from2021` are both built and carried. No price series
had been examined when this was written, so neither baseline can have been selected on an
outcome — but whichever is used downstream must be named in advance.

**What S4 does not do.** It measures *anticipated* load. A zone with a large upward revision
has not necessarily energized anything. That makes it the right object for capacity prices
and a leading indicator at best for retail prices. The realized series becomes the
**corroborating** series, and the two are never merged into one column.

### A10.2 Leave-DOM-out variants

**Every spec is built in a leave-DOM-out variant from the start**, not added later as a
robustness check. The reason is structural, not stylistic: DOM is simultaneously the largest
zone, the only zone with a census-quality series, and the zone with by far the most
data-center load. Any pooled estimate is therefore at risk of being a DOM estimate wearing a
panel's clothes. Reporting `S1`, `S2`, `S3` and `S1_no_dom`, `S2_no_dom`, `S3_no_dom` side by
side makes that dependence measurable instead of arguable. If the leave-DOM-out estimate is
null or opposite-signed, that is the finding.

---

## What these decisions imply before any curation happens

Three of them have consequences worth stating up front, because they bound the whole
exercise:

1. **A4 + A5 + A10** mean the primary estimand is continuous dose, and that DOM is
   always-treated under the economically correct definition. That is now reported as a
   result rather than removed by choosing a cutoff that preserves a DiD.
2. **A6** means that every zone except DOM is likely to yield a *lower bound* rather than a
   level, because census-quality sources exist per *utility*, not per facility, and I
   cannot demonstrate facility-level completeness.
3. **A3's denominator** is the one thing that got easier: PJM Table B-1 supplies realized
   zone summer peaks for all 20 zones back to 2006, so the share-normalized dose has a
   sourced, predetermined denominator.

None is a reason to stop curating. Together they are why the honest output is likely a
lower-bound dose series with one always-treated zone — supporting a synthetic-control or
dose-response reading, and not supporting staggered DiD.
