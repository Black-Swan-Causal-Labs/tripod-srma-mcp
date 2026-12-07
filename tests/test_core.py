import json
from pathlib import Path

import pytest

from tripod_srma_mcp.spec import (load_spec, leaves_for_study_type, SpecError,
                                 DECLARATION)
from tripod_srma_mcp.ingest import parse_text, parse_pdf, build_bundle
from tripod_srma_mcp.assess import build_judge_request, finalize_assessment, VerdictValidationError

REPO_PARENT = Path(__file__).resolve().parents[2]
SRMA_PDF = REPO_PARENT / "TRIPOD-SRMA-source" / "TRIPOD-SRMA-1.pdf"

FAKE_PAPER = """Prognostic models for mortality after hip fracture: a systematic review and meta-analysis

Abstract
We systematically reviewed studies developing or validating prognostic models
for 30-day mortality after hip fracture. Across 12 external validations the
Nottingham Hip Fracture Score discriminated modestly (pooled c-statistic 0.70).

Introduction
Many prognostic models for mortality after hip fracture have been published,
and no review has summarised their performance in external validation.

Methods
We searched MEDLINE and Embase from inception to 31 March 2022 for studies
developing or validating prognostic models for mortality after hip fracture.
Risk of bias and applicability were assessed with PROBAST by two reviewers
working independently, with disagreements resolved by discussion.
C-statistics were pooled using random-effects meta-analysis on the logit scale,
with 95% prediction intervals for the expected performance in a new setting.

Results
Of 4210 records screened, 37 studies reporting 52 models were included (PRISMA
flow diagram, Figure 1). Most models were at high risk of bias in the analysis domain.
The pooled c-statistic of the Nottingham Hip Fracture Score was 0.70 (95% CI 0.67 to 0.73).

Discussion
Existing models discriminate modestly and their calibration is rarely reported.
"""

# The engine still threads a study type through assessment, stamp and render;
# for TRIPOD-SRMA it is always this constant (there is no declared scope).
DECL = DECLARATION

# Leaf ids used by the synthetic verdict fixtures below, each with a quotable
# span in the fake review above.
Q_LEAF = "6"           # information sources and date last searched (methods)
Q_LEAF_ROB = "11"      # risk of bias / applicability methods, PROBAST (methods)
Q_LEAF_POOLED = "18a"  # results of syntheses, pooled c-statistic (results)
Q_LEAF_SYNTH = "12a"   # synthesis methods, random-effects meta-analysis (methods)
Q_LEAF_FLOW = "14"     # search and selection results, PRISMA flow (results)
ALWAYS_LEAF = "20"     # summary of evidence - always applicable, never legally N/A
ABSTRACT_LEAVES = [f"2.{n}" for n in range(1, 13)]
MAIN_LEAVES = ["1", "3", "4", "5", "6", "7", "8", "9", "10a", "10b", "10c", "11",
               "12a", "12b", "12c", "13", "14", "15", "16", "17", "18a", "18b",
               "18c", "19", "20", "21", "22", "23a", "23b", "23c", "24", "25", "26"]


# ------------------------------------------------------------------ the spec

def test_spec_loads_and_counts():
    spec = load_spec()
    assert spec["spec_version"] == "tripod-srma-0.1.0"
    items = spec["items"]
    assert len(items) == 45
    assert {i["item_no"] for i in items} == set(range(1, 27))
    # 33 main-checklist leaves + 12 abstract leaves
    assert [i["id"] for i in items if i["item_no"] != 2] == MAIN_LEAVES
    for i in items:
        assert i["required_elements"], i["id"]
        # the TRIPOD-LLM scope tags did not survive the fork
        assert "designs" not in i and "tasks" not in i, i["id"]


def test_abstract_leaves_are_exactly_2_1_to_2_12():
    items = load_spec()["items"]
    assert [i["id"] for i in items if i["item_no"] == 2] == ABSTRACT_LEAVES
    assert [i["id"] for i in items if i["section"] == "abstract"] == ABSTRACT_LEAVES


def test_sections_are_the_srma_checklist_sections():
    items = load_spec()["items"]
    assert [i["section"] for i in items][:1] == ["title"]
    assert {i["section"] for i in items} == {
        "title", "abstract", "introduction", "methods", "results",
        "discussion", "other_information"}


def test_default_version_and_unknown_version():
    from tripod_srma_mcp.spec import DEFAULT_VERSION, available_versions
    assert DEFAULT_VERSION == "tripod-srma-0.1.0"
    assert available_versions() == ["tripod-srma-0.1.0"]
    with pytest.raises(SpecError):
        load_spec("tripod-srma-9.9.9")


def test_conditional_leaves_are_exactly_18b_18c_19():
    items = load_spec()["items"]
    cond = {i["id"] for i in items if i.get("applicability") == "conditional"}
    assert cond == {"18b", "18c", "19"}
    for i in items:
        if i["id"] in cond:
            assert i.get("applicability_rule"), i["id"]


PAIRS = [("11", "16"), ("12a", "18a"), ("12b", "18b"), ("12c", "18c"), ("13", "19")]


def test_method_result_pairs_are_symmetric_and_complete():
    by_id = {i["id"]: i for i in load_spec()["items"]}
    for m, r in PAIRS:
        assert by_id[m].get("paired_with") == [r], m
        assert by_id[r].get("paired_with") == [m], r
        assert by_id[m]["section"] == "methods" and by_id[r]["section"] == "results"
    paired = {lid for lid, it in by_id.items() if it.get("paired_with")}
    assert paired == {x for pair in PAIRS for x in pair}


def test_leaves_for_study_type_returns_every_leaf_and_takes_no_scope():
    spec = load_spec()
    ids = [i["id"] for i in spec["items"]]
    assert leaves_for_study_type(spec) == ids
    assert leaves_for_study_type(spec, DECLARATION) == ids
    assert DECLARATION == "systematic review of prediction model studies"
    for bad in ("evaluation", "development", "both", "designs=E; tasks=QA"):
        with pytest.raises(SpecError):
            leaves_for_study_type(spec, bad)
    sm = parse_text(FAKE_PAPER, manuscript_id="bad-scope")
    with pytest.raises(SpecError):
        build_judge_request(sm, "evaluation")


def test_declaration_helpers_from_tripod_llm_are_gone():
    import tripod_srma_mcp.spec as spec_mod
    for name in ("make_declaration", "parse_declaration", "leaf_in_scope",
                 "DESIGNS", "TASKS"):
        assert not hasattr(spec_mod, name), name


def test_core_elements_never_carry_a_trigger():
    # Enforced at load; pinned here so a hand edit cannot quietly break it.
    for leaf in load_spec()["items"]:
        for e in leaf["required_elements"]:
            if e["kind"] == "conditional":
                assert e.get("trigger"), f"{e['id']} conditional without trigger"
            else:
                assert not e.get("trigger"), f"{e['id']} core with a trigger"


# ------------------------------------------------------------- the prompt

def test_system_prompt_names_tripod_srma_and_the_meta_analysis_rule():
    from tripod_srma_mcp.assess import PROMPT_TEMPLATE_VERSION
    assert PROMPT_TEMPLATE_VERSION == "tripod-srma-judge-prompt/0.1.0"
    sm = parse_text(FAKE_PAPER, manuscript_id="prompt")
    req = build_judge_request(sm, DECL)
    system = req["system"]
    preamble = system.split("Checklist leaves to assess")[0]
    assert "TRIPOD-SRMA" in preamble and "Snell et al." in preamble
    assert "BMJ 2023;381:e073538" in preamble
    assert "SYSTEMATIC REVIEW" in preamble and "META-ANALYSIS" in preamble
    for other in ("TRIPOD-LLM", "Gallifant", "TRIPOD+AI", "EXISTING LLM"):
        assert other not in preamble, other
    # rule 14 is the meta-analysis rule: pooling-specific elements trigger only
    # when estimates were pooled; an explicit "not done" satisfies 12b/12c/13
    assert "14. META-ANALYSIS" in system
    rule14 = system.split("14. META-ANALYSIS", 1)[1].split("15.", 1)[0]
    assert "statistically pooled" in rule14 and "not_triggered" in rule14
    assert "not done" in rule14 and "silence does not" in rule14
    # every leaf is scored, and the prompt says so
    assert "(45 of 45 leaves)" in system
    assert req["leaf_ids"] == [i["id"] for i in load_spec()["items"]]
    assert req["study_type"] == DECLARATION
    for lid in ("2.1", "2.12", "10c", "18c", "23c", "26"):
        assert f"### Leaf {lid} " in system, lid


