"""Application tasks, guardrails and the rule-based draft, with the LLM replaced by a fake."""

from __future__ import annotations

from pathlib import Path

import pytest
from factories import make_posting
from test_discovery_agents import FakeRunner

from opportunity_crew.crews.discovery_crew import CrewJudge, RulesOnlyJudge
from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.config import Style
from opportunity_crew.models.package import (
    ClaimCheckReport,
    ClaimIssue,
    CvDraft,
    CvLine,
    CvSection,
)
from opportunity_crew.services.config_loader import load_llm_config
from opportunity_crew.services.llm_factory import AGENT_ROLES, TokenMeter
from opportunity_crew.tasks import application_tasks as at
from opportunity_crew.tools.claim_trace import ClaimTracer

ROOT = Path(__file__).resolve().parents[2]
POSTING = make_posting(requirements=["Zendesk and Salesforce", "SQL for account data"])
JOB_TOOLS = ["Salesforce", "SQL", "Zendesk"]


@pytest.fixture
def tracer(registry: FactRegistry) -> ClaimTracer:
    return ClaimTracer(registry, Style())


def draft(**changes) -> CvDraft:
    data = dict(
        headline=CvLine(text="Technical Support Specialist", fact_ids=["role-1"]),
        summary=CvLine(text="Support specialist who wrote SQL queries.", fact_ids=["skill-1"]),
        sections=[
            CvSection(
                heading="Highlights",
                lines=[CvLine(text="Used Zendesk and Jira for tickets", fact_ids=["tool-1"])],
            )
        ],
        cover_letter=[CvLine(text="I handled 40 tickets a day.", fact_ids=["role-1"])],
    )
    data.update(changes)
    return CvDraft(**data)


def test_rules_draft_traces_clean_and_orders_by_the_ad(registry, tracer) -> None:
    d = at.rules_draft(POSTING, registry, JOB_TOOLS)
    assert d.headline.text == "Technical Support Specialist"
    assert all(tracer.trace(line, JOB_TOOLS).ok for _, line in at.all_lines(d))
    # The two facts that speak to the ad lead the summary; SQL plus "account data" ranks first.
    assert d.summary.fact_ids == ["skill-1", "tool-1"]
    headings = [s.heading for s in d.sections]
    assert headings == ["Experience", "Highlights", "Education", "Languages"]
    assert "(2023 to 2025)" in d.sections[0].lines[0].text
    assert "used Zendesk" in d.cover_letter[1].text
    assert "Salesforce" not in " ".join(line.text for _, line in at.all_lines(d))


def test_tailor_guardrail_accepts_a_traced_draft(tracer) -> None:
    ok, value = at.tailor_guardrail(tracer, JOB_TOOLS)(draft())
    assert ok and isinstance(value, CvDraft)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"summary": CvLine(text="Salesforce admin and SQL writer.", fact_ids=["skill-1"])},
            "Salesforce",
        ),
        (
            {"cover_letter": [CvLine(text="I led 12 engineers.", fact_ids=["role-1"])]},
            "12",
        ),
        ({"headline": CvLine(text="SQL expert", fact_ids=["skill-1"])}, "role fact"),
        (
            {
                "sections": [
                    CvSection(
                        heading="Highlights",
                        lines=[CvLine(text="Used Zendesk", fact_ids=["tool-1"])] * 8,
                    ),
                    CvSection(
                        heading="Skills",
                        lines=[CvLine(text="Wrote SQL queries", fact_ids=["skill-1"])] * 8,
                    ),
                ]
            },
            "one page",
        ),
    ],
)
def test_tailor_guardrail_rejects(tracer, changes: dict, message: str) -> None:
    ok, err = at.tailor_guardrail(tracer, JOB_TOOLS)(draft(**changes))
    assert not ok and message in err


def test_check_guardrail_and_inputs(tracer) -> None:
    lines = [CvLine(text="Used Zendesk", fact_ids=["tool-1"])]
    check = at.check_guardrail(1)
    assert check(ClaimCheckReport(unsupported=[ClaimIssue(index=0, reason="x")]))[0]
    assert not check(ClaimCheckReport(unsupported=[ClaimIssue(index=3, reason="x")]))[0]
    inputs = at.check_inputs(lines, tracer)
    assert inputs["lines"].startswith("<document_lines_data>")
    assert "CITED FACTS: tool-1: Used Zendesk and Jira" in inputs["lines"]


def test_tailor_inputs_wrap_ad_and_facts(registry) -> None:
    inputs = at.tailor_inputs(POSTING, registry, JOB_TOOLS, ["Salesforce"])
    assert inputs["job_ad"].startswith("<job_ad_data>")
    assert (
        inputs["facts"].startswith("<candidate_facts_data>") and "role-1 [role]" in inputs["facts"]
    )
    assert inputs["gaps"] == "Salesforce"
    assert "{facts}" in at.TAILOR_DESCRIPTION and "Northwind" not in at.TAILOR_DESCRIPTION


def test_crew_judge_runs_tailor_and_checker(registry, tracer) -> None:
    llm = load_llm_config(ROOT / "config" / "llm.yaml", env={})
    report = ClaimCheckReport()
    runner = FakeRunner([draft(), report])
    judge = CrewJudge(llm, TokenMeter(cap=10_000), runner=runner)
    assert judge.tailor_cv(POSTING, registry, tracer, JOB_TOOLS, []) == draft()
    assert judge.check_claims([draft().headline], tracer) == report
    assert [c[0].role for c in runner.calls] == ["CV Tailor", "Fact Checker"]
    assert all(c[0].tools == [] for c in runner.calls)
    assert (AGENT_ROLES["cv_tailor"], AGENT_ROLES["fact_checker"]) == ("writing", "checking")


def test_crew_judge_rejects_a_fabricated_draft(registry, tracer) -> None:
    llm = load_llm_config(ROOT / "config" / "llm.yaml", env={})
    bad = draft(summary=CvLine(text="Certified Salesforce admin.", fact_ids=["tool-1"]))
    judge = CrewJudge(llm, TokenMeter(cap=10_000), runner=FakeRunner([bad]))
    assert judge.tailor_cv(POSTING, registry, tracer, JOB_TOOLS, []) is None
    assert any("cv_tailor output rejected" in p for p in judge.problems)


def test_rules_only_judge(registry, tracer) -> None:
    judge = RulesOnlyJudge()
    assert judge.tailor_cv(POSTING, registry, tracer, JOB_TOOLS, []) is None
    assert judge.check_claims([], tracer) is None
