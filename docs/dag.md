# The causal DAG — what we condition on, and what we must not

This document encodes the causal structure the whole study rests on. It is written
**before** the panel is assembled, because it decides which columns are allowed to
become controls. The machine-readable version is
[`data/reference/causal_roles.csv`](../data/reference/causal_roles.csv); the control
set `X` used by every downstream estimator is defined as *exactly* the variables with
`role == confounder` there, and `tests/test_no_bad_controls.py` enforces it.

Nothing in this file is an estimate. It is a set of assumptions, stated so they can be
attacked.

---

## 1. The graph

```mermaid
flowchart LR
    subgraph U["Unobserved / pre-determined"]
        Z["Zone attractiveness<br/>(cheap land, tax policy,<br/>fiber, historical rates)"]
        NAT["National shocks<br/>(gas market, macro,<br/>federal policy)"]
    end

    HH["henry_hub_usd_mmbtu"]
    MIX["installed_*_capacity_share<br/>(fleet mix, lagged)"]
    GCE["gas_cost_exposure<br/>= HH x installed gas share"]
    DD["cooling / heating<br/>degree_days"]
    WX(("Weather"))

    D["**D: dc_load_gw**<br/>cumulative energized<br/>data-center load"]

    LOAD["sysload_total_mwh<br/>sysload_peak_mw"]
    GEN["gen_share_* (realized)<br/>net generation, interchange"]
    LMP["lmp_da_usd_mwh"]
    CAP["capacity_price_usd_mwday"]

    Y["**Y: retail_price_usd_mwh**"]

    NEV["n_events_cumulative<br/>(count of curated events)"]
    SALES["retail sales MWh,<br/>customers, revenue"]

    Z --> D
    Z --> Y
    NAT --> HH
    NAT --> D
    HH --> GCE
    MIX --> GCE
    MIX --> LMP
    GCE --> LMP
    GCE --> Y
    HH --> LMP
    HH --> Y
    WX --> DD
    DD --> LOAD
    DD --> Y
    DD --> D

    D --> LOAD
    LOAD --> GEN
    LOAD --> LMP
    LOAD --> CAP
    GEN --> LMP
    LMP --> Y
    CAP --> Y
    D --> CAP

    D --> NEV
    Y -.->|"press attention rises<br/>when bills rise"| NEV
    D --> SALES
    Y -.->|"demand response"| SALES

    classDef conf fill:#dbeafe,stroke:#1e40af,color:#0b1b3a;
    classDef med fill:#fef3c7,stroke:#b45309,color:#3a2a06;
    classDef col fill:#fee2e2,stroke:#b91c1c,color:#3a0b0b;
    classDef tx fill:#dcfce7,stroke:#15803d,color:#052e12;
    class HH,MIX,GCE,DD conf;
    class LOAD,GEN,LMP,CAP med;
    class NEV,SALES col;
    class D,Y tx;
```

Blue = confounder (condition on it). Amber = mediator (do **not** condition on it).
Red = collider / bad control (do **not** condition on it). Green = treatment and
headline outcome. Dotted arrows are the outcome→collider edges that make conditioning
on those nodes actively harmful.

---

## 2. The estimand, stated precisely

> **The total effect** of one additional GW of cumulative energized data-center load in
> a PJM zone on that zone's residential retail electricity price, in `$/MWh per GW`,
> averaged over the post-energization months in the sample.

"Total" is the load-bearing word. It means every channel by which data-center load
reaches the retail bill — more system load, tighter dispatch, higher LMP, higher
capacity clearing prices, more transmission spend — counts as part of the effect we
are measuring. That choice determines everything in §3.

---

## 3. Confounder vs. mediator: the three calls that matter

### 3.1 Total system load is a **mediator**, not a confounder

This is the single most consequential classification in the study.

A data center *is* load. When 1 GW of data center energizes in Dominion, PJM's metered
zonal demand rises by roughly that amount, dispatch moves up the supply curve, and
price rises. The path is:

```
dc_load_gw ──▶ sysload_total_mwh ──▶ lmp_da_usd_mwh ──▶ retail_price_usd_mwh
```

