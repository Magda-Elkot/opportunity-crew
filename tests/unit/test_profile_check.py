"""ProfileCheckTool: rule-based reading, fee and scam signals, organisation check, decision.

All people and organisations are fictional. No network: Firecrawl answers come from FakeWeb.
"""

from __future__ import annotations

import pytest
from fakes import FakeWeb

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.recruiter import RecruiterChecks, RecruiterHit, RecruiterReading
from opportunity_crew.tools.budget import BudgetMeter
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.firecrawl import Firecrawl
from opportunity_crew.tools.profile_check import (
    ProfileCheckTool,
    decide,
    fee_statement,
    looks_like_person,
    org_tokens,
)

LI_POST = "https://www.linkedin.com/posts/nadia-fictional-12ab_hiring-activity-7000000000001-AbCd"


def hit(url: str, title: str, description: str, source: str = "linkedin_public_posts"):
    return RecruiterHit(url=url, title=title, description=description, source=source)


def checker(profile: SearchProfile, web: FakeWeb | None = None, key: str | None = "k", cap=10):
    budget = BudgetMeter(run_cap=cap, provider_caps={"firecrawl": cap})
    fc = Firecrawl(key, (web or FakeWeb()).http(), budget, Cache())
    return ProfileCheckTool(profile, fc)


# Reading ------------------------------------------------------------------------------------


def test_reads_a_linkedin_post(profile: SearchProfile) -> None:
    h = hit(
        LI_POST,
        "Nadia Fictional on LinkedIn: #hiring remote support",
        "I am hiring Technical Support Specialists for Northstar Talent. The roles are open to "
        "candidates in Egypt and across EMEA.",
    )
    r = checker(profile).read_rules(h)
    assert r.is_recruiter
    assert (r.name, r.org) == ("Nadia Fictional", "Northstar Talent")
    assert r.region_quote == "The roles are open to candidates in Egypt and across EMEA."
    assert "linkedin" in r.contact_method and "@" not in r.contact_method


def test_reads_a_linkedin_profile_title(profile: SearchProfile) -> None:
    h = hit(
        "https://www.linkedin.com/in/karim-sample",
        "Karim Sample - Talent Partner - Orbit Hiring Co | LinkedIn",
        "Recruiting remote support agents across the Middle East.",
    )
    r = checker(profile).read_rules(h)
    assert r.is_recruiter and (r.title, r.org) == ("Talent Partner", "Orbit Hiring Co")


@pytest.mark.parametrize(
    ("title", "description", "reason"),
    [
        ("Nadia Fictional on LinkedIn: hello", "Great week at the office in Egypt.", "hiring"),
        ("Nadia Fictional on LinkedIn: hiring", "We are hiring in Germany only.", "region"),
        ("Acme Careers on LinkedIn: hiring", "We are hiring in Egypt.", "named person"),
        ("Nadia Fictional on LinkedIn: hiring", "Hiring now, open to Egypt.", "organisation"),
    ],
)
def test_rules_say_no_when_unclear(profile, title: str, description: str, reason: str) -> None:
    r = checker(profile).read_rules(hit(LI_POST, title, description))
    assert not r.is_recruiter and reason in r.reason


def test_rules_do_not_read_web_pages(profile: SearchProfile) -> None:
    h = hit("https://agency.example/jobs", "Jane Roe, recruiter", "Hiring in Egypt", "web")
    r = checker(profile).read_rules(h)
    assert not r.is_recruiter and "agent" in r.reason


def test_profile_url_from_result_url(profile: SearchProfile) -> None:
    c = checker(profile)
    assert c.profile_url(hit(LI_POST, "", "")) == "https://www.linkedin.com/in/nadia-fictional-12ab"
    ig = hit(
        "https://www.instagram.com/p/XyZ123/",
        "Mona Example (@mona.hires) on Instagram: hiring",
        "",
        "instagram_public_posts",
    )
    assert c.profile_url(ig) == "https://www.instagram.com/mona.hires/"
    web = hit("https://agency.example/team/jane?utm_source=x", "", "", "web")
    assert c.profile_url(web) == "https://agency.example/team/jane"


def test_name_and_org_helpers() -> None:
    assert looks_like_person("Nadia Fictional")
    assert not looks_like_person("Acme Recruitment")
    assert not looks_like_person("Nadia")
    assert org_tokens("The Northstar Talent Group") == ["northstar"]


