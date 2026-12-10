"""Recruiter tasks, guardrails and the outreach template, with the LLM replaced by a fake."""

from __future__ import annotations

from pathlib import Path

import pytest
from factories import NOW
from test_discovery_agents import FakeRunner

from opportunity_crew.crews.discovery_crew import CrewJudge, RulesOnlyJudge
from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.config import CandidateConfig, LlmConfig, SearchProfile
from opportunity_crew.models.discovery import QuotedValue
from opportunity_crew.models.recruiter import (
    OutreachText,
    RecruiterHit,
    RecruiterLead,
    RecruiterReading,
)
from opportunity_crew.services.config_loader import load_llm_config
from opportunity_crew.services.llm_factory import AGENT_ROLES, TokenMeter
from opportunity_crew.tasks import recruiter_tasks as rt

ROOT = Path(__file__).resolve().parents[2]
HIT = RecruiterHit(
    url="https://www.linkedin.com/posts/nadia-fictional-12ab_hiring-activity-1",
    title="Nadia Fictional on LinkedIn: #hiring",
    description="I am hiring support specialists for Northstar Talent. The roles are open to "
    "candidates in Egypt and across EMEA. Apply via careers@northstar-talent.example.",
    source="linkedin_public_posts",
)
LEAD = RecruiterLead(
    name="Nadia Fictional",
    title="Talent Partner",
    org="Northstar Talent",
    profile_url="https://www.linkedin.com/in/nadia-fictional-12ab",
    status="checked",
    found_by="opportunity-crew/run-test",
    found_at=NOW,
)


@pytest.fixture
def llm_config() -> LlmConfig:
    return load_llm_config(ROOT / "config" / "llm.yaml", env={})


@pytest.fixture
def ctx(candidate: CandidateConfig, registry: FactRegistry, profile) -> rt.OutreachContext:
    return rt.OutreachContext(candidate, registry, profile.style)


def reading(**kw) -> RecruiterReading:
    data = dict(
        is_recruiter=True,
        name="Nadia Fictional",
        org="Northstar Talent",
        region_quote="The roles are open to candidates in Egypt and across EMEA.",
        contact_method="Email stated in the post: careers@northstar-talent.example",
    )
    data.update(kw)
    return RecruiterReading(**data)


# Recruiter Scout guardrail ------------------------------------------------------------------


def test_read_guardrail_accepts_quoted_reading(profile: SearchProfile) -> None:
    ok, value = rt.read_guardrail(HIT.text, profile)(reading())
    assert ok and value.org == "Northstar Talent"
    assert rt.read_guardrail(HIT.text, profile)(RecruiterReading(is_recruiter=False))[0]


@pytest.mark.parametrize(
    "bad",
    [
        reading(name="Nadia F."),  # not copied exactly
        reading(org=""),  # recruiter without an organisation
        reading(org="Northstar Recruitment Ltd"),
        reading(region_quote="Open to candidates worldwide."),  # not in the text
        reading(region_quote="I am hiring support specialists for Northstar Talent."),  # no region
        reading(contact_method="Email nadia@northstar-talent.example"),  # guessed email
        reading(contact_method="Guess her email from the company pattern"),
        reading(contact_method="Log in to LinkedIn and look up her profile"),
        reading(scam_signals=[QuotedValue(value="fee", quote="Pay a fee to apply.")]),
        RecruiterReading(
            is_recruiter=False, scam_signals=[QuotedValue(value="fee", quote="Pay us.")]
        ),
    ],
)
def test_read_guardrail_rejects(profile: SearchProfile, bad: RecruiterReading) -> None:
    ok, message = rt.read_guardrail(HIT.text, profile)(bad)
    assert not ok and isinstance(message, str)


def test_read_inputs_wrap_result_as_data(profile: SearchProfile) -> None:
    inputs = rt.read_inputs(HIT, profile)
    assert inputs["result"].startswith("<search_result_data>")
    assert "guess_email" in inputs["never"] and inputs["region"] == "Egypt"
    assert "{result}" in rt.READ_DESCRIPTION and "Northstar" not in rt.READ_DESCRIPTION


# Outreach Writer guardrail and template -----------------------------------------------------


def test_template_passes_claim_lint(ctx: rt.OutreachContext, profile: SearchProfile) -> None:
    text = rt.outreach_template(LEAD, ctx, "Egypt", profile)
    assert len(text.connection_note) <= rt.NOTE_LIMIT
    assert text.connection_note.startswith("Hi Nadia,")
    assert "remote roles (Egypt)" in text.connection_note
    assert "I am a Technical Support Specialist" in text.message
    assert "Technical Support Specialist" in text.message and "Layla Example" in text.message
    assert rt.lint_problems(ctx.lint_for(LEAD), text.connection_note, text.message) == []
    assert rt.write_guardrail(ctx.lint_for(LEAD), ctx.registry)(text)[0]


