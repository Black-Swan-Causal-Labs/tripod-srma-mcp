"""Retrieval layer: fetch main text (JATS) and supplements for a PMC article.

v1 covers the open-access PMC tier via Europe PMC:
  - main text as JATS XML  -> clean sectioned plain text
  - supplements via the supplementaryFiles endpoint (returned as a ZIP)
If Europe PMC is down or slow, the main text falls back to NCBI's PMC copy
(E-utilities efetch, same JATS), and a failed supplement fetch degrades to
supplement_status="not_retrieved" with a warning instead of failing the parse.

Honest about coverage: if no PMC-hosted supplement is found we report
supplement_status="not_retrieved" (a supplement may still exist on the
publisher site), never "none_exists". Only a human assertion yields none_exists.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import httpx

from .ingest import (
    SectionMap,
    build_bundle,
    extract_file,
    parse_text,
)

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
NCBI_EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
_TIMEOUT = 60.0
_EPMC_MAIN_TIMEOUT = 20.0
_SUPPL_DEADLINE = 30.0  # wall-clock cap: a trickling download never trips per-read timeouts  # fail over to NCBI fast; MCP clients time out near 60 s
_SUPPL_EXT_ORDER = {".pdf": 0, ".docx": 1, ".doc": 2, ".xlsx": 3, ".txt": 4}


def normalize_pmcid(pmcid: str) -> str:
    s = str(pmcid).strip().upper()
    if s.startswith("PMC"):
        return s
    if s.isdigit():
        return f"PMC{s}"
    raise ValueError(f"Not a PMCID: {pmcid!r}")


def jats_to_text(xml_bytes: bytes) -> str:
    """Render JATS XML to sectioned plain text (title, abstract, body sections)."""
    root = ET.fromstring(xml_bytes)

    def text(el: ET.Element) -> list[str]:
        # Formulas often carry the same content twice inside <alternatives>:
        # MathML and a <tex-math> holding a full LaTeX document (preamble and
        # all). Keep the MathML reading and skip the LaTeX copy - on PeerJ it
        # was ~45% of the flattened text (2026-11-30 test run, PMC11784758).
        out: list[str] = []
        if el.text and el.tag != "tex-math":
            out.append(el.text)
        for child in el:
            # boxed-text (Lancet "Research in context", BMJ "What this study
            # adds") is emitted as its own titled block by block(), never
            # flattened into the paragraph that happens to contain it.
            if child.tag not in ("tex-math", "boxed-text"):
                out += text(child)
            if child.tail:
                out.append(child.tail)
        return out

    def strip(el: ET.Element) -> str:
        return re.sub(r"\s+", " ", "".join(text(el))).strip()

    out: list[str] = []
    title = root.find(".//article-meta//article-title")
    if title is not None:
        out += [strip(title), ""]
    # Some publishers (JAMA network) carry several <abstract>s: a key-points box,
    # a teaser, and the real structured abstract with no abstract-type. Taking
    # the first one dropped the real abstract (PMC12541540). Prefer the untyped
    # abstract, keep key points after it (authors' own summary of findings), and
    # skip teasers (an editorial one-liner, not part of the paper).
    abstracts = root.findall(".//article-meta//abstract")
    main_abs = [a for a in abstracts if not a.get("abstract-type")]
    extra = [a for a in abstracts if a.get("abstract-type") in ("key-points", "summary")]
    chosen = main_abs + extra if main_abs else [a for a in abstracts
                                                if a.get("abstract-type") != "teaser"][:1]
    if chosen:
        out += ["Abstract"] + [strip(a) for a in chosen] + [""]

    def table(tw: ET.Element) -> None:
        # Tables carry what TRIPOD+AI items 20-23 ask for (characteristics,
        # event counts, performance with CIs); dropping them made those leaves
        # read not_reported. Rows are flattened one per line, cells " | ".
        head = " ".join(strip(e) for e in (tw.find("label"), tw.find("caption")) if e is not None)
        if head:
            out.append(head)
        for tr in tw.iter("tr"):
            cells = [strip(c) for c in tr if c.tag in ("td", "th")]
            if any(cells):
                out.append(" | ".join(cells))
        for fn in tw.iter("table-wrap-foot"):
            out.append(strip(fn))

    def block(child: ET.Element) -> None:
        if child.tag == "sec":
            walk(child)
        elif child.tag in ("p", "list"):
            if strip(child):
                out.append(strip(child))
            for tw in child.iter("table-wrap"):  # tables nested inside a <p>
                table(tw)
            panels.extend(child.iter("boxed-text"))  # panels nested inside a <p>
        elif child.tag == "boxed-text":
            panels.append(child)
        elif child.tag == "table-wrap":
            table(child)
        elif child.tag == "fn-group":
            # PeerJ nests COI / data-availability footnotes inside a back <sec>.
            t = child.find("title")
            if t is not None:
                out.append(strip(t))
            for fn in child.iter("fn"):
                if fn.get("fn-type") not in ("abbr", "edited-by", "reviewed-by") and strip(fn):
                    out.append(strip(fn))
        elif child.tag == "fig":
            cap = " ".join(strip(e) for e in (child.find("label"), child.find("caption")) if e is not None)
            if cap:
                out.append(cap)

    # Journal panels (Lancet "Research in context", BMJ "What this study adds")
    # sit between the abstract and the introduction. They are neither, and the
    # sectioner (strictly ordered canonical sections) would file them under the
    # abstract - which credited abstract leaves with panel text (EClinicalMedicine
    # PMC12593713). They are collected here and emitted with the back matter.
    panels: list[ET.Element] = []

    def walk(sec: ET.Element) -> None:
        t = sec.find("title")
        if t is not None:
            out.append(strip(t))
        for child in sec:
            block(child)
        out.append("")

    body = root.find(".//body")
    if body is not None:
        for child in body:
            block(child)

    # Author manuscripts (NIHMS) and some publishers park every table and
    # figure in a <floats-group> after <body>; they belong to the body text.
    # Found on the TRIPOD-LLM paper (PMC12104976), whose checklist IS Table 2.
    floats = root.find(".//floats-group")
    if floats is not None:
        for child in floats:
            block(child)
        out.append("")

    # Back matter: funding, conflicts of interest, ethics and data-availability
    # statements (TRIPOD+AI 17, 18a-18f) live here in most JATS, not in <body>.
    # Emitted under a "Declarations" heading so the section detector files it
    # as 'other'. The reference list is deliberately left out.
    back: list[str] = []
    for fs in root.findall(".//article-meta//funding-group"):
        if strip(fs):
            back += ["Funding", strip(fs), ""]
    # author-notes: some publishers use typed <fn>s; the JAMA network puts its
    # whole "Article Information" block here as <p>s (funding, role of the
    # funder, conflicts, contributions, data sharing) - all dropped before
    # (PMC12541540). Keep every paragraph/footnote except correspondence
    # addresses and abbreviation lists.
    # Europe PMC's copy of the same paper wraps these in <fn>s, one of them the
    # correspondence block (label "✉", id "...cor..."); contact details never
    # belong in a scoring document, so that is skipped in either form.
    def _is_corresp(el):
        lab = el.find("label")
        return (el.tag == "corresp" or "cor" in (el.get("id") or "").lower()
                or (lab is not None and "✉" in "".join(lab.itertext()))
                or strip(el).lstrip("✉ ").lower().startswith("corresponding author"))
    for an in root.findall(".//article-meta//author-notes"):
        for c in an:
            if c.tag in ("title", "label") or _is_corresp(c):
                continue
            if c.tag == "fn" and c.get("fn-type") in ("abbr", "edited-by", "reviewed-by", "present-address"):
                continue
            paras = c.findall("p") if c.tag == "fn" else [c]
            back += [strip(x) for x in paras if x.tag == "p" and strip(x)]
        back.append("")
    bk = root.find(".//back")
    if bk is not None:
        n0 = len(out)
        for child in bk:
            if child.tag == "ack":
                walk(child)
            elif child.tag == "sec" and child.get("sec-type") != "supplementary-material":
                walk(child)
            elif child.tag == "fn-group":
                block(child)
                out.append("")
        back += out[n0:]
        del out[n0:]
    for bx in panels:
        n0 = len(out)
        t = next((e for e in (bx.find("caption/title"), bx.find("title"),
                              bx.find("label")) if e is not None and strip(e)), None)
        out.append(strip(t) if t is not None else "Panel")
        for c in bx:
            if c.tag not in ("caption", "title", "label"):
                block(c)
        out.append("")
        back += out[n0:]
        del out[n0:]
    if any(line.strip() for line in back):
        out += ["Declarations"] + back
    return "\n".join(out)


def citation_from_jats(xml_bytes: bytes) -> str:
    """Build an APA-style reference from JATS article-meta. Best-effort: any
    missing piece is simply omitted, and a parse failure returns ""."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return ""

    def text(el: ET.Element | None) -> str:
        if el is None:
            return ""
        return re.sub(r"\s+", " ", "".join(el.itertext())).strip()

    meta = root.find(".//article-meta")
    if meta is None:
        return ""

    # Author markup varies: some JATS tags each <contrib contrib-type="author">,
    # Europe PMC often tags the group instead (<contrib-group content-type="author">
    # with untyped contribs). Accept a contrib when neither level says otherwise.
    author_contribs = [
        contrib
        for group in meta.findall(".//contrib-group")
        if group.get("content-type", "author").startswith("author")
        for contrib in group.findall("contrib")
        if contrib.get("contrib-type", "author") == "author"
    ]
    authors: list[str] = []
    for contrib in author_contribs:
        surname = text(contrib.find("name/surname"))
        given = text(contrib.find("name/given-names"))
        if not surname:
            collab = text(contrib.find("collab"))
            if collab:
                authors.append(collab)
            continue
        initials = " ".join(f"{part[0]}." for part in re.split(r"[\s\-]+", given) if part)
        authors.append(f"{surname}, {initials}" if initials else surname)
    if len(authors) > 20:  # APA 7: first 19, ellipsis, final author
        authors = authors[:19] + ["…"] + authors[-1:]
    if not authors:
        author_str = ""
    elif len(authors) == 1:
        author_str = authors[0]
    elif authors[-2] == "…":
        author_str = ", ".join(authors)
    else:
        author_str = ", ".join(authors[:-1]) + f", & {authors[-1]}"

    year = ""
    for sel in ("pub-date[@pub-type='ppub']", "pub-date[@date-type='pub']", "pub-date"):
        y = text(meta.find(f"{sel}/year"))
        if y:
            year = y
            break

    title = text(meta.find(".//title-group/article-title")).rstrip(".")
    journal = text(root.find(".//journal-meta//journal-title"))
    volume = text(meta.find("volume"))
    issue = text(meta.find("issue"))
    fpage, lpage = text(meta.find("fpage")), text(meta.find("lpage"))
    pages = f"{fpage}–{lpage}" if fpage and lpage and lpage != fpage else fpage
    if not pages:
        pages = text(meta.find("elocation-id"))
    doi = text(meta.find("article-id[@pub-id-type='doi']"))

    parts: list[str] = []
    if author_str:
        parts.append(author_str if author_str.endswith(".") else author_str + ".")
    if year:
        parts.append(f"({year}).")
    if title:
        parts.append(title + ".")
    src = journal
    if volume:
        src += f", {volume}" + (f"({issue})" if issue else "")
    if pages:
        src += f", {pages}"
    if src:
        parts.append(src + ".")
    if doi:
        parts.append(f"https://doi.org/{doi}")
    return " ".join(parts).strip()


