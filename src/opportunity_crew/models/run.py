"""Run summary, stored as one row of the run log."""

from __future__ import annotations

from pydantic import AwareDatetime, Field

from opportunity_crew.models.common import Record


class RunReport(Record):
    run_id: str = Field(min_length=1)
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    counts: dict[str, int] = {}
    top_roles: list[str] = []
    problems: list[str] = []
    budget_used: dict[str, int] = {}
    skipped_providers: list[str] = []
