"""Assessment layer: pinned-model judging of a SectionMap against the spec.

TRIPOD-SRMA (inherited from tripod-ai-mcp): the verdict is DERIVED from a per-element grid rather than
asserted. The assessor marks each of the leaf's required elements
present / absent / not_triggered, and the server computes the verdict by the
spec's `verdict_rule` (all triggered elements present -> reported; some ->
partial; none -> not_reported). An asserted verdict that disagrees with its own
element grid is rejected with an actionable message, so the countable rule is
enforced rather than aspirational.

Judge mode (default): this module makes the model call itself, with a fixed
model id, temperature 0.0, and a prompt hash stamped on the result, so a
corpus run is reproducible and does not depend on the calling agent.

Scaffold mode: `build_judge_request` returns the exact prompt + schema for a
calling agent to execute; `finalize_assessment` validates and provenance-
stamps verdicts produced either way. Both modes share one validation path.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
from typing import Any

from .ingest import SectionMap
from .spec import (load_spec, leaves_for_study_type, evidence_sections,
                   DEFAULT_VERSION, VERDICTS)

DEFAULT_JUDGE_MODEL = os.environ.get("TRIPOD_JUDGE_MODEL", "claude-sonnet-5")
JUDGE_TEMPERATURE = 0.0
MAX_OUTPUT_TOKENS = 16000
PROMPT_TEMPLATE_VERSION = "tripod-srma-judge-prompt/0.1.0"

_SUBMIT_TOOL_NAME = "submit_tripod_srma_assessment"


# --------------------------------------------------------------- prompt build

def _scope_label(leaf: dict[str, Any]) -> str:
    return "applies to every systematic review of prediction model studies"


def _render_leaf(leaf: dict[str, Any]) -> str:
    lines = [
        f"### Leaf {leaf['id']} — {leaf['label']}",
        f"Checklist section: {leaf['section']}",
        ("Evidence typically lives in: "
         + ", ".join(evidence_sections(leaf))),
        f"Scope: {_scope_label(leaf)}",
        f"Intent: {leaf['intent'].strip()}",
    ]
    lines.append("Required elements (mark each one):")
    for el in leaf["required_elements"]:
        if el["kind"] == "core":
            lines.append(f"  - {el['id']} [core] {el['text'].strip()}")
        else:
            lines.append(
                f"  - {el['id']} [conditional — required only if: "
                f"{el['trigger'].strip()}] {el['text'].strip()}"
            )
    lines.append(f"Verdict boundaries: {leaf['assessor_notes'].strip()}")
    if leaf.get("applicability") == "conditional":
        lines.append(f"Applicability: {leaf['applicability_rule'].strip()}")
    else:
        lines.append(
            "Applicability: always applicable — not_applicable is NOT a legal "
            "verdict for this leaf."
        )
    if leaf.get("elements_source") == "checklist_only":
        lines.append(
            "Note: this leaf has no TRIPOD+AI analogue and TRIPOD-SRMA publishes "
            "no item-level adherence tool, so its elements are stated at checklist "
            "granularity and its boundaries are softer than elsewhere. Judge it "
            "on the checklist wording, and say so in your rationale if the call "
            "is close."
        )
    if leaf.get("paired_with"):
        lines.append(
            f"Paired leaf/leaves: {', '.join(leaf['paired_with'])} — score THIS leaf "
            "independently; do not credit content that only satisfies the pair."
        )
    return "\n".join(lines)


def _system_prompt(spec: dict[str, Any], leaf_ids: list[str], study_type: str) -> str:
    leaves = [it for it in spec["items"] if it["id"] in set(leaf_ids)]
    rendered = "\n\n".join(_render_leaf(l) for l in leaves)
    return f"""You are a reporting-completeness assessor implementing the \
TRIPOD-SRMA guideline (Snell et al., BMJ 2023;381:e073538) as a measurement \
instrument. You will receive a manuscript reporting a SYSTEMATIC REVIEW and/or \
META-ANALYSIS of diagnostic or prognostic prediction model studies, split into \
sections. Assess each checklist leaf below against the manuscript. Every leaf \
applies to every such review ({len(leaves)} of {len(spec['items'])} leaves).

How to score — the element grid, not an impression:
1. Each leaf lists its required elements. For EVERY element, return a status:
   - `present`   — the manuscript addresses it with enough detail to act on
   - `absent`    — it is required here but the manuscript does not address it
   - `not_triggered` — a CONDITIONAL element whose trigger does not hold for
     this manuscript. A core element can never be `not_triggered`.