`sysload_total_mwh` sits **on** that path. Conditioning on it asks: *"comparing two
zone-months with the same total load, does data-center load raise price?"* — a question
whose answer is mechanically near zero, because we have held fixed the very quantity
through which the effect travels. It would deliver a confidently-estimated,
tightly-bounded, and completely wrong "no effect here" result.

**Decision: `sysload_total_mwh` and `sysload_peak_mw` are excluded from `X` at every
lag.** They are retained in the panel, prefixed `sysload_`, for the Phase 5 mediation
check that decomposes how much of the total effect runs through metered load.

*A note on lags.* Phase 2's `panel_build.py` put a 12-month lag of system load into the
confounder block, reasoning that lagged load pre-dates current treatment. That
reasoning does not survive a cumulative treatment: `dc_load_gw` at month *t* includes
every data center energized before *t*, so load at *t−12* is a function of treatment at
*t−12*, which is part of treatment at *t*. Lagged load is post-treatment. Phase 3
supersedes that choice, and the config's `confounders.blocks.demand` block is
re-pointed at degree days accordingly.

**What we lose and how we cover it.** Genuine demand shocks *not* caused by data
centers — a hot summer, a manufacturing boom — do confound: they raise price and can
correlate with siting. Dropping realized load leaves them uncontrolled. The cover is
`cooling_degree_days` / `heating_degree_days`, which capture the weather-driven share
of demand variation *without* being downstream of treatment: a data center does not
change the weather. That is the whole reason degree days earn their place in `X` while
the load they drive does not.

### 3.2 Wholesale LMP is a **mediator** for the retail outcome

LMP is the mechanism by which wholesale scarcity becomes a retail bill, through default
service auctions, fuel adjustment clauses, and rate cases. For `Y = retail_price`, LMP
is a mediator and is excluded from `X`.

LMP is also an **outcome in its own right** — `outcomes.wholesale` in the config — and
is analyzed as such. A variable's role is defined relative to the outcome in play; the
roles table records the canonical role plus the context in which it shifts. Because `X`
is drawn only from `role == confounder`, no outcome or mediator can leak in regardless
of which specification is running.

The same argument applies to `capacity_price_usd_mwday` (capacity costs flow into
retail bills through the same tariffs) and to `congestion_price_da` /
`marginal_loss_price_da`, which are LMP components.

### 3.3 Realized generation shares are mediators; **installed** capacity is a confounder

`gen_share_gas` from EIA-930 is *realized dispatch*. Dispatch responds to load within
the hour, and load includes data centers — so realized shares are downstream of
treatment and cannot be controls.

*Installed* nameplate capacity mix is a different object: it is a slow-moving,
largely pre-determined feature of a zone's fleet that shifts the supply curve and helps
explain both why data centers site somewhere (cheap, reliable power) and what prices do
there. It is admissible — **with a caveat that must be respected in construction.**
Over a 2015–2026 window, capacity additions late in the sample are partly *caused* by
load growth, including data centers. Conditioning on contemporaneous installed capacity
would therefore partially condition on a mediator.

**Decision: installed capacity shares enter `X` at a 12-month lag**, so the fleet mix
we condition on pre-dates the load it is being asked to explain. This is a mitigation,
not a proof of exogeneity; the residual risk is documented and revisited in Phase 6.

---

## 4. Colliders and other bad controls

A collider is a variable caused by *both* treatment and something that also drives the
outcome. Conditioning on one manufactures an association where none existed. Two live
examples in this dataset:

**`n_events_cumulative`** — the count of curated data-center events in a zone. It is
caused by actual data-center buildout (treatment) *and* by reporting intensity, which
rises when electricity prices become newsworthy. Outcome → collider ← treatment.
Kept as a data-quality diagnostic; never a control.

**Retail sales volume, customer counts, and revenue** (EIA-861M `sales`, `customers`,
`revenue`). Sales volume is caused by data-center load where data centers are billed
retail, and separately by price through demand response. Revenue is literally
price × quantity — conditioning on it conditions on the outcome. All three are
excluded; `revenue` additionally trips the leakage test in §8.

**Post-2022 LDA separation.** When a Locational Deliverability Area separates in an RPM
auction, it is *because* load grew relative to local capacity, and separation then
drives the zonal capacity price. A "zone is in a separated LDA" indicator is therefore a
collider on the capacity-price path. The `priced_lda` column in the BRA reference table
is retained as metadata and provenance, never as a regressor.

