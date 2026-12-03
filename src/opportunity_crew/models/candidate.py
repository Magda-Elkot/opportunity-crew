"""Candidate profile and the fact registry that limits what documents may claim."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from opportunity_crew.models.common import Record
from opportunity_crew.models.config import Contact

FactKind = Literal["skill", "role", "tool", "education", "result", "certification", "language"]


class CandidateProfile(Record):
    name: str
    location: str
    contact: Contact
    summary: str = ""
    skills: list[str] = []
    roles: list[str] = []
    education: list[str] = []
    certifications: list[str] = []


class Fact(Record):
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    source_section: str = Field(min_length=1)
    dates: str | None = None
    kind: FactKind


class FactRegistry(Record):
    """Facts taken from the master CV. A person confirms the registry once."""

    confirmed: bool = False
    facts: list[Fact] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> FactRegistry:
        ids = [f.id for f in self.facts]
        if len(ids) != len(set(ids)):
            raise ValueError("fact ids must be unique")
        return self

    def corpus(self) -> str:
        """All fact text and dates, used for claim checks."""
        return "\n".join(f"{f.text} {f.dates or ''}" for f in self.facts)
