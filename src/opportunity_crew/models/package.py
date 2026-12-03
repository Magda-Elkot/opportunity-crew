"""Tailored application documents for one shortlisted posting."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field

from opportunity_crew.models.common import Provenance, Record


class KeywordRow(Record):
    keyword: str
    in_job_ad: bool
    in_cv: bool
    fact_id: str | None = None


class TailoredPackage(Provenance):
    posting_id: int
    cv_path: Path
    cover_letter_path: Path | None = None
    analysis: str = ""
    keyword_table: list[KeywordRow] = []
    change_log: list[str] = []
    gap_alerts: list[str] = Field(default=[], max_length=3)
