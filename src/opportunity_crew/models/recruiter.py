"""Recruiter leads and outreach drafts. Public professional data only."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, HttpUrl

from opportunity_crew.models.common import Provenance, Record


class RecruiterChecks(Record):
    person_real: bool | None = None
    org_real: bool | None = None
    charges_candidates: bool | None = None
    scam_signals: list[str] = []


class RecruiterLead(Provenance):
    name: str = Field(min_length=1)
    title: str = ""
    org: str = Field(min_length=1)
    profile_url: HttpUrl
    contact_method: str = ""
    why_relevant: str = ""
    checks: RecruiterChecks = RecruiterChecks()
    status: Literal["new", "checked", "rejected", "contacted"] = "new"


class OutreachDraft(Record):
    recruiter_id: int
    connection_note: str = Field(max_length=300)
    message: str
    attachments: list[str] = []