def _get_jats_xml_with_source(pmcid: str, client: httpx.Client) -> tuple[bytes | None, str]:
    """Main-text JATS from Europe PMC, else NCBI PMC. Returns (xml, source tag).

    Europe PMC was down for a whole session during the 2026-11-30 test runs
    (502s and read timeouts), which made every PMCID review fail. NCBI serves
    the same open-access JATS through E-utilities, so it is the fallback.
    """
    pmcid = normalize_pmcid(pmcid)
    try:
        r = client.get(f"{EPMC}/{pmcid}/fullTextXML", timeout=_EPMC_MAIN_TIMEOUT)
        if r.status_code == 200 and b"<body" in r.content:
            return r.content, f"europepmc:{pmcid}"
    except httpx.HTTPError:
        pass
    try:
        r = client.get(NCBI_EFETCH, params={"db": "pmc", "id": pmcid[3:], "tool": "tripod-srma-mcp"})
        if r.status_code == 200 and b"<body" in r.content:
            return r.content, f"ncbi-pmc:{pmcid}"
    except httpx.HTTPError:
        pass
    return None, ""


def _get_jats_xml(pmcid: str, client: httpx.Client) -> bytes | None:
    return _get_jats_xml_with_source(pmcid, client)[0]


def fetch_jats(pmcid: str, client: httpx.Client | None = None) -> str | None:
    owns = client is None
    client = client or httpx.Client(timeout=_TIMEOUT, follow_redirects=True)
    try:
        xml = _get_jats_xml(pmcid, client)
        return jats_to_text(xml) if xml else None
    finally:
        if owns:
            client.close()


