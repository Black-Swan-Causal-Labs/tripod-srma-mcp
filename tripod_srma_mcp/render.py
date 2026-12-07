"""Render layer: project a finalized assessment onto the TRIPOD-SRMA checklist
form.

The official TRIPOD+AI checklist (Collins et al., BMJ 2024) is an author-facing
table whose one fill-in column is *Reported on page* — where in the paper each
item appears. This module turns an instrument assessment into that same form,
enriched: alongside each item's location it carries the instrument's verdict
(reported/partial/not_reported/N/A), the element grid behind that verdict, and
the verbatim evidence quote that justifies the location.

No scoring happens here. `render_checklist` is a pure projection of an
assessment object into rows + Markdown.

Item wording: unlike the TARGET renderer, this one does NOT reproduce the
published checklist wording. The TRIPOD+AI checklist carries no explicit
redistribution licence that could be verified when this was built, so the item
column shows the spec's own re-worded label and the render states plainly that
it is not a substitute for the published checklist. Readers are pointed at
tripod-statement.org for the authoritative wording. If the licence is later
confirmed to permit verbatim redistribution, populate OFFICIAL_TEXT below and
the item column switches over with no other change.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .spec import SECTIONS, load_spec

INSTRUMENT = "TRIPOD-SRMA MCP (Black Swan Causal Labs) - PREVIEW"


def content_digest(assessment: dict[str, Any]) -> str:
    """SHA-256 over the assessment CONTENT that a render displays.

    Covers, per leaf and in checklist order: the leaf id, the verdict, every
    element id with its status, the rationale, the not_applicable condition, and
    each evidence quote. Deliberately EXCLUDES `assessed_at` and anything else
    that varies between two runs of identical content, so the digest answers
    "are these the same verdicts?" and not "were these produced at the same
    moment"."""
    payload = []
    for item in assessment.get("items", []):
        payload.append({
            "id": str(item.get("id", "")),
            "verdict": str(item.get("verdict", "")),
            "elements": [[str(e.get("id", "")), str(e.get("status", ""))]
                         for e in item.get("elements", [])],
            "rationale": str(item.get("rationale", "")).strip(),
            "na_condition": str(item.get("not_applicable_condition", "")).strip(),
            "evidence": [str(ev.get("quote", "")) for ev in item.get("evidence", [])],
        })
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def provenance(assessment: dict[str, Any]) -> dict[str, Any]:
    """A self-attesting provenance block binding this record to its inputs AND
    to its verdicts.

    `stamp` is a short code deterministically derived from the spec version, the
    hash of the exact ingested text, the prompt hash, the model that scored, and
    a digest of the assessment content itself — so a document that was NOT
    produced by this renderer cannot carry the correct stamp, and a consumer can
    detect a hand-assembled report, or an edited one, masquerading as instrument
    output. Every rendered artifact (Markdown, HTML, .docx) carries it.

    The content digest is load-bearing and was added after validation runs 3 and
    4 produced IDENTICAL stamps on all nine corpus papers while disagreeing on
    verdicts: before it, the stamp attested which manuscript had been parsed
    under which spec and prompt, but said nothing about what the assessment
    concluded, so any set of verdicts could be attached to a valid-looking
    stamp."""
    spec = str(assessment.get("spec_version", ""))
    text_sha = str(assessment.get("text_sha256", ""))
    prompt_hash = str(assessment.get("prompt_hash", ""))
    model = str(assessment.get("model", "")).removeprefix("external:")
    digest = content_digest(assessment)
    basis = f"{spec}|{text_sha}|{prompt_hash}|{model}|{digest}|{INSTRUMENT}"
    stamp = "TPD-" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:12].upper()
    return {
        "instrument": INSTRUMENT,
        "spec_version": spec,
        "text_sha256": text_sha,
        "prompt_hash": prompt_hash,
        "content_sha256": digest,
        "prompt_template_version": str(assessment.get("prompt_template_version", "")),
        "extractor_version": str(assessment.get("extractor_version", "")),
        "assessed_at": str(assessment.get("assessed_at", "")),
        "mode": str(assessment.get("mode", "")),
        "model": str(assessment.get("model", "")).removeprefix("external:"),
        "stamp": stamp,
    }


def provenance_line(prov: dict[str, Any]) -> str:
    """One-line stamp for artifact footers — the value of record for detecting
    unstamped (hand-built) documents."""
    sha = prov.get("text_sha256", "") or ""
    ph = prov.get("prompt_hash", "").removeprefix("sha256:") if prov.get("prompt_hash") else ""
    content = prov.get("content_sha256", "") or ""
    return (f"Provenance — {prov.get('instrument', INSTRUMENT)} · "
            f"stamp {prov.get('stamp', '?')} · "
            f"text sha256:{sha[:12]} · spec {prov.get('spec_version', '?')}"
            + (f" · content {content[:12]}" if content else "")
            + (f" · prompt {ph[:12]}" if ph else ""))