# Signals ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("Pay a small registration fee of $50 to start.", True),
        ("Candidates must pay for their own training.", True),
        ("No interview, just pay the registration fee.", True),
        ("We never charge a registration fee.", False),
        ("Our service is free for candidates.", False),
        ("We do not charge candidates.", False),
        ("We cover your visa fee and relocation.", False),
        ("The company pays the visa fee.", False),
        ("Visa fees are covered by us.", False),
        ("We send payment on the first of each month.", False),
        ("Candidates pay a training fee, which we never refund.", True),
        ("No experience needed in tickets.", None),
        ("We offer a training budget.", None),
    ],
)
def test_fee_statement(sentence: str, expected: bool | None) -> None:
    assert fee_statement(sentence) is expected


def test_text_signals(profile: SearchProfile) -> None:
    s = ProfileCheckTool.text_signals(
        "Hiring now. Earn $900 per week from home. No interview needed. "
        "Message me on WhatsApp or write to quickjobs.hr@gmail.com."
    )
    assert s.charges is None
    assert {q.value for q in s.signals} == {
        "pay promised per day or week",
        "no interview or experience needed",
        "contact through a messaging app",
        "personal email address for a company recruiter",
    }
    clean = ProfileCheckTool.text_signals("We hire in Egypt. We never charge candidates.")
    assert clean.charges is False and not clean.signals


# Organisation -------------------------------------------------------------------------------


def test_org_check_finds_own_website(profile: SearchProfile) -> None:
    web = FakeWeb()
    web.add_search(
        '"Northstar Talent"',
        [
            ("https://www.linkedin.com/company/northstar", "Northstar Talent | LinkedIn", ""),
            ("https://northstar-talent.example/", "Northstar Talent: remote hiring", "About us"),
        ],
    )
    c = checker(profile, web)
    org = c.check_org("Northstar Talent")
    assert org.real is True and org.website == "https://northstar-talent.example/"
    assert c.check_org("northstar talent") is org  # one search per organisation per run
    assert c.firecrawl.budget.used() == 2


def test_org_check_reports_complaints_and_absence(profile: SearchProfile) -> None:
    web = FakeWeb()
    web.add_search(
        '"Fastwork Global"',
        [("https://forum.example/t/1", "Fastwork Global scam?", "Fastwork Global asked a fee")],
    )
    web.add_search('"Ghost Org"', [])
    c = checker(profile, web)
    bad = c.check_org("Fastwork Global")
    assert bad.real is None and bad.signals == ["public page links the organisation with 'scam'"]
    assert c.check_org("Ghost Org").real is False


def test_org_check_without_key_or_credits(profile: SearchProfile) -> None:
    assert checker(profile, key=None).check_org("Northstar Talent").real is None
    assert checker(profile, cap=1).check_org("Northstar Talent").real is None


def test_check_skips_org_search_when_text_already_rejects(profile: SearchProfile) -> None:
    c = checker(profile)
    h = hit(LI_POST, "Omar Quick on LinkedIn: hiring", "Pay a registration fee to join Fastwork.")
    reading = RecruiterReading(is_recruiter=True, name="Omar Quick", org="Fastwork")
    checks, evidence = c.check(reading, h)
    assert checks.charges_candidates is True
    assert c.firecrawl.budget.used() == 0
    assert any(e.field == "fee" for e in evidence)


# Decision -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("checks", "status"),
    [
        (RecruiterChecks(person_real=True, org_real=True), "checked"),
        (RecruiterChecks(person_real=True, org_real=True, charges_candidates=False), "checked"),
        (RecruiterChecks(person_real=True, org_real=True, charges_candidates=True), "rejected"),
        (RecruiterChecks(person_real=True, org_real=False), "rejected"),
        (RecruiterChecks(person_real=True, org_real=True, scam_signals=["a", "b"]), "rejected"),
        (RecruiterChecks(person_real=True, org_real=True, scam_signals=["a"]), "new"),
        (RecruiterChecks(person_real=True), "new"),
        (RecruiterChecks(), "new"),
    ],
)
def test_decide(checks: RecruiterChecks, status: str) -> None:
    assert decide(checks)[0] == status


def test_org_check_ignores_the_tld(profile: SearchProfile) -> None:
    web = FakeWeb()
    web.add_search('"Net Talent"', [("https://random.net/", "Random", "Net Talent mention")])
    assert checker(profile, web).check_org("Net Talent").real is None


def test_a_person_named_in_someone_elses_post_is_not_the_author(profile: SearchProfile) -> None:
    from opportunity_crew.tools.profile_check import OrgCheck

    h = hit(LI_POST, "Nadia Fictional on LinkedIn: hiring", "Contact John Doe at Acme in Egypt.")
    c = checker(profile)
    assert "/posts/nadia-fictional-12ab_" in c.profile_url(h, "John Doe")  # not a profile
    assert c.profile_url(h, "Nadia Fictional").endswith("/in/nadia-fictional-12ab")
    john = RecruiterReading(is_recruiter=True, name="John Doe", org="Acme")
    assert ProfileCheckTool.person_real(john, h, OrgCheck()) is None
