from __future__ import annotations

import pytest

from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.config import CandidateConfig, Style
from opportunity_crew.tools.claim_lint import ClaimLint, default_vocabulary


@pytest.fixture
def lint(registry: FactRegistry, candidate: CandidateConfig) -> ClaimLint:
    c = candidate.contact
    return ClaimLint(registry, Style(), allowed_text=f"{c.location} | {c.phone} | {c.email}")


def _kinds(report) -> list[tuple[str, str]]:
    return [(v.kind, v.value) for v in report.violations]


def test_clean_text_passes(lint: ClaimLint) -> None:
    text = (
        "Cairo, Egypt | +20 100 000 0000 | layla.example@example.com\n"
        "Technical Support Specialist (2023 to 2025): handled 40 tickets a day in Zendesk "
        "and Jira, cut first response time by 30% in 6 months, wrote SQL queries."
    )
    report = lint.check(text)
    assert report.ok, report.violations


def test_em_dash(lint: ClaimLint) -> None:
    assert _kinds(lint.check("Support — fast")) == [("em_dash", "—")]


def test_em_dash_allowed_when_style_allows(registry: FactRegistry) -> None:
    assert ClaimLint(registry, Style(em_dashes=True)).check("a — b").ok


@pytest.mark.parametrize(
    "text",
    [
        "See https://example.com/me",
        "Profile: linkedin.com/in/layla",
        "Code at github.com/layla",
        "Portfolio www.layla.dev",
    ],
)
def test_links(lint: ClaimLint, text: str) -> None:
    assert [k for k, _ in _kinds(lint.check(text))] == ["link"]


def test_tool_named_in_prose_still_caught(lint: ClaimLint) -> None:
    assert _kinds(lint.check("Daily GitHub user.")) == [("tool", "GitHub")]


def test_links_allowed_when_style_allows(registry: FactRegistry) -> None:
    assert ClaimLint(registry, Style(profile_links_in_cv=True)).check("github.com/x").ok


def test_unknown_email(lint: ClaimLint) -> None:
    assert _kinds(lint.check("Write to other@example.com")) == [("email", "other@example.com")]


def test_invented_numbers(lint: ClaimLint) -> None:
    report = lint.check("Handled 1,200 tickets and kept 98.5% CSAT over 40 days.")
    assert _kinds(report) == [("number", "1200"), ("number", "98.5")]


def test_number_inside_words_ignored(lint: ClaimLint) -> None:
    assert lint.check("L1 and L2 support").ok


def test_unknown_tool_from_vocabulary(lint: ClaimLint) -> None:
    report = lint.check("Experienced with Zendesk and Salesforce.")
    assert _kinds(report) == [("tool", "Salesforce")]


def test_job_ad_tools_catch_fabrication(lint: ClaimLint) -> None:
    # The job ad asks for a tool the candidate lacks; the CV must not claim it.
    report = lint.check("Built dashboards in Acme Insights.", extra_tools=["Acme Insights"])
    assert _kinds(report) == [("tool", "Acme Insights")]


def test_tool_whole_word(lint: ClaimLint) -> None:
    # "Excel" must not match "excellent"; "Git" must not match "digital".
    assert lint.check("Excellent digital skills.").ok


def test_vocabulary_has_no_duplicates() -> None:
    words = [w.lower() for w in default_vocabulary()]
    assert len(words) == len(set(words)) > 20