def test_verdict_derives_from_the_element_grid():
    from tripod_srma_mcp.assess import derive_verdict
    assert derive_verdict(["present", "present"]) == "reported"
    assert derive_verdict(["present", "absent"]) == "partial"
    assert derive_verdict(["absent", "absent"]) == "not_reported"
    # a conditional element whose trigger does not hold drops out entirely
    assert derive_verdict(["present", "not_triggered"]) == "reported"
    assert derive_verdict(["absent", "not_triggered"]) == "not_reported"
    # nothing triggered at all means the leaf did not apply
    assert derive_verdict(["not_triggered", "not_triggered"]) == "not_applicable"


def test_parse_text_sections_and_locate():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    names = [s.name for s in sm.sections]
    for required in ("abstract", "introduction", "methods", "results", "discussion"):
        assert required in names
    span = sm.locate("Risk of bias and applicability were assessed with PROBAST")
    assert span is not None
    assert sm.section_at(span[0]) == "methods"
    # whitespace-insensitive matching across the collapsed form
    assert sm.locate("random-effects   meta-analysis on the\nlogit scale") is not None
    assert sm.locate("this text does not exist anywhere") is None


@pytest.mark.skipif(not SRMA_PDF.exists(), reason="reference PDF not present")
def test_parse_real_pdf():
    sm = parse_pdf(SRMA_PDF)
    assert sm.n_pages == 8
    assert "abstract" in {s.name for s in sm.sections}
    # A verbatim span from the TRIPOD-SRMA statement survives extraction and
    # resolves, which is what evidence quoting depends on.
    assert sm.locate("systematic reviews") is not None


def _grid(lid, status, spec=None):
    """An element grid for one leaf with every element set to `status`.

    Core elements can never be not_triggered, so a caller asking for that gets
    `absent` on the core ones - which is what a not_reported verdict needs.
    """
    spec = spec or load_spec()
    leaf = next(i for i in spec["items"] if i["id"] == lid)
    out = []
    for e in leaf["required_elements"]:
        st = status
        if st == "not_triggered" and e["kind"] == "core":
            st = "absent"
        out.append({"id": e["id"], "status": st})
    return out


def _full_verdicts(request, sm):
    """Synthetic verdict set: a handful of leaves reported with real quotes,
    everything else not_reported. Verdicts are consistent with their element
    grids, because finalize_assessment rejects any that are not."""
    quote_by_leaf = {
        Q_LEAF: "We searched MEDLINE and Embase from inception to 31 March 2022",
        Q_LEAF_ROB: "Risk of bias and applicability were assessed with PROBAST by two reviewers",
        Q_LEAF_POOLED: "The pooled c-statistic of the Nottingham Hip Fracture Score was 0.70 (95% CI 0.67 to 0.73).",
        Q_LEAF_SYNTH: "C-statistics were pooled using random-effects meta-analysis on the logit scale",
        Q_LEAF_FLOW: "Of 4210 records screened, 37 studies reporting 52 models were included",
    }
    spec = load_spec(request["spec_version"])
    items = []
    for lid in request["leaf_ids"]:
        if lid in quote_by_leaf:
            items.append({"id": lid, "verdict": "reported",
                          "elements": _grid(lid, "present", spec),
                          "confidence": 0.9, "rationale": "stated",
                          "evidence_quotes": [quote_by_leaf[lid]]})
        else:
            items.append({"id": lid, "verdict": "not_reported",
                          "elements": _grid(lid, "absent", spec),
                          "confidence": 0.8, "rationale": "absent"})
    return items


def test_finalize_resolves_evidence_and_rolls_up():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm, DECL)
    assert len(request["leaf_ids"]) == len(leaves_for_study_type(load_spec(), DECL))
    # TRIPOD-SRMA has no declared scope: a full-text review scores all 45.
    assert len(request["leaf_ids"]) == 45
    assert request["excluded_leaves"] == []
    result = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    assert result["full_text_available"] is True
    assert result["unresolved_evidence_leaves"] == []
    ev = next(i for i in result["items"] if i["id"] == Q_LEAF)["evidence"][0]
    assert ev["resolved"] and ev["section"] == "methods"
    ev = next(i for i in result["items"] if i["id"] == Q_LEAF_POOLED)["evidence"][0]
    assert ev["resolved"] and ev["section"] == "results"
    assert result["study_type"] == DECLARATION
    # section rollups tally verdicts per section
    assert result["section_rollups"]["methods"]["reported"] >= 1


def test_evidence_required_for_reported():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm, DECL)
    verdicts = _full_verdicts(request, sm)
    verdicts[0]["verdict"] = "reported"
    verdicts[0].pop("evidence_quotes", None)
    with pytest.raises(VerdictValidationError):
        finalize_assessment(sm, verdicts, request, mode="judge")


def test_not_applicable_only_on_conditional_leaves():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm, DECL)
    verdicts = _full_verdicts(request, sm)
    for v in verdicts:
        if v["id"] == ALWAYS_LEAF:  # always-applicable leaf
            v["verdict"] = "not_applicable"
    with pytest.raises(VerdictValidationError):
        finalize_assessment(sm, verdicts, request, mode="judge")


def test_coverage_mismatch_raises():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm, DECL)
    with pytest.raises(VerdictValidationError):
        finalize_assessment(sm, _full_verdicts(request, sm)[:-1], request, mode="judge")


def test_abstract_only_gating():
    abstract_only = FAKE_PAPER.split("Introduction")[0]
    sm = parse_text(abstract_only, manuscript_id="fake-abs")
    request = build_judge_request(sm, DECL)
    # Only abstract-supportable leaves are scored: all twelve abstract leaves
    # (2.1-2.12). The title leaf is tolerated either way.
    scored = set(request["leaf_ids"])
    assert set(ABSTRACT_LEAVES) <= scored <= set(ABSTRACT_LEAVES) | {"1"}
    causes = [e["cause"] for e in request["excluded_leaves"]]
    assert causes.count("study_type") == 0
    assert causes.count("abstract_only") == 45 - len(scored)
    assert len(request["excluded_leaves"]) == 45 - len(scored)
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in request["leaf_ids"]]
    result = finalize_assessment(sm, items, request, mode="judge")
    assert result["full_text_available"] is False
    # the non-abstract leaves are excluded, not scored
    assert len(result["excluded_leaves"]) == 45 - len(scored)


def test_build_bundle_source_tagging_and_resolution():
    main = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    suppl_text = ("Supplementary Table S1. Full predictor definitions.\n"
                  "Serum albumin, g/L, measured on the morning of admission.\n"
                  "Charlson comorbidity index, computed from ICD-10 codes.")
    bundle = build_bundle(main, [("suppl.pdf", suppl_text, 2)], supplement_status="user_provided")

    assert bundle.supplement_status == "user_provided"
    assert any(s.source == "supplement:suppl.pdf" for s in bundle.sections)
    assert {d["kind"] for d in bundle.documents} == {"main", "supplement"}
    # a quote unique to the supplement resolves and is tagged to its source
    span = bundle.locate("Serum albumin, g/L, measured on the morning of admission")
    assert span is not None
    assert bundle.source_at(span[0]) == "supplement:suppl.pdf"
    # a quote from the main text still resolves and is tagged main
    mspan = bundle.locate("C-statistics were pooled using random-effects meta-analysis")
    assert mspan is not None and bundle.source_at(mspan[0]) == "main"


