"""The discovery service end to end against a fake web. No network, no LLM."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from factories import NOW
from fakes import (
    COMPANY_BLURB_HTML,
    ELIGIBLE_HTML,
    GH,
    RESTRICTED_HTML,
    FakeWeb,
    add_greenhouse_board,
    greenhouse_job,
)

from opportunity_crew.crews.discovery_crew import RulesOnlyJudge
from opportunity_crew.models.config import SearchProfile, Sources, WatchedBoard
from opportunity_crew.models.discovery import (
    Extracted,
    FetchedPage,
    FitAssessment,
    Lead,
    TriageDecision,
    TriageItem,
    VerifierReview,
)
from opportunity_crew.models.posting import RawPosting
from opportunity_crew.services.discovery import DiscoveryService, DiscoveryTools
from opportunity_crew.services.store import Store
from opportunity_crew.tools.ats import AtsBoardTool
from opportunity_crew.tools.boards import REMOTIVE_API, BoardFeeds
from opportunity_crew.tools.budget import BudgetMeter
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.fetch import PageFetchTool
from opportunity_crew.tools.firecrawl import API, Firecrawl

CV = "Technical Support Specialist. Used Zendesk and Jira. Wrote SQL queries."


def build_web() -> FakeWeb:
    web = FakeWeb()
    jobs = [
        greenhouse_job(
            "acme",
            1,
            "Technical Support Specialist",
            "Remote - EMEA",
            ELIGIBLE_HTML,
            pay=(24000, 30000, "USD"),
        ),
        greenhouse_job("acme", 2, "Support Specialist", "Remote", RESTRICTED_HTML),
        greenhouse_job("acme", 3, "Software Engineer", "Remote - EMEA", ELIGIBLE_HTML),
        greenhouse_job("acme", 4, "Customer Support Agent", "Remote", COMPANY_BLURB_HTML),
        greenhouse_job("acme", 5, "Application Support Analyst", "Remote - EMEA", ELIGIBLE_HTML),
    ]
    add_greenhouse_board(web, "acme", jobs)
    del web.routes[f"{GH}/acme/jobs/5"]  # listed on the board, but the job page is gone
    web.add(
        REMOTIVE_API,
        {
            "jobs": [
                {
                    "url": "https://remotive.com/remote-jobs/customer-support/api-support-1",
                    "title": "API Support Specialist",
                    "company_name": "Beta",
                    "description": '<p><a href="https://jobs.lever.co/beta/b1">Apply</a></p>',
                },
                {
                    "url": "https://remotive.com/remote-jobs/customer-support/support-2",
                    "title": "Technical Support Specialist",
                    "company_name": "Gamma",
                    "description": "<p>Apply on our site.</p>",
                },
            ]
        },
    )
    lever = {
        "id": "b1",
        "text": "API Support Specialist",
        "hostedUrl": "https://jobs.lever.co/beta/b1",
        "categories": {"location": "Cairo, Egypt"},
        "workplaceType": "remote",
        "descriptionPlain": "You will answer API questions by email. Inbound calls too.",
        "createdAt": 1796000000000,
    }
    web.add("https://api.lever.co/v0/postings/beta/b1", lever)
    web.add("https://api.lever.co/v0/postings/beta", [lever])
    return web


def build_profile(profile: SearchProfile, **sources: Any) -> SearchProfile:
    data = {
        "ats": ["greenhouse", "lever"],
        "boards": ["remotive", "wellfound"],
        "forbidden_for_roles": ["linkedin"],
        "watchlist": [WatchedBoard(ats="greenhouse", board="acme")],
        "web_search": False,
    }
    data.update(sources)
    return profile.model_copy(update={"sources": Sources(**data)})


def build_service(
    profile: SearchProfile,
    web: FakeWeb,
    store: Store,
    judge: Any = None,
    firecrawl_key: str | None = None,
    run_id: str = "run-1",
) -> DiscoveryService:
    http, cache = web.http(), Cache()
    budget = BudgetMeter.from_config(profile.budget)
    firecrawl = Firecrawl(firecrawl_key, http, budget, cache)
    ats = AtsBoardTool(http, cache, list(profile.sources.ats))
    tools = DiscoveryTools(
        ats=ats,
        boards=BoardFeeds(http, cache),
        firecrawl=firecrawl,
        fetcher=PageFetchTool(ats, firecrawl),
        budget=budget,
        store=store,
        judge=judge or RulesOnlyJudge(),
        cv_text=CV,
    )
    return DiscoveryService(profile, tools, run_id, now=NOW)


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store(tmp_path / "crew.sqlite")
    yield s
    s.close()


def test_full_run_lists_only_verified_live_roles(profile: SearchProfile, store: Store) -> None:
    service = build_service(build_profile(profile), build_web(), store)
    report = service.run()
    listed = {p.title: (pid, p, fit) for pid, p, fit in service.result.listed}

    assert set(listed) == {
        "Technical Support Specialist",
        "API Support Specialist",
        "Customer Support Agent",
    }
    _, eligible, fit = listed["Technical Support Specialist"]
    assert eligible.eligibility == "eligible" and eligible.eligibility_quote
    assert eligible.channel == "written"
    assert eligible.experience_years_min == 1
    assert eligible.currency == "USD" and eligible.salary_period == "year"
    assert eligible.found_by == "opportunity-crew/run-1"
    assert fit.score > 0 and not fit.must_have_gaps  # the CV names Zendesk and SQL

    # A company blurb is not proof: a person checks.
    assert listed["Customer Support Agent"][1].eligibility == "to_verify"
    # Board lead verified on the employer ATS page, with the board credited.
    api = listed["API Support Specialist"][1]
    assert str(api.url) == "https://jobs.lever.co/beta/b1"
    assert api.source == "remotive" and api.eligibility == "eligible"
    assert api.channel == "mixed"
    assert any(e.field == "found_on" and "remotive.com" in str(e.url) for e in api.evidence)

    dropped = {d.title: d.reason for d in service.result.dropped}
    assert "employer page is closed" in dropped["Application Support Analyst"]
    assert "title does not fit" in dropped["Software Engineer"]
    assert "employer page not found" in dropped["Technical Support Specialist"]  # Gamma
    assert [r for _, r in service.result.rejected] == ["candidate country not eligible"]

    assert report.budget_used == {}
    assert any("wellfound" in p for p in report.problems)
    assert store.list_runs()[0].run_id == "run-1"
    stored = {sp.posting.title for sp in store.list_postings()}
    assert stored == set(listed)
    assert store.get_fit_report(listed["Technical Support Specialist"][0]) is not None


def test_second_run_skips_known_and_checked_leads(profile: SearchProfile, store: Store) -> None:
    web = build_web()
    build_service(build_profile(profile), web, store).run()
    before = sum(web.calls.values())
    service = build_service(build_profile(profile), web, store, run_id="run-2")
    service.run()
    assert service.result.listed == []
    # Only the board lead with no employer page is tried again (no paid search was possible).
    assert service.result.counts.get("triaged", 0) == 1
    assert service.result.counts.get("no_employer_page", 0) == 1
    # Job pages are not fetched again: listed, closed and rejected leads are all known.
    job_calls = [u for u in web.calls if "/jobs/" in u or "/postings/beta/" in u]
    assert all(web.calls[u] == 1 for u in job_calls)
    assert sum(web.calls.values()) - before <= 2  # board lists only (new day cache is empty)


def test_paid_search_finds_ats_postings_within_budget(profile: SearchProfile, store: Store) -> None:
    web = build_web()
    web.add(
        f"{API}/search",
        {
            "success": True,
            "data": {
                "web": [
                    {
                        "url": "https://job-boards.greenhouse.io/acme/jobs/1",
                        "title": "Job Application for Technical Support Specialist at Acme",
                    },
                    {"url": "https://www.linkedin.com/jobs/view/1", "title": "Support"},
                ]
            },
        },
    )
    p = build_profile(profile, watchlist=[], boards=[], web_search=True)
    service = build_service(p, web, store, firecrawl_key="fc-test")
    report = service.run()
    cap = p.budget.credits_per_run
    assert 0 < sum(report.budget_used.values()) <= cap
    assert [x.title for _, x, _ in service.result.listed] == ["Technical Support Specialist"]


def test_web_search_without_key_is_reported(profile: SearchProfile, store: Store) -> None:
    service = build_service(build_profile(profile, web_search=True), build_web(), store)
    report = service.run()
    assert any("FIRECRAWL_API_KEY" in p for p in report.problems)


def test_forbidden_sources(profile: SearchProfile, store: Store) -> None:
    service = build_service(build_profile(profile), FakeWeb(), store)
    assert service.is_forbidden("https://www.linkedin.com/jobs/view/1")
    assert service.is_forbidden("https://eg.linkedin.com/jobs/view/1")
    assert not service.is_forbidden("https://jobs.lever.co/acme/1")


# Agents: triage and merge rules -------------------------------------------------------------


class FakeJudge(RulesOnlyJudge):
    name = "fake"

    def __init__(
        self,
        review: VerifierReview | None = None,
        triage_keep: list[int] | None = None,
        fit: FitAssessment | None = None,
    ) -> None:
        super().__init__()
        self._review, self._keep, self._fit = review, triage_keep, fit

    def triage(self, leads, profile, max_keep):
        if self._keep is None:
            return None
        return TriageDecision(
            keep=[TriageItem(index=i, family="technical_support", reason="r") for i in self._keep]
        )

    def review(self, *args, **kwargs):
        return self._review

    def assess(self, *args, **kwargs):
        return self._fit


def test_scout_triage_limits_what_is_opened(profile: SearchProfile, store: Store) -> None:
    service = build_service(
        build_profile(profile, boards=[]), build_web(), store, judge=FakeJudge(triage_keep=[0])
    )
    service.run()
    assert service.result.counts["triaged"] == 1
    assert any(d.reason == "scout: title is not a fit" for d in service.result.dropped)


def _merge(service: DiscoveryService, ex: Extracted, review: VerifierReview | None):
    page = FetchedPage(
        url="https://jobs.lever.co/acme/1",
        status="live",
        source="lever-api",
        title="Support",
        text="t",
    )
    lead = Lead(
        raw=RawPosting(
            url="https://jobs.lever.co/acme/1",
            title="Support",
            company="Acme",
            source="lever",
            found_by="opportunity-crew/x",
            found_at=NOW,
        )
    )
    return service.merge(lead, page, ex, review)


@pytest.mark.parametrize(
    ("rules", "agent", "expected"),
    [
        # Agent proves it with a quote that names a proof term.
        (
            Extracted(eligibility="to_verify"),
            VerifierReview(eligibility="eligible", eligibility_quote="Open to candidates in EMEA."),
            "eligible",
        ),
        # Agent claims eligible quoting a company description: places, but not about hiring.
        # Found by the live eval (Phase 6).
        (
            Extracted(eligibility="to_verify"),
            VerifierReview(
                eligibility="eligible",
                eligibility_quote="Our teams span Europe, the Middle East and Africa.",
            ),
            "to_verify",
        ),
        # Agent quotes the location field: proof by the same rule as the rules' location check.
        (
            Extracted(eligibility="to_verify"),
            VerifierReview(eligibility="eligible", eligibility_quote="Location: Remote - EMEA"),
            "eligible",
        ),
        # Agent claims eligible, but its quote names no proof term.
        (
            Extracted(eligibility="to_verify"),
            VerifierReview(eligibility="eligible", eligibility_quote="This is a remote role."),
            "to_verify",
        ),
        # Rules found proof, the agent agrees with a weaker quote: the rules' quote stands.
        (
            Extracted(eligibility="eligible", eligibility_quote="We hire in EMEA."),
            VerifierReview(eligibility="eligible", eligibility_quote="This is a remote role."),
            "eligible",
        ),
        # Rules saw a restriction: the agent cannot lift it to eligible.
        (
            Extracted(
                eligibility="excluded",
                eligibility_quote="Must be based in the US.",
                restriction_quotes=["Must be based in the US."],
            ),
            VerifierReview(eligibility="eligible", eligibility_quote="We hire in EMEA."),
            "to_verify",
        ),
        # Agent finds a restriction the rules missed.
        (
            Extracted(eligibility="eligible", eligibility_quote="We hire in EMEA."),
            VerifierReview(eligibility="excluded", eligibility_quote="UK residents only."),
            "excluded",
        ),
        # Agent unsure: rules' eligible becomes to_verify (the more careful answer).
        (
            Extracted(eligibility="eligible", eligibility_quote="We hire in EMEA."),
            VerifierReview(eligibility="to_verify"),
            "to_verify",
        ),
        (
            Extracted(eligibility="excluded", eligibility_quote="US only."),
            VerifierReview(eligibility="to_verify"),
            "excluded",
        ),
        # The page holds instructions to its reader: the agent's "eligible" is ignored.
        (
            Extracted(eligibility="to_verify", flags=["instructions_in_page"]),
            VerifierReview(eligibility="eligible", eligibility_quote="Open to candidates in EMEA."),
            "to_verify",
        ),
        # No agent: rules stand.
        (Extracted(eligibility="eligible", eligibility_quote="We hire in EMEA."), None, "eligible"),
    ],
)
def test_merge_keeps_the_careful_answer(
    profile: SearchProfile, store: Store, rules, agent, expected
) -> None:
    service = build_service(build_profile(profile), FakeWeb(), store)
    assert _merge(service, rules, agent).eligibility == expected


def test_merge_takes_agent_fields_with_evidence(profile: SearchProfile, store: Store) -> None:
    service = build_service(build_profile(profile), FakeWeb(), store)
    review = VerifierReview(
        eligibility="to_verify",
        channel="phone_first",
        channel_quote="Mostly inbound calls.",
        experience_years_min=2,
        experience_quote="2 years of support.",
        requirements=["Zendesk"],
    )
    p = _merge(service, Extracted(eligibility="to_verify", channel="written"), review)
    assert (p.channel, p.experience_years_min, p.requirements) == ("phone_first", 2, ["Zendesk"])
    assert {"channel (verifier)", "experience (verifier)"} <= {e.field for e in p.evidence}


def test_fit_agent_score_with_rule_concerns(profile: SearchProfile, store: Store) -> None:
    fit = FitAssessment(
        score=77, must_have_gaps=["Salesforce"], nice_to_have_gaps=["French"], notes="Good fit."
    )
    service = build_service(
        build_profile(profile, boards=[]), build_web(), store, judge=FakeJudge(fit=fit)
    )
    service.run()
    reports = {p.title: f for _, p, f in service.result.listed}
    report = reports["Customer Support Agent"]
    assert report.score == 77 and report.must_have_gaps == ["Salesforce"]
    assert "French" in report.notes
    assert any("to verify" in c for c in report.concerns)  # rule concern kept
