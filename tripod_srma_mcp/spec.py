"""Spec layer: versioned, validated access to the encoded TRIPOD-SRMA checklist."""

from __future__ import annotations

import functools
import re
from importlib import resources
from typing import Any

import yaml

EXPECTED_LEAF_COUNT = 45   # 33 main-checklist leaves + 12 abstract leaves (2.1-2.12)
EXPECTED_ITEM_COUNT = 26
DEFAULT_VERSION = "tripod-srma-0.1.0"

SECTIONS = ("title", "abstract", "introduction", "methods", "results",
            "discussion", "other_information", "other")
VERDICTS = ("reported", "partial", "not_reported", "not_applicable")

# TRIPOD-SRMA is not modular: every item applies to every systematic review of
# prediction model studies. What varies - whether a meta-analysis was done,
# whether optional analyses were run - is carried by conditional elements and
# conditional leaves, not by a declared study type. The engine still threads a
# declaration through assessment, stamp and render, so it is this constant.
DECLARATION = "systematic review of prediction model studies"


ELEMENT_KINDS = ("core", "conditional")

# Two section vocabularies exist and must not be conflated. A leaf's `section`
# is its grouping in the PUBLISHED CHECKLIST, which the render reproduces -
# TRIPOD+AI groups items under headings like OPEN SCIENCE and PATIENT & PUBLIC
# INVOLVEMENT that are not manuscript headings at all. Where the EVIDENCE for
# such a leaf actually lives in a manuscript is a different question, answered
# by the ingester's canonical manuscript sections. This map translates one to
# the other, as a hint for the scorer; it is derived from `section`, so it is
# computed here rather than duplicated onto every leaf.
EVIDENCE_SECTIONS = {
    "title":        ("front matter (before the abstract)",),
    "abstract":     ("abstract",),
    "introduction": ("introduction",),
    "methods":      ("methods",),
    # Registration, protocol, funding, conflicts, data and code availability are
    # printed as back matter by most journals, and land in `other` - though some
    # journals put availability statements inside methods or after the
    # discussion.
    "other_information": ("back matter / other", "methods", "discussion"),
    "results":      ("results",),
    "discussion":   ("discussion",),
    "other":        ("other",),
}


def evidence_sections(leaf: dict[str, Any]) -> tuple[str, ...]:
    """Where a leaf's evidence plausibly lives in a manuscript."""
    return EVIDENCE_SECTIONS[leaf["section"]]
ELEMENTS_SOURCES = ("tripod_ai_adapted", "checklist_only")


def leaves_for_study_type(spec: dict[str, Any], study_type: str = DECLARATION) -> list[str]:
    """All leaf ids, in spec order. Kept for engine parity: TRIPOD-SRMA has no
    declared scope, so every leaf applies (see DECLARATION)."""
    if study_type != DECLARATION:
        raise SpecError(f"TRIPOD-SRMA takes no study type; got {study_type!r}")
    return [it["id"] for it in spec["items"]]


def required_elements(leaf: dict[str, Any], kind: str | None = None) -> list[dict[str, Any]]:
    """A leaf's required elements, optionally filtered to core or conditional."""
    els = leaf.get("required_elements", [])
    return [e for e in els if kind is None or e["kind"] == kind]


class SpecError(ValueError):
    pass


def available_versions() -> list[str]:
    files = resources.files("tripod_srma_mcp.specs")
    return sorted(
        p.name.removesuffix(".yaml")
        for p in files.iterdir()
        if p.name.endswith(".yaml")
    )


@functools.lru_cache(maxsize=8)
def load_spec(version: str = DEFAULT_VERSION) -> dict[str, Any]:
    """Load and structurally validate a spec version."""
    ref = resources.files("tripod_srma_mcp.specs").joinpath(f"{version}.yaml")
    try:
        raw = ref.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SpecError(
            f"Unknown spec version {version!r}. Available: {available_versions()}"
        ) from None
    spec = yaml.safe_load(raw)
    _validate(spec)
    return spec