def test_supplement_supplies_leaf_and_source_tagged_evidence():
    # Main text names PROBAST briefly; the supplement carries the full risk of
    # bias procedure, which is where review methods detail routinely lives.
    main = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    suppl = ("Risk of bias procedure: each model was rated with all four PROBAST "
             "domains and the applicability tool, by two reviewers independently.")
    bundle = build_bundle(main, [("s1.pdf", suppl, 1)], supplement_status="user_provided")
    request = build_judge_request(bundle, DECL)
    verdicts = []
    for lid in request["leaf_ids"]:
        if lid == Q_LEAF_ROB:
            verdicts.append({"id": lid, "verdict": "reported",
                             "elements": _grid(lid, "present"),
                             "confidence": 0.9,
                             "rationale": "risk of bias procedure in supplement",
                             "evidence_quotes": [
                                 "each model was rated with all four PROBAST "
                                 "domains"]})
        else:
            verdicts.append({"id": lid, "verdict": "reported",
                             "elements": _grid(lid, "present"), "confidence": 0.8,
                             "rationale": "x", "evidence_quotes": ["a quote that is not in the manuscript"]})
    result = finalize_assessment(bundle, verdicts, request, mode="scaffold")
    ev = next(i for i in result["items"] if i["id"] == Q_LEAF_ROB)["evidence"][0]
    assert ev["resolved"] and ev["source_document"] == "supplement:s1.pdf"
    assert result["supplement_status"] == "user_provided"


def test_aggregate_corpus():
    from tripod_srma_mcp.corpus import aggregate_corpus
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm, DECL)
    # paper A: Q_LEAF_SYNTH reported; paper B: Q_LEAF_SYNTH not_reported
    a = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    a["manuscript_id"] = "A"
    vb = _full_verdicts(request, sm)
    for v in vb:
        if v["id"] == Q_LEAF_SYNTH:
            v["verdict"] = "not_reported"
            v["elements"] = _grid(Q_LEAF_SYNTH, "absent")
            v.pop("evidence_quotes", None)
    b = finalize_assessment(sm, vb, request, mode="judge")
    b["manuscript_id"] = "B"
    for x in (a, b):
        x["supplement_status"] = "none_exists"
    summ = aggregate_corpus([a, b])
    assert summ["n_papers"] == 2
    g_leaf = next(r for r in summ["per_leaf"] if r["id"] == Q_LEAF_SYNTH)
    assert g_leaf["reported"] == 1 and g_leaf["not_reported"] == 1
    assert g_leaf["reported_rate"] == 0.5
    assert summ["coverage"]["evidence_resolution_rate"] == 1.0


def test_validation_harness():
    from tripod_srma_mcp.validate import build_coding_sheet, compare
    sm = parse_text(FAKE_PAPER, manuscript_id="P1")
    request = build_judge_request(sm, DECL)
    instr = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    instr["manuscript_id"] = "P1"

    # blind coding sheet: no instrument verdicts leaked, one row per scored leaf
    sheet = build_coding_sheet([instr], blind=True)
    assert len(sheet) == 1 and sheet[0]["manuscript_id"] == "P1"
    assert all("_instrument_verdict" not in r for r in sheet[0]["items"])
    assert {r["id"] for r in sheet[0]["items"]} == set(request["leaf_ids"])

    # a human coding that agrees on everything except Q_LEAF_ROB (human: partial)
    human_items = []
    for i in instr["items"]:
        v = i["verdict"]
        if i["id"] == Q_LEAF_ROB:
            v = "partial"
        human_items.append({"id": i["id"], "verdict": v, "note": "coded"})
    human = {"manuscript_id": "P1", "spec_version": instr["spec_version"], "items": human_items}

    result = compare([instr], [human])
    assert result["n_papers"] == 1
    assert result["n_disagreements"] == 1
    d = result["disagreements"][0]
    assert d["id"] == Q_LEAF_ROB and d["instrument_verdict"] == "reported" and d["human_verdict"] == "partial"
    # disagreement carries the instrument's evidence span for adjudication
    assert d["instrument_evidence"] and d["instrument_evidence"][0]["resolved"]
    # Q_LEAF_ROB: instrument=reported, human=partial -> a false positive for "reported"
    row_qo = next(r for r in result["per_leaf"] if r["id"] == Q_LEAF_ROB)
    assert row_qo["binary_reported"]["fp"] == 1
    assert row_qo["raw_agreement"] == 0.0
    # a leaf both coded 'reported' shows perfect agreement
    row_q = next(r for r in result["per_leaf"] if r["id"] == Q_LEAF)
    assert row_q["raw_agreement"] == 1.0


def test_render_checklist_enriched():
    from tripod_srma_mcp.render import render_checklist, OFFICIAL_TEXT
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm, DECL)
    result = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")

    report = render_checklist(result)
    # one row per encoded leaf, in checklist order, all officially worded
    assert len(report["rows"]) == 45
    assert [r["id"] for r in report["rows"]] == [i["id"] for i in load_spec()["items"]]
    # no declared scope: every leaf is applicable, none is out of scope
    assert report["completeness"]["not_in_scope"] == 0
    assert report["completeness"]["applicable"] == 45
    assert not [r for r in report["rows"] if r["verdict"] == "not_in_scope"]
    # rows carry no TRIPOD-LLM scope tags
    assert all("designs" not in r and "tasks" not in r for r in report["rows"])
    # OFFICIAL_TEXT is deliberately empty (unverified redistribution licence),
    # so every item cell falls back to the spec's own re-worded label
    assert OFFICIAL_TEXT == {}
    labels = {i["id"]: i["label"] for i in load_spec()["items"]}
    assert all(r["official_text"] == labels[r["id"]] for r in report["rows"])

    # a reported leaf carries its resolved location, not "Not reported"
    row_q = next(r for r in report["rows"] if r["id"] == Q_LEAF)
    assert row_q["verdict"] == "reported"
    assert row_q["location"] == "Methods"
    row_p = next(r for r in report["rows"] if r["id"] == Q_LEAF_POOLED)
    assert row_p["verdict"] == "reported" and row_p["location"] == "Results"
    # a not_reported leaf reads "Not reported"
    row2 = next(r for r in report["rows"] if r["id"] == "2.1")
    assert row2["verdict"] == "not_reported" and row2["location"] == "Not reported"

    assert report["completeness"]["reported"] == 5
    assert "floor" not in report  # the critical floor was removed
    md = report["markdown"]
    title_line = md.splitlines()[0]
    assert title_line.startswith("# TRIPOD-SRMA Checklist")
    assert "TRIPOD-LLM" not in title_line and "TRIPOD+AI" not in title_line
    assert "TRIPOD-LLM" not in md and "Gallifant" not in md
    assert "Black Swan Causal Labs — Completeness Assessment" in md
    # every SRMA checklist section gets its heading, incl. Other information (23a-26)
    for h in ("Title", "Abstract", "Introduction", "Methods", "Results",
              "Discussion", "Other information"):
        assert f"\n## {h}" in md, h
    # The instrument is unvalidated, and every render must say so.
    assert "PREVIEW" in md
    # The guideline is cited: Snell et al., BMJ 2023;381:e073538.
    assert "Snell KIE" in md and "BMJ 2023;381:e073538" in md
    # The "third-party assessment" framing was removed from the report header.
    # Scope the guard to the header: an item label could legitimately mention
    # third-party evaluation, so a whole-document check would false-positive.
    header = report["markdown"].split("## ", 1)[0].lower()
    assert "third-party" not in header
    assert "Location reported" in report["markdown"]


def test_render_checklist_official_view_and_supplement_location():
    from tripod_srma_mcp.render import render_checklist
    main = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    suppl = ("Risk of bias procedure: each model was rated with all four PROBAST "
             "domains and the applicability tool.")
    bundle = build_bundle(main, [("s1.pdf", suppl, 1)], supplement_status="user_provided")
    request = build_judge_request(bundle, DECL)
    verdicts = []
    for lid in request["leaf_ids"]:
        if lid == Q_LEAF_ROB:
            verdicts.append({"id": lid, "verdict": "reported",
                             "elements": _grid(lid, "present"),
                             "confidence": 0.9,
                             "rationale": "risk of bias procedure in supplement",
                             "evidence_quotes": [
                                 "each model was rated with all four PROBAST "
                                 "domains"]})
        else:
            verdicts.append({"id": lid, "verdict": "not_reported",
                             "elements": _grid(lid, "absent"),
                             "confidence": 0.8, "rationale": "absent"})
    result = finalize_assessment(bundle, verdicts, request, mode="scaffold")

    # supplement-sourced evidence surfaces as a Supplement location
    report = render_checklist(result)
    row_qo = next(r for r in report["rows"] if r["id"] == Q_LEAF_ROB)
    assert row_qo["location"] == "Supplement — s1.pdf"

    # official view drops the verdict/evidence columns from the table header
    official = render_checklist(result, view="official")
    assert "| Verdict |" not in official["markdown"]
    assert "Evidence & rationale" not in official["markdown"]
    assert "| Verdict |" in render_checklist(result)["markdown"]  # present in enriched
    assert "Location reported" in official["markdown"]


