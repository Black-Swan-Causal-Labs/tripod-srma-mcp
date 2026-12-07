# Contributing

Thanks for your interest in the TRIPOD-SRMA Checklist MCP server. This is a research
instrument as much as a piece of software: it scores how *completely* a systematic review or meta-analysis of prediction model studies
reports what the TRIPOD-SRMA guideline requires (Snell et al., *BMJ* 2023;381:e073538), with auditable evidence.
A few conventions keep it trustworthy; please skim this before opening a PR.

## Read first

- **`README.md`**: what the instrument does, its scope rules and its validation status.
- **`docs/STATUS.md`**: a short snapshot of where the project is.
- **`docs/DECISIONS.md`**: the decision log, newest first. Several things are the
  way they are on purpose; read it before proposing a structural change.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m pytest -q        # 97 tests, should all pass
```

Run the server (stdio) with `.venv/bin/tripod-srma-mcp`. Batch corpus runs use
`.venv/bin/tripod-srma-mcp-corpus ids.txt -o out/` (judge mode; needs
`ANTHROPIC_API_KEY`).

## Architecture, briefly

A one-way pipeline, each layer a module under `tripod_srma_mcp/`:

`spec` (encoded checklist) → `ingest` (SectionMap, source-tagged spans) →
`retrieve` (Europe PMC, NCBI fallback) → `assess` (scaffold + judge; one
`finalize_assessment` validation path) → `render` / `render_html` / `render_docx`
(completed checklist) → `corpus` + `corpus_run` (aggregate; concurrent batch) +
`validate` (agreement). `server.py` is the MCP composition layer (11 tools) and
also serves the fan-out skill in `tripod_srma_mcp/skills/` over MCP.

## Conventions that keep the instrument honest

Please preserve these. They are the difference between a scorer and an auditable
instrument.

1. **The spec YAML is the single source of truth.** The 45 leaves live in
   `tripod_srma_mcp/specs/tripod-srma-<version>.yaml`. To change scoring semantics, add a
   **new versioned file** rather than editing a published one: provenance stamps
   and prior results reference the version.
2. **Own words only.** The spec re-expresses each item's *intent* and required
   elements in original wording; it must **not** reproduce the published
   TRIPOD-SRMA checklist text. The renderer shows these re-worded labels and points
   readers to the published checklist. `OFFICIAL_TEXT` in `render.py` stays
   empty unless a redistribution licence for the checklist wording is confirmed.
3. **Verdicts are derived, not asserted.** Each leaf's verdict is computed from
   its element grid, and the server rejects a verdict that contradicts it. Don't
   add a path that lets a caller set a verdict directly.
4. **Evidence is verbatim and resolved to spans.** Every `reported`/`partial`
   verdict carries quotes copied character for character from the ingested text,
   machine-resolved to offsets. Don't loosen this to paraphrase.
5. **The stamped render is the artifact of record.** Don't add paths that
   hand-assemble a checklist document outside the renderer; it would lack the
   provenance stamp. If you surface a model label, attest it truthfully (scaffold
   mode can't verify the caller's model, so `unspecified` is the honest default).
6. **Structured I/O discipline.** MCP output TypedDicts are `total=False`, and any
   field that can be absent must be typed `X | None`: returns are validated
   strictly. See the `usage`/`report` fields in `server.py` for the pattern.
7. **Scope.** The tool measures reporting *completeness*, not study *quality*. A
   clearly reported but questionable choice is still `reported`. Keep verdicts and
   any new docs on that side of the line.

## Tests

- All PRs must keep `pytest` green. Add tests for new behaviour.
- **Tests must not hit the network or a paid API.** Use the scaffold path
  (`build_judge_request` + `finalize_assessment`) for assessment, and inject
  `fetch_fn`/`judge_fn` into `run_corpus` (see `tests/test_corpus_run.py`) rather
  than calling Europe PMC or Anthropic.
- Parser fixes need a regression test with a minimal JATS or text fixture.

## Pull requests

- Keep changes focused; one concern per PR.
- Record any decision that future contributors shouldn't relitigate in
  `docs/DECISIONS.md` (newest first: what, why, status).
- Never commit secrets. `.anthropic-api-key` is git-ignored; API keys belong in the
  environment, never in code, tests or fixtures.
- Don't commit third-party articles or their supplements as fixtures; use short
  synthetic text.

## Reporting issues

Bug reports that name a real, openly available manuscript (a PMCID or DOI) and
the surprising verdict or behaviour are especially useful; the instrument has
been hardened by exactly these. For scoring disagreements, include the leaf id,
the paper, and what you expected.

## Licensing

Code is Apache-2.0 (see `LICENSE`/`NOTICE`). By contributing you agree your
contributions are licensed under the same terms. Do not add code under an
incompatible licence, and do not paste verbatim TRIPOD-SRMA checklist wording into the
spec (see convention 2).