2. The verdict follows arithmetically from that grid and is recomputed \
server-side, so it must match:
   - every triggered element `present`            -> reported
   - at least one `present`, at least one `absent` -> partial
   - every triggered element `absent`             -> not_reported
   - no element triggered at all (every element `not_triggered`) -> \
not_applicable
   A verdict that contradicts your own grid is rejected, so fill the grid first \
and read the verdict off it.
3. `not_applicable` is legal ONLY for leaves whose entry states a conditional \
applicability rule, and it requires naming the condition invoked. For an \
always-applicable leaf, silence in the manuscript is `not_reported` — never \
`not_applicable`. In particular: a topic the authors simply never considered \
(registration, a protocol, certainty of evidence) is \
`not_reported`. HOW TO SUBMIT IT: a leaf you judge inapplicable takes \
`verdict: not_applicable`, an EMPTY `elements` array, and \
`not_applicable_condition` naming the condition. Do NOT express it by marking \
the leaf's elements `not_triggered` - several of these leaves have only `core` \
elements, which may never be `not_triggered`, so that submission is rejected.
4. For `reported` or `partial` you MUST supply 1-3 evidence quotes copied \
VERBATIM from the manuscript text (short spans, <=300 characters each). Do not \
paraphrase inside quotes. Quotes are machine-resolved to character offsets; a \
quote that cannot be found in the text invalidates the evidence.
5. Leaves whose section is `abstract` are scored on the ABSTRACT ALONE. Their \
evidence must come from inside the abstract; content that appears only in the \
body does not satisfy an abstract leaf, and quotes resolving outside the \
abstract are rejected. The abstract is a self-contained reporting unit under \
the TRIPOD-SRMA checklist for abstracts.
6. Several leaves are satisfiable by a pointer to something outside the \
manuscript — a repository, protocol, registration, model object or API. Judge \
whether the pointer is SPECIFIC and RESOLVABLE (URL, DOI, accession, \
registration number, or a named repository with retrieval conditions). The \
artifact itself is never fetched. A bare promise — "data available on \
reasonable request", "code available from the authors" — is not a resolvable \
pointer and that element is `absent`.
7. Judge reporting completeness, not methodological quality: a clearly \
reported but questionable choice is still `present`. Conversely, do not credit \
an element because the choice was obvious or standard — it has to be stated.
8. Supplementary material counts as reported only if it appears in the text you \
were given; otherwise judge on what is present.
9. confidence is your calibrated probability (0-1) that a careful human \
assessor applying the same element definitions would produce the same verdict.
10. rationale: one to three sentences, naming which elements are missing when \
the verdict is `partial`. That is the sentence a reader uses, so make it \
specific.
11. Evidence must cohere with the grid. Before marking an element `absent`, \
re-read your own quotes: if one of them contains what that element asks for \
(an event count, a follow-up time, a threshold), either mark the element \
`present` or say in the rationale exactly why that content does not discharge \
it (for example: the count is given overall but not for each analysis). Do not \
cite a passage as evidence for one element while silently ignoring that it \
also bears on another.
12. A number counts as stated if it is written out OR follows by EXACT \
arithmetic from figures the manuscript states: a total times a stated split \
ratio, or a percentage of a stated denominator, gives a count ONLY if the \
result is a whole number. A product that needs rounding (5,759 x 0.8) is an \
approximation, not a stated count. Overall events times a split ratio is an \
EXPECTED value and does not count - and a split stated to be stratified on the \
outcome does NOT change this: stratification makes the per-partition event \
counts approximately proportional, not stated. Apply this one rule to every element in every leaf - never \
credit a derivation for one element and refuse the same derivation for another.
13. Outcome-type triggers ("rather than continuous", "the outcome is not \
continuous") are judged per analysis. If ANY analysis the study reports uses a \
binary, categorical or time-to-event outcome - including categories derived \
from a continuous prediction, such as birthweight classified as SGA/AGA/LGA - \
the element is triggered for that analysis. It is `not_triggered` only when \
every reported analysis has a continuous outcome.
14. META-ANALYSIS: elements that apply "if a meta-analysis was carried out" \
are triggered only when performance estimates were statistically pooled across \
studies. A narrative or tabular synthesis without pooling leaves them \
`not_triggered`. For the optional analyses (causes of heterogeneity, \
sensitivity analyses, certainty of evidence), an explicit statement in the \
methods that the analysis was not done or not possible satisfies the methods \
leaf; silence does not.
15. Assess every leaf listed; return them in the same order.

