"""Server-level integration tests: the MCP tool surface, structured I/O, and
the interactive review round-trip through call_tool()."""

import asyncio

import pytest

from fastmcp import Client

from tripod_srma_mcp.server import mcp
from tripod_srma_mcp.spec import load_spec

FAKE = """Prognostic models for mortality after hip fracture: a systematic review and meta-analysis
Abstract
We reviewed prognostic models for mortality after hip fracture. The pooled c-statistic was 0.70.
Methods
We searched MEDLINE and Embase from inception to 31 March 2022.
Risk of bias was assessed with PROBAST by two independent reviewers.
Results
Of 4210 records screened, 37 studies were included (PRISMA flow diagram).
The pooled c-statistic of the Nottingham Hip Fracture Score was 0.70 (95% CI 0.67 to 0.73).
Discussion
Existing models discriminate modestly.
"""

from tripod_srma_mcp.spec import (load_spec as _load_spec,
                                 leaves_for_study_type as _lfst, DECLARATION)
# TRIPOD-SRMA takes no declaration: every review is scored on every leaf.
N_LEAVES = len(_lfst(_load_spec()))
assert N_LEAVES == 45
N_ROWS = len(_load_spec()["items"])  # the render always carries the full checklist
QLEAF = "6"  # information sources and date last searched — quotable from FAKE above
QUOTE = "We searched MEDLINE and Embase from inception to 31 March 2022"


def _grid(lid, status, spec=None):
    """Element grid for one leaf, every element set to `status`. Core elements
    cannot be not_triggered, so they fall back to absent."""
    spec = spec or load_spec()
    leaf = next(i for i in spec["items"] if i["id"] == lid)
    return [{"id": e["id"],
             "status": ("absent" if status == "not_triggered" and e["kind"] == "core"
                        else status)}
            for e in leaf["required_elements"]]

EXPECTED_TOOLS = {
    "get_checklist", "parse_manuscript", "parse_pmcid", "assess_manuscript",
    "submit_scaffold_verdicts", "render_checklist", "render_checklist_docx",
    "render_checklist_html", "aggregate_corpus", "build_coding_sheet",
    "validate_against_gold",
}


def _call(name, args):
    # Through a real in-memory MCP client (FastMCP 4), so the test sees what a
    # connected client sees: structured content, and tool errors raised as
    # ToolError. The server keeps its parse/assessment cache across clients.
    async def go():
        async with Client(mcp) as c:
            return (await c.call_tool(name, args)).structured_content
    return asyncio.run(go())


def _list_tools():
    async def go():
        async with Client(mcp) as c:
            return await c.list_tools()
    return asyncio.run(go())


def test_tool_surface_and_output_schemas():
    tools = _list_tools()
    assert {t.name for t in tools} == EXPECTED_TOOLS
    # every tool declares a structured output schema
    for t in tools:
        assert getattr(t, "output_schema", None) is not None, t.name
    # submit_scaffold_verdicts takes a structured array, not a JSON string
    sub = next(t for t in tools if t.name == "submit_scaffold_verdicts")
    assert sub.input_schema["properties"]["items"]["type"] == "array"


def test_review_round_trip_structured_io():
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "rt-1"})
    sha = parsed["text_sha256"]
    assert parsed["n_pages"] is None  # text input -> nullable field tolerated
    assert {"methods", "results"} <= {s["name"] for s in parsed["sections"]}

    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    assert scaf["mode"] == "scaffold" and len(scaf["leaf_ids"]) == N_LEAVES

    items = [
        {"id": lid,
         "verdict": "reported" if lid == QLEAF else "not_reported",
         "elements": _grid(lid, "present" if lid == QLEAF else "absent"),
         "confidence": 0.8, "rationale": "x",
         **({"evidence_quotes": [QUOTE]}
            if lid == QLEAF else {})}
        for lid in scaf["leaf_ids"]
    ]
    res = _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items, "model": "test"})
    assert res["mode"] == "scaffold" and len(res["items"]) == N_LEAVES
    r_q = next(i for i in res["items"] if i["id"] == QLEAF)
    assert r_q["evidence"][0]["resolved"] and r_q["evidence"][0]["source_document"] == "main"

    agg = _call("aggregate_corpus", {"use_session": True})
    assert agg["n_papers"] >= 1


