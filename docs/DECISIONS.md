# Decisions log - tripod-srma-mcp

Newest first. The engine (ingestion, element-grid scoring, stamped renders,
Skills over MCP) is shared with
[tripod-ai-mcp](https://github.com/Black-Swan-Causal-Labs/tripod-ai-mcp) and
[tripod-llm-mcp](https://github.com/Black-Swan-Causal-Labs/tripod-llm-mcp);
their logs hold the engine's history. This log covers what is specific to
TRIPOD-SRMA.

## 2026-12-07 · First test runs on three published prediction-model reviews

Scored end to end with the fan-out skill (claude-sonnet-5-5, pinned) through
the real tool surface; all three accepted by the server's grid validation on
the first submission, every evidence quote resolved.

| Review | Fully reported |
|---|---|
| Luo et al., *EClinicalMedicine* 2025 (PMC12593713) - epilepsy prediction models in children, SR + MA | 29 of 44 (66%) |
| Ma et al., *BMC Med Inform Decis Mak* 2025 (PMC12481961) - ML for diabetic peripheral neuropathy, SR + pooled AUC | 19 of 42 (45%) |
| Guo et al., *PeerJ* 2024 (PMC11260075) - diabetic foot ulcer models, MA | 19 of 43 (44%) |

All three pooled performance estimates, so the narrative-synthesis path (no
pooling) is not yet exercised by a real paper.

Found and fixed in the shared ingestion (all three repositories, with a
regression test): the Lancet-family "Research in context" panel was read as
part of the abstract, so abstract leaves were credited with panel text.
Journal panels now go to the back matter. The affected abstract leaves were
re-scored against the corrected text.

## 2026-12-07 · Spec tripod-srma-0.1.0 (preview)

**Source.** Snell et al., BMJ 2023;381:e073538 (PMC10155050): Table 1 (26
items, 33 components besides the abstract) and Table 2 (12 abstract items);
the Delphi appendix informed intent. TRIPOD-SRMA publishes no item-level
adherence tool, so each leaf's required elements are our decomposition of the
checklist wording. 31 of 45 leaves adapt elements from the validated
tripod-ai-0.2.1 spec (`tripod_ai_analogue` names the source leaf); 14 are
`checklist_only`. 129 required elements.

**No declared scope.** Unlike TRIPOD+AI (study type) and TRIPOD-LLM (designs ×
tasks), every TRIPOD-SRMA item applies to every prediction-model review, so the
tools take no declaration. A constant travels in the engine's study-type slot.

**Meta-analysis.** Pooling-specific requirements are conditional elements
triggered only when performance estimates were statistically pooled (12a:
transformations, heterogeneity quantification and handling, software; 18a:
summary estimates, intervals, heterogeneity measures; abstract 2.8). A
narrative or tabular synthesis leaves them `not_triggered`.

**Optional analyses.** 12b (causes of heterogeneity), 12c (sensitivity
analyses) and 13 (certainty of evidence) are always applicable: an explicit
"not done / not possible" satisfies them, silence does not. Their results
leaves 18b, 18c and 19 are conditional and `not_applicable` when the analysis
was not done. 23c (amendments): a "no deviations" statement satisfies it; a
registered review silent on deviations is `not_reported`, because the registry
record is never fetched to compare.

**Judgement calls recorded for reviewers:**

- Item 4 / abstract 2.2 (PICOTS): population, outcome, prediction horizon,
  intended moment of use and setting are core; index and comparator models are
  conditional ("as relevant") on the review targeting specific models or
  comparing them. Diagnostic reviews meet the horizon element when the outcome
  is a present condition (as TRIPOD+AI 2.6).
- 7 (search strategy): a pointer to a supplement that was not ingested and has
  no resolvable link does not count.
- 8 / 9: reviewers per record and per full-text report are separate elements;
  "in duplicate" without "independently" fails independence. Automation tools
  are conditional, triggered by ML/LLM screening or extraction or figure
  digitisers, not by platforms that only record human decisions.
- 11 / 16: risk of bias AND applicability, per model development or
  validation; naming PROBAST alone does not show applicability was assessed.
- 20 vs 21: findings and strengths/limitations of the EVIDENCE (20) are kept
  apart from strengths and limitations of the REVIEW PROCESS (21).
- 26: each of the five material types is its own element. An explicit "not
  publicly available" satisfies an element; "available on request" does not,
  consistent with tripod-ai-mcp 18e/18f.
- Abstract 2.12 follows TRIPOD+AI 2.13 (binary; "not registered" does not
  satisfy it), unlike main item 23a, which accepts a "not registered" statement.

**Status: preview.** Not yet validated against independent human coding;
every render and the README say so.
