from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fakes import ELIGIBLE_HTML, GH, FakeWeb, add_greenhouse_board, greenhouse_job

from opportunity_crew.models.common import Provenance
from opportunity_crew.tools.ats import AtsBoardTool, AtsRef, parse_ats_url
from opportunity_crew.tools.boards import REMOTE_OK_API, REMOTIVE_API, BoardFeeds
from opportunity_crew.tools.cache import Cache

PROV = Provenance(found_by="opportunity-crew/run-test", found_at=datetime(2026, 12, 3, tzinfo=UTC))
VENDORS = ["greenhouse", "lever", "ashby", "workable", "teamtailor"]


@pytest.mark.parametrize(
    ("url", "ref"),
    [
        (
            "https://job-boards.greenhouse.io/acme/jobs/123?gh_src=x",
            AtsRef("greenhouse", "acme", "123"),
        ),
        ("https://boards.eu.greenhouse.io/acme/jobs/9", AtsRef("greenhouse", "acme", "9")),
        (
            "https://boards.greenhouse.io/embed/job_app?for=acme&token=55",
            AtsRef("greenhouse", "acme", "55"),
        ),
        ("https://jobs.lever.co/acme/abc-1/apply", AtsRef("lever", "acme", "abc-1")),
        ("https://jobs.eu.lever.co/acme/abc-2", AtsRef("lever", "acme", "abc-2", "eu")),
        ("https://jobs.ashbyhq.com/Acme/uuid-1", AtsRef("ashby", "Acme", "uuid-1")),
        ("https://apply.workable.com/acme/j/AB12CD/", AtsRef("workable", "acme", "AB12CD")),
        ("https://acme.com/careers/123", None),
        ("https://job-boards.greenhouse.io/acme", None),
    ],
)
def test_parse_ats_url(url: str, ref: AtsRef | None) -> None:
    assert parse_ats_url(url) == ref


def _tool(web: FakeWeb) -> AtsBoardTool:
    return AtsBoardTool(web.http(), Cache(), VENDORS)


def test_unsupported_vendors_are_reported() -> None:
    tool = _tool(FakeWeb())
    assert tool.unsupported == ["teamtailor"]
    assert not tool.supports(AtsRef("teamtailor", "a", "1"))


def test_greenhouse_live_closed_unreachable() -> None:
    web = FakeWeb()
    job = greenhouse_job(
        "acme", 1, "Support Specialist", "Remote - EMEA", ELIGIBLE_HTML, pay=(20000, 30000, "USD")
    )
    add_greenhouse_board(web, "acme", [job])
    tool = _tool(web)
    live = tool.fetch(AtsRef("greenhouse", "acme", "1"))
    assert live.status == "live"
    assert live.location == "Remote - EMEA"
    assert "We hire anywhere in EMEA" in live.text
    assert (live.salary_min, live.salary_max, live.currency) == (20000, 30000, "USD")
    assert live.salary_text == "USD 20,000 to 30,000 (Base salary)"
    assert live.posted_at is not None and live.posted_at.tzinfo is not None
    # The board answers but the job is gone: closed.
    assert tool.fetch(AtsRef("greenhouse", "acme", "2")).status == "closed"
    # The board itself does not answer: unreachable, never closed.
    gone = tool.fetch(AtsRef("greenhouse", "nosuchboard", "3"))
    assert gone.status == "unreachable"
    assert gone.problem


def test_greenhouse_server_error_is_unreachable() -> None:
    web = FakeWeb()
    web.add(f"{GH}/acme/jobs/1", {"error": "boom"}, status=500)
    assert _tool(web).fetch(AtsRef("greenhouse", "acme", "1")).status == "unreachable"


def test_lever_page_and_closed() -> None:
    web = FakeWeb()
    posting = {
        "id": "abc",
        "text": "Support Specialist",
        "hostedUrl": "https://jobs.lever.co/acme/abc",
        "categories": {"location": "Cairo, Egypt", "commitment": "Full-time"},
        "workplaceType": "remote",
        "descriptionPlain": "You will answer tickets.",
        "lists": [{"text": "Requirements", "content": "<li>Zendesk</li>"}],
        "createdAt": 1796000000000,
        "salaryRange": {
            "min": 1000,
            "max": 1500,
            "currency": "USD",
            "interval": "per-month-salary",
        },
    }
    web.add("https://api.lever.co/v0/postings/acme/abc", posting)
    web.add("https://api.lever.co/v0/postings/acme", [posting])
    tool = _tool(web)
    page = tool.fetch(AtsRef("lever", "acme", "abc"))
    assert page.status == "live"
    assert page.location == "Cairo, Egypt (remote)"
    assert "- Zendesk" in page.text
    assert (page.salary_period, page.employment_type) == ("month", "Full-time")
    assert tool.fetch(AtsRef("lever", "acme", "zzz")).status == "closed"