def test_render_checklist_round_trip():
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "rt-3",
                                        "supplement_status": "none_exists"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [
        {"id": lid,
         "verdict": "reported" if lid == QLEAF else "not_reported",
         "elements": _grid(lid, "present" if lid == QLEAF else "absent"),
         "confidence": 0.8, "rationale": "x",
         **({"evidence_quotes": [QUOTE]}
            if lid == QLEAF else {})}
        for lid in scaf["leaf_ids"]
    ]
    _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items, "model": "test"})

    # render by manuscript_id from the session
    report = _call("render_checklist", {"manuscript_id": "rt-3"})
    assert len(report["rows"]) == N_ROWS
    assert report["view"] == "enriched"
    assert "floor" not in report
    assert "TRIPOD-SRMA Checklist" in report["markdown"]
    row_q = next(r for r in report["rows"] if r["id"] == QLEAF)
    assert row_q["location"] == "Methods"


def test_render_checklist_docx_round_trip(tmp_path):
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "rt-4",
                                        "supplement_status": "none_exists"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [
        {"id": lid,
         "verdict": "reported" if lid == QLEAF else "not_reported",
         "elements": _grid(lid, "present" if lid == QLEAF else "absent"),
         "confidence": 0.8, "rationale": "x",
         **({"evidence_quotes": [QUOTE]}
            if lid == QLEAF else {})}
        for lid in scaf["leaf_ids"]
    ]
    _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items, "model": "test"})

    out = str(tmp_path / "rt4.docx")
    res = _call("render_checklist_docx", {"manuscript_id": "rt-4", "path": out})
    assert res["path"] == out and res["view"] == "enriched" and res["n_rows"] == N_ROWS
    assert res["bytes"] > 0

    # the file is a valid docx whose one table carries every leaf id
    from docx import Document
    doc = Document(out)
    seen = {c.text.strip()
            for t in doc.tables for row in t.rows for c in [row.cells[0]]}
    assert {i["id"] for i in _load_spec()["items"]} <= seen


def test_render_docx_logo_is_a_documented_no_op(tmp_path):
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "rt-5",
                                        "supplement_status": "none_exists"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in scaf["leaf_ids"]]
    _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items, "model": "t"})

    # No redistributable TRIPOD-SRMA banner ships with this server, so `logo=True`
    # is accepted and honestly reported back as not applied, on either view, and
    # no image is embedded.
    import zipfile
    for view in ("enriched", "official"):
        res = _call("render_checklist_docx",
                    {"manuscript_id": "rt-5", "view": view, "logo": True,
                     "path": str(tmp_path / f"{view}.docx")})
        assert res["logo_applied"] is False
        with zipfile.ZipFile(res["path"]) as z:
            assert not any(n.startswith("word/media/") for n in z.namelist())


def test_render_docx_default_path_is_writable():
    import os
    import tempfile
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "wr"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in scaf["leaf_ids"]]
    _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items})
    # no path given -> must default into a writable temp dir, not the filesystem root
    res = _call("render_checklist_docx", {"manuscript_id": "wr"})
    assert res["path"].startswith(tempfile.gettempdir())
    assert os.path.exists(res["path"])


def test_submit_reparses_on_cache_miss():
    from tripod_srma_mcp.server import _parsed
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "cm"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in scaf["leaf_ids"]]
    _parsed.clear()  # simulate a server restart wiping the in-process parse cache
    with pytest.raises(Exception):
        _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items})
    # re-supplying the document re-parses transparently so staged verdicts survive
    res = _call("submit_scaffold_verdicts",
                {"text_sha256": sha, "items": items, "document": FAKE})
    assert len(res["items"]) == N_LEAVES


def test_submit_returns_stamped_deliverable_inline():
    # The structural safeguard: the finished, stamped render falls out of submit,
    # so there is no separate render step to skip or hand-build around.
    import base64
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "deliv",
                                        "supplement_status": "none_exists"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in scaf["leaf_ids"]]
    res = _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items, "model": "t"})
    rep = res["report"]
    assert rep["provenance"]["stamp"].startswith("TPD-")
    # Default bundle is HTML ONLY: extra formats transit the caller's context
    # window (the triple-format bundle caused a real client timeout).
    assert rep["html"].startswith("<!doctype html>")
    assert rep["provenance"]["stamp"] in rep["html"]
    assert "markdown" not in rep and "docx_base64" not in rep
    # Opting in via report_formats still yields the full stamped bundle.
    res = _call("submit_scaffold_verdicts",
                {"text_sha256": sha, "items": items, "model": "t",
                 "report_formats": ["html", "markdown", "docx"]})
    rep = res["report"]
    assert "TRIPOD-SRMA Checklist" in rep["markdown"] and rep["provenance"]["stamp"] in rep["markdown"]
    assert rep["html"].startswith("<!doctype html>")
    # docx bytes are in hand, valid, and carry the stamp in core properties
    raw = base64.b64decode(rep["docx_base64"])
    assert raw[:2] == b"PK"
    from docx import Document
    import io
    doc = Document(io.BytesIO(raw))
    assert doc.core_properties.keywords == rep["provenance"]["stamp"]


