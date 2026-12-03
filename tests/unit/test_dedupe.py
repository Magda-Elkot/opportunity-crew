from __future__ import annotations

import pytest
from factories import make_posting

from opportunity_crew.tools.dedupe import company_title_key, dedupe, url_key


@pytest.mark.parametrize(
    "a, b",
    [
        ("https://www.example.com/jobs/1/", "https://example.com/jobs/1"),
        ("https://example.com/jobs/1?utm_source=x&gh_src=y", "https://example.com/jobs/1"),
        (
            "https://boards.greenhouse.io/acme/jobs/9",
            "https://job-boards.greenhouse.io/acme/jobs/9",
        ),
        ("https://jobs.lever.co/acme/abc-123/apply", "https://jobs.lever.co/acme/abc-123"),
        ("https://jobs.ashbyhq.com/acme/x1/application", "https://jobs.ashbyhq.com/acme/x1"),
        ("https://example.com/jobs/1#apply", "https://example.com/jobs/1"),
        ("https://EXAMPLE.com/jobs/1?b=2&a=1", "https://example.com/jobs/1?a=1&b=2"),
    ],
)
def test_url_variants_match(a: str, b: str) -> None:
    assert url_key(a) == url_key(b)


def test_meaningful_query_kept() -> None:
    assert url_key("https://acme.com/careers?gh_jid=1") != url_key(
        "https://acme.com/careers?gh_jid=2"
    )


def test_company_title_normalisation() -> None:
    assert company_title_key("ExampleCorp Inc.", "Technical Support Engineer (EMEA)") == (
        company_title_key("examplecorp", "Technical Support Engineer - EMEA")
    )
    assert company_title_key("A", "Support Engineer EMEA") != company_title_key(
        "A", "Support Engineer APAC"
    )


def test_dedupe_across_sources_and_store() -> None:
    first = make_posting()
    same_url = make_posting(url="https://boards.greenhouse.io/examplecorp/jobs/1001?utm_source=x")
    same_role = make_posting(url="https://remotive.com/jobs/77", company="ExampleCorp Ltd")
    other = make_posting(url="https://example.org/j/2", title="Application Support Analyst")
    stored = make_posting(url="https://stored.example.com/j/5", title="API Support Specialist")

    known = {url_key(str(stored.url))}
    result = dedupe([first, same_url, same_role, other, stored], known_keys=known)

    assert result.unique == [first, other]
    reasons = [reason for _, reason in result.duplicates]
    assert reasons == ["same url", "same company and title", "same url"]
