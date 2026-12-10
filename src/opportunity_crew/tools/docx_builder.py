"""DocxBuilder: one-column, ATS-safe CV and cover letter with python-docx.

A4 pages, one column, no tables, text boxes, images, headers or footers: applicant tracking
systems read the body text in order. Arial is used because LibreOffice renders it with
metric-compatible fonts on every platform, so the page check matches what Word shows.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

FONT = "Arial"
MIN_FONT_PT = 9.5


@dataclass(frozen=True)
class Layout:
    body_pt: float = 10.5
    name_pt: float = 16.0
    heading_pt: float = 11.0
    margin_mm: float = 16.0
    space_after_pt: float = 2.0

    def smaller(self) -> Layout | None:
        """The next, tighter layout, or None at the smallest readable size."""
        if self.body_pt - 0.5 < MIN_FONT_PT:
            return None
        return replace(
            self,
            body_pt=self.body_pt - 0.5,
            heading_pt=self.heading_pt - 0.5,
            margin_mm=max(12.0, self.margin_mm - 2.0),
            space_after_pt=max(1.0, self.space_after_pt - 0.5),
        )


@dataclass
class CvDocument:
    name: str
    contact_line: str
    headline: str
    summary: str
    sections: list[tuple[str, list[str]]] = field(default_factory=list)


@dataclass
class LetterDocument:
    name: str
    contact_line: str
    salutation: str
    opener: str
    paragraphs: list[str]
    closing: str


def _new_document(layout: Layout):  # -> docx.Document
    from docx import Document
    from docx.shared import Mm, Pt

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Mm(layout.margin_mm))
    normal = doc.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(layout.body_pt)
    normal.paragraph_format.space_after = Pt(layout.space_after_pt)
    normal.paragraph_format.space_before = Pt(0)
    bullet = doc.styles["List Bullet"]
    bullet.font.name = FONT
    bullet.font.size = Pt(layout.body_pt)
    bullet.paragraph_format.space_after = Pt(layout.space_after_pt / 2)
    return doc


def _bold(doc, text: str, size_pt: float, space_before_pt: float = 0.0) -> None:
    from docx.shared import Pt

    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(space_before_pt)
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(size_pt)


class DocxBuilder:
    def build_cv(self, cv: CvDocument, path: Path, layout: Layout = Layout()) -> Path:
        doc = _new_document(layout)
        _bold(doc, cv.name, layout.name_pt)
        doc.add_paragraph(cv.contact_line)
        _bold(doc, cv.headline, layout.heading_pt)
        doc.add_paragraph(cv.summary)
        for heading, lines in cv.sections:
            if not lines:
                continue
            _bold(doc, heading, layout.heading_pt, space_before_pt=layout.body_pt / 2)
            for line in lines:
                doc.add_paragraph(line, style="List Bullet")
        path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(path))
        return path

    def build_letter(self, letter: LetterDocument, path: Path, layout: Layout = Layout()) -> Path:
        from docx.shared import Pt

        doc = _new_document(replace(layout, space_after_pt=8.0))
        _bold(doc, letter.name, layout.heading_pt + 2)
        doc.add_paragraph(letter.contact_line)
        doc.add_paragraph("").paragraph_format.space_after = Pt(4)
        for text in (letter.salutation, letter.opener, *letter.paragraphs, letter.closing):
            for i, part in enumerate(text.split("\n")):
                p = doc.add_paragraph(part)
                if i < text.count("\n"):
                    p.paragraph_format.space_after = Pt(0)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(path))
        return path


def docx_text(path: Path) -> str:
    """All paragraph text of a DOCX, one line per paragraph: what the final gate reads."""
    from docx import Document

    return "\n".join(p.text for p in Document(str(path)).paragraphs if p.text.strip())