Checklist leaves to assess ({len(leaves)} of {len(spec['items'])}; spec \
{spec['spec_version']}; {study_type}):

{rendered}"""


def _submit_tool(leaf_ids: list[str], element_ids: dict[str, list[str]]) -> dict[str, Any]:
    all_element_ids = sorted({e for lid in leaf_ids for e in element_ids[lid]})
    return {
        "name": _SUBMIT_TOOL_NAME,
        "description": (
            "Submit the completed TRIPOD-SRMA assessment. Fill the element grid "
            "for every leaf; the verdict must follow from it arithmetically."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "enum": leaf_ids},
                            "verdict": {"type": "string", "enum": list(VERDICTS)},
                            "elements": {
                                "type": "array",
                                "description": (
                                    "One entry per required element of this "
                                    "leaf, in the order listed in the rubric."
                                ),
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string",
                                               "enum": all_element_ids},
                                        "status": {
                                            "type": "string",
                                            "enum": ["present", "absent",
                                                     "not_triggered"],
                                        },
                                    },
                                    "required": ["id", "status"],
                                },
                            },
                            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                            "evidence_quotes": {
                                "type": "array",
                                "items": {"type": "string"},
                                "maxItems": 3,
                            },
                            "rationale": {"type": "string"},
                            "not_applicable_condition": {"type": "string"},
                        },
                        "required": ["id", "verdict", "elements", "confidence",
                                     "rationale"],
                    },
                },
            },
            "required": ["items"],
        },
    }


def _manuscript_block(sm: SectionMap) -> str:
    has_suppl = any(s.source != "main" for s in sm.sections)
    header = (f"MANUSCRIPT {sm.manuscript_id} (sections as extracted; "
              f"extractor {sm.extractor_version})")
    if has_suppl:
        header += ("\nNOTE: Supplementary material is included below and is a "
                   "legitimate reporting location under TRIPOD-SRMA; evidence found "
                   "there counts, but quote it verbatim from the supplement text.")
    parts = [header]
    for s in sm.sections:
        tag = f"SECTION {s.name}" if s.source == "main" else f"{s.source}"
        parts.append(f"\n<<{tag}{' — ' + s.heading if s.heading else ''}>>\n"
                     f"{sm.full_text[s.start:s.end]}")
    return "\n".join(parts)


_ABSTRACT_ONLY_MAX_CHARS = 6000
_ABSTRACT_LENGTH_CHARS = 3000  # a pasted abstract rarely exceeds ~2,500 chars


def select_leaves(
    sm: SectionMap, spec: dict[str, Any], study_type: str
) -> tuple[list[str], list[dict[str, Any]]]:
    """Gate the checklist by declared study type, then by document completeness.

    Two gates, in order, and both are recorded so the denominator is always
    explainable:

    1. Study type. The published D / E / D;E tag means a development-only study
       is scored on 59 leaves, an evaluation-only study on 54, and a study doing
       both on all 64. Leaves dropped here are NOT `not_applicable` verdicts -
       they were never in this study's checklist - so they are reported as
       excluded with the tag that excluded them.
    2. Document completeness. Full assessment applies when the document carries
       body text, not just an abstract. Detected Methods+Results headings satisfy
       this, but the gate does NOT depend on them: a substantial body
       (>= ~6000 chars) also qualifies, so legitimate journal layouts the
       sectioner mishandles - Methods printed after Discussion in accepted
       manuscript proofs, or headings the regex misses - are still fully
       assessed. Only genuinely abstract-only input (a short paste with no body)
       is restricted to abstract-supportable leaves.
    """
    in_scope = set(leaves_for_study_type(spec, study_type))
    excluded = [
        {"id": it["id"],
         "cause": "study_type",
         "reason": (f"leaf {_scope_label(it)}; declared {study_type}")}
        for it in spec["items"] if it["id"] not in in_scope
    ]

    present = {s.name for s in sm.sections}
    has_body_headings = "methods" in present and "results" in present
    substantial = len(sm.full_text) >= _ABSTRACT_ONLY_MAX_CHARS
    # A short document is abstract-only only if it LOOKS like an abstract: it
    # carries an Abstract heading, or it is abstract-length outright. A research
    # letter (JAHA, ~5.5k chars, no headings, no abstract by design) is a
    # complete paper and must be scored in full - it was not, before this
    # (PMC11935728, 2026-12-07: 11 of 51 leaves).
    looks_like_abstract = ("abstract" in present
                           or len(sm.full_text) < _ABSTRACT_LENGTH_CHARS)
    if has_body_headings or substantial or not looks_like_abstract:
        return [it["id"] for it in spec["items"] if it["id"] in in_scope], excluded

    scored = [it["id"] for it in spec["items"]
              if it["id"] in in_scope and it.get("abstract_supportable")]
    excluded += [
        {"id": it["id"],
         "cause": "abstract_only",
         "reason": ("only an abstract-length document was ingested "
                    f"({len(sm.full_text)} chars, no Methods/Results body); "
                    "leaf not abstract-supportable")}
        for it in spec["items"]
        if it["id"] in in_scope and not it.get("abstract_supportable")
    ]
    return scored, excluded


def build_judge_request(
    sm: SectionMap,
    study_type: str,
    spec_version: str = DEFAULT_VERSION,
    model: str = DEFAULT_JUDGE_MODEL,
) -> dict[str, Any]:
    """The exact request judge mode sends. Also the scaffold-mode payload.

    `study_type` is required, not defaulted: it sets the denominator, and a
    silent default would silently mis-scope every rate computed downstream.
    """
    spec = load_spec(spec_version)
    leaf_ids, excluded = select_leaves(sm, spec, study_type)
    element_ids = {
        it["id"]: [e["id"] for e in it["required_elements"]]
        for it in spec["items"]
    }
    system = _system_prompt(spec, leaf_ids, study_type)
    tool = _submit_tool(leaf_ids, element_ids)
    prompt_hash = hashlib.sha256(
        json.dumps(
            {"template": PROMPT_TEMPLATE_VERSION, "system": system, "tool": tool},
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    return {
        "model": model,
        "temperature": JUDGE_TEMPERATURE,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "system": system,
        "tool": tool,
        "user_content": _manuscript_block(sm),
        "prompt_hash": f"sha256:{prompt_hash}",
        "spec_version": spec_version,
        "study_type": study_type,
        "leaf_ids": leaf_ids,
        "excluded_leaves": excluded,
    }


# ---------------------------------------------------------------- validation

class VerdictValidationError(ValueError):
    pass


def _unresolved_reason(sm: SectionMap, quote: str) -> str:
    """Actionable explanation for why a quote failed to resolve, so an agent in
    the loop can correct the quote rather than face an opaque flag."""
    words = [w for w in quote.split() if len(w) > 3]
    if words:
        text_lc = sm.full_text.lower()
        hits = sum(1 for w in words if w.lower() in text_lc)
        if hits / len(words) < 0.5:
            return ("quote not found in the ingested text; most of its words are "
                    "absent, so it may be paraphrased, mis-transcribed, or drawn "
                    "from a supplement/section that was not ingested. Re-quote "
                    "verbatim from the provided text.")
    return ("quote not found as a contiguous verbatim span (wording or internal "
            "punctuation likely differs from the source). Copy the exact "
            "characters from the ingested text, keeping it short.")


ELEMENT_STATUSES = ("present", "absent", "not_triggered")


def derive_verdict(statuses: list[str]) -> str:
    """The spec's verdict_rule, as arithmetic over an element grid.

    Elements marked `not_triggered` drop out of the required set entirely: a
    conditional element whose trigger does not hold neither helps nor hurts. Of
    what remains, all present -> reported, all absent -> not_reported, a mix ->
    partial. An empty remaining set means no element was required at all, which
    is only reachable on a conditionally-applicable leaf and means
    not_applicable.
    """
    triggered = [st for st in statuses if st != "not_triggered"]
    if not triggered:
        return "not_applicable"
    if all(st == "present" for st in triggered):
        return "reported"
    if all(st == "absent" for st in triggered):
        return "not_reported"
    return "partial"


def _check_elements(
    leaf: dict[str, Any], raw: dict[str, Any]
) -> tuple[list[dict[str, str]], str]:
    """Validate one leaf's element grid and return it plus the derived verdict."""
    lid = raw["id"]
    spec_els = {e["id"]: e for e in leaf["required_elements"]}
    given = raw.get("elements") or []
    seen = [g["id"] for g in given]

    if sorted(seen) != sorted(spec_els):
        missing = sorted(set(spec_els) - set(seen))
        extra = sorted(set(seen) - set(spec_els))
        raise VerdictValidationError(
            f"Leaf {lid}: element grid does not match the leaf's required "
            f"elements. missing={missing} extra={extra}. Return exactly one "
            f"entry per element listed in the rubric for this leaf."
        )
    if len(seen) != len(set(seen)):
        raise VerdictValidationError(f"Leaf {lid}: duplicate element ids in the grid")

    grid: list[dict[str, str]] = []
    for g in given:
        status = g["status"]
        if status not in ELEMENT_STATUSES:
            raise VerdictValidationError(
                f"Element {g['id']}: status must be one of "
                f"{list(ELEMENT_STATUSES)}, got {status!r}"
            )
        el = spec_els[g["id"]]
        if status == "not_triggered" and el["kind"] == "core":
            raise VerdictValidationError(
                f"Element {g['id']} on leaf {lid} is a CORE element and cannot "
                "be not_triggered — it is required whenever the leaf applies. "
                "Mark it present or absent. If the whole leaf does not apply, "
                "give the leaf a not_applicable verdict instead."
            )
        grid.append({"id": g["id"], "kind": el["kind"], "status": status})

    # Order the grid as the spec lists the elements, so renders are stable.
    order = {eid: i for i, eid in enumerate(spec_els)}
    grid.sort(key=lambda g: order[g["id"]])
    return grid, derive_verdict([g["status"] for g in grid])