def test_path_like_but_missing_raises_not_silently_ingested():
    from tripod_srma_mcp.ingest import parse_document
    # a path that doesn't resolve must RAISE, not become a 30-char "manuscript"
    with pytest.raises(FileNotFoundError):
        parse_document("other pubs/Nonexistent Paper 2024.pdf")
    with pytest.raises(FileNotFoundError):
        parse_document("/absolute/missing/paper.docx")
    # genuine inline text is still parsed as text, not mistaken for a path
    sm = parse_document(FAKE_PAPER)
    assert len(sm.full_text) > 500
    assert "methods" in {s.name for s in sm.sections}


def test_extraction_guards():
    from tripod_srma_mcp.ingest import (_assert_plausible, ExtractionError,
                                   _too_sparse, _looks_like_path)
    # a paged doc that resolves to near-nothing fails loudly
    with pytest.raises(ExtractionError):
        _assert_plausible("   ", 12, "scan.pdf")
    _assert_plausible("x" * 300, 3, "ok.pdf")  # plausible -> no raise
    _assert_plausible("short but no page count", None, "text")  # non-paged -> no raise
    assert _too_sparse([""] * 10) is True
    assert _too_sparse(["word " * 60]) is False
    assert _looks_like_path("/abs/paper.pdf") and _looks_like_path("folder/p.docx")
    assert not _looks_like_path("We emulated a target trial of drug A versus B in adults.")


def test_space_starved_pdf_triggers_word_boundary_repair(monkeypatch):
    """Some publisher PDFs position every glyph instead of emitting spaces, so
    the text layer extracts run-together. Evidence quotes are rendered verbatim
    from that text, so the repair pass must recover word boundaries — and must
    leave a normally-spaced extraction untouched."""
    from tripod_srma_mcp import ingest

    starved = ["Weconductedacomparativeeffectivenessstudyusingtargettrialemulation." * 4]
    spaced = ["We conducted a comparative effectiveness study using target trial emulation. " * 4]

    assert ingest._space_starved(starved) is True
    assert ingest._space_starved(spaced) is False
    assert ingest._space_starved([""]) is False  # empty is not "starved"

    seen = {}

    def fake_plumber(path, **kwargs):
        seen.update(kwargs)
        return spaced if kwargs.get("x_tolerance") else starved

    monkeypatch.setattr(ingest, "_pypdf_pages", lambda p: starved)
    monkeypatch.setattr(ingest, "_pdfplumber_pages", fake_plumber)
    pages, engine = ingest._extract_pdf(Path("glyph-positioned.pdf"))
    assert pages == spaced
    assert engine == ingest._REPAIR_ENGINE
    assert seen == ingest._REPAIR_KWARGS

    # a well-spaced primary extraction is never re-extracted
    seen.clear()
    monkeypatch.setattr(ingest, "_pypdf_pages", lambda p: spaced)
    pages, engine = ingest._extract_pdf(Path("well-formed.pdf"))
    assert (pages, engine) == (spaced, "pypdf")
    assert seen == {}


def test_bundle_reports_the_engine_that_read_the_main_text():
    """A bundled parse must not relabel its extractor: the stamp is provenance,
    and a supplement merge previously reset it to the module default."""
    sm = parse_text(FAKE_PAPER, manuscript_id="m")
    sm.extractor_version = "target-mcp-ingest/9.9.9 (some-engine)"
    bundled = build_bundle(sm, [("s.pdf", "eTable 1. Codes", 2)], "user_provided")
    assert bundled.extractor_version == "target-mcp-ingest/9.9.9 (some-engine)"


def test_out_of_order_layout_still_fully_assessed():
    # Methods printed AFTER Discussion (accepted-manuscript proof): the sectioner
    # drops the out-of-order Methods heading, but a substantial body still unlocks
    # the full checklist rather than excluding 36 leaves.
    body = ("Discussion\n" + "We interpret the findings in context. " * 300
            + "\nMethods\n" + "Eligibility required age over 40 and a diagnosis. " * 40)
    sm = parse_text("Title line\nAbstract\nWe emulated a target trial.\n" + body,
                    manuscript_id="ooo")
    request = build_judge_request(sm, DECL)
    assert len(request["leaf_ids"]) == len(leaves_for_study_type(load_spec(), DECL)) == 45
    assert request["excluded_leaves"] == []


def test_unresolved_quote_carries_actionable_reason():
    sm = parse_text(FAKE_PAPER, manuscript_id="ur")
    request = build_judge_request(sm, DECL)
    verds = _full_verdicts(request, sm)
    for v in verds:
        if v["id"] == "15":
            v["verdict"] = "reported"
            v["elements"] = _grid("15", "present")
            v["evidence_quotes"] = ["this exact phrase appears nowhere in the manuscript"]
    res = finalize_assessment(sm, verds, request, mode="judge")
    ev = next(i for i in res["items"] if i["id"] == "15")["evidence"][0]
    assert ev["resolved"] is False
    assert ev.get("reason")  # opaque None replaced by an actionable explanation
    assert "15" in res["unresolved_evidence_leaves"]


def test_provenance_stamp_binds_to_inputs():
    from tripod_srma_mcp.render import provenance, render_checklist
    sm = parse_text(FAKE_PAPER, manuscript_id="prov")
    request = build_judge_request(sm, DECL)
    res = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    p = provenance(res)
    assert p["stamp"].startswith("TPD-") and len(p["stamp"]) == 16
    assert p["text_sha256"] == res["text_sha256"]
    # stamp changes if the ingested text changes (different manuscript => different sha)
    sm2 = parse_text(FAKE_PAPER + "\nExtra sentence.", manuscript_id="prov2")
    r2 = build_judge_request(sm2, DECL)
    res2 = finalize_assessment(sm2, _full_verdicts(r2, sm2), r2, mode="judge")
    assert provenance(res2)["stamp"] != p["stamp"]
    # the render carries the stamp in its footer and structured block
    report = render_checklist(res)
    assert report["provenance"]["stamp"] == p["stamp"]
    assert p["stamp"] in report["markdown"]


def test_render_html_is_self_contained_and_stamped():
    from tripod_srma_mcp.render import render_checklist
    from tripod_srma_mcp.render_html import render_html
    sm = parse_text(FAKE_PAPER, manuscript_id="html-1")
    request = build_judge_request(sm, DECL)
    res = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    html = render_html(render_checklist(res))
    assert html.startswith("<!doctype html>")
    assert "<style>" in html  # styles are inlined
    # No FETCHABLE external references (a bare URL in prose text is fine).
    for attr in ('src="http', "src='http", 'href="http', "href='http",
                 "url(http", "@import"):
        assert attr not in html
    assert "TRIPOD-SRMA Checklist" in html
    assert "TRIPOD+AI" not in html and "TRIPOD-LLM" not in html
    assert "Black Swan Causal Labs — Completeness Assessment" in html
    assert "PREVIEW" in html
    assert "Snell KIE" in html and "BMJ 2023;381:e073538" in html
    # every one of the 45 leaf ids is present
    for i in load_spec()["items"]:
        assert f'class="col-id">{i["id"]}<' in html, i["id"]
    # provenance stamp embedded
    assert render_checklist(res)["provenance"]["stamp"] in html
    assert 'name="tripod-srma-mcp:stamp"' in html


def test_characteristics_table_detected_from_delimited_row():
    from tripod_srma_mcp.ingest import _detect_characteristics_table
    # A characteristics table reduced to delimited text keeps its row shape even
    # when the literal word "table" is lost, so the row fallback catches it.
    piped = "Age, years | 72 (65-81)\nMale sex | 240 (34%)"
    tabbed = "Diabetes\t180 (25%)"
    assert _detect_characteristics_table(piped)
    assert _detect_characteristics_table(tabbed)
    # An explicit caption is detected on the caption path alone.
    assert _detect_characteristics_table(
        "Table 1. Baseline characteristics of the study cohort")
    # Prose about participants does not false-positive.
    assert not _detect_characteristics_table(
        "We described the participants and reported their outcomes.")


