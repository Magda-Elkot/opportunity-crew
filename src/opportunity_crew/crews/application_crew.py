"""Application Crew: CV Tailor and Fact Checker, as one-task crews.

CrewJudge (discovery_crew.py) mixes in ApplicationCrew. None from a method means "use the
rule-based draft" (tailor) or "the Fact Checker did not run" (check).
"""

from __future__ import annotations

from typing import Any, Protocol

from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.package import ClaimCheckReport, CvDraft, CvLine
from opportunity_crew.models.posting import VerifiedPosting
from opportunity_crew.tasks import application_tasks as at
from opportunity_crew.tools.claim_trace import ClaimTracer


class ApplicationJudge(Protocol):
    name: str
    problems: list[str]

    def tailor_cv(
        self,
        posting: VerifiedPosting,
        registry: FactRegistry,
        tracer: ClaimTracer,
        job_tools: list[str],
        gaps: list[str],
    ) -> CvDraft | None: ...

    def check_claims(self, lines: list[CvLine], tracer: ClaimTracer) -> ClaimCheckReport | None: ...


class ApplicationCrew:
    """Agent calls for the application step. Needs the host class's `_run`."""

    _run: Any

    def tailor_cv(
        self,
        posting: VerifiedPosting,
        registry: FactRegistry,
        tracer: ClaimTracer,
        job_tools: list[str],
        gaps: list[str],
    ) -> CvDraft | None:
        return self._run(
            "cv_tailor",
            at.TAILOR_DESCRIPTION,
            "A CV draft and cover letter body in which every line cites its fact ids.",
            CvDraft,
            at.tailor_guardrail(tracer, job_tools),
            at.tailor_inputs(posting, registry, job_tools, gaps),
        )

    def check_claims(self, lines: list[CvLine], tracer: ClaimTracer) -> ClaimCheckReport | None:
        return self._run(
            "fact_checker",
            at.CHECK_DESCRIPTION,
            "The numbers of unsupported lines, each with a reason; empty if all are supported.",
            ClaimCheckReport,
            at.check_guardrail(len(lines)),
            at.check_inputs(lines, tracer),
        )
