from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from pypdf import PdfWriter

from opportunity_crew.tools.page_count import (
    A4_POINTS,
    PageCheckError,
    PageCountChecker,
    find_soffice,
)

LETTER = (612.0, 792.0)


def _fake_converter(pages: int, size: tuple[float, float] = A4_POINTS, seen: list | None = None):
    def convert(docx: Path, out_dir: Path) -> Path:
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=size[0], height=size[1])
        pdf = out_dir / (docx.stem + ".pdf")
        with pdf.open("wb") as fh:
            writer.write(fh)
        if seen is not None:
            seen.append(pdf)
        return pdf

    return convert


@pytest.fixture
def docx(tmp_path: Path) -> Path:
    path = tmp_path / "cv.docx"
    doc = Document()
    doc.add_paragraph("Layla Example, fictional candidate.")
    doc.save(str(path))
    return path


def test_one_a4_page_passes_and_pdf_is_deleted(docx: Path) -> None:
    seen: list[Path] = []
    result = PageCountChecker(_fake_converter(1, seen=seen)).check(docx)
    assert result.ok and result.pages == 1 and result.a4
    assert seen and not seen[0].exists()


def test_two_pages_flagged(docx: Path) -> None:
    result = PageCountChecker(_fake_converter(2)).check(docx)
    assert not result.ok and result.pages == 2


def test_letter_size_flagged(docx: Path) -> None:
    result = PageCountChecker(_fake_converter(1, size=LETTER)).check(docx)
    assert not result.ok and not result.a4


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(PageCheckError, match="not found"):
        PageCountChecker(_fake_converter(1)).check(tmp_path / "none.docx")


def test_unreadable_pdf(docx: Path) -> None:
    def broken(d: Path, out: Path) -> Path:
        pdf = out / "x.pdf"
        pdf.write_bytes(b"not a pdf")
        return pdf

    with pytest.raises(PageCheckError, match="could not read"):
        PageCountChecker(broken).check(docx)


@pytest.mark.skipif(find_soffice() is None, reason="LibreOffice is not installed")
def test_libreoffice_real_conversion(docx: Path) -> None:
    result = PageCountChecker().check(docx)
    assert result.pages == 1
