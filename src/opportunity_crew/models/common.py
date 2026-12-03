"""Shared pieces for stored records."""

from __future__ import annotations

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

SYSTEM_FOUND_BY_PREFIX = "opportunity-crew/"
"""Records whose found_by starts with this were found by this system."""


class Record(BaseModel):
    """Base for records passed between agents and tools."""

    model_config = ConfigDict(extra="forbid")


class Provenance(Record):
    """Who found a record and when. Every stored record carries it."""

    found_by: str = Field(min_length=1, description="Agent or run id, e.g. opportunity-crew/run-12")
    found_at: AwareDatetime

    @property
    def found_by_system(self) -> bool:
        return self.found_by.startswith(SYSTEM_FOUND_BY_PREFIX)