def test_calibration_and_model_artifact_detection():
    from tripod_srma_mcp.ingest import parse_text
    sm = parse_text(
        "Methods\nWe produced calibration plots and a nomogram.\n"
        "Results\nCode is at https://github.com/example/repo\n",
        manuscript_id="d")
    assert sm.calibration_display_detected
    assert sm.model_artifact_detected
    plain = parse_text("Methods\nWe fitted a model.\nResults\nAUC was 0.7.\n",
                       manuscript_id="e")
    assert not plain.calibration_display_detected
    assert not plain.model_artifact_detected


def test_prompt_hash_stable():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    r1 = build_judge_request(sm, DECL)
    r2 = build_judge_request(sm, DECL)
    assert r1["prompt_hash"] == r2["prompt_hash"]
    assert r1["prompt_hash"].startswith("sha256:")


def test_citation_from_jats_builds_apa():
    from tripod_srma_mcp.retrieve import citation_from_jats
    xml = b"""<article>
      <front>
        <journal-meta><journal-title-group>
          <journal-title>New England Journal of Medicine</journal-title>
        </journal-title-group></journal-meta>
        <article-meta>
          <article-id pub-id-type="doi">10.1056/NEJMoa2115463</article-id>
          <title-group><article-title>Comparative Effectiveness of BNT162b2 and mRNA-1273 Vaccines.</article-title></title-group>
          <contrib-group>
            <contrib contrib-type="author"><name><surname>Dickerman</surname><given-names>Barbra A.</given-names></name></contrib>
            <contrib contrib-type="author"><name><surname>Gerlovin</surname><given-names>Hanna</given-names></name></contrib>
            <contrib contrib-type="author"><name><surname>Madenci</surname><given-names>Arin L.</given-names></name></contrib>
          </contrib-group>
          <pub-date pub-type="ppub"><year>2022</year></pub-date>
          <volume>386</volume><issue>2</issue>
          <fpage>105</fpage><lpage>115</lpage>
        </article-meta>
      </front>
      <body/>
    </article>"""
    cite = citation_from_jats(xml)
    assert cite == ("Dickerman, B. A., Gerlovin, H., & Madenci, A. L. (2022). "
                    "Comparative Effectiveness of BNT162b2 and mRNA-1273 Vaccines. "
                    "New England Journal of Medicine, 386(2), 105–115. "
                    "https://doi.org/10.1056/NEJMoa2115463")
    # best-effort: garbage in, empty string out (never raises)
    assert citation_from_jats(b"<not-jats/>") == ""
    assert citation_from_jats(b"broken <<<") == ""


# --- unheaded introduction (journals that print no "Introduction" heading) ---

_BJA_STYLE = """Abstract
Background: Virtual care is increasingly used for preoperative assessment.
Methods: We conducted a retrospective observational study using a target trial
emulation framework.
Conclusions: The study was inconclusive with respect to major morbidity.
Keywords : causal inference; epidemiology; preoperative assessment
Received: 26 January 2026; Accepted: 30 June 2026
© 2026 The Authors. Published by Elsevier Ltd on behalf of the journal. This is
an open access article under the CC BY license.
doi: 10.1016/j.example.2026.06.012
Editor's key points
• Virtual consultations became common during the pandemic and studies
comparing outcomes were lacking.
• Readers should be cautious in drawing causal inferences from these studies.
Perioperative care has widespread impacts on the millions of patients who
undergo surgery annually, their families, and the health care system. More than
20% of surgical patients experience complications or impaired recovery, and the
perioperative period can be stressful for families because of healthcare visits,
testing, and coordination of postoperative care. Therefore, strategies that
mitigate these burdens are a research priority, and we conducted an
observational comparative effectiveness study using the target trial emulation
framework to address it. Surgery also consumes substantial healthcare resources,
with costs exceeding $US 25 000 per case and complications contributing an
additional $US 20 000 or more per patient episode. Environmentally, surgical care
contributes markedly to carbon emissions, and this impact excludes emissions from
transportation to and from preoperative appointments. Optimising preoperative
assessment was identified through patient and public partnership as a top ten
priority in perioperative research, and the variable uptake of virtual care
created a natural experiment that can be leveraged to evaluate virtual versus
in-person consultations. Our objectives were to estimate clinical noninferiority
and to estimate potential population-level reductions in carbon emissions.
Methods
We emulated a target trial of virtual versus in-person consultation.
Results
Ninety-day morbidity did not differ between groups.
Discussion
The study was inconclusive about noninferiority.
"""


def test_unheaded_introduction_is_split_from_abstract():
    sm = parse_text(_BJA_STYLE, manuscript_id="bja-style")
    names = [s.name for s in sm.sections]
    assert "introduction" in names, "unheaded introduction should be recovered"
    assert names.index("abstract") < names.index("introduction") < names.index("methods")

    intro = next(s for s in sm.sections if s.name == "introduction")
    # The introduction begins at its real first sentence — not mid-licence and
    # not at the key-points box, which stays with the abstract.
    assert sm.full_text[intro.start:].startswith("Perioperative care has widespread")
    assert "Editor's key points" not in sm.full_text[intro.start:intro.end]
    assert "CC BY license" not in sm.full_text[intro.start:intro.end]
    # It carries no heading, because the paper prints none: reporting one would
    # misstate where the content lives.
    assert intro.heading == ""

    # The abstract keeps its own heading and its front matter.
    abstract = next(s for s in sm.sections if s.name == "abstract")
    assert abstract.heading == "Abstract"
    assert "Keywords" in sm.full_text[abstract.start:abstract.end]


def test_explicit_introduction_heading_is_left_alone():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-2")
    intro = next(s for s in sm.sections if s.name == "introduction")
    assert intro.heading != "", "a real heading must be preserved, not blanked"


def test_no_split_without_a_confident_boundary():
    # Abstract terminators present but nothing that reads as a paragraph start:
    # the map is left exactly as it was rather than guessed at.
    text = "Abstract\nA short abstract.\nKeywords : one; two\nMethods\nWe did things.\n"
    sm = parse_text(text, manuscript_id="stub")
    assert "introduction" not in [s.name for s in sm.sections]


# --- headings whose leading capital was stranded by PDF glyph positioning ---

_SPLIT_HEADING_PAPER = """Abstract
We emulated a target trial of vaccination versus no vaccination.
Introduction
Reinfection after vaccination remains poorly characterised in this population,
and no prior study has emulated a target trial to address it.
Methods
We used a nationwide claims database and defined time zero at the index date.
R esults
Among 12 000 patients, reinfection risk was 5.2% versus 7.9%.
Discussion
Bivalent vaccination meaningfully reduced reinfection risk.
"""


def test_heading_with_stranded_capital_is_detected():
    sm = parse_text(_SPLIT_HEADING_PAPER, manuscript_id="split-heading")
    names = [s.name for s in sm.sections]
    assert "results" in names, "'R esults' is an extraction artifact, not a missing section"
    assert "Sections not detected" not in " ".join(sm.warnings)
    # Methods must stop where Results begins rather than swallowing it.
    methods = next(s for s in sm.sections if s.name == "methods")
    assert "reinfection risk was 5.2%" not in sm.full_text[methods.start:methods.end]
    # The recorded heading is the repaired form: the page prints "Results",
    # the stray space is ours.
    results = next(s for s in sm.sections if s.name == "results")
    assert results.heading == "Results"


def test_repair_does_not_invent_headings():
    # A stranded letter that does not resolve to the closed vocabulary must not
    # become a section boundary.
    text = ("Abstract\nShort abstract.\nMethods\nWe did things.\n"
            "R andomisation\nNot a canonical section heading.\n"
            "Results\nNumbers here.\n")
    sm = parse_text(text, manuscript_id="no-invent")
    assert [s.name for s in sm.sections].count("results") == 1
    assert all(s.heading != "Randomisation" for s in sm.sections)


