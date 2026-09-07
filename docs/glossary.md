# Glossary

One plain sentence each, in the order a reader is likely to meet them.

- **Treatment (the dose).** The thing whose effect we want: here, data-center electricity load in a PJM zone, measured in gigawatts from PJM's own published July peaks.
- **Outcome.** What the treatment might change: the residential retail electricity price, in dollars per megawatt-hour ($/MWh). A household using 1,000 kWh a month pays that number, in dollars, per month for each $/MWh.
- **Estimand.** The exact quantity being estimated, stated before looking at data; here, the change in Dominion's residential price relative to what it would have been without the data-center load growth, and that change divided by the gigawatts added.
- **Counterfactual.** What would have happened without the treatment; it is never observed, so every method below is a way of estimating it.
- **Synthetic control.** Build a fake "twin" of the treated region as a weighted mix of untreated regions that matched it before the treatment, then read the effect as the gap between the real region and its twin afterwards.
- **Donor pool.** The untreated regions a synthetic control may be built from; here, PJM zones without measured data-center exposure.
- **In-space placebo.** Pretend each untreated region was the treated one, rebuild its twin, and see how big a gap the method produces where no effect can exist; if the real gap is not larger than most of those, it is not evidence.
- **Placebo p-value.** The share of placebo regions whose gap (or fit ratio) is at least as extreme as the treated region's; with ten distinct regions it cannot be smaller than one tenth.
- **RMSPE ratio.** How badly the twin fits after treatment relative to before; a large ratio means something changed after onset that the twin does not explain.
- **Difference-in-differences (DiD).** Compare the change over time in treated regions with the change over time in untreated ones; the difference of those differences is the effect, if the two groups would otherwise have moved together.
- **Parallel trends.** The DiD assumption that treated and untreated regions would have followed the same path without treatment; testable only in the period before treatment, through the event-study leads.
- **Event study.** A DiD estimated month by month around the onset date, so one can see whether the groups diverged before treatment (they should not) and how the effect evolves after.
- **Anticipation.** Prices moving before the load arrives, because markets price expected load; capacity auctions clear years ahead, so this is a live risk here.
- **Staggered adoption.** Different regions being treated at different dates, which breaks naive regressions; the Goodman–Bacon decomposition shows how much of a naive estimate rests on bad comparisons.
- **Two-way fixed effects.** Removing each region's average level and each month's economy-wide shock before comparing, so only within-region changes over time carry information.
- **Double machine learning (DML).** First use flexible models to predict the outcome and the treatment from the controls, then estimate the effect from the parts neither model could predict; this removes the bias that would come from the machine-learning models themselves.
- **Nuisance model.** The prediction models inside DML (price given controls, load given controls); they are tools, not findings, and their feature importances say what predicts, not what causes.
- **Cross-fitting.** Fitting the nuisance models on some regions and predicting others, so a region's own data never trains the model that judges it.
- **Confounder.** Something that moves both the treatment and the outcome (gas prices, weather, a region's fleet of power plants); it must be adjusted for.
- **Mediator.** Something the treatment changes on the way to the outcome (total system load, wholesale prices); adjusting for it removes the very effect being measured, so it must be left out.
- **Collider.** Something caused by both the treatment and the outcome; adjusting for it manufactures a spurious relationship.
- **Dose-response.** How the effect changes as the treatment gets larger; here, the synthetic-control gap in each year plotted against that year's data-center load.
- **CATE (conditional average treatment effect).** The effect for a particular kind of unit, such as one zone or one season; not identifiable here, because the treatment is observed once a year in four zones.
- **Cluster (in inference).** The unit at which shocks are correlated and treatment is assigned, here the zone; standard errors must account for it, and with very few treated clusters the usual formulas break.
- **Wild cluster bootstrap.** A resampling method that keeps each cluster's structure and flips signs; honest about size but almost powerless when only one or two clusters are treated.
- **Randomization inference.** Re-assign the treatment to every other region in turn and compare; exact, needs no formulas, and coarse: with one treated region among twenty the p-value is a multiple of 1/20.
- **Oster's delta.** How much stronger unobserved confounding would have to be than the observed controls to explain away the estimate; above one is the conventional comfort level.
- **Overlap (positivity).** Every kind of region must have some variation in the treatment, otherwise there is nothing to compare within that kind.
- **Winsorizing.** Clipping the most extreme 1 percent of an outcome to check that a few spikes are not driving the result; used only as a check here, since price spikes are real.
- **Leave-one-out.** Refit without one donor (or zone) at a time; if the answer swings, the result depends on that one unit.
- **Right-censored.** The data stop before the process does: PJM's published load runs to July 2025, so later months carry no dose and the estimation window ends where the outcome ends.
- **Independent Market Monitor (IMM).** PJM's external watchdog (Monitoring Analytics), whose published attribution of capacity-market cost to data centers is the external benchmark here.
- **Capacity market versus retail price.** The IMM's figure is what generators were paid to be available, set in an auction; the retail price is what households pay, which includes that cost plus energy, transmission and distribution. Same direction, different quantities.
