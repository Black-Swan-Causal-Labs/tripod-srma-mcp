# TRIPOD-SRMA Checklist MCP (preview)

<!-- mcp-name: com.blackswancausallabs/tripod-srma-mcp -->

[![DOI: 10.5281/zenodo.25368449](https://zenodo.org/badge/DOI/10.5281/zenodo.25368449.svg)](https://doi.org/10.5281/zenodo.25368449)

An MCP server that operationalizes the **TRIPOD-SRMA** reporting guideline
(Snell et al., *BMJ* 2023;381:e073538) as a provenanced instrument for measuring
how completely a **systematic review or meta-analysis of prediction model
studies** reports what the checklist requires.

It answers one question, per item, with evidence: *did this review report this?*
It does **not** judge whether the review was well done.

> **Preview.** This server shares its architecture with
> [tripod-ai-mcp](https://github.com/Black-Swan-Causal-Labs/tripod-ai-mcp),
> which has been validated against independent human coding. TRIPOD-SRMA has
> been benchmarked against the completed checklists that TRIPOD-SRMA authors
> published for two of their own reviews: it agrees on 94% of items and is
> stricter where it differs (`docs/DECISIONS.md`). Treat its output as a
> structured first pass, not a measurement.

## How it works

**Verdicts are derived, not asserted.** Each checklist item is decomposed into
required elements. The assessor marks every element `present` / `absent` /
`not_triggered`, and the server computes the verdict:

| element grid | verdict |
|---|---|
| every triggered element present | `reported` |
| some present, some absent | `partial` |
| every triggered element absent | `not_reported` |
| nothing triggered at all | `not_applicable` |

A verdict that contradicts its own grid is rejected. Evidence quotes must be
verbatim and are resolved to character spans; the finished checklist carries a
provenance stamp bound to the exact text, spec and prompt.

**Structure.** 26 published items become **45 scoreable leaves**: the 33
components of the main checklist and the 12 items of the *TRIPOD-SRMA checklist
for abstracts* (`2.1`-`2.12`).

**No study type to declare.** Every item applies to every review. Whether a
meta-analysis was done is handled inside the items: pooling details (summary
estimates, heterogeneity measures, transformations, software) are required only
when performance estimates were actually pooled. For optional analyses -
causes of heterogeneity, sensitivity analyses, certainty of evidence - an
explicit "not done" in the methods counts as reported; the matching results
items are then not applicable.

## Where the elements come from

TRIPOD-SRMA publishes a checklist but no item-level adherence tool. Where an
item descends from TRIPOD+AI (title, objectives, funding, competing interests,
registration, protocol, data and code availability, limitations), its elements
are adapted from tripod-ai-mcp's validated spec; the rest are our decomposition
of the checklist wording. Every element is re-worded in our own words; this is
**not a substitute for the published checklist**
([tripod-statement.org](https://www.tripod-statement.org/)).

## Review flow

```
parse_manuscript         → SectionMap with character-offset, source-tagged spans
assess_manuscript        → the rubric + prompt for YOU to run (scaffold mode)
submit_scaffold_verdicts → validates, resolves evidence, returns the STAMPED artifact
```

The stamped render returned in `report` is the **artifact of record**.

### The fan-out skill, served by the server

The server ships an orchestration skill that splits the leaves across parallel
scoring subagents, merges them with integrity checks, and submits once. It is
delivered over MCP via the
[Skills extension](https://modelcontextprotocol.io/seps/2640-skills-extension)
(SEP-2640) at `skill://tripod-srma-checklist-fanout/SKILL.md`; clients without the
extension see it as an ordinary resource.

## Install

```bash
pip install tripod-srma-mcp
```

```json
{
  "mcpServers": {
    "tripod-srma-checklist": {
      "command": "tripod-srma-mcp"
    }
  }
}
```

## Attribution

TRIPOD-SRMA is the work of Snell, Levis, Damen, Dhiman, Debray, Hooft, Reitsma,
Moons, Collins and Riley. This server is an independent implementation and is
not endorsed by the TRIPOD group.

Part of the Black Swan Causal Labs TRIPOD family: `tripod-ai-mcp` (TRIPOD+AI),
`tripod-llm-mcp` (TRIPOD-LLM), `tripod-srma-mcp` (TRIPOD-SRMA).

Apache-2.0.