def test_render_checklist_html_tool():
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "htool",
                                        "supplement_status": "none_exists"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in scaf["leaf_ids"]]
    _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items, "render": False})
    out = _call("render_checklist_html", {"manuscript_id": "htool"})
    assert out["html"].startswith("<!doctype html>") and out["filename"].endswith(".html")
    import base64
    assert base64.b64decode(out["content_base64"]).startswith(b"<!doctype html>")
    assert out["provenance"]["stamp"].startswith("TPD-")


def test_render_docx_returns_retrievable_bytes():
    import base64
    import io
    from docx import Document
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "b64"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in scaf["leaf_ids"]]
    _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items})
    res = _call("render_checklist_docx", {"manuscript_id": "b64"})
    # the deliverable is retrievable without touching the server filesystem
    assert res["content_base64"] and res["filename"].endswith(".docx")
    raw = base64.b64decode(res["content_base64"])
    assert raw[:2] == b"PK"  # zip/docx magic
    doc = Document(io.BytesIO(raw))  # reopens as a valid Word document
    assert any("TRIPOD-SRMA Checklist" in p.text for p in doc.paragraphs)


def test_submit_usage_field_is_nullable_in_schema():
    # regression for the "None is not of type 'object'" crash: scaffold results
    # omit `usage`, whose total=False default is null; the schema must accept null
    import asyncio
    tools = _list_tools()
    sub = next(t for t in tools if t.name == "submit_scaffold_verdicts")
    usage = sub.output_schema["properties"]["usage"]
    types = {b.get("type") for b in usage.get("anyOf", [usage])}
    assert "null" in types and "object" in types


def test_render_checklist_accepts_structured_assessment():
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "rt-2",
                                        "supplement_status": "none_exists"})
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in scaf["leaf_ids"]]
    assessment = _call("submit_scaffold_verdicts", {"text_sha256": sha, "items": items})
    # pass the assessment object straight in (structured input, not a JSON string)
    report = _call("render_checklist", {"assessment": assessment})
    assert len(report["rows"]) == N_ROWS
    assert report["completeness"]["not_reported"] == N_LEAVES


def test_citation_flows_from_parse_to_every_render():
    import base64
    apa = ("Doe, J., & Roe, R. (2024). Prognostic models for hip fracture "
           "mortality: a systematic review. Journal of Testing, 12(3), 1-10. "
           "https://doi.org/10.1000/test")
    parsed = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "cite-1",
                                        "supplement_status": "none_exists",
                                        "citation": apa})
    assert parsed["citation"] == apa
    sha = parsed["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    items = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
             for lid in scaf["leaf_ids"]]
    res = _call("submit_scaffold_verdicts",
                {"text_sha256": sha, "items": items,
                 "report_formats": ["html", "markdown", "docx"]})
    assert res["citation"] == apa
    rep = res["report"]
    import html as _html
    assert _html.escape(apa) in rep["html"] and "Manuscript assessed:" in rep["html"]
    assert f"**Manuscript assessed:** {apa}" in rep["markdown"]
    from docx import Document
    import io
    doc = Document(io.BytesIO(base64.b64decode(rep["docx_base64"])))
    assert any(apa in p.text for p in doc.paragraphs)
    # without a citation, renders fall back to the short manuscript_id
    parsed2 = _call("parse_manuscript", {"document": FAKE + " x", "manuscript_id":
                                         "cite-2", "supplement_status": "none_exists"})
    scaf2 = _call("assess_manuscript", {"document": parsed2["text_sha256"],
                                        "mode": "scaffold"})
    items2 = [{"id": lid, "verdict": "not_reported", "elements": _grid(lid, "absent"),
              "confidence": 0.7, "rationale": "x"}
              for lid in scaf2["leaf_ids"]]
    res2 = _call("submit_scaffold_verdicts",
                 {"text_sha256": parsed2["text_sha256"], "items": items2})
    assert "Manuscript assessed:</span> cite-2" in res2["report"]["html"]


