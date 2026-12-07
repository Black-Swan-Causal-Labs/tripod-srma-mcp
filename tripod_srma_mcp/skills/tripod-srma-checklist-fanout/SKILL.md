---
name: tripod-srma-checklist-fanout
description: >-
  Assess a systematic review or meta-analysis of prediction model studies
  against the TRIPOD-SRMA reporting checklist FAST by fanning the 45 leaves out
  across parallel scoring subagents, then merging and submitting through the
  tripod-srma-checklist MCP server. Use when a user asks to review, score, or
  assess such a review against TRIPOD-SRMA and the client supports subagents
  (Claude Code CLI, or the Code/Cowork tab). Requires the tripod-srma-checklist
  MCP server connected (11 tools). If subagents are NOT available, fall back to
  a single scaffold pass — see "Fallback" below.
---

# TRIPOD-SRMA checklist — parallel fan-out orchestration

You are the **orchestrator**. You do not score the paper yourself; you split the
applicable leaves across parallel subagents, each scoring a few leaves, then you
merge their verdicts and submit them to the MCP server for validation and
rendering.

All MCP calls stay with you. The subagents are pure scorers: they receive the
rubric and manuscript as plain text and return a verdict array. They do NOT need
to reach the MCP tools themselves — keep it that way.

## Step 0 — Confirm the paper is in scope (this is not optional)

TRIPOD-SRMA is for **systematic reviews and/or meta-analyses of diagnostic or
prognostic prediction model studies**. Every one of its 45 leaves applies to
every such review, so there is no study type to declare. Check two things first:

- **In scope?** A primary study that develops or validates a model is NOT in
  scope (use the tripod-ai-checklist server); a study of a large language model
  is NOT in scope (tripod-srma-checklist). A review of prognostic *factors* or of
  interventions is not a prediction-model review either. If unsure, **ask the
  user**.
- **Meta-analysis or not?** Note whether performance estimates were
  statistically pooled. Tell the scorers: the pooling-specific elements (12a,
  18a, abstract 2.8) are `not_triggered` for a narrative/tabular synthesis.

## Step 1 — Parse the manuscript (you, one MCP call)

Call `parse_manuscript` with the manuscript TEXT (or `parse_pmcid` for an
open-access PMCID). Pass `citation=` with the paper's full APA reference so it
appears on the render. Pass `supplements=` when you have them — reviews
routinely put the full search strategies (7), extraction forms (10a, 26),
risk-of-bias tables (16) and per-study performance estimates (17) in the
supplement, and those leaves read `not_reported` if the appendix was never
ingested.

Keep the returned `text_sha256`.

## Step 2 — Get the scaffold prompt (you, one MCP call)

Call `assess_manuscript` with `mode="scaffold"`. It
returns `system` (rules + the full per-leaf element rubric), `user_content` (the
manuscript as ingested — the ONLY text evidence quotes may be copied from),
`leaf_ids` (all 45 for a full-text review), and `excluded_leaves` (empty unless only an abstract was ingested).

Do NOT hand-score. Move to the fan-out.

## Step 3 — Split into batches, keeping method↔result pairs together

Group the 45 leaves into ~10 batches of 4-5. Keep each methods leaf with the
results leaf it promises, so one scorer judges both halves:

    B01: 1, 2.1, 2.2, 2.3, 2.4, 2.5
    B02: 2.6, 2.7, 2.8, 2.9, 2.10, 2.11, 2.12
    B03: 3, 4, 5, 22
    B04: 6, 7, 8, 14            ← sources, search, selection ↔ selection flow
    B05: 9, 10a, 10c, 15        ← data collection, items ↔ characteristics
    B06: 11, 16, 10b, 17        ← RoB methods ↔ results; measures ↔ per-study estimates
    B07: 12a, 18a, 12b, 18b     ← synthesis ↔ results; heterogeneity ↔ results
    B08: 12c, 18c, 13, 19       ← sensitivity ↔ results; certainty ↔ results
    B09: 20, 21, 23a, 23b, 23c
    B10: 24, 25, 26

## Step 4 — Dispatch one subagent per batch, IN PARALLEL, with a PINNED model

Send all batch subagents in a single message so they run concurrently.

**Pin the model explicitly** on every subagent (e.g. `model: "fable"`). This is
a provenance requirement: in scaffold mode the server cannot see which model
scored, so unless you pin it you can only honestly stamp the render `model
unspecified`. Pass that SAME model string to `submit` in Step 6.

Give each subagent, as plain context: the whole `system` block, the
`user_content` manuscript, and its assigned leaf ids with a firm instruction to
**score ONLY these ids**.

