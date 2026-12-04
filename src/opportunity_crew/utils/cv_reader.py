"""Read the master CV as plain text: Markdown, text, DOCX or PDF."""

from __future__ import annotations

from pathlib import Path


def read_cv(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".md", ".txt"):
        return path.read_text(encoding="utf-8")
    if suffix == ".docx":
        from docx import Document

        return "\n".join(p.text for p in Document(str(path)).paragraphs if p.text.strip())
    if suffix == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    raise ValueError(f"unsupported CV format: {path.suffix} (use .md, .txt, .docx or .pdf)")