_DROPCAP_PAPER = """Abstract
Background: We studied fibroid surgery and cardiovascular disease.
Conclusions: Myomectomy was not strongly associated with atherosclerotic CVD.
Key Words: uterine fibroids, target trial emulation, cardiovascular disease
U
terine fibroids are common benign gynecologic tumors affecting over 26 million
reproductive-aged individuals in the United States. Atherosclerotic disease is
the leading cause of death among women, and fibroids have been associated with
higher risk even after controlling for conventional risk factors. Proposed
mechanisms include smooth muscle cell proliferation and hormonal alterations
that may accelerate atherosclerosis through systemic inflammation. Whether
surgical removal alters that risk has not been established, and we therefore
emulated a target trial to estimate it in a nationwide claims cohort of
reproductive-aged individuals with newly diagnosed uterine fibroids. Prior
observational analyses have compared surgical and expectant management without
aligning eligibility, treatment assignment, and the start of follow-up, leaving
them open to immortal time bias and to confounding by indication that varies
with age and comorbidity burden. Emulating a target trial makes those choices
explicit and lets the analysis address the question a randomised trial would
have answered, which is what we set out to do here for myomectomy and for
hysterectomy without oophorectomy, estimating five-year risk in each arm.
MATERIALS AND METHODS
We used deidentified claims data and defined time zero at diagnosis.
RESULTS
Myomectomy was not strongly associated with the outcome.
DISCUSSION
These associations warrant further investigation.
"""


def test_dropcap_marks_the_start_of_an_unheaded_introduction():
    # Elsevier sets the first letter of a section large; it extracts alone on
    # its own line ("U" / "terine fibroids are..."). Without recognising that,
    # the cut lands a paragraph or two late and introduction prose is reported
    # as abstract.
    sm = parse_text(_DROPCAP_PAPER, manuscript_id="dropcap")
    intro = next(s for s in sm.sections if s.name == "introduction")
    assert sm.full_text[intro.start:].startswith("U\nterine fibroids are common")
    abstract = next(s for s in sm.sections if s.name == "abstract")
    assert "terine fibroids are common" not in sm.full_text[abstract.start:abstract.end]


def test_lone_capital_is_not_a_dropcap_when_followed_by_a_capital():
    # An initial in an author line ("J\nDiTosto") must not be read as a drop cap.
    text = ("Abstract\nShort abstract text goes here.\nKeywords: one; two\n"
            "J\nDiTosto and colleagues previously reported this.\n"
            "Methods\nWe did things.\n")
    sm = parse_text(text, manuscript_id="not-a-dropcap")
    assert "introduction" not in [s.name for s in sm.sections]


def test_long_abstract_without_introduction_warns():
    # A lay-summary box between abstract and an unheaded introduction is prose,
    # structurally indistinguishable from introduction prose, so the split
    # declines. It must not do so silently.
    body = ("Abstract\n" + "This is abstract prose about the study. " * 60 + "\n"
            + "Lay summary\n" + "Plain language text for patients. " * 60 + "\n"
            + "Methods\nWe emulated a target trial.\nResults\nNumbers.\n"
              "Discussion\nInterpretation.\n")
    sm = parse_text(body, manuscript_id="lay-summary")
    assert "introduction" not in [s.name for s in sm.sections]
    assert any("may have swallowed an unheaded introduction" in w for w in sm.warnings)


def test_normal_abstract_does_not_warn():
    sm = parse_text(FAKE_PAPER, manuscript_id="normal")
    assert not any("swallowed" in w for w in sm.warnings)


def test_section_hint_adds_a_section_without_touching_the_text():
    body = ("Abstract\n" + "This is abstract prose about the study. " * 60 + "\n"
            + "Lay summary\n" + "Plain language text for patients. " * 60 + "\n"
            + "Methods\nWe emulated a target trial.\nResults\nNumbers.\n"
              "Discussion\nInterpretation.\n")
    plain = parse_text(body, manuscript_id="hint-a")
    offset = plain.full_text.index("Plain language text")
    hinted = parse_text(body, manuscript_id="hint-a", section_hints={"introduction": offset})

    assert hinted.text_sha256 == plain.text_sha256, "a hint must not alter the document"
    intro = next(s for s in hinted.sections if s.name == "introduction")
    assert intro.start == offset
    assert intro.heading == "", "the paper prints no heading; the map must not claim one"
    # the host section is truncated, not duplicated
    abstract = next(s for s in hinted.sections if s.name == "abstract")
    assert abstract.end == offset
    assert not any("swallowed an unheaded introduction" in w for w in hinted.warnings)


def test_bad_section_hints_raise_rather_than_pass_silently():
    sm_text = FAKE_PAPER
    with pytest.raises(ValueError, match="Unknown section"):
        parse_text(sm_text, section_hints={"prologue": 10})
    with pytest.raises(ValueError, match="outside the text"):
        parse_text(sm_text, section_hints={"introduction": 10**9})
    with pytest.raises(ValueError, match="already detected"):
        # FAKE_PAPER has a real Introduction heading
        parse_text(sm_text, section_hints={"introduction": 50})


# --- Wiley's numbered-pipe headings ("2 | Methods") ---

_WILEY_PIPE_PAPER = """Abstract
We emulated a target trial of drug A versus drug B in a hospital cohort.
1   |   Introduction
Optimal timing of therapy in this population is poorly defined.
2   |   Methods
We used two tertiary hospital databases and defined time zero at the index date.
2.1   |   Study Design
Eligible patients were adults with a first recorded diagnosis.
2.10   |   Sensitivity and Subgroup Analyses
We varied the grace period from 6 to 18 months.
3   |   Results
Among 4 210 patients, the weighted risk difference was 10.3%.
4   |   Discussion
Timing of therapy was associated with survival.
"""


def test_wiley_numbered_pipe_headings_are_detected():
    sm = parse_text(_WILEY_PIPE_PAPER, manuscript_id="wiley-pipe")
    names = [s.name for s in sm.sections]
    for expected in ("introduction", "methods", "results", "discussion"):
        assert expected in names, f"{expected!r} lost to 'other' by the pipe separator"
    assert "Sections not detected" not in " ".join(sm.warnings)
    # Methods must stop where Results begins rather than swallowing it.
    methods = next(s for s in sm.sections if s.name == "methods")
    body = sm.full_text[methods.start:methods.end]
    assert "weighted risk difference" not in body
    # Subsection numbering must not be mistaken for a top-level boundary: the
    # 2.1/2.10 subheads are not in the vocabulary and stay inside methods.
    assert "Eligible patients were adults" in body
    assert "grace period from 6 to 18 months" in body


def test_plain_numbered_headings_still_match():
    # The pipe branch is additive — the forms that worked before must not regress.
    for prefix in ("", "2 ", "2. ", "2.1 ", "2 | ", "2  |  "):
        sm = parse_text(
            f"Abstract\nWe emulated a target trial.\n{prefix}Methods\n"
            "We defined time zero at the index date.\n",
            manuscript_id="numbered",
        )
        assert "methods" in [s.name for s in sm.sections], f"prefix {prefix!r} broke"


def test_pipe_prefix_does_not_promote_arbitrary_prose():
    # The vocabulary stays closed: a numbered-pipe heading whose text is not a
    # canonical section must not become a boundary.
    sm = parse_text(
        "Abstract\nWe emulated a target trial.\n"
        "2   |   Methods\nWe defined time zero at the index date.\n"
        "2.4   |   Statistical Analysis\nWe fitted a pooled logistic model.\n",
        manuscript_id="closed-vocab",
    )
    headings = [s.heading for s in sm.sections]
    assert "2.4   |   Statistical Analysis" not in headings