**Demand forecast** (`demand_forecast_mwh`, and PJM's Table B-9b large-load
adjustments). PJM's forecast explicitly incorporates announced data-center load, so it
is a function of treatment. B-9b is best understood as an *alternative forward
measurement of the treatment itself* — which is exactly why it is the causally relevant
load measure for the capacity outcome, since RPM auctions clear against forecast rather
than realized load. It is never a control.

---

## 5. What conditioning is actually doing

The identifying variation after conditioning is: **within-zone, over-time changes in
cumulative energized data-center load, relative to the contemporaneous changes in zones
that did not energize data centers, holding fixed national gas prices, a zone's
gas-price *exposure*, and weather.**

- **Zone fixed effects** absorb everything time-invariant about a zone: cheap land, a
  favorable tax regime, proximity to Ashburn's fiber, a historically low rate base,
  whether the state is restructured. These are the classic siting confounders and they
  are also the most dangerous ones, because they point the *opposite* way from the
  effect — data centers go where power is cheap, which biases a naive cross-sectional
  comparison downward. This is the selection mechanism the Phase 1 synthetic check
  deliberately reproduces (`selection_strength: -2.0`).
- **Time fixed effects** absorb national shocks: the 2021 winter storm, the 2022 gas
  spike, federal policy. Note they also absorb `henry_hub_usd_mmbtu` entirely, since it
  is a single national series — which is precisely why `gas_cost_exposure` exists.
- **`gas_cost_exposure = henry_hub × installed_gas_share(t−12)`** survives both sets of
  fixed effects. A national gas spike hits a gas-heavy zone harder than a nuclear-heavy
  one; that differential is real, time-varying, zone-specific confounding, and it is not
  absorbed by anything else in the model. It is the most important engineered control in
  the panel.
- **Degree days** carry the weather-driven component of demand, standing in for the
  realized load we deliberately refuse to condition on.

**What remains unaddressed** — and no control set can fix it — is a time-varying,
zone-specific shock that moves siting and price together and is not weather, not gas
exposure, and not fixed. A state-level regulatory change that simultaneously attracts
data centers and permits a rate increase would qualify. This is the assumption the
event-study pre-trends in Phase 4 probe, and it is the reason the study is honest about
being observational.

---

## 6. Instrument candidates — recorded, not implemented

Recorded for a possible Phase 6 IV robustness check. None is implemented in Phase 3,
and each has an exclusion-restriction problem stated alongside it.

| Candidate | Relevance | Exclusion-restriction concern |
|---|---|---|
| Long-haul fiber-route density / distance to Ashburn IX | Strong driver of siting; latency is close to a hard constraint | Fiber corridors follow rail and interstate corridors, which also track industrial load and grid topology |
| State data-center sales-and-use tax exemption enactment dates | Sharp, dated, plausibly exogenous to a zone's monthly price path | State legislatures may act on energy policy in the same session; a state-level shock hits both |
| Undeveloped industrially-zoned land within a substation radius | Binding physical constraint on siting | Correlated with rural/low-cost areas, which have different price dynamics |
| Transmission interconnection queue *position* (as-of date) | Determines energization timing given a request | Queue position responds to expected local prices |

---

## 7. Role summary

The authoritative, machine-readable table is
[`data/reference/causal_roles.csv`](../data/reference/causal_roles.csv).

| Role | Meaning | In `X`? |
|---|---|---|
| `treatment` | The causal variable and its variants, lags, and binarizations | No — it is `D` |
| `outcome` | A dependent variable in some specification | No |
| `confounder` | Affects both siting/timing and price; not downstream of treatment | **Yes — `X` is exactly this set** |
| `mediator` | On the causal path from treatment to outcome | No — kept for mechanism analysis |
| `collider` | Jointly caused by treatment and an outcome-driver | No — conditioning creates bias |
| `instrument` | Candidate exogenous shifter of treatment | No — noted for later IV work |
| `key` / `meta` | Identifiers, design flags, provenance, quality indicators | No |

Anything not in that file is not eligible to be a control. Adding a variable to `X`
requires adding a row here first, with a rationale — which is the point.