def finalize_assessment(
    sm: SectionMap,
    raw_items: list[dict[str, Any]],
    request: dict[str, Any],
    mode: str,
) -> dict[str, Any]:
    """Validate raw verdicts, resolve evidence quotes to spans, stamp provenance."""
    spec = load_spec(request["spec_version"])
    by_id = {it["id"]: it for it in spec["items"]}
    expected = list(request["leaf_ids"])
    got = [i.get("id") for i in raw_items]
    if sorted(got) != sorted(expected):
        missing = set(expected) - set(got)
        extra = set(got) - set(expected)
        raise VerdictValidationError(
            f"Leaf coverage mismatch. missing={sorted(missing)} extra={sorted(extra)}"
        )

    items: list[dict[str, Any]] = []
    unresolved: list[str] = []
    off_section: list[str] = []
    abstract_detected = any(sec.name == "abstract" for sec in sm.sections)
    for raw in raw_items:
        leaf = by_id[raw["id"]]
        verdict = raw["verdict"]
        if verdict not in VERDICTS:
            raise VerdictValidationError(f"Leaf {raw['id']}: bad verdict {verdict!r}")
        if verdict == "not_applicable" and leaf.get("applicability") != "conditional":
            raise VerdictValidationError(
                f"Leaf {raw['id']}: not_applicable on an always-applicable leaf. "
                "A requirement the authors simply never addressed is "
                "not_reported."
            )

        # The element grid, and the verdict it implies. not_applicable is settled
        # by the leaf's applicability rule rather than by the grid, so it may
        # come in with an empty grid and short-circuits the derivation.
        if verdict == "not_applicable" and not (raw.get("elements") or []):
            grid: list[dict[str, str]] = []
        else:
            grid, derived = _check_elements(leaf, raw)
            if derived != verdict:
                present = [g["id"] for g in grid if g["status"] == "present"]
                absent = [g["id"] for g in grid if g["status"] == "absent"]
                raise VerdictValidationError(
                    f"Leaf {raw['id']}: verdict {verdict!r} contradicts its own "
                    f"element grid, which implies {derived!r} "
                    f"(present={present} absent={absent}). Fill the grid first, "
                    "then read the verdict off it."
                )

        item: dict[str, Any] = {
            "id": raw["id"],
            "verdict": verdict,
            "elements": grid,
            "elements_required": sum(1 for g in grid if g["status"] != "not_triggered"),
            "elements_present": sum(1 for g in grid if g["status"] == "present"),
            "confidence": float(raw.get("confidence", 0.0)),
            "rationale": str(raw.get("rationale", "")).strip(),
            "evidence": [],
        }
        if verdict == "not_applicable":
            condition = str(raw.get("not_applicable_condition", "")).strip()
            if not condition:
                raise VerdictValidationError(
                    f"Leaf {raw['id']}: not_applicable requires naming the "
                    "applicability condition invoked."
                )
            item["not_applicable_condition"] = condition
        if verdict in ("reported", "partial"):
            quotes = [q for q in raw.get("evidence_quotes", []) if q and q.strip()]
            if not quotes:
                raise VerdictValidationError(
                    f"Leaf {raw['id']}: verdict {verdict!r} without evidence quotes"
                )
            for q in quotes:
                span = sm.locate(q)
                if span is None:
                    item["evidence"].append(
                        {"quote": q, "span": None, "section": None,
                         "source_document": None, "resolved": False,
                         "reason": _unresolved_reason(sm, q)}
                    )
                    unresolved.append(raw["id"])
                else:
                    ev = {
                        "quote": q,
                        "span": list(span),
                        "section": sm.section_at(span[0]),
                        "source_document": sm.source_at(span[0]),
                        "resolved": True,
                    }
                    # An abstract leaf is scored on the abstract alone, so
                    # evidence pulled from the body does not support it. Only
                    # enforceable where an abstract was actually detected.
                    if (leaf["section"] == "abstract" and abstract_detected
                            and ev["section"] != "abstract"):
                        ev["in_scored_section"] = False
                        ev["reason"] = (
                            "leaf is scored on the abstract alone, but this "
                            f"quote resolves in the {ev['section']} section; "
                            "content outside the abstract does not satisfy an "
                            "abstract leaf"
                        )
                        off_section.append(raw["id"])
                    item["evidence"].append(ev)
        items.append(item)

    order = {lid: i for i, lid in enumerate(expected)}
    items.sort(key=lambda x: order[x["id"]])

    rollups: dict[str, dict[str, int]] = {}
    for item in items:
        sec = by_id[item["id"]]["section"]
        rollups.setdefault(sec, {v: 0 for v in VERDICTS})
        rollups[sec][item["verdict"]] += 1

    return {
        "manuscript_id": sm.manuscript_id,
        "citation": sm.citation,
        "spec_version": request["spec_version"],
        "study_type": request["study_type"],
        "mode": mode,
        "model": request["model"] if mode == "judge" else f"external:{request['model']}",
        "temperature": request["temperature"],
        "prompt_hash": request["prompt_hash"],
        "prompt_template_version": PROMPT_TEMPLATE_VERSION,
        "extractor_version": sm.extractor_version,
        "text_sha256": sm.text_sha256,
        "assessed_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "full_text_available": not any(
            e.get("cause") == "abstract_only" for e in request["excluded_leaves"]
        ),
        "excluded_leaves": request["excluded_leaves"],
        "supplement_status": sm.supplement_status,
        "documents": sm.documents,
        "items": items,
        "section_rollups": rollups,
        "unresolved_evidence_leaves": sorted(set(unresolved)),
        "off_section_evidence_leaves": sorted(set(off_section)),
    }


