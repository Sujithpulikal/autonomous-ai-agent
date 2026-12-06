"""Build, save and validate real .docx files with python-docx."""
from __future__ import annotations

import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document
from docx.document import Document as DocumentType
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from app.schemas import Block, Draft

FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,150}\.docx$")
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
FONT = "Calibri"


class DocumentGenerationError(RuntimeError):
    """Raised when a Word document cannot be created or fails validation."""


# --------------------------------------------------------------------------- #
# Filenames and paths
# --------------------------------------------------------------------------- #
def unique_filename(title: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9]+", "-", title or "").strip("-").lower()[:60] or "document"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stem}-{stamp}-{uuid.uuid4().hex[:8]}.docx"


def resolve_output_path(output_dir: Path, filename: str) -> Path:
    """Return a path guaranteed to be a direct child of output_dir, or raise."""
    if not FILENAME_PATTERN.match(filename or ""):
        raise DocumentGenerationError("Invalid filename.")
    base = output_dir.resolve()
    path = (base / filename).resolve()
    if path.parent != base:
        raise DocumentGenerationError("Path escapes the output directory.")
    return path


# --------------------------------------------------------------------------- #
# Styling helpers
# --------------------------------------------------------------------------- #
def _style_font(style: Any, size: int, color: str | None = None) -> None:
    style.font.name = FONT
    style.font.size = Pt(size)
    if color:
        style.font.color.rgb = RGBColor.from_string(color)
    rpr = style.element.get_or_add_rPr()
    fonts = rpr.rFonts
    if fonts is not None:
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            fonts.attrib.pop(qn(attr), None)
        fonts.set(qn("w:eastAsia"), FONT)


def _configure_document(doc: DocumentType) -> None:
    for section in doc.sections:
        section.top_margin = section.bottom_margin = Inches(1)
        section.left_margin = section.right_margin = Inches(1)
    _style_font(doc.styles["Normal"], 11)
    normal = doc.styles["Normal"].paragraph_format
    normal.space_after = Pt(6)
    normal.line_spacing = 1.15
    _style_font(doc.styles["Title"], 26, "1F3A4D")
    _style_font(doc.styles["Subtitle"], 12, "5A6B75")
    _style_font(doc.styles["Heading 1"], 16, "1F3A4D")
    _style_font(doc.styles["Heading 2"], 13, "2E5B73")
    doc.styles["Heading 1"].paragraph_format.space_before = Pt(18)
    doc.styles["Heading 2"].paragraph_format.space_before = Pt(12)


def _add_page_number(doc: DocumentType) -> None:
    paragraph = doc.sections[0].footer.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    run.font.size = Pt(9)
    for kind, text in (("begin", None), ("instr", " PAGE "), ("end", None)):
        if kind == "instr":
            element = OxmlElement("w:instrText")
            element.set(qn("xml:space"), "preserve")
            element.text = text
        else:
            element = OxmlElement("w:fldChar")
            element.set(qn("w:fldCharType"), kind)
        run._r.append(element)


def _shade(cell: Any, fill: str) -> None:
    props = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    props.append(shading)


def _add_block(doc: DocumentType, block: Block) -> None:
    if block.type == "paragraph":
        doc.add_paragraph(block.text)
    elif block.type == "subheading":
        doc.add_heading(block.text, level=2)
    elif block.type == "bullets":
        for item in block.items:
            doc.add_paragraph(item, style="List Bullet")
    elif block.type == "numbered":
        # Manual numbering so every list restarts at 1 (python-docx's "List Number" continues).
        for number, item in enumerate(block.items, start=1):
            paragraph = doc.add_paragraph()
            fmt = paragraph.paragraph_format
            fmt.left_indent, fmt.first_line_indent, fmt.space_after = Inches(0.5), Inches(-0.25), Pt(3)
            paragraph.add_run(f"{number}.\t{item}")
    elif block.type == "table":
        table = doc.add_table(rows=1, cols=len(block.headers))
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        for index, header in enumerate(block.headers):
            cell = table.rows[0].cells[index]
            run = cell.paragraphs[0].add_run(header)
            run.bold = True
            run.font.size = Pt(10)
            _shade(cell, "DCE6EE")
        for row in block.rows:
            cells = table.add_row().cells
            for index, value in enumerate(row):
                cells[index].paragraphs[0].add_run(value).font.size = Pt(10)
        doc.add_paragraph()


def _build_document(draft: Draft) -> DocumentType:
    doc = Document()
    _configure_document(doc)
    title = draft.title or "Untitled Document"
    doc.add_paragraph(title, style="Title")
    label = draft.doc_type.replace("_", " ").title() if draft.doc_type else "Document"
    doc.add_paragraph(f"{label}  |  {datetime.now().strftime('%d %B %Y')}", style="Subtitle")
    for section in draft.sections:
        doc.add_heading(section.heading, level=1)
        for block in section.blocks:
            _add_block(doc, block)
    _add_page_number(doc)
    props = doc.core_properties
    props.title = title[:200]
    props.author = "Autonomous Document Agent"
    return doc


# --------------------------------------------------------------------------- #
# Validation and public entry point
# --------------------------------------------------------------------------- #
def validate_docx(path: Path) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise DocumentGenerationError("Generated file is missing or empty.")
    if not zipfile.is_zipfile(path):
        raise DocumentGenerationError("Generated file is not a valid DOCX container.")
    with zipfile.ZipFile(path) as archive:
        if "word/document.xml" not in archive.namelist():
            raise DocumentGenerationError("Generated file has no document body.")
    try:
        reopened = Document(str(path))
    except Exception as exc:  # noqa: BLE001
        raise DocumentGenerationError(f"Generated file cannot be opened: {type(exc).__name__}") from exc
    if not reopened.paragraphs and not reopened.tables:
        raise DocumentGenerationError("Generated document is empty.")


def create_docx(draft_data: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    """Create a uniquely named .docx in output_dir (never overwrites) and validate it."""
    draft = Draft.model_validate(draft_data)
    if not draft.sections:
        raise DocumentGenerationError("The draft has no sections to write.")
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = unique_filename(draft.title)
    path = resolve_output_path(output_dir, filename)
    document = _build_document(draft)
    try:
        with open(path, "xb") as handle:  # "x": fail instead of overwriting
            document.save(handle)
    except FileExistsError as exc:
        raise DocumentGenerationError("Refusing to overwrite an existing file.") from exc
    try:
        validate_docx(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {
        "filename": filename,
        "title": draft.title or "Untitled Document",
        "size_bytes": path.stat().st_size,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