def fetch_supplements(pmcid: str, client: httpx.Client | None = None) -> list[tuple[str, bytes]]:
    """Return [(filename, raw_bytes)] from the Europe PMC supplementaryFiles ZIP.
    Empty list if none are hosted (which does NOT prove none exist)."""
    pmcid = normalize_pmcid(pmcid)
    owns = client is None
    client = client or httpx.Client(timeout=_TIMEOUT, follow_redirects=True)
    try:
        import time
        t0, buf = time.monotonic(), bytearray()
        try:
            with client.stream("GET", f"{EPMC}/{pmcid}/supplementaryFiles") as r:
                if r.status_code != 200:
                    return []
                for chunk in r.iter_bytes():
                    buf += chunk
                    if time.monotonic() - t0 > _SUPPL_DEADLINE:
                        raise TimeoutError(
                            f"Europe PMC supplement download exceeded {_SUPPL_DEADLINE:.0f}s")
        except httpx.HTTPError:
            return []  # service down: caller reports not_retrieved, never none_exists
        if not buf:
            return []
        try:
            zf = zipfile.ZipFile(io.BytesIO(bytes(buf)))
        except zipfile.BadZipFile:
            return []
        files: list[tuple[str, bytes]] = []
        for name in zf.namelist():
            if name.endswith("/"):
                continue
            files.append((name, zf.read(name)))
        # deterministic order, preferred file types first
        files.sort(key=lambda kv: (_SUPPL_EXT_ORDER.get(
            "." + kv[0].rsplit(".", 1)[-1].lower(), 9), kv[0]))
        return files
    finally:
        if owns:
            client.close()