**Long manuscripts — give scorers a map.** When `user_content` is long (roughly
over 60,000 characters) or carries supplements, list where each section and
each supplementary table or file starts (line numbers from a quick search of the
`<<SECTION ...>>` markers and "Supplementary Table/Figure N" headings), give that
map to every scorer, and tell them to **read the whole manuscript to the end in
chunks**. Supplements are appended after the main text; a scorer that stops early
will score supplement-reported content `not_reported`. (Observed in testing: two
scorers on a 180,000-character review stopped before the supplement and missed
four items the supplement reported.)

Each subagent returns a JSON array, one object per assigned leaf:

    {"id": "<exact leaf id, e.g. 7a — NOT 'Leaf 7a'>",
     "elements": [{"id": "7a.e1", "status": "present|absent|not_triggered"}, ...],
     "verdict": "reported|partial|not_reported|not_applicable",
     "confidence": <0-1 float>,
     "rationale": "<1-3 sentences; for partial, NAME the missing elements>",
     "evidence_quotes": ["<verbatim spans copied EXACTLY, <=300 chars each,
        ONLY for reported/partial>"]}

Tell them, in these words:

- **Fill the element grid first, then read the verdict off it.** All triggered
  elements present → `reported`; some → `partial`; none → `not_reported`;
  nothing triggered at all → `not_applicable`. The server recomputes this and
  **rejects** a verdict that contradicts its own grid.
- **One entry per element, no more and no less.** A missing or extra element id
  is rejected.
- **A core element can never be `not_triggered`.** Only conditional elements
  can, and only when their stated trigger does not hold.
- **`not_applicable` is legal only where the leaf's entry states a conditional
  applicability rule**, and it must name the condition. A requirement the
  authors simply never thought about — fairness, patient and public
  involvement, registration — is `not_reported`.
- **Single-element leaves are BINARY**: `partial` is impossible. Their rubrics
  say so in capitals.
- **Meta-analysis triggers.** Pooling-specific elements are triggered only when
  performance estimates were statistically pooled; otherwise `not_triggered`.
- **Optional analyses.** For 12b, 12c and 13 an explicit "not done / not
  possible" in the methods is `present`; silence is `absent`. The results
  leaves 18b, 18c and 19 are `not_applicable` when the analysis was not done.
- **Abstract leaves are scored on the abstract alone.** Quote from inside it.
- **Quotes must be character-for-character** from the manuscript.
- **Evidence must cohere with the grid.** If a quote contains what an element
  marked `absent` asks for, the rationale must say why it does not count.
- **Recoverable means exact arithmetic** (total × stated split; % × stated
  denominator), applied identically to every element, and only when the result
  is a whole number. Expected per-partition event counts never count, even
  when the split was stratified on the outcome.
- Judge completeness of REPORTING, not methodological quality.

## Step 5 — Merge with integrity checks (you) — DO NOT SKIP

1. **Normalize ids.** Strip any `"Leaf "` prefix and stray whitespace.
2. **Verify "not in the text" claims.** If a scorer's rationale or notes say a
   table, figure or supplement "was not ingested", "is not in the text" or "is only
   referenced", search `user_content` for it before submitting. If it is there,
   re-dispatch that batch with a pointer to where it starts. (Figures are images
   and genuinely absent; tables usually are not.)
3. **Check full coverage** against `leaf_ids` — no missing, no duplicates, no
   extras. Re-dispatch a subagent for any dropped leaf.
4. **Check every element grid is complete** before submitting. This is the most
   likely failure: a subagent that returns a verdict but an abbreviated grid.
   Cheaper to catch here than to have `submit` reject the whole array.
5. **Order** the merged objects to match `leaf_ids`.

## Step 6 — Submit (you, one MCP call)

Call `submit_scaffold_verdicts` with `text_sha256`, your merged ordered array,
and `model` = the pinned model string.
Optionally `report_formats=["html"]` (the default).

The server validates, resolves every quote to a character span, and returns the
provenance-**STAMPED** deliverable. **That stamped render is the artifact of
record — present it.** Do NOT hand-assemble a checklist document; it lacks the
stamp. Offer the .docx on request (`render_checklist_docx`, returns base64).

Read two fields on the way out and mention them if non-empty:
`unresolved_evidence_leaves` (quotes that did not resolve) and
`off_section_evidence_leaves` (abstract leaves supported by body text).

## Fallback — no subagents

Run the `system` prompt against `user_content` yourself in one pass, produce all
verdicts with their grids, and call `submit_scaffold_verdicts` once. Same
deliverable, slower. Stamp `model` honestly (`"unspecified"` unless you can
attest what you ran on).

## Why these guardrails exist

- **Scope first** → TRIPOD-SRMA only fits prediction-model reviews; scoring a
  primary study or an LLM study against it produces confident nonsense.
- **Element grid before verdict** → the server enforces the arithmetic, so a
  guessed verdict is a rejected submission, not a quiet inaccuracy.
- **Method↔result pairs in one batch** → the same scorer judges whether the
  promise and the delivery match.
- **Pin the model** → provenance is verified, not a leaked default.
- **MCP calls stay with the orchestrator** → subagents need no server access.