def _validate(spec: dict[str, Any]) -> None:
    items = spec.get("items", [])
    ids = [it["id"] for it in items]
    if len(ids) != len(set(ids)):
        raise SpecError("Duplicate leaf ids in spec")
    if len(items) != EXPECTED_LEAF_COUNT:
        raise SpecError(f"Expected {EXPECTED_LEAF_COUNT} leaves, found {len(items)}")
    item_nos = {it["item_no"] for it in items}
    if item_nos != set(range(1, EXPECTED_ITEM_COUNT + 1)):
        raise SpecError(f"Expected item_no 1..{EXPECTED_ITEM_COUNT}, found {sorted(item_nos)}")

    by_id = {it["id"]: it for it in items}
    for it in items:
        if it["section"] not in SECTIONS:
            raise SpecError(f"Leaf {it['id']}: bad section {it['section']!r}")
        for pid in it.get("paired_with", []):
            if pid not in by_id:
                raise SpecError(f"Leaf {it['id']}: pairs with unknown leaf {pid!r}")
            if it["id"] not in by_id[pid].get("paired_with", []):
                raise SpecError(f"Pairing not symmetric: {it['id']} -> {pid}")
        if it.get("applicability") == "conditional" and not it.get("applicability_rule"):
            raise SpecError(f"Leaf {it['id']}: conditional without applicability_rule")
        if it.get("elements_source") not in ELEMENTS_SOURCES:
            raise SpecError(
                f"Leaf {it['id']}: elements_source must be one of "
                f"{list(ELEMENTS_SOURCES)}, got {it.get('elements_source')!r}"
            )
        els = it.get("required_elements")
        if not els:
            raise SpecError(f"Leaf {it['id']}: no required_elements")
        el_ids = [e["id"] for e in els]
        if len(el_ids) != len(set(el_ids)):
            raise SpecError(f"Leaf {it['id']}: duplicate element ids")
        for e in els:
            if e["kind"] not in ELEMENT_KINDS:
                raise SpecError(
                    f"Element {e['id']}: kind must be one of {list(ELEMENT_KINDS)}"
                )
            # A conditional element is meaningless without the condition that
            # brings it into the required set.
            if e["kind"] == "conditional" and not e.get("trigger"):
                raise SpecError(f"Element {e['id']}: conditional without a trigger")
            if e["kind"] == "core" and e.get("trigger"):
                raise SpecError(
                    f"Element {e['id']}: core elements must not carry a trigger"
                )
            if not str(e.get("text", "")).strip():
                raise SpecError(f"Element {e['id']}: empty text")
        # A leaf with exactly one required element is BINARY: `partial` is
        # arithmetically unreachable for it. Its rubric must say so, or an
        # assessor will be told to look for a verdict the server will reject.
        # (This invariant was added after a real submission was rejected for
        # returning `partial` on a single-element leaf whose notes invited it.)
        if len(els) == 1 and "BINARY" not in it["assessor_notes"]:
            raise SpecError(
                f"Leaf {it['id']}: has one required element, so `partial` is "
                "unreachable, but its assessor_notes do not say so. Either "
                "split the element or document the leaf as BINARY."
            )
        # Every leaf needs at least one path to `reported`. A leaf of only
        # conditional elements can have an empty required set, which is the
        # not_applicable case, so it must be gated conditionally.
        if not any(e["kind"] == "core" for e in els) and it["applicability"] != "conditional":
            raise SpecError(
                f"Leaf {it['id']}: all elements conditional, so its required set "
                "can be empty, but applicability is not conditional"
            )


def get_leaf(leaf_id: str, version: str = DEFAULT_VERSION) -> dict[str, Any]:
    spec = load_spec(version)
    for it in spec["items"]:
        if it["id"] == leaf_id:
            return it
    raise SpecError(f"Unknown leaf id {leaf_id!r} in {version}")
