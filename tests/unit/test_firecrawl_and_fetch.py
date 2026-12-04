from __future__ import annotations

from fakes import ELIGIBLE_HTML, FakeWeb, add_greenhouse_board, greenhouse_job

from opportunity_crew.tools.ats import AtsBoardTool
from opportunity_crew.tools.budget import BudgetMeter
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.fetch import PageFetchTool, is_board_url
from opportunity_crew.tools.firecrawl import API, Firecrawl, search_credits


def _firecrawl(web: FakeWeb, key: str | None = "fc-test", cap: int = 10) -> Firecrawl:
    budget = BudgetMeter(run_cap=cap, provider_caps={"firecrawl": cap})
    return Firecrawl(key, web.http(), budget, Cache())


def _search_web() -> FakeWeb:
    web = FakeWeb()
    web.add(
        f"{API}/search",
        {
            "success": True,
            "data": {
                "web": [
                    {
                        "url": "https://job-boards.greenhouse.io/acme/jobs/1",
                        "title": "Support - Acme",
                    }
                ]
            },
        },
    )
    web.add(
        f"{API}/scrape",
        {
            "success": True,
            "data": {
                "markdown": "# Support Specialist\nWe hire in EMEA.",
                "metadata": {"statusCode": 200, "title": "Support Specialist"},
            },
        },
    )
    return web


def test_search_credits() -> None:
    assert (search_credits(3), search_credits(10), search_credits(11)) == (2, 2, 4)


def test_no_key_means_no_result_and_no_spend() -> None:
    web = _search_web()
    fc = _firecrawl(web, key=None)
    assert fc.search("support") == []
    assert fc.scrape_live("https://acme.com/job") is None
    assert fc.budget.used() == 0
    assert not web.calls


def test_search_spends_and_caches() -> None:
    web = _search_web()
    fc = _firecrawl(web)
    hits = fc.search("support", 10)
    assert hits[0].url.endswith("/jobs/1")
    assert fc.budget.used("firecrawl") == 2
    assert fc.search("support", 10) == hits
    assert fc.budget.used("firecrawl") == 2  # cache hit, not paid twice


def test_budget_cap_skips_provider() -> None:
    web = _search_web()
    fc = _firecrawl(web, cap=3)
    assert fc.search("one")
    assert fc.search("two") == []  # would pass the cap
    assert "firecrawl" in fc.budget.skipped
    assert not fc.available
    assert any("budget" in p for p in fc.problems)


def test_scrape_is_fresh() -> None:
    web = _search_web()
    fc = _firecrawl(web)
    scrape = fc.scrape_live("https://acme.com/careers/1")
    assert scrape is not None and scrape.status_code == 200
    assert web.bodies[-1]["maxAge"] == 0  # a cached page cannot prove a posting is live


def test_failed_search_returns_no_result() -> None:
    web = FakeWeb()
    web.add(f"{API}/search", {"error": "bad"}, status=500)
    fc = _firecrawl(web)
    assert fc.search("support") == []
    assert fc.problems


def _fetcher(web: FakeWeb, key: str | None = "fc-test") -> PageFetchTool:
    ats = AtsBoardTool(web.http(), Cache(), ["greenhouse"])
    return PageFetchTool(ats, _firecrawl(web, key))


def test_fetch_prefers_free_ats_api() -> None:
    web = _search_web()
    add_greenhouse_board(
        web, "acme", [greenhouse_job("acme", 1, "Support", "Remote", ELIGIBLE_HTML)]
    )
    fetcher = _fetcher(web)
    page = fetcher.fetch("https://job-boards.greenhouse.io/acme/jobs/1")
    assert page.status == "live" and page.source == "greenhouse-api"
    assert fetcher.firecrawl.budget.used() == 0
    closed = fetcher.fetch("https://job-boards.greenhouse.io/acme/jobs/2")
    assert closed.status == "closed" and closed.url.endswith("/jobs/2")


def test_fetch_board_page_is_never_the_employer_page() -> None:
    fetcher = _fetcher(_search_web())
    assert is_board_url("https://remotive.com/remote-jobs/x")
    assert is_board_url("https://www.linkedin.com/jobs/view/1")
    page = fetcher.fetch("https://remotive.com/remote-jobs/x")
    assert page.status == "unreachable"
    assert not fetcher.can_fetch("https://remotive.com/remote-jobs/x")


def test_fetch_other_pages_with_paid_scrape() -> None:
    web = _search_web()
    fetcher = _fetcher(web)
    page = fetcher.fetch("https://acme.com/careers/1")
    assert page.status == "live" and page.source == "firecrawl"
    assert fetcher.firecrawl.budget.used() == 1


def test_fetch_closed_words_and_404() -> None:
    web = FakeWeb()
    web.add(
        f"{API}/scrape",
        {
            "success": True,
            "data": {
                "markdown": "This job is no longer accepting applications.",
                "metadata": {"statusCode": 200},
            },
        },
    )
    assert _fetcher(web).fetch("https://acme.com/careers/1").status == "closed"
    web.add(
        f"{API}/scrape",
        {"success": True, "data": {"markdown": "", "metadata": {"statusCode": 404}}},
    )
    assert _fetcher(web).fetch("https://acme.com/careers/2").status == "closed"


def test_fetch_without_key_is_unreachable() -> None:
    fetcher = _fetcher(FakeWeb(), key=None)
    assert fetcher.fetch("https://acme.com/careers/1").status == "unreachable"
    assert not fetcher.can_fetch("https://acme.com/careers/1")
