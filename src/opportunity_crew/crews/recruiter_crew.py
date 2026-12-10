"""Recruiter Crew: Recruiter Scout and Outreach Writer, as one-task crews.

CrewJudge (discovery_crew.py) mixes in RecruiterCrew, so one judge object serves the whole run:
one token cap and one problem list. None from a method means "use the rules or template".
"""

from __future__ import annotations

from typing import Any, Protocol

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.recruiter import (
    OutreachText,
    RecruiterHit,
    RecruiterLead,
    RecruiterReading,
)
from opportunity_crew.tasks import recruiter_tasks as rt


class RecruiterJudge(Protocol):
    """What the recruiter service asks of agents."""

    name: str
    problems: list[str]

    def read_recruiter(
        self, hit: RecruiterHit, profile: SearchProfile
    ) -> RecruiterReading | None: ...

    def write_outreach(
        self,
        lead: RecruiterLead,
        hit: RecruiterHit,
        ctx: rt.OutreachContext,
        region: str,
        profile: SearchProfile,
    ) -> OutreachText | None: ...


class RecruiterCrew:
    """Agent calls for the recruiter step. Needs the host class's `_run`."""

    _run: Any

    def read_recruiter(self, hit: RecruiterHit, profile: SearchProfile) -> RecruiterReading | None:
        return self._run(
            "recruiter_scout",
            rt.READ_DESCRIPTION,
            "Whether this is a recruiter for the region, with name, organisation and quotes.",
            RecruiterReading,
            rt.read_guardrail(hit.text, profile),
            rt.read_inputs(hit, profile),
        )

    def write_outreach(
        self,
        lead: RecruiterLead,
        hit: RecruiterHit,
        ctx: rt.OutreachContext,
        region: str,
        profile: SearchProfile,
    ) -> OutreachText | None:
        return self._run(
            "outreach_writer",
            rt.WRITE_DESCRIPTION,
            "A connection note of at most 300 characters, a short message and the fact ids used.",
            OutreachText,
            rt.write_guardrail(ctx.lint_for(lead), ctx.registry),
            rt.write_inputs(lead, hit, ctx, region, profile),
        )