def test_fastmcp_dependency_is_pinned_to_the_api_the_server_uses():
    """The server imports standalone FastMCP 4 and its skills provider.

    History: 0.1.2 of the sibling target-mcp broke on fresh installs when mcp
    2.0 removed `mcp.server.fastmcp`; this server pinned mcp<2 until 0.3.0 moved
    to FastMCP 4 (which brings mcp 2.x) for Skills over MCP. The suite runs
    against the dev venv, not what a user resolves, so assert the constraint
    and the import it protects. If you move off FastMCP 4, update both - do
    not simply delete this test.
    """
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent
    text = (root / "pyproject.toml").read_text()
    m = re.search(r'"(fastmcp[^"]*)"', text)
    assert m, "the fastmcp dependency vanished from pyproject.toml"
    assert ">=4.2" in m.group(1) and "<5" in m.group(1), m.group(1)
    assert '"mcp[cli]' not in text, "a direct mcp pin would fight fastmcp's own"
    src = (root / "tripod_srma_mcp" / "server.py").read_text()
    assert "from fastmcp import FastMCP" in src
    assert "from mcp.server.fastmcp" not in src
    assert "from fastmcp.skills.provider import SkillsDirectoryProvider" in src


def _skills_session(fn, *, extension=False):
    from fastmcp.skills import SkillsClientExtension
    kw = {"extensions": [SkillsClientExtension()]} if extension else {}

    async def go():
        async with Client(mcp, **kw) as c:
            return await fn(c)
    return asyncio.run(go())


def test_fanout_skill_is_served_over_the_skills_extension():
    """Skills over MCP (SEP-2640): the fan-out skill ships in the package and a
    client that speaks the extension discovers it with skills/list, then reads
    SKILL.md through resources/read - no repo checkout needed."""
    async def fn(c):
        listed = await c.list_skills()
        got = await c.read_resource("skill://tripod-srma-checklist-fanout/SKILL.md")
        return listed, got
    listed, got = _skills_session(fn, extension=True)
    entries = list(getattr(listed, "skills", listed))
    assert [e.frontmatter.name for e in entries] == ["tripod-srma-checklist-fanout"]
    assert entries[0].uri == "skill://tripod-srma-checklist-fanout/SKILL.md"
    body = got[0].text
    assert body.startswith("---\nname: tripod-srma-checklist-fanout")
    assert "submit_scaffold_verdicts" in body


def test_skill_is_visible_as_a_plain_resource_to_clients_without_the_extension():
    uris = _skills_session(lambda c: c.list_resources())
    assert "skill://tripod-srma-checklist-fanout/SKILL.md" in {str(r.uri) for r in uris}


def test_packaged_skill_matches_the_repo_skill():
    # .claude/skills/<name> is a symlink to the packaged copy, so there is one
    # source of truth; guard against someone replacing it with a stale copy.
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    repo = root / ".claude" / "skills" / "tripod-srma-checklist-fanout"
    pkg = root / "tripod_srma_mcp" / "skills" / "tripod-srma-checklist-fanout"
    assert repo.is_symlink() and repo.resolve() == pkg.resolve()


# --- no declaration at the tool surface ---------------------------------------

def test_server_name_and_no_declaration_parameters():
    assert mcp.name == "tripod-srma-checklist"
    tools = {t.name: t for t in _list_tools()}
    for name in ("assess_manuscript", "submit_scaffold_verdicts"):
        props = tools[name].input_schema["properties"]
        for p in ("study_type", "research_designs", "llm_tasks", "designs", "tasks"):
            assert p not in props, (name, p)
    assert set(tools["assess_manuscript"].input_schema.get("required", [])) == {"document"}
    assert set(tools["submit_scaffold_verdicts"].input_schema.get("required", [])) == {
        "text_sha256", "items"}


def test_scaffold_scores_every_leaf_under_the_constant_declaration():
    sha = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "decl"})["text_sha256"]
    scaf = _call("assess_manuscript", {"document": sha, "mode": "scaffold"})
    assert scaf["study_type"] == DECLARATION
    assert scaf["leaf_ids"] == [i["id"] for i in _load_spec()["items"]]
    assert scaf["excluded_leaves"] == []
    assert "TRIPOD-SRMA" in scaf["system"] and "14. META-ANALYSIS" in scaf["system"]


def test_tripod_llm_declaration_arguments_are_rejected():
    sha = _call("parse_manuscript", {"document": FAKE, "manuscript_id": "decl-bad"})["text_sha256"]
    for bad in ({"research_designs": ["E"], "llm_tasks": ["QA"]},
                {"study_type": "evaluation"}):
        with pytest.raises(Exception, match="Unexpected keyword argument"):
            _call("assess_manuscript", {"document": sha, "mode": "scaffold", **bad})