CITATION = (
    "Snell KIE, Levis B, Damen JAA, Dhiman P, Debray TPA, Hooft L, et al. "
    "Transparent reporting of multivariable prediction models for individual "
    "prognosis or diagnosis: checklist for systematic reviews and meta-analyses "
    "(TRIPOD-SRMA). BMJ 2023;381:e073538. doi:10.1136/bmj-2022-073538"
)
LICENSE = (
    "Item labels shown here are this instrument's own re-wording of the "
    "TRIPOD-SRMA items, not the published checklist wording. This form is not a "
    "substitute for the published checklist: see "
    "https://www.tripod-statement.org/ for the authoritative text. PREVIEW: this instrument has not yet been "
    "validated against independent human coding."
)
TITLE = ("TRIPOD-SRMA Checklist: reporting of systematic reviews and "
         "meta-analyses of prediction model studies")
SUBTITLE = "Black Swan Causal Labs — Completeness Assessment"


def instrument_line(src: dict[str, Any]) -> str:
    """One-line provenance: instrument, spec, mode, model, date, supplement.

    Accepts either a render `report` (provenance under `generated_from`) or a raw
    `assessment` (provenance at top level)."""
    gen = src.get("generated_from") or src
    model = str(gen.get("model") or "?").removeprefix("external:")
    parts = [
        f"spec {src.get('spec_version', '?')}",
        f"{gen.get('mode', '?')} mode",
        f"model {model}",
    ]
    # The declared study type sets the denominator, so it belongs on the face of
    # the artifact, not only in the provenance block.
    st = src.get("study_type") or gen.get("study_type")
    if st:
        parts.insert(1, f"declared {st}")
    assessed = gen.get("assessed_at")
    if assessed:
        parts.append(f"assessed {str(assessed)[:10]}")
    suppl = str(src.get("supplement_status", "not_checked")).replace("_", "-")
    parts.append(f"supplement: {suppl}")
    return f"Instrument: {INSTRUMENT}, " + " · ".join(parts)


def completeness_line(completeness: dict[str, int]) -> str:
    segs = [
        f"{completeness['reported']} Reported",
        f"{completeness['partial']} Partial",
        f"{completeness['not_reported']} Not reported",
        f"{completeness['not_applicable']} N/A",
    ]
    if completeness.get("not_in_scope"):
        segs.append(f"{completeness['not_in_scope']} out of scope")
    if completeness.get("not_assessed"):
        segs.append(f"{completeness['not_assessed']} Not assessed")
    pct = completeness.get("pct_reported")
    if pct is not None:
        segs.append(f"{pct}% of {completeness['denominator']} applicable "
                    "leaves fully reported")
    return "Completeness: " + " · ".join(segs)

# Published checklist item wording, keyed by encoded leaf id. Deliberately
# EMPTY: see the module docstring. `build_rows` falls back to the spec's own
# re-worded `label` for every leaf, so the render is complete and honestly
# attributed without redistributing wording whose licence is unverified. To
# switch to verbatim wording once its licence is confirmed, populate this map
# and update LICENSE; nothing else needs to change.
OFFICIAL_TEXT: dict[str, str] = {}

SECTION_TITLE = {
    "title": "Title",
    "abstract": "Abstract",
    "introduction": "Introduction",
    "methods": "Methods",
    "open_science": "Open science",
    "ppi": "Patient & public involvement",
    "results": "Results",
    "discussion": "Discussion",
    "other_information": "Other information",
    "other": "Other information",
    # Manuscript-side section names that can appear as an evidence location but
    # are never a checklist section.
    "supplement": "Supplement",
}

# Scope tags shown beside items that apply to only one kind of study, so a
# reader of the form can see why an item is absent from another study's
# denominator.
_SCOPE_LABEL = {
    "D": "development only",
    "E": "evaluation only",
}

_VERDICT_DISPLAY = {
    "reported": "✓ Reported",
    "partial": "◑ Partial",
    "not_reported": "✗ Not reported",
    "not_applicable": "— N/A",
    # Excluded by the published D/E tag: this leaf was never part of this
    # study's checklist, which is a different statement from "we could not
    # assess it" and must not be read as a reporting failure.
    "not_in_scope": "· Out of scope",
    "not_assessed": "· Not assessed",
}


