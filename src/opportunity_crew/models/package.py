"""Tailored application documents for one shortlisted posting, and the drafts behind them."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field

from opportunity_crew.models.common import Provenance, Record

SectionHeading = Literal[
    "Experience", "Highlights", "Skills", "Education", "Certifications", "Languages"
]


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


# Drafts -------------------------------------------------------------------------------------


class CvLine(Record):
    """One claim in a document, with the facts that support it."""

    text: str = Field(min_length=1, max_length=800)
    fact_ids: list[str] = Field(min_length=1, description="Ids of the facts this line uses")


class CvSection(Record):
    heading: SectionHeading
    lines: list[CvLine] = Field(min_length=1, max_length=10)


class CvDraft(Record):
    """CV Tailor output, and the rule-based draft in the same shape."""

    headline: CvLine = Field(description="The candidate's professional title, from a role fact")
    summary: CvLine = Field(description="Two sentences at most, tailored to the job ad")
    sections: list[CvSection] = Field(min_length=1, max_length=6)
    cover_letter: list[CvLine] = Field(
        min_length=1, max_length=4, description="Body paragraphs of the cover letter"
    )
    change_log: list[str] = Field(default=[], max_length=12)


class ClaimIssue(Record):
    index: int = Field(ge=0, description="Number of the line in the list you were given")
    reason: str = Field(max_length=200)


class ClaimCheckReport(Record):
    """Fact Checker output: lines the cited facts do not support."""

    unsupported: list[ClaimIssue] = []


Writer = Literal["agent", "rules"]