def test_structured_abstract_subheadings_do_not_become_sections():
    """A structured abstract prints its own Background/Methods/Results.

    Before this was handled, those subheadings claimed the canonical names, the
    real body headings were discarded as duplicates, and the abstract collapsed
    to a few characters with the whole body misattributed. Observed on a real
    BMC paper (Kuhle 2018), where the abstract came out 19 characters long.
    """
    # Block sizes match a real structured abstract (~1500 chars total), because
    # the compactness of the abstract is exactly what makes this hard: its
    # "Background" sits only a few hundred characters before the real one.
    doc = ("Predicting something\n\nAbstract\n\nBackground\n" + "ab " * 120 +
           "\n\nMethods\n" + "am " * 120 + "\n\nResults\n" + "ar " * 120 +
           "\n\nConclusions\n" + "ac " * 120 +
           "\n\nBackground\n" + "real intro " * 120 +
           "\n\nMethods\n" + "real methods " * 200 +
           "\n\nResults\n" + "real results " * 200 +
           "\n\nDiscussion\n" + "real discussion " * 120)
    sm = parse_text(doc, manuscript_id="structured")
    names = [s.name for s in sm.sections]
    for required in ("abstract", "introduction", "methods", "results", "discussion"):
        assert required in names, (required, names)
    abstract = next(s for s in sm.sections if s.name == "abstract")
    # the abstract holds its own subheadings, not just the word "Abstract"
    assert abstract.end - abstract.start > 400
    assert "real intro" not in sm.full_text[abstract.start:abstract.end]
    # the real body headings win, not the abstract's copies
    methods = next(s for s in sm.sections if s.name == "methods")
    assert "real methods" in sm.full_text[methods.start:methods.end]
    assert any("Structured-abstract subheadings ignored" in w for w in sm.warnings)


def test_last_occurrence_of_a_heading_is_never_dropped():
    """The recurrence condition is the safeguard: a paper whose only Methods
    heading falls early must keep it."""
    doc = ("Title\n\nAbstract\n" + "a " * 60 + "\n\nMethods\n" + "m " * 400 +
           "\n\nResults\n" + "r " * 400 + "\n\nDiscussion\n" + "d " * 200)
    sm = parse_text(doc, manuscript_id="short")
    assert "methods" in [s.name for s in sm.sections]


def test_conclusions_heading_maps_to_discussion():
    """Papers that go Results -> Conclusions with no Discussion heading."""
    doc = ("Title\n\nAbstract\n" + "a " * 60 + "\n\nMethods\n" + "m " * 400 +
           "\n\nResults\n" + "r " * 400 + "\n\nConclusions\n" + "c " * 200)
    sm = parse_text(doc, manuscript_id="concl")
    disc = next(s for s in sm.sections if s.name == "discussion")
    assert sm.full_text[disc.start:disc.end].lstrip().startswith("Conclusions")


def test_results_and_discussion_compound_heading():
    doc = ("Title\n\nAbstract\n" + "a " * 60 + "\n\nMethods\n" + "m " * 400 +
           "\n\nResults and discussion\n" + "rd " * 400)
    sm = parse_text(doc, manuscript_id="rd")
    assert "results" in [s.name for s in sm.sections]


def test_scaffold_prompt_says_how_to_submit_not_applicable():
    # Validation run 2 lost 36 submissions to this: an assessor judging a leaf
    # inapplicable expressed it by marking every element `not_triggered`, which
    # is what the verdict means arithmetically and what the rules forbid, since
    # conditional leaves (18b, 18c, 19) have only core elements. The prompt must state
    # the sanctioned encoding.
    from tripod_srma_mcp.ingest import parse_text
    sm = parse_text(FAKE_PAPER, manuscript_id="na-prompt")
    system = build_judge_request(sm, DECL)["system"]
    assert "not_applicable_condition" in system
    assert "EMPTY" in system or "empty" in system
    assert "not_triggered" in system


# --- the provenance stamp must bind the verdicts, not just the inputs --------
# Validation runs 3 and 4 scored the same nine papers under the same spec and
# reached different verdicts, yet produced IDENTICAL stamps on all nine, because
# the basis covered only spec version, text hash and prompt hash. A stamp that
# cannot tell two different assessments apart cannot do the job the render
# claims for it.

def _assessment_for_stamp_tests():
    sm = parse_text(FAKE_PAPER, manuscript_id="stamp-fixture")
    request = build_judge_request(sm, DECL)
    items = [{"id": lid, "verdict": "not_reported",
              "elements": [{"id": e["id"], "status": "absent"}
                           for e in next(i for i in load_spec()["items"] if i["id"] == lid)
                           ["required_elements"]],
              "confidence": 0.5, "rationale": "nothing found"}
             for lid in request["leaf_ids"]]
    request["model"] = "test-model"
    return finalize_assessment(sm, items, request, "scaffold")


def test_stamp_changes_when_a_verdict_changes():
    from tripod_srma_mcp.render import provenance
    a = _assessment_for_stamp_tests()
    before = provenance(a)["stamp"]

    b = json.loads(json.dumps(a))          # deep copy
    target = next(i for i in b["items"] if i["elements"])
    target["verdict"] = "partial"
    target["elements"][0]["status"] = "present"
    after = provenance(b)["stamp"]

    assert before != after, (
        "flipping a verdict and an element status left the stamp unchanged; "
        "the stamp does not bind the assessment content"
    )


def test_stamp_changes_when_the_model_changes():
    from tripod_srma_mcp.render import provenance
    a = _assessment_for_stamp_tests()
    b = json.loads(json.dumps(a))
    b["model"] = "some-other-model"
    assert provenance(a)["stamp"] != provenance(b)["stamp"]


def test_stamp_is_stable_for_identical_content():
    # Deterministic: the same verdicts scored at a different moment must stamp
    # the same, or the stamp stops being verifiable by a third party.
    from tripod_srma_mcp.render import provenance
    a = _assessment_for_stamp_tests()
    b = json.loads(json.dumps(a))
    b["assessed_at"] = "2099-01-01T00:00:00+00:00"
    assert provenance(a)["stamp"] == provenance(b)["stamp"]


def test_stamp_changes_when_an_evidence_quote_changes():
    from tripod_srma_mcp.render import provenance
    a = _assessment_for_stamp_tests()
    b = json.loads(json.dumps(a))
    b["items"][0]["evidence"] = [{"quote": "fabricated support", "span": [0, 5],
                                  "section": "methods", "resolved": True}]
    assert provenance(a)["stamp"] != provenance(b)["stamp"]


def test_provenance_exposes_the_content_digest():
    from tripod_srma_mcp.render import provenance, content_digest
    a = _assessment_for_stamp_tests()
    prov = provenance(a)
    assert prov["content_sha256"] == content_digest(a) and len(prov["content_sha256"]) == 64


def test_jats_to_text_keeps_tables_and_back_matter():
    # Regression (2026-11-30 test run, Liang & Luo 2025, PMC11802579): the
    # JATS flattener read only <body> sections, so tables and every back-matter
    # statement (funding, COI, ethics, data availability) were dropped and
    # leaves 17 and 18a-18e read not_reported on a paper that reports them.
    from tripod_srma_mcp.retrieve import jats_to_text
    xml = b"""<article><front><article-meta>
      <title-group><article-title>A model</article-title></title-group>
      <abstract><p>Short abstract.</p></abstract>
      <funding-group><funding-statement>Funded by grant X-1.</funding-statement></funding-group>
    </article-meta></front>
    <body><sec><title>Methods</title><p>We fitted a model.</p>
      <table-wrap><label>Table 1</label><caption><p>Events by cohort.</p></caption>
        <table><tr><th>Cohort</th><th>Events</th></tr><tr><td>Train</td><td>412</td></tr></table>
      </table-wrap></sec>
      <sec><title>Results</title><p>It worked.</p></sec></body>
    <back><ack><p>We thank the nurses.</p></ack>
      <sec sec-type="ethics-statement"><title>Ethics statement</title><p>Approved by board Y (ref 7).</p></sec>
      <sec sec-type="COI-statement"><title>Conflict of interest</title><p>None declared.</p></sec>
      <fn-group><fn fn-type="abbr"><p>SCLC, small cell lung cancer.</p></fn></fn-group>
      <sec sec-type="additional-information"><title>Additional Information</title>
        <fn-group><title>Data Availability</title><fn><p>Code is on Zenodo.</p></fn></fn-group></sec>
      <ref-list><ref><mixed-citation>Smith 2020.</mixed-citation></ref></ref-list>
    </back></article>"""
    t = jats_to_text(xml)
    assert "Table 1 Events by cohort." in t and "Train | 412" in t
    for s in ("Code is on Zenodo.", "Funded by grant X-1.", "We thank the nurses.", "Approved by board Y (ref 7).", "None declared."):
        assert s in t
    assert "Smith 2020" not in t and "small cell lung cancer" not in t
    assert t.index("Declarations") > t.index("It worked.")