# ---------------------------------------------------------------- judge mode

def run_judge(sm: SectionMap, study_type: str,
              spec_version: str = DEFAULT_VERSION,
              model: str = DEFAULT_JUDGE_MODEL) -> dict[str, Any]:
    """Judge mode: build request, call the pinned model, validate, stamp."""
    import anthropic

    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(
            "Judge mode needs ANTHROPIC_API_KEY in the environment. "
            "Alternatively use scaffold mode (build_judge_request + finalize_assessment)."
        )
    request = build_judge_request(sm, study_type, spec_version=spec_version,
                                  model=model)
    client = anthropic.Anthropic()
    call = dict(
        model=request["model"],
        max_tokens=request["max_tokens"],
        system=request["system"],
        tools=[request["tool"]],
        tool_choice={"type": "tool", "name": _SUBMIT_TOOL_NAME},
        messages=[{"role": "user", "content": request["user_content"]}],
    )
    # Newer models (e.g. claude-sonnet-5) deprecate the temperature knob and are
    # deterministic without it; older ones honor temperature=0. Send it, and on
    # the deprecation error retry without — recording which path was taken so the
    # provenance stamp stays truthful.
    temperature_applied: float | None = request["temperature"]
    try:
        response = client.messages.create(temperature=request["temperature"], **call)
    except anthropic.BadRequestError as e:
        if "temperature" not in str(e).lower():
            raise
        temperature_applied = None
        response = client.messages.create(**call)
    tool_use = next(b for b in response.content if b.type == "tool_use")
    result = finalize_assessment(sm, tool_use.input["items"], request, mode="judge")
    result["temperature"] = temperature_applied  # None => model is deterministic without the knob
    result["model"] = response.model  # resolved model id from the API, not the alias
    result["usage"] = {
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }
    return result