def _fmt_location(section: str | None, source: str | None) -> str:
    if source and source.startswith("supplement:"):
        return f"Supplement — {source.split(':', 1)[1]}"
    title = SECTION_TITLE.get(section or "", (section or "Unknown").title())
    if source and source not in ("main", ""):
        return f"{title} ({source})"
    return title


def _location_for(item: dict[str, Any], verdict: str) -> str:
    if verdict in ("reported", "partial"):
        evidence = item.get("evidence", [])
        locs: list[str] = []
        for ev in evidence:
            if ev.get("resolved"):
                loc = _fmt_location(ev.get("section"), ev.get("source_document"))
                if loc not in locs:
                    locs.append(loc)
        if locs:
            text = "; ".join(locs)
            if any(not ev.get("resolved") for ev in evidence):
                text += " (+ unresolved quote)"
            return text
        return "Quoted; location not resolved"
    if verdict == "not_reported":
        return "Not reported"
    if verdict == "not_applicable":
        cond = (item.get("not_applicable_condition") or "").strip()
        return f"N/A — {cond}" if cond else "Not applicable"
    return "—"


def build_rows(assessment: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per encoded leaf (all 64, in checklist order), whether or not the
    leaf was scored.

    The full published checklist is always rendered, so a reader sees every item
    and why it carries no verdict. Two distinct non-verdicts exist and are kept
    apart: `not_in_scope` means the published D/E tag excluded the leaf from this
    study type's checklist, and `not_assessed` means the leaf was in scope but
    the ingested document could not support it (an abstract-only parse)."""
    spec = load_spec(assessment["spec_version"])
    by_leaf = {i["id"]: i for i in spec["items"]}
    scored = {i["id"]: i for i in assessment.get("items", [])}
    excluded = {e["id"]: e for e in assessment.get("excluded_leaves", [])}

    rows: list[dict[str, Any]] = []
    for leaf in spec["items"]:
        lid = leaf["id"]
        item = scored.get(lid)
        if item is not None:
            verdict = item["verdict"]
            location = _location_for(item, verdict)
            # The title lives in front matter, which the ingester files under
            # `other` because it has no heading of its own. "Other information"
            # is a confusing location for the title item, so name it.
            if leaf["section"] == "title" and location == "Other information":
                location = "Title / front matter"
            rationale = item.get("rationale", "")
            confidence = item.get("confidence")
            elements = {
                "required": item.get("elements_required", 0),
                "present": item.get("elements_present", 0),
                "missing": [g["id"] for g in item.get("elements", [])
                            if g["status"] == "absent"],
                "not_triggered": [g["id"] for g in item.get("elements", [])
                                  if g["status"] == "not_triggered"],
            }
            evidence = [
                {
                    "quote": ev.get("quote", ""),
                    "location": (_fmt_location(ev.get("section"), ev.get("source_document"))
                                 if ev.get("resolved") else "unresolved"),
                    "resolved": bool(ev.get("resolved")),
                }
                for ev in item.get("evidence", [])
            ]
        else:
            exc = excluded.get(lid, {})
            verdict = ("not_in_scope" if exc.get("cause") == "study_type"
                       else "not_assessed")
            location = exc.get("reason", "not assessed")
            rationale = exc.get("reason", "")
            confidence = None
            evidence = []
            elements = {"required": 0, "present": 0, "missing": [],
                        "not_triggered": []}
        rows.append({
            "id": lid,
            "item_no": leaf["item_no"],
            "role": leaf.get("role"),
            "section": leaf["section"],
            "elements_source": leaf.get("elements_source"),
            "official_text": OFFICIAL_TEXT.get(lid, leaf["label"]),
            "verdict": verdict,
            "verdict_display": _VERDICT_DISPLAY[verdict],
            "location": location,
            "evidence": evidence,
            "rationale": rationale,
            "confidence": confidence,
            "elements": elements,
        })
    return rows


def _cell(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def _evidence_cell(row: dict[str, Any]) -> str:
    parts: list[str] = []
    for ev in row["evidence"]:
        q = ev["quote"].strip()
        if not q:
            continue
        mark = "" if ev["resolved"] else " *(unresolved)*"
        parts.append(f"“{q}”{mark}")
    quote_txt = " / ".join(parts)
    rationale = (row.get("rationale") or "").strip()
    els = row.get("elements") or {}
    # For a partial verdict the useful sentence is which element is missing, so
    # put the count and the missing element ids on the face of the row.
    tally = ""
    if row["verdict"] == "partial" and els.get("required"):
        missing = ", ".join(els.get("missing", []))
        tally = f" **[{els['present']}/{els['required']} elements"
        tally += f"; missing {missing}]**" if missing else "]**"
    body = " — ".join(x for x in (quote_txt, rationale) if x)
    return (body + tally).strip()


def _item_cell(row: dict[str, Any], view: str) -> str:
    text = row["official_text"]
    scope = _SCOPE_LABEL.get(row.get("dev_eval", "DE"))
    if scope and view == "enriched":
        return f"{text} _({scope})_"
    return text


def _id_cell(row: dict[str, Any]) -> str:
    return row["id"]


def render_markdown(
    assessment: dict[str, Any],
    rows: list[dict[str, Any]],
    completeness: dict[str, int],
    view: str,
    prov: dict[str, Any],
) -> str:
    mid = assessment.get("manuscript_id", "(unnamed)")
    # Full bibliographic reference of the assessed publication when supplied;
    # the short manuscript_id is only the fallback.
    manuscript_ref = assessment.get("citation") or mid

    lines = [
        f"# {TITLE}",
        f"### {SUBTITLE}",
        "",
        f"*{CITATION}*",
        "",
        f"**Manuscript assessed:** {manuscript_ref}  ",
        instrument_line(assessment),
        "",
        f"**{completeness_line(completeness)}**",
        "",
    ]

    header = (["Item", "Checklist item", "Location reported"] if view == "official"
              else ["Item", "Checklist item", "Verdict", "Location reported",
                    "Evidence & rationale"])
    rows_by_section: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_section.setdefault(row["section"], []).append(row)

    for section in SECTIONS:
        section_rows = rows_by_section.get(section)
        if not section_rows:
            continue
        lines.append(f"## {SECTION_TITLE[section]}")
        lines.append("")
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "|".join(["---"] * len(header)) + "|")
        for row in section_rows:
            if view == "official":
                cells = [_id_cell(row), _cell(_item_cell(row, view)), _cell(row["location"])]
            else:
                cells = [
                    _id_cell(row),
                    _cell(_item_cell(row, view)),
                    row["verdict_display"],
                    _cell(row["location"]),
                    _cell(_evidence_cell(row)),
                ]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")

    lines.append("---")
    lines.append(f"*{provenance_line(prov)}*")
    lines.append("")
    lines.append(f"*{LICENSE}*")
    return "\n".join(lines)


def render_checklist(
    assessment: dict[str, Any],
    view: str = "enriched",
) -> dict[str, Any]:
    """Project a finalized assessment onto the TRIPOD-SRMA checklist form.

    `view='enriched'` (default) carries verdict + evidence alongside the location
    column; `view='official'` strips to the published form's columns (Item /
    Checklist item / Location reported).
    """
    if view not in ("enriched", "official"):
        raise ValueError(f"Unknown view {view!r}; use 'enriched' or 'official'.")

    rows = build_rows(assessment)
    completeness = {v: 0 for v in
                    ("reported", "partial", "not_reported", "not_applicable",
                     "not_in_scope", "not_assessed")}
    for row in rows:
        completeness[row["verdict"]] += 1
    completeness["total_leaves"] = len(rows)
    # `applicable` is this study type's checklist: the denominator for any rate
    # quoted from this assessment. `scored` removes leaves the document could
    # not support. `not_applicable` leaves stay in `applicable` but are excluded
    # from `denominator`, matching how the reference reviews computed rates.
    completeness["applicable"] = len(rows) - completeness["not_in_scope"]
    completeness["scored"] = completeness["applicable"] - completeness["not_assessed"]
    completeness["denominator"] = completeness["scored"] - completeness["not_applicable"]
    den = completeness["denominator"]
    completeness["pct_reported"] = (
        round(100.0 * completeness["reported"] / den, 1) if den else None)

    prov = provenance(assessment)
    markdown = render_markdown(assessment, rows, completeness, view, prov)

    return {
        "manuscript_id": assessment.get("manuscript_id", ""),
        "citation": assessment.get("citation", ""),
        "spec_version": assessment.get("spec_version", ""),
        "view": view,
        "generated_from": {
            "mode": assessment.get("mode"),
            "model": assessment.get("model"),
            "assessed_at": assessment.get("assessed_at"),
            "text_sha256": assessment.get("text_sha256"),
            "extractor_version": assessment.get("extractor_version"),
        },
        "supplement_status": assessment.get("supplement_status", "not_checked"),
        "provenance": prov,
        "completeness": completeness,
        "rows": rows,
        "markdown": markdown,
        "attribution": {
            "citation": CITATION,
            "license": LICENSE,
        },
    }
