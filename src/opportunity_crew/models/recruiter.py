"""Recruiter leads and outreach drafts. Public professional data only."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, HttpUrl

from opportunity_crew.models.common import Provenance, Record
from opportunity_crew.models.config import RecruiterSource
from opportunity_crew.models.discovery import QuotedValue
from opportunity_crew.models.posting import Evidence

RecruiterStatus = Literal["new", "checked", "rejected", "contacted"]
"""new: a person still verifies; checked: public checks passed; rejected: fee or scam signals;
contacted: set by a person only."""


class RecruiterChecks(Record):
    """Public signals, not proof. None means the check found nothing either way."""

    person_real: bool | None = None
    org_real: bool | None = None
    charges_candidates: bool | None = None
    scam_signals: list[str] = []
    org_website: HttpUrl | None = None
    notes: str = ""


class RecruiterLead(Provenance):
    name: str = Field(min_length=1)
    title: str = ""
    org: str = Field(min_length=1)
    profile_url: HttpUrl
    source_url: HttpUrl | None = Field(
        default=None, description="The public post or page the recruiter was found on"
    )
    contact_method: str = ""
    why_relevant: str = ""
    checks: RecruiterChecks = RecruiterChecks()
    evidence: list[Evidence] = []
    status: RecruiterStatus = "new"


class OutreachDraft(Provenance):
    """A draft for a person to edit and send from their own account. Never sent by the system."""

    recruiter_id: int
    connection_note: str = Field(min_length=1, max_length=300)
    message: str = Field(min_length=1)
    attachments: list[str] = []
    written_by: Literal["agent", "template"] = "template"


class RecruiterHit(Record):
    """One search result. Its title and description are all the system reads of the page."""

    url: str
    title: str = ""
    description: str = ""
    source: RecruiterSource
    query: str = ""

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.description}".strip()


class RecruiterReading(Record):
    """Recruiter Scout output, and the rule-based reading in the same shape."""

    is_recruiter: bool = Field(
        description="true only for a named person who hires or places candidates in the region"
    )
    name: str = Field(default="", description="Copied exactly from the result")
    title: str = Field(default="", description="Their job title, if stated")
    org: str = Field(default="", description="Their company or agency, copied exactly")
    region_quote: str | None = Field(
        default=None, description="Exact quote that names the target region"
    )
    why_relevant: str = Field(default="", max_length=300)
    contact_method: str = Field(default="", max_length=200)
    scam_signals: list[QuotedValue] = Field(default=[], max_length=6)
    reason: str = Field(default="", max_length=200, description="Why it is or is not a recruiter")


class OutreachText(Record):
    """Outreach Writer output."""

    connection_note: str = Field(max_length=300, description="At most 300 characters")
    message: str = Field(max_length=1500)
    fact_ids: list[str] = Field(default=[], description="Ids of the facts the text uses")