def test_jats_to_text_drops_tex_math_duplicates():
    # Regression (PMC11784758): <alternatives> held MathML plus a full LaTeX
    # document per formula; the LaTeX copy was ~45% of the flattened text.
    from tripod_srma_mcp.retrieve import jats_to_text
    xml = b"""<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><front><article-meta>
      <title-group><article-title>T</article-title></title-group></article-meta></front>
      <body><sec><title>Methods</title><p>Split <inline-formula><alternatives>
        <tex-math>\\documentclass{minimal}\\begin{document}$70\\%$\\end{document}</tex-math>
        <mml:math><mml:mn>70</mml:mn><mml:mo>%</mml:mo></mml:math></alternatives></inline-formula> for training.</p></sec></body></article>"""
    t = jats_to_text(xml)
    assert "documentclass" not in t
    assert "70" in t and "for training." in t


def test_retrieve_falls_back_to_ncbi_when_europepmc_is_down(monkeypatch):
    # Regression (2026-11-30): Europe PMC returned 502s / read timeouts for a
    # whole session, so every parse_pmcid call failed. NCBI PMC serves the
    # same JATS; the bundle must come from there, labelled, with supplements
    # honestly reported as not_retrieved rather than silently absent.
    import httpx
    from tripod_srma_mcp import retrieve
    xml = (b"<article><front><article-meta><title-group><article-title>T</article-title>"
           b"</title-group><abstract><p>A.</p></abstract></article-meta></front><body>"
           b"<sec><title>Methods</title><p>" + b"We fitted a model. " * 200 + b"</p></sec>"
           b"<sec><title>Results</title><p>It worked.</p></sec></body></article>")

    def handler(request):
        if "europepmc" in str(request.url):
            raise httpx.ReadTimeout("down", request=request)
        assert request.url.params["db"] == "pmc" and request.url.params["id"] == "123"
        return httpx.Response(200, content=xml)

    real = httpx.Client
    monkeypatch.setattr(retrieve.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handler)))
    sm = retrieve.retrieve_bundle("PMC123")
    assert sm.source == "ncbi-pmc:PMC123"
    assert sm.supplement_status == "not_retrieved"
    assert any("NCBI PMC" in w for w in sm.warnings)


def test_jats_to_text_reads_tables_in_floats_group():
    # Regression (PMC12104976, a NIHMS author manuscript): NIHMS author manuscripts
    # put every table in <floats-group> after <body>; the checklist itself was
    # Table 2 and came out missing.
    from tripod_srma_mcp.retrieve import jats_to_text
    xml = b"""<article><front><article-meta><title-group><article-title>T</article-title>
      </title-group></article-meta></front><body><sec><title>Methods</title><p>See Table 2.</p></sec></body>
      <floats-group><table-wrap><label>Table 2:</label><caption><p>Checklist</p></caption>
        <table><tr><th>Item</th><th>Description</th></tr><tr><td>1</td><td>Identify the study.</td></tr></table>
      </table-wrap></floats-group></article>"""
    t = jats_to_text(xml)
    assert "Table 2: Checklist" in t and "1 | Identify the study." in t


def test_jats_to_text_prefers_the_structured_abstract_over_key_points():
    # Regression (PMC12541540, JAMA Netw Open): the key-points box came first and
    # was the only "abstract" ingested; the real structured abstract was dropped.
    from tripod_srma_mcp.retrieve import jats_to_text
    xml = b"""<article><front><article-meta><title-group><article-title>T</article-title></title-group>
      <abstract abstract-type="key-points"><p>Question: can it?</p></abstract>
      <abstract abstract-type="teaser"><p>Editorial teaser.</p></abstract>
      <abstract><sec><title>Importance</title><p>Real abstract text.</p></sec></abstract>
      </article-meta></front><body><sec><title>Methods</title><p>M.</p></sec></body></article>"""
    t = jats_to_text(xml)
    assert "Real abstract text." in t and "Question: can it?" in t
    assert "Editorial teaser." not in t
    assert t.index("Real abstract text.") < t.index("Question: can it?") < t.index("Methods")


def test_research_letter_without_headings_is_scored_in_full():
    # Regression (PMC11935728, JAHA research letter): ~5.5k chars, no section
    # headings and no abstract by design, wrongly gated as abstract-only.
    from tripod_srma_mcp.ingest import parse_text
    from tripod_srma_mcp.assess import select_leaves
    from tripod_srma_mcp.spec import load_spec
    letter = "A study of something important.\n\n" + ("We did a careful thing and report it here. " * 120)
    sm = parse_text(letter, manuscript_id="letter")
    assert 3000 < len(sm.full_text) < 6000
    spec = load_spec()
    scored, excluded = select_leaves(sm, spec, DECLARATION)
    assert not [e for e in excluded if e["cause"] == "abstract_only"]
    assert len(scored) == 45


def test_jats_to_text_keeps_jama_article_information_paragraphs():
    # Regression (PMC12541540, JAMA Netw Open): funding, role of the funder,
    # conflicts and data sharing live as <p>s in <author-notes> and were dropped.
    from tripod_srma_mcp.retrieve import jats_to_text
    xml = b"""<article><front><article-meta><title-group><article-title>T</article-title></title-group>
      <author-notes><title>Article Information</title><corresp>Corresponding Author: x@y.org</corresp>
        <p content-type="COI-statement">Conflict of Interest Disclosures: None reported.</p>
        <p content-type="funding-statement">Funding/Support: Grant 42.</p>
        <p>Role of the Funder/Sponsor: The funder had no role.</p></author-notes>
      </article-meta></front><body><sec><title>Methods</title><p>M.</p></sec></body></article>"""
    t = jats_to_text(xml)
    for s in ("None reported.", "Grant 42.", "The funder had no role."):
        assert s in t and t.index(s) > t.index("Declarations")
    assert "x@y.org" not in t


def test_jats_to_text_author_notes_in_fn_form_drops_correspondence():
    # Europe PMC's copy of PMC12541540 wraps Article Information in <fn>s,
    # including a correspondence block that must never reach the scored text.
    from tripod_srma_mcp.retrieve import jats_to_text
    xml = """<article><front><article-meta><title-group><article-title>T</article-title></title-group>
      <author-notes><fn id="p1"><p>Accepted: 2025.</p><p>Published: 2025.</p></fn>
        <fn id="x1cor1"><label>✉</label><p>Corresponding Authors: Dr X (x@y.org).</p></fn>
        <fn id="p4"><p>Funding/Support: Grant 42.</p><p>Role of the Funder: none.</p></fn></author-notes>
      </article-meta></front><body><sec><title>Methods</title><p>M.</p></sec></body></article>""".encode()
    t = jats_to_text(xml)
    assert "Grant 42." in t and "Role of the Funder: none." in t
    assert "x@y.org" not in t and "Accepted: 2025.\nPublished: 2025." in t


def test_journal_panel_is_moved_out_of_the_abstract():
    # Regression (EClinicalMedicine PMC12593713): the "Research in context"
    # panel sits in the first body <p>; it was flattened into the text right
    # after the abstract, and the sectioner filed it under the abstract.
    from tripod_srma_mcp.retrieve import jats_to_text
    from tripod_srma_mcp.ingest import parse_text
    xml = b"""<article><front><article-meta><title-group><article-title>T</article-title></title-group>
      <abstract><p>Real abstract.</p></abstract></article-meta></front><body><p>
      <boxed-text><caption><title>Research in context</title></caption>
        <sec><title>Evidence before this study</title><p>Panel evidence text.</p></sec></boxed-text></p>
      <sec><title>Introduction</title><p>Intro text.</p></sec><sec><title>Methods</title><p>M.</p></sec>
      <sec><title>Results</title><p>R.</p></sec></body></article>"""
    t = jats_to_text(xml)
    assert "Panel evidence text." in t and t.index("Panel evidence text.") > t.index("Declarations")
    sm = parse_text(t, manuscript_id="panel")
    ab = next(s for s in sm.sections if s.name == "abstract")
    assert "Panel evidence text." not in t[ab.start:ab.end]
    assert "Real abstract." in t[ab.start:ab.end]