@pytest.mark.parametrize(
    ("note", "message", "ids", "problem"),
    [
        ("Hi Nadia, let us connect.", "I have 7 years of experience.", [], "number"),
        ("Hi Nadia, let us connect.", "I am an expert in Salesforce.", [], "tool"),
        ("Hi Nadia — let us connect.", "Hello.", [], "em_dash"),
        ("Hi Nadia, see linkedin.com/in/layla", "Hello.", [], "link"),
        ("Hi Nadia, let us connect.", "Write to layla@other.example", [], "email"),
        ("Hi Nadia, let us connect.", "Hello.", ["no-such-fact"], "unknown fact ids"),
    ],
)
def test_write_guardrail_rejects_unsupported_claims(
    ctx: rt.OutreachContext, note: str, message: str, ids: list[str], problem: str
) -> None:
    text = OutreachText(connection_note=note, message=message, fact_ids=ids)
    ok, err = rt.write_guardrail(ctx.lint_for(LEAD), ctx.registry)(text)
    assert not ok and problem in err


def test_lint_allows_contact_line_and_names(ctx: rt.OutreachContext) -> None:
    lead = LEAD.model_copy(update={"org": "Orbit 360 Talent"})
    text = "Hi Nadia, I enjoyed the Orbit 360 Talent post. Reach me at layla.example@example.com."
    assert rt.lint_problems(ctx.lint_for(lead), text) == []


def test_write_inputs_wrap_facts_and_post(ctx: rt.OutreachContext, profile) -> None:
    inputs = rt.write_inputs(LEAD, HIT, ctx, "Egypt", profile)
    assert inputs["facts"].startswith("<candidate_facts_data>") and "role-1:" in inputs["facts"]
    assert inputs["post"].startswith("<recruiter_post_data>")


# CrewJudge ----------------------------------------------------------------------------------


def test_crew_judge_reads_and_writes(
    llm_config: LlmConfig, profile: SearchProfile, ctx: rt.OutreachContext
) -> None:
    good = OutreachText(
        connection_note="Hi Nadia, I saw your post about roles in Egypt. Glad to connect.",
        message="Hi Nadia, I work in technical support. Best regards, Layla Example",
        fact_ids=["role-1"],
    )
    runner = FakeRunner([reading(), good])
    judge = CrewJudge(llm_config, TokenMeter(cap=1000), runner=runner)
    assert judge.read_recruiter(HIT, profile).name == "Nadia Fictional"
    assert judge.write_outreach(LEAD, HIT, ctx, "Egypt", profile) == good
    roles = [call[0].role for call in runner.calls]
    assert roles == ["Recruiter Scout", "Outreach Writer"]
    assert all(call[0].tools == [] for call in runner.calls)
    assert AGENT_ROLES["recruiter_scout"] == "extraction"
    assert AGENT_ROLES["outreach_writer"] == "writing"


def test_crew_judge_rejects_invented_claims(
    llm_config: LlmConfig, profile: SearchProfile, ctx: rt.OutreachContext
) -> None:
    invented = OutreachText(connection_note="Hi Nadia", message="I know Salesforce well.")
    judge = CrewJudge(llm_config, TokenMeter(cap=1000), runner=FakeRunner([invented]))
    assert judge.write_outreach(LEAD, HIT, ctx, "Egypt", profile) is None
    assert any("outreach_writer output rejected" in p for p in judge.problems)


def test_rules_only_judge_has_no_recruiter_answers(profile, ctx) -> None:
    judge = RulesOnlyJudge()
    assert judge.read_recruiter(HIT, profile) is None
    assert judge.write_outreach(LEAD, HIT, ctx, "Egypt", profile) is None


def test_template_article_and_non_place_region(ctx: rt.OutreachContext, profile) -> None:
    from opportunity_crew.models.candidate import Fact

    facts = [
        Fact(id="r", text="Application Support Analyst at Example", source_section="E", kind="role")
    ]
    other = rt.OutreachContext(ctx.candidate, FactRegistry(facts=facts), ctx.style)
    text = rt.outreach_template(LEAD, other, "Worldwide", profile)
    assert "I am an Application Support Analyst" in text.message
    assert "remote roles (Worldwide)" in text.connection_note
