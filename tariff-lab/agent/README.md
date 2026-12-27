# Source-backed tariff review prototype

**A capital planner can inspect filed clauses before comparing demand-charge scenarios.** The original Ohio/Virginia calculator remains unchanged. This separate research workflow extends the source evidence to Indiana I.P., LG&E Kentucky EHLF and Evergy Missouri West LLPS. It does not publish new billing rules automatically.

Three source records illustrate why copying a generic floor or a previous tariff fails:

| Historical source record | Native demand basis | Contract floor / demand ratchet |
|---|---|---|
| [Indiana I.P., sheets 21.3–21.7](https://www.indianamichiganpower.com/lib/docs/ratesandtariffs/Indiana/IM_IN_TB_20_10-28-2026v1.pdf#page=88) | kW | 80% of applicable contract capacity, and 80% of the highest **previous billed** demand in 11 months. The revised collateral sheet is effective June 24, 2026; base provisions February 19, 2025. |
| [LG&E EHLF, sheets 26–26.2](https://psc.ky.gov/tariffs/Electric/Louisville%20Gas%20and%20Electric%20Company/Tariff.pdf#page=33) | kVA | 80% of contract capacity, and 100% of highest **previous measured** load in 11 billing periods. Sheet 26 effective September 1, 2026; 26.1–26.2 February 16, 2026. Actual filed eligibility is new customers above 50 MVA and above 85% expected load factor, not the proposed 100 MVA threshold. |
| [Evergy Missouri West LLPS, March 9, 2026 historical substitute filing](https://efis.psc.mo.gov/Document/Display/866165#page=7), [docket](https://efis.psc.mo.gov/Tariff/Display/103110) | kW | Billing demand uses current peak or 80% of annual contract capacity; separate **grid demand** uses highest measured peak in 12 months including current. This snapshot predates possible later revisions, not a claim of current applicability. |

The frozen excerpts are entire paragraphs on selected pages, not full tariff books. Each source URL, page, text and PDF fingerprint is in cases.json. The page selection and the single-annotator reference are manual. Input packets take exact evidence IDs, never generate legal terms or quotes. An optional local LLM proposes evidence selections, and the verifier rejects unknown IDs, malformed or incomplete packets and known incorrect sets before a scenario can run. The reviewer must inspect every cited clause and explicitly confirm review. The receipt binds the packet to frozen source bytes; it is a local integrity check, **not identity authentication or a substitute for utility approval**.

## Walkthrough (Python 3.12, no packages)

From the repository root:

```sh
cd tariff-lab/agent
python review.py extract kentucky > /tmp/tariff-rules.json
python review.py explain /tmp/tariff-rules.json
python review.py score /tmp/tariff-rules.json
# An optional live model needs local Ollama and the model installed:
python review.py extract kentucky --mode model --model qwen2.5:7b > /tmp/tariff-model.json

# No model needed: open a manually annotated reference packet, not an AI prediction.
python review.py extract kentucky --mode reference > /tmp/tariff-reference.json
python review.py explain /tmp/tariff-reference.json
# After reading the source and checking every field:
python review.py approve /tmp/tariff-reference.json --confirm-reviewed > /tmp/tariff-receipt.json
python review.py scenario /tmp/tariff-receipt.json example-ky.json
python -m unittest -v
```

Model error stops without approval, calculation or fabricated fallback. The comparison is on a fixed source selection task: each field is complete only if its set of cited paragraphs exactly matches the manual reference, including multiple clauses. Partial overlap is reported as citation precision and recall. This is not a full-document or independently adjudicated legal extraction test.

## Benchmark status

The frozen keyword baseline picks at most three paragraphs per field. Development/regression: Indiana 0/8 exact field sets, Kentucky 2/8. New-family diagnostic: Missouri 1/8 (12.5% field precision, 0 complete packets; citation precision 59.1%, recall 37.1%). Other tariff families are not tested. Missouri is a new family relative to the previous Ohio/Virginia calculator, but the same author inspected and annotated it, so it is **not a blinded independent holdout**. Three cases cannot establish generalization. The original run's optional model endpoint was unavailable. A subsequent [small local-model execution diagnostic](LOCAL_MODEL_DIAGNOSTIC.md) used Qwen2.5-0.5B and returned zero valid packets in three bounded attempts. This is not the intended 7B benchmark; no model uplift or human review-time comparison has been established. The target of +20 percentage points complete correct packets at >=95% exact-field precision and zero accepted unsupported material terms is therefore **not demonstrated**. Reference replay is a manual pathway, not an agent score.

For a real release study, lock the source-family list and paragraph extraction before annotators see model outputs; include irrelevant, superseded and conflicting sheets and prospective new utility families; have independent reviewers resolve field sets and normalized legal values; compare the same context budget and field definitions. Report complete-packet rates, exact precision, absolute counts, abstentions and unsupported material values. Separately counterbalance manual vs assisted review of the same filings to measure elapsed time and correct decisions (20% target). Nothing here measures actual billing, avoided investment loss or review productivity.

## Deterministic scenario boundary

Only the three reviewed source snapshots and explicitly selected demand components are executable. A new family needs analyst translation and a separate test before adding a calculator mapping. For Kentucky the example uses a 100,000 kVA confirmed contract, current 60,000 kVA and preceding maximum measured load 95,000 kVA. Billing demand is 95,000 kVA, not just the 80,000 kVA floor; a hypothetical $10/kVA gives a **$950,000 demand-charge component**. Rates are illustrative. Indiana uses preceding billed peaks; Missouri reports grid demand separately, not as a billed demand ratchet. Eleven complete previous observations in the correct native unit are required. The worksheet has no automatic eligibility, off-peak, special-contract, total-bill, rider, reactive-demand, exit or credit-relief calculation. An optional utility-confirmed security basis reports full initial collateral separately (24x the initial verified monthly basis for Indiana/Kentucky, full two-year utility calculation for Missouri). Never add security to charge revenues. No contract-specific input is sent to the model; no utility contacts or bill simulation.

## Source reproduction

Download the linked PDFs separately and run `python verify_sources.py CASE PATH_TO_PDF` with Poppler's pdftotext. The verifier checks the SHA-256 and compares all frozen paragraphs and IDs. A later source revision fails deliberately rather than silently changing the research vintage. Original downloads verified 49 Indiana, 33 Kentucky and 64 Missouri paragraphs from 14 pages total. Historical filings may have changed; always reverify before a real commercial decision.
