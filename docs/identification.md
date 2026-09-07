# Identification: what each estimator assumes, and how Phase 4 tests it

This document is the contract for Phase 4. It states, per estimator, the assumptions
that must hold for its number to be causal; which of those are testable, which are
only *boundable*, and which check in `src/identification/` interrogates each one.

Phase 4 produces **no treatment effects**. It produces the evidence that decides
whether the Phase 5 numbers are worth reporting. A failed check is a finding, written
up and adapted to — never tuned away.

---

## 1. Why triangulate three estimators

The three estimators lean on *different* assumptions. That is the whole point: an
effect that survives all three is not an artefact of any single identifying story.
Where they disagree, the disagreement localises which assumption is doing the work.

| | Double ML (primary) | Staggered DiD / event study | Synthetic control |
|---|---|---|---|
| Identifying idea | Selection on **observables** `X` | Selection on **unobserved fixed** unit and time effects | Selection on a **low-rank factor structure** |
| Treatment used | Continuous dose `dc_load_gw` | Binarized onset + `cohort` | Continuous, one treated unit (DOM) |
| Fails when | An unobserved confounder moves `D` and `Y` | Treated and control zones were on diverging paths | No donor mix reproduces the treated unit's pre-period |
| Phase 4 check | §5 sensitivity, §4 overlap, §8 nuisance fit | §3 pre-trends, §6 anticipation + staggering | §7 pre-period RMSPE, donor validity |

Crucially, **conditional ignorability (DML) and parallel trends (DiD) are not nested.**
DML can be right where DiD fails (if the confounder is observed and time-varying), and
DiD can be right where DML fails (if the confounder is unobserved but fixed). Agreement
across them is therefore informative rather than mechanical.

---

## 2. Two treatment representations, deliberately

The phase uses **two** encodings of the same underlying exposure. They are never
interchangeable and are never pooled.

| | **Binarized** | **Continuous dose** |
|---|---|---|
| Definition | Zone is treated from the first month cumulative energized data-center load crosses `treatment.threshold_gw` (= 1.0 GW). `cohort` = that month. | `dc_load_gw` — cumulative energized data-center load in GW. |
| Used by | Event study (§3), Goodman–Bacon (§6), anticipation (§6), in-space placebo (§9) | DML overlap (§4), coefficient stability (§5), nuisance diagnostics (§8) |
| Why | Event-study and staggered-DiD theory is written for absorbing binary adoption; `cohort` is what defines relative event time. | The economics is a *dose* response — 3 GW should not be coded the same as 1 GW — and DML handles continuous treatment natively. |

A statement about "the treated group" always refers to the binarized encoding; a
statement about "a $/MWh per GW" always refers to the dose. Conflating them is the
easiest way to produce a plausible-looking wrong number, so every table in this phase
records which encoding it used in a `treatment_encoding` column.

---

## 3. Assumption → check map

### 3.1 Double Machine Learning (primary)

| Assumption | Testable? | Check | Artifact |
|---|---|---|---|
| **Conditional ignorability** — `D ⟂ Y(d) \| X`. No unobserved common cause of data-center siting and price, given `X`. | **No.** Untestable in principle. | Bounded two ways: coefficient stability across nested control blocks, and an Oster-style δ (how much stronger selection on unobservables would have to be than on observables to null the result). | `coef_stability.csv` |
| **Overlap / positivity** — for a continuous dose, every region of `X` must retain non-degenerate variation in `D`. | **Yes.** | Cross-fitted `m(X) = E[D\|X]`; inspect the residual `v = D − m(X)`. If `v` collapses anywhere, `D` is deterministic in `X` there and no counterfactual exists. | `overlap_treatment.png`, `overlap_diagnostics.csv` |
| **Well-fit nuisances** — Neyman orthogonality tolerates slow nuisance convergence, not arbitrarily bad fits. | **Yes.** | Out-of-fold cross-fit R² and calibration for `g(X) = E[Y\|X]` and `m(X)`. | `nuisance_diagnostics.csv` |
| **No bad controls** — `X` contains no mediator or collider. | **Yes, by construction.** | `X` is *exactly* `role == confounder` in `causal_roles.csv`; `tests/test_no_bad_controls.py` fails the build otherwise. | test |
| **Cross-fitting is leakage-free** | **Yes.** | Folds assigned by zone; no row's own outcome trains the nuisance that predicts it. | `nuisance_diagnostics.csv` |

### 3.2 Staggered difference-in-differences / event study

| Assumption | Testable? | Check | Artifact |
|---|---|---|---|
| **Parallel trends** — absent treatment, treated and control zones would have moved together. | **Partially.** Pre-treatment leads are testable; the counterfactual post-period is not. | Dynamic event study with leads `k = −12 … −2` (reference `k = −1`), plus a joint Wald test that all leads are zero. | `pretrends_event_study.png`, `pretrends.csv` |
| **No anticipation** — price does not respond before onset. Genuinely at risk here: interconnection agreements and capacity auctions are forward-looking. | **Yes.** | Near-onset leads `β₋₁, β₋₂, β₋₃` against a k = −4 reference, by randomization across zones when treated clusters are few; plus a sensitivity that shifts onset earlier. | `anticipation_near_onset.csv`, `anticipation_onset_shift.csv` |
| **Correct handling of staggered, heterogeneous timing** | **Yes, diagnosable.** | Goodman–Bacon decomposition of the naive TWFE estimand: how much weight sits on forbidden already-treated-as-control 2×2s. | `bacon_decomposition.png`, `bacon_decomposition.csv` |
| **Valid comparison group** — controls are never-treated or not-yet-treated, never already-treated. | **Yes, by construction.** | Sun–Abraham / Callaway–Sant'Anna use clean controls by design. Bacon quantifies what naive TWFE *would* have done wrong. | as above |

