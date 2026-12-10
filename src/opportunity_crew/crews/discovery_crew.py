"""Discovery Crew: Scout, Verifier and Fit Analyst, as one-task crews the flow calls in turn.

CrewJudge also runs the Recruiter and Application Crew agents (recruiter_crew.py,
application_crew.py), so a run has one judge.

Each method returns the agent's validated output, or None when the agent cannot run (no
model configured, token cap reached, or an error). None never means "make something up":
the service then keeps the rule-based result and records the problem.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

from opportunity_crew.agents import (
    cv_tailor,
    fact_checker,
    fit_analyst,
    outreach_writer,
    recruiter_scout,
    scout,
    verifier,
)
from opportunity_crew.crews.application_crew import ApplicationCrew
from opportunity_crew.crews.recruiter_crew import RecruiterCrew
from opportunity_crew.models.config import LlmConfig, SearchProfile
from opportunity_crew.models.discovery import (
    Extracted,
    FitAssessment,
    Lead,
    TriageDecision,
    VerifierReview,
)
from opportunity_crew.models.posting import VerifiedPosting
from opportunity_crew.services.llm_factory import AGENT_ROLES, TokenMeter, build_llm
from opportunity_crew.tasks import discovery_tasks as t

log = logging.getLogger(__name__)


class Judge(Protocol):
    """What the discovery service asks of agents."""

    name: str
    problems: list[str]

    def triage(
        self, leads: list[Lead], profile: SearchProfile, max_keep: int
    ) -> TriageDecision | None: ...

    def review(
        self, title: str, company: str, text: str, extracted: Extracted, profile: SearchProfile
    ) -> VerifierReview | None: ...

    def assess(
        self, posting: VerifiedPosting, cv_text: str, profile: SearchProfile
    ) -> FitAssessment | None: ...


class RulesOnlyJudge:
    """No agents: every decision comes from the deterministic tools. Used offline and in tests."""

    name = "rules"

    def __init__(self) -> None:
        self.problems: list[str] = []

    def triage(self, leads: list[Lead], profile: SearchProfile, max_keep: int) -> None:
        return None

    def review(self, *args: Any, **kwargs: Any) -> None:
        return None

    def assess(self, *args: Any, **kwargs: Any) -> None:
        return None

    def read_recruiter(self, *args: Any, **kwargs: Any) -> None:
        return None

    def write_outreach(self, *args: Any, **kwargs: Any) -> None:
        return None

    def tailor_cv(self, *args: Any, **kwargs: Any) -> None:
        return None

    def check_claims(self, *args: Any, **kwargs: Any) -> None:
        return None


CrewRunner = Callable[[Any, Any, dict[str, str]], tuple[Any, int]]


def run_one_task_crew(agent: Any, task: Any, inputs: dict[str, str]) -> tuple[Any, int]:
    """Kick off a crew of one agent and one task. Returns (pydantic output, total tokens)."""
    from crewai import Crew, Process

    crew = Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False)
    out = crew.kickoff(inputs=inputs)
    tokens = getattr(getattr(out, "token_usage", None), "total_tokens", 0) or 0
    return out.pydantic, int(tokens)


class CrewJudge(RecruiterCrew, ApplicationCrew):
    """Agents backed by the LLMs in config/llm.yaml, for every crew."""

    name = "crew"

    def __init__(
        self,
        llm_config: LlmConfig,
        tokens: TokenMeter,
        runner: CrewRunner = run_one_task_crew,
        llm_builder: Callable[[Any], Any] = build_llm,
    ) -> None:
        self.llm_config = llm_config
        self.tokens = tokens
        self.runner = runner
        self.problems: list[str] = []
        self._llm_builder = llm_builder

    def _agent(self, name: str) -> Any:
        """A new agent with a new LLM for every task.

        CrewAI reports token usage summed over the life of an LLM object, so a reused agent
        would report every earlier call again and the token cap would be reached too early.
        """
        role = self.llm_config.roles[AGENT_ROLES[name]]
        builder = {
            "scout": scout.build,
            "verifier": verifier.build,
            "fit_analyst": fit_analyst.build,
            "recruiter_scout": recruiter_scout.build,
            "outreach_writer": outreach_writer.build,
            "cv_tailor": cv_tailor.build,
            "fact_checker": fact_checker.build,
        }
        return builder[name](self._llm_builder(role))

    def _run(
        self,
        agent_name: str,
        description: str,
        expected: str,
        model: type,
        guardrail: t.Guardrail,
        inputs: dict[str, str],
    ) -> Any:
        if self.tokens.exhausted:
            self.problems.append(f"token cap reached; {agent_name} skipped, rules used")
            return None
        from crewai import Task

        agent = self._agent(agent_name)
        task = Task(
            description=description,
            expected_output=expected,
            agent=agent,
            output_pydantic=model,
            guardrail=guardrail,
            guardrail_max_retries=t.MAX_RETRIES,
        )
        try:
            result, tokens = self.runner(agent, task, inputs)
        except Exception as exc:  # an agent failure must not stop the run
            log.warning("%s failed: %s", agent_name, exc)
            self.problems.append(f"{agent_name} failed ({type(exc).__name__}); rules used")
            return None
        self.tokens.add(agent_name, tokens)
        ok, value = guardrail(result)
        if not ok:
            self.problems.append(f"{agent_name} output rejected ({value}); rules used")
            return None
        return value

    def triage(
        self, leads: list[Lead], profile: SearchProfile, max_keep: int
    ) -> TriageDecision | None:
        families = {f.name for f in profile.role_families}
        return self._run(
            "scout",
            t.TRIAGE_DESCRIPTION,
            "The indexes of the leads to keep, best first, each with its role family and reason.",
            TriageDecision,
            t.triage_guardrail(len(leads), families, max_keep),
            t.triage_inputs(leads, profile, max_keep),
        )

    def review(
        self, title: str, company: str, text: str, extracted: Extracted, profile: SearchProfile
    ) -> VerifierReview | None:
        return self._run(
            "verifier",
            t.REVIEW_DESCRIPTION,
            "Eligibility, channel, experience, shifts and flags, each with an exact quote.",
            VerifierReview,
            t.review_guardrail(text, profile),
            t.review_inputs(title, company, text, extracted, profile),
        )

    def assess(
        self, posting: VerifiedPosting, cv_text: str, profile: SearchProfile
    ) -> FitAssessment | None:
        return self._run(
            "fit_analyst",
            t.FIT_DESCRIPTION,
            "A fit score from 0 to 100, gaps and concerns.",
            FitAssessment,
            t.fit_guardrail(),
            t.fit_inputs(posting, cv_text, profile),
        )
