"""PageCountChecker: confirm a DOCX renders to one A4 page, then delete the PDF."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

ENV_SOFFICE = "OPPORTUNITY_CREW_SOFFICE"
A4_POINTS = (595.28, 841.89)
_TOLERANCE = 2.0
_WINDOWS_PATHS = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
)

Converter = Callable[[Path, Path], Path]
"""(docx_path, output_dir) -> pdf_path"""


class PageCheckError(RuntimeError):
    """The document could not be converted or read."""


def find_soffice() -> str | None:
    configured = os.environ.get(ENV_SOFFICE)
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    return next((p for p in _WINDOWS_PATHS if Path(p).is_file()), None)


def profile_dir() -> Path:
    """A LibreOffice profile of our own, kept between runs.

    The default profile fails when LibreOffice is open on the desktop, and in a container
    whose user has no home entry ("User installation could not be completed", exit 77).
    """
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return Path(tempfile.gettempdir()) / f"opportunity-crew-libreoffice-{uid}"


def libreoffice_converter(docx: Path, out_dir: Path) -> Path:
    soffice = find_soffice()
    if soffice is None:
        raise PageCheckError(f"LibreOffice not found; install it or set {ENV_SOFFICE}")
    cmd = [
        soffice,
        f"-env:UserInstallation={profile_dir().as_uri()}",
        "--headless",
        "--convert-to",
        "pdf",
        "--outdir",
        str(out_dir),
        str(docx),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=180)
    except (subprocess.SubprocessError, OSError) as exc:
        raise PageCheckError(f"conversion failed for {docx.name}: {exc}") from exc
    pdf = out_dir / (docx.stem + ".pdf")
    if not pdf.is_file():
        raise PageCheckError(f"conversion produced no PDF for {docx.name}")
    return pdf


@dataclass(frozen=True)
class PageCheck:
    pages: int
    a4: bool
    max_pages: int

    @property
    def ok(self) -> bool:
        return self.a4 and 1 <= self.pages <= self.max_pages


def _is_a4(width: float, height: float) -> bool:
    return abs(width - A4_POINTS[0]) <= _TOLERANCE and abs(height - A4_POINTS[1]) <= _TOLERANCE


class PageCountChecker:
    def __init__(self, converter: Converter = libreoffice_converter, max_pages: int = 1) -> None:
        self.converter = converter
        self.max_pages = max_pages

    def check(self, docx: Path) -> PageCheck:
        if not docx.is_file():
            raise PageCheckError(f"file not found: {docx}")
        # The PDF lives in a temporary folder that is removed when the check ends.
        with tempfile.TemporaryDirectory() as tmp:
            pdf = self.converter(docx, Path(tmp))
            try:
                reader = PdfReader(str(pdf))
                sizes = [(float(p.mediabox.width), float(p.mediabox.height)) for p in reader.pages]
            except Exception as exc:
                raise PageCheckError(f"could not read PDF for {docx.name}: {exc}") from exc
        return PageCheck(
            pages=len(sizes),
            a4=bool(sizes) and all(_is_a4(w, h) for w, h in sizes),
            max_pages=self.max_pages,
        )
