"""The three document tools used by the workflow nodes, plus small draft helpers."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError

from app.schemas import MAX_BLOCKS, MAX_SECTIONS, Draft, Section, SectionUpdate
from app.tools.document_generator import create_docx

_PLACEHOLDER_RE = re.compile(r"(lorem ipsum|\bTBD\b|\[insert|\[your |\[name\])", re.IGNORECASE)


class DocumentToolError(ValueError):
    """Raised when a tool receives input it cannot safely apply."""


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower()) or text.lower().strip()


def _find(sections: list[Section], key: str) -> int | None:
    for index, section in enumerate(sections):
        if _norm(section.heading) == key:
            return index
    return None


def empty_draft(requirements: dict[str, Any] | None = None) -> dict[str, Any]:
    reqs = requirements or {}
    return {
        "title": reqs.get("title") or "Untitled Document",
        "doc_type": reqs.get("doc_type") or "",
        "sections": [],
    }


def has_sections(draft: dict[str, Any] | None) -> bool:
    return bool(draft and draft.get("sections"))


# --------------------------------------------------------------------------- #
# Tool 1: update_document_draft
# --------------------------------------------------------------------------- #
def update_document_draft(
    draft: dict[str, Any] | None,
    updates: list[SectionUpdate],
    *,
    title: str | None = None,
    doc_type: str | None = None,
) -> dict[str, Any]:
    """Apply section updates (replace / append / remove) and return the new draft."""
    try:
        current = Draft.model_validate(draft) if draft else Draft()
    except ValidationError as exc:
        raise DocumentToolError("Existing draft is invalid.") from exc

    sections = list(current.sections)
    changed: list[str] = []
    warnings: list[str] = []
    for update in updates:
        key = _norm(update.heading)
        position = _find(sections, key)
        if update.action == "remove":
            if position is None:
                warnings.append(f"Section '{update.heading}' not found; nothing removed.")
            else:
                sections.pop(position)
                changed.append(update.heading)
            continue
        if not update.blocks:
            warnings.append(f"Ignored empty update for '{update.heading}'.")
            continue
        if position is None:
            index = len(sections) if update.position is None else min(update.position, len(sections))
            sections.insert(index, Section(heading=update.heading, blocks=update.blocks))
        elif update.action == "append":
            merged = [*sections[position].blocks, *update.blocks][:MAX_BLOCKS]
            sections[position] = Section(heading=sections[position].heading, blocks=merged)
        else:
            sections[position] = Section(heading=sections[position].heading, blocks=update.blocks)
        changed.append(update.heading)

    if len(sections) > MAX_SECTIONS:
        raise DocumentToolError(f"A document may have at most {MAX_SECTIONS} sections.")
    new_draft = Draft(
        title=(title or current.title).strip(),
        doc_type=(doc_type or current.doc_type).strip(),
        sections=sections,
    )
    return {"draft": new_draft.model_dump(), "changed": changed, "warnings": warnings}


# --------------------------------------------------------------------------- #
# Tool 2: review_document
# --------------------------------------------------------------------------- #
def review_document(draft: dict[str, Any] | None, requirements: dict[str, Any] | None) -> dict[str, Any]:
    """Deterministic completeness checks against the user's requirements."""
    issues: list[str] = []
    missing: list[str] = []
    try:
        parsed = Draft.model_validate(draft or {})
    except ValidationError:
        return {"passed": False, "issues": ["The draft structure is invalid."], "missing_sections": []}

    if not parsed.title or parsed.title == "Untitled Document":
        issues.append("The document needs a specific title.")
    if not parsed.sections:
        issues.append("The draft has no sections yet.")

    headings = [_norm(s.heading) for s in parsed.sections]
    for required in (requirements or {}).get("required_sections", []) or []:
        key = _norm(str(required))
        if not any(key in h or h in key for h in headings if h):
            missing.append(str(required))
    if missing:
        issues.append("Missing requested sections: " + ", ".join(missing) + ".")

    for section in parsed.sections:
        chars = 0
        for block in section.blocks:
            chars += len(block.text) + sum(len(i) for i in block.items)
            chars += sum(len(h) for h in block.headers) + sum(len(c) for r in block.rows for c in r)
            blob = " ".join([block.text, *block.items, *block.headers, *(c for r in block.rows for c in r)])
            if _PLACEHOLDER_RE.search(blob):
                issues.append(f"Section '{section.heading}' contains placeholder text.")
                break
        if not section.blocks:
            issues.append(f"Section '{section.heading}' is empty.")
        elif chars < 30:
            issues.append(f"Section '{section.heading}' is too thin to be useful.")
    return {"passed": not issues, "issues": issues, "missing_sections": missing}


# --------------------------------------------------------------------------- #
# Tool 3: generate_word_document
# --------------------------------------------------------------------------- #
def generate_word_document(draft: dict[str, Any] | None, output_dir: Path) -> dict[str, Any]:
    """Write the draft to a new, validated .docx file inside output_dir."""
    if not has_sections(draft):
        raise DocumentToolError("There is no drafted content to turn into a document.")
    return create_docx(draft or {}, output_dir)


TOOLS: dict[str, Callable[..., Any]] = {
    "update_document_draft": update_document_draft,
    "review_document": review_document,
    "generate_word_document": generate_word_document,
}


# --------------------------------------------------------------------------- #
# Prompt helpers
# --------------------------------------------------------------------------- #
def draft_outline(draft: dict[str, Any] | None) -> str:
    if not has_sections(draft):
        return ""
    lines = [f"Title: {draft.get('title', '')} (type: {draft.get('doc_type') or 'unspecified'})"]
    for index, section in enumerate(draft["sections"]):
        lines.append(f"{index}. {section['heading']} ({len(section.get('blocks', []))} blocks)")
    return "\n".join(lines)


def draft_for_prompt(draft: dict[str, Any] | None, limit: int = 12000) -> str:
    """Compact JSON of the draft; long text is shortened when the draft is big."""
    data = draft or {}
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= limit:
        return text

    def shorten(value: Any, width: int) -> Any:
        if isinstance(value, str):
            return value if len(value) <= width else value[:width] + "..."
        if isinstance(value, list):
            return [shorten(v, width) for v in value[:12]]
        if isinstance(value, dict):
            return {k: shorten(v, width) for k, v in value.items()}
        return value

    for width in (400, 200, 100):
        text = json.dumps(shorten(data, width), ensure_ascii=False, separators=(",", ":"))
        if len(text) <= limit:
            break
    return text[:limit]