### 3.3 Synthetic control

| Assumption | Testable? | Check | Artifact |
|---|---|---|---|
| **Good pre-treatment fit** — the donor mix reproduces the treated unit before onset. | **Yes.** | Pre-period RMSPE, and a hard gate: a fit whose pre-period loss is not below uniform donor weights is rejected, never written. | `synthetic_control_estimate.csv` |
| **Valid donor pool** — no donor is itself treated or spilled onto. | **Yes.** | Donors are PJM zones screened on PJM's own forecast revisions and realized series (docs/donor_pool_assessment.md); in-space placebos re-fit every donor as pseudo-treated. | `synthetic_control_placebos.csv`, `synthetic_control_weights.csv` |
| **No interference / SUTVA** — a data center in DOM does not move price in the donors. | **Weakly.** | Donors are outside PJM, so no shared capacity auction; residual concern is gas-market linkage, which `X` absorbs. | discussed in verdict |

---

## 4. Inference, and the small-cluster problem

Treated units are counted in the low tens, not the hundreds. This changes what
inference is honest.

1. **Serial correlation.** Electricity prices are strongly autocorrelated. Standard
   errors that ignore this are badly anti-conservative (Bertrand, Duflo & Mullainathan
   2004), so all SEs cluster by `zone`.
2. **Too few clusters.** Cluster-robust asymptotics need many clusters. With ~20 PJM
   zones — and materially fewer that ever cross the threshold — the cluster-robust
   *t* over-rejects. It is reported, but never relied on alone.
3. **What we rely on instead.** Wild cluster bootstrap-*t* with Rademacher weights and
   the null imposed (Cameron, Gelbach & Miller 2008; Roodman et al. 2019), plus
   randomization inference that permutes treatment onset across zones. Where the three
   disagree, the divergence itself is reported.
4. **The binding constraint is the number of *treated* clusters**, not total clusters.
   With one or two treated zones the cluster-robust t over-rejects and the restricted
   wild bootstrap has little power (`results/tables/inference_validation.csv`).
   Randomization inference over which zones are treated is exact and is the reported
   basis there; with one treated zone among twenty its floor is 1/20. Below
   `estimation.few_treated_clusters` the pre-trends and anticipation verdicts also come
   from randomization across zones, because the cluster-bootstrap sup-t fires on every
   true-null panel with a single treated zone (`results/tables/pretrends_validation.csv`).

---

## 5. Bad controls: the standing rule

Re-asserted from Phase 3 and enforced in every model in this phase:

> `X` is read from `data/reference/causal_roles.csv` (`role == confounder`) via
> `src.features.roles`. No module in `src/identification/` hand-assembles a control
> list. The `confounders.blocks` in `conf/config.yaml` exist only to *order* the
> coefficient-stability table, and every block entry is intersected against the roles
> registry before use.

The exclusions that matter most, and why (full reasoning in `docs/dag.md`):

- `sysload_total_mwh` — a data center *is* load. Conditioning on system load blocks the
  exact channel being measured. Excluded at every lag, because a cumulative treatment
  makes lagged load post-treatment too.
- `gen_share_*` — realized dispatch responds to realized load, which contains the
  treatment. (Distinct from `installed_*_capacity_share`, which is slow-moving,
  lagged 12 months, and admissible.)
- `lmp_da_usd_mwh`, `capacity_price_usd_mwday` — outcomes in their own right and
  *mediators* for retail price.
- `retail_sales_mwh`, `retail_customers`, `n_events_cumulative`, `priced_lda` —
  colliders.

---

## 6. Preconditions this phase depends on

Every check in §3 requires a treatment series with variation. Two curated series reach
the panel (`docs/data_dictionary.md` §4.2): PJM's realized data-center July peaks for
four zones, and the forecast dose for all twenty. The default run uses the realized
series; `make identify-forecast` runs the same checks on the forecast dose and
`make identify-narrow` on the realized series with exposed zones dropped from the
comparison set. Each artifact records which encoding it used.

Phase 4 runs each check in one of two modes, recorded in every artifact:

- `source = real` — run against `panel_monthly.parquet`. Where an input is absent the
  module writes a `not_estimable` row naming it. It never substitutes zero for a
  missing treatment; zero would assert that no data center energized anywhere in PJM.
- `source = synthetic` — run against the Phase 1 DGP (`src/validation/simulate.py`),
  which has staggered adoption, a known θ, and known-true parallel trends. This
  validates that each check *has the power to detect what it claims to detect*.

The verdict in `reports/identification.md` reports both, and never presents a
synthetic-source result as evidence about PJM.