def test_ashby_and_workable_find_job_on_board() -> None:
    web = FakeWeb()
    web.add(
        "https://api.ashbyhq.com/posting-api/job-board/acme",
        {
            "jobs": [
                {
                    "id": "u1",
                    "title": "Support Specialist",
                    "location": "Remote - EMEA",
                    "jobUrl": "https://jobs.ashbyhq.com/acme/u1",
                    "isListed": True,
                    "descriptionHtml": "<p>Hello</p>",
                    "publishedAt": "2026-12-01T00:00:00Z",
                    "compensation": {"compensationTierSummary": "$2K - $3K per month"},
                }
            ]
        },
    )
    web.add(
        "https://apply.workable.com/api/v1/widget/accounts/acme",
        {
            "name": "Acme",
            "jobs": [
                {
                    "shortcode": "AB12",
                    "title": "Support Agent",
                    "country": "Egypt",
                    "telecommuting": True,
                    "description": "<p>Hi</p>",
                    "published_on": "2026-12-01",
                }
            ],
        },
    )
    tool = _tool(web)
    ashby = tool.fetch(AtsRef("ashby", "acme", "U1"))
    assert ashby.status == "live" and ashby.salary_text == "$2K - $3K per month"
    assert tool.fetch(AtsRef("ashby", "acme", "u2")).status == "closed"
    work = tool.fetch(AtsRef("workable", "acme", "AB12"))
    assert work.status == "live" and work.location == "Egypt (remote)"
    assert work.url == "https://apply.workable.com/acme/j/AB12"


def test_list_board_and_daily_cache() -> None:
    web = FakeWeb()
    add_greenhouse_board(web, "acme", [greenhouse_job("acme", 1, "Support", "Remote", "")])
    tool = _tool(web)
    leads = tool.list_board("greenhouse", "acme", PROV)
    assert leads is not None and leads[0].raw.source == "greenhouse"
    assert leads[0].raw.found_by == PROV.found_by
    tool.list_board("greenhouse", "acme", PROV)
    assert web.calls[f"{GH}/acme/jobs"] == 1
    assert tool.list_board("greenhouse", "missing", PROV) is None


def test_board_feeds() -> None:
    web = FakeWeb()
    web.add(
        REMOTIVE_API,
        {
            "jobs": [
                {
                    "url": "https://remotive.com/remote-jobs/customer-support/support-1",
                    "title": "Support Specialist",
                    "company_name": "Acme",
                    "candidate_required_location": "Worldwide",
                    "salary": "$2k/month",
                    "description": '<p>Apply at <a href="https://jobs.lever.co/acme/abc">Lever</a></p>',
                    "publication_date": "2026-12-01T10:00:00",
                    "job_type": "full_time",
                }
            ]
        },
    )
    web.add(
        REMOTE_OK_API,
        [
            {"legal": "notice"},
            {
                "url": "https://remoteok.com/remote-jobs/1",
                "position": "Support Agent",
                "company": "Beta",
                "salary_min": "30000",
                "salary_max": "40000",
                "epoch": "1796000000",
                "apply_url": "https://jobs.ashbyhq.com/beta/u9",
                "description": "<p>Help</p>",
            },
        ],
    )
    feeds = BoardFeeds(web.http(), Cache())
    remotive = feeds.read("remotive", PROV)
    assert remotive and remotive[0].links == ["https://jobs.lever.co/acme/abc"]
    assert remotive[0].posted_at is not None and remotive[0].posted_at.tzinfo is not None
    remote_ok = feeds.read("remote-ok", PROV)
    assert remote_ok and remote_ok[0].salary_text == "USD 30000 to 40000 a year"
    assert "https://jobs.ashbyhq.com/beta/u9" in remote_ok[0].links
    feeds.read("remotive", PROV)
    assert web.calls[REMOTIVE_API] == 1  # once a day: board terms limit calls
    assert not feeds.supports("wellfound")
