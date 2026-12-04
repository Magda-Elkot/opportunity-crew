"""Contracts used inside a discovery run: leads, fetched pages, extracted fields, agent outputs."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field

from opportunity_crew.models.common import Record
from opportunity_crew.models.config import Channel, Eligibility, PayPeriod
from opportunity_crew.models.posting import Evidence, PostingStatus, RawPosting


class Lead(Record):
    """A raw posting plus whatever the source already told us about it."""

    raw: RawPosting
    location: str | None = None
    description: str = ""
    salary_text: str | None = None
    employment_type: str | None = None
    posted_at: AwareDatetime | None = None
    links: list[str] = []
    family: str | None = None
    title_score: float = 0.0


class FetchedPage(Record):
    """One employer or ATS page as fetched for verification."""

    url: str
    status: PostingStatus
    source: str = Field(description="How it was fetched, e.g. greenhouse-api or firecrawl")
    title: str = ""
    company: str = ""
    location: str | None = None
    text: str = ""
    posted_at: AwareDatetime | None = None
    employment_type: str | None = None
    salary_text: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_period: PayPeriod | None = None
    currency: str | None = None
    problem: str | None = None


class Extracted(Record):
    """Fields found by deterministic rules, each with its evidence."""

    eligibility: Eligibility
    eligibility_quote: str | None = None
    eligibility_reason: str = ""
    restriction_quotes: list[str] = []
    proof_quotes: list[str] = []
    channel: Channel | None = None
    experience_required: str | None = None
    experience_years_min: float | None = None
    shifts: str | None = None
    salary_text: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_period: PayPeriod | None = None
    currency: str | None = None
    employment_type: str | None = None
    flags: list[str] = []
    requirements: list[str] = []
    evidence: list[Evidence] = []


# Agent outputs ------------------------------------------------------------------------------


class TriageItem(Record):
    index: int = Field(ge=0, description="Index of the lead in the list you were given")
    family: str = Field(description="Role family name the title fits")
    reason: str = Field(description="Short reason, at most 15 words")


class TriageDecision(Record):
    """Scout output: which leads are worth verifying, best first."""

    keep: list[TriageItem] = []


class QuotedValue(Record):
    value: str
    quote: str = Field(description="Exact sentence copied from the posting")


class VerifierReview(Record):
    """Verifier output. Every value must come with an exact quote from the posting."""

    eligibility: Eligibility = Field(
        description="eligible only if a quote proves the candidate country can apply"
    )
    eligibility_quote: str | None = Field(
        default=None, description="Exact quote that proves or rules out eligibility"
    )
    channel: Channel | None = None
    channel_quote: str | None = None
    experience_years_min: float | None = Field(default=None, ge=0)
    experience_quote: str | None = None
    shifts_quote: str | None = None
    flags: list[QuotedValue] = []
    requirements: list[str] = Field(default=[], max_length=12)


class FitAssessment(Record):
    """Fit Analyst output."""

    score: float = Field(ge=0, le=100)
    must_have_gaps: list[str] = Field(default=[], max_length=6)
    nice_to_have_gaps: list[str] = Field(default=[], max_length=6)
    concerns: list[str] = Field(default=[], max_length=6)
    notes: str = Field(default="", max_length=600)


Decision = Literal["listed", "rejected", "over_limit", "dropped"]
