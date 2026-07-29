# Methodology

## Research question and estimands

The project asks: **By how many dollars per megawatt-hour does each additional
gigawatt of data-center load raise regional U.S. electricity prices, and how
confident are we in that number?**

The primary estimand is

\[
\theta = \frac{\partial E[Y\mid D,X]}{\partial D},
\]

where `Y` is residential retail electricity price in $/MWh, `D` is cumulative
operational data-center load in GW, and `X` contains pre-treatment or otherwise
valid confounders. Thus `theta` is reported in **$/MWh per additional GW**, with
a zone-clustered 95% confidence interval. The same pipeline is applied to
day-ahead wholesale LMP and, where the panel supports it, capacity-auction
clearing price.

The secondary estimand is a group-time average treatment effect for a zone
crossing a configurable large-load threshold (1 GW in the primary
specification). This discrete estimand is not numerically interchangeable with
the per-GW continuous estimand.

## Why causal ML and panel econometrics—not reinforcement learning

Reinforcement learning optimizes sequential actions and rewards. Here no agent
chooses interventions; the task is to identify an effect from observational
panel data. The appropriate tools are orthogonalized causal machine learning,
modern staggered difference-in-differences, and synthetic control.

The primary partially linear model is

\[
Y = \theta D + g(X) + \varepsilon, \qquad D = m(X) + v.
\]

Cross-fitted machine-learning models estimate the nuisance functions `g` and
`m`. The final residual-on-residual score is Neyman-orthogonal, reducing
first-stage regularization bias. Zone and time structure must be handled in the
nuisance design, and inference is clustered by zone.

The corroborating event study uses cohort-specific comparisons (Sun–Abraham or
Callaway–Sant'Anna), not a naive two-way-fixed-effect event study. Synthetic
control compares Dominion (`DOM`) with a weighted donor combination and uses
donor-placebo RMSPE ratios for inference.

## Identification assumptions and diagnostics

The continuous-treatment estimate requires conditional exchangeability: after
the fixed effects and observed confounders, no unmeasured factor jointly changes
data-center energization and price. It also requires overlap, a correctly timed
treatment, no anticipation, and a stable interpretation of a GW across zones.
These assumptions cannot be proved from observational data.

The empirical checks are:

- **Siting selection and reverse causality:** zone fixed effects, energized-date
  timing, lagged-treatment sensitivities, and event-study pre-trends.
- **Fuel, weather, demand, and supply confounding:** flexible nuisance models
  and a coefficient-stability table that adds confounder blocks sequentially.
- **Staggered heterogeneous timing:** cohort-aware DiD rather than naive TWFE.
- **Spillovers/SUTVA:** ISO-level sensitivity estimates and an explicit warning
  that market-wide spillovers may attenuate zone comparisons.
- **Falsification:** fake pre-period treatment dates, leave-one-zone-out fits,
  donor permutations, and a defensible negative-control outcome if available.

Event-study leads close to zero support—but do not establish—the parallel-trends
assumption. Estimator agreement is corroboration, not proof.

## Treatment and mediator discipline

The primary treatment is cumulative energized data-center capacity attributed
to a zone. Request-date capacity is retained as a sensitivity. Both are public
proxies for actual operational load and may contain measurement error.

Phase 3 settled this discipline into a written DAG ([`docs/dag.md`](dag.md)) and
a machine-readable role for every candidate variable
([`data/reference/causal_roles.csv`](../data/reference/causal_roles.csv)). The
control set `X` is *derived* from that file as exactly the `confounder` rows and
is never hand-assembled; `tests/test_no_bad_controls.py` refuses any control set
containing a mediator or collider.

The audit reached a stronger conclusion than "exclude data-center load from
system load". Because the treatment is a *cumulative* stock, realized system
load is post-treatment at **every** lag: load at *t−12* is a function of
treatment at *t−12*, which is part of treatment at *t*. Realized load, peak
demand, realized generation shares, and any reserve margin built on them are
therefore mediators at all lags, kept for mechanism analysis and forbidden as
controls. Their place in `X` is taken by degree days, which carry the
weather-driven component of demand without being downstream of treatment, and by
installed capacity mix entered at a 12-month lag.

## Synthetic validation gate

Before real data are accessed, a simulated balanced zone-month panel supplies a
known `theta` while adding negative siting selection, nonlinear confounding,
zone/time effects, staggered energization, and dynamic doses. Acceptance
requires the orthogonal continuous-treatment estimate to cover the known effect
and the modern discrete/synthetic estimators to reproduce their own DGP-implied
targets within declared tolerances. Naive OLS/TWFE is shown for diagnosis, not
treated as a valid benchmark.

## External validation

The final estimate is translated into an annual PJM consumer-cost scale and
compared with Monitoring Analytics' published capacity-cost attribution. That
comparison is an order-of-magnitude validity check, not ground truth: the
published figure and this study may cover different markets, mechanisms, time
periods, and counterfactuals.