def _bytes_to_text(filename: str, data: bytes) -> tuple[str, int | None]:
    """Extract text from an in-memory supplement file by writing through
    ingest.extract_file semantics without touching disk where possible."""
    import tempfile
    from pathlib import Path

    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix in (".txt", ".csv", ".tsv", ".xml", ".html", ".htm"):
        return data.decode("utf-8", errors="replace"), None
    # pypdf / python-docx need a filesystem path
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        return extract_file(Path(tmp.name))


def retrieve_bundle(
    pmcid: str,
    include_supplements: bool = True,
    supplement_types: tuple[str, ...] = (".pdf", ".docx", ".doc", ".txt", ".xml", ".htm", ".html"),
) -> SectionMap:
    """Fetch main text + supplements for a PMCID and return a merged SectionMap.

    Raises if the main text cannot be retrieved (no point assessing without it).
    """
    pmcid = normalize_pmcid(pmcid)
    with httpx.Client(timeout=_TIMEOUT, follow_redirects=True) as client:
        xml, source = _get_jats_xml_with_source(pmcid, client)
        if not xml:
            raise RuntimeError(
                f"No JATS full text available for {pmcid} from Europe PMC or NCBI PMC "
                "(article may not be open access, or both services are unreachable). "
                "Supply the document directly."
            )
        main = parse_text(jats_to_text(xml), source=source,
                          manuscript_id=pmcid)
        main.citation = citation_from_jats(xml)

        if not include_supplements:
            main.supplement_status = "not_checked"
            return main

        failover_note = ""
        if source.startswith("europepmc:"):
            try:
                raw = fetch_supplements(pmcid, client=client)
            except TimeoutError as e:
                raw = []
                failover_note = (f"{e}; supplements were not fetched. "
                                 "Pass them via parse_manuscript if you have them.")
        else:
            # Europe PMC just failed for the main text; its supplement endpoint
            # would only burn another timeout. Report honestly and move on.
            raw = []
            failover_note = (
                "Main text came from NCBI PMC because Europe PMC was unreachable; "
                "supplements were not fetched. Pass them via parse_manuscript if you have them.")

    supplements: list[tuple[str, str, int | None]] = []
    skipped: list[str] = []
    for filename, data in raw:
        ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in supplement_types:
            skipped.append(filename)
            continue
        try:
            text, n_pages = _bytes_to_text(filename, data)
        except Exception as e:  # noqa: BLE001 - one bad file shouldn't sink the bundle
            skipped.append(f"{filename} (extract failed: {e})")
            continue
        if text.strip():
            supplements.append((filename, text, n_pages))

    if supplements:
        status = "retrieved"
    else:
        # No PMC-hosted supplement obtained; cannot confirm none exists.
        status = "not_retrieved"
    bundle = build_bundle(main, supplements, supplement_status=status)
    if skipped:
        bundle.warnings.append(f"Supplement files skipped: {skipped}")
    if failover_note:
        bundle.warnings.append(failover_note)
    return bundle
