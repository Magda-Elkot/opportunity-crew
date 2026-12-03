"""Job posting contracts, from raw search hit to verified, scored posting."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, HttpUrl, model_validator

from opportunity_crew.models.common import Provenance, Record
from opportunity_crew.models.config import Channel, Eligibility, PayPeriod

PostingStatus = Literal["live", "closed", "unreachable"]


class Evidence(Record):
    """An exact quote from the employer page that supports one field."""

    field: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    url: HttpUrl


class RawPosting(Provenance):
    url: HttpUrl
    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    source: str = Field(min_length=1, description="Provider or board name")


class VerifiedPosting(Provenance):
    url: HttpUrl
    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    source: str = Field(min_length=1)
    status: PostingStatus
    posted_at: AwareDatetime | None = None
    posted_or_fresh_evidence: str | None = None
    eligibility: Eligibility = "to_verify"
    eligibility_quote: str | None = None
    employment_type: str | None = None
    experience_required: str | None = None
    experience_years_min: float | None = Field(default=None, ge=0)
    channel: Channel | None = None
    shifts: str | None = None
    salary_text: str | None = None
    salary_min: float | None = Field(default=None, ge=0)
    salary_max: float | None = Field(default=None, ge=0)
    salary_period: PayPeriod | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    flags: list[str] = []
    requirements: list[str] = []
    evidence: list[Evidence] = []

    @model_validator(mode="after")
    def _eligible_needs_quote(self) -> VerifiedPosting:
        # Guardrail: "eligible" is only allowed with a quote that proves it.
        if self.eligibility == "eligible" and not (self.eligibility_quote or "").strip():
            raise ValueError("eligibility 'eligible' requires eligibility_quote")
        return self


class FitReport(Record):
    posting_id: int
    score: float = Field(ge=0, le=100)
    must_have_gaps: list[str] = []
    concerns: list[str] = []
    notes: str = ""
