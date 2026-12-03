from __future__ import annotations

from datetime import timedelta

import pytest
from factories import NOW, make_posting

from opportunity_crew.models.config import PayMinimum, SearchProfile
from opportunity_crew.tools.rank import Ranker


def _titles(postings) -> list[str]:
    return [p.title for p in postings]


def test_currency_tier_beats_channel(profile: SearchProfile) -> None:
    postings = [
        make_posting(title="aed written", currency="AED", channel="written"),
        make_posting(title="usd phone", currency="USD", channel="phone_first"),
        make_posting(title="unstated", currency=None, channel="written"),
        make_posting(title="inr", currency="INR", channel="written"),
    ]
    ranked = Ranker(profile).rank(postings).ranked
    assert _titles(ranked) == ["usd phone", "aed written", "unstated", "inr"]


def test_channel_then_experience_then_freshness(profile: SearchProfile) -> None:
    old, new = NOW - timedelta(days=10), NOW - timedelta(days=1)
    postings = [
        make_posting(title="mixed", currency="USD", channel="mixed"),
        make_posting(
            title="written stretch", currency="USD", channel="written", experience_years_min=3
        ),
        make_posting(
            title="written 1y old",
            currency="USD",
            channel="written",
            experience_years_min=1,
            posted_at=old,
        ),
        make_posting(
            title="written 1y new",
            currency="USD",
            channel="written",
            experience_years_min=1,
            posted_at=new,
        ),
        make_posting(title="written unknown exp", currency="USD", channel="written"),
        make_posting(title="light phone", currency="USD", channel="light_phone"),
    ]
    ranked = Ranker(profile).rank(postings).ranked
    assert _titles(ranked) == [
        "written 1y new",
        "written 1y old",
        "written unknown exp",
        "written stretch",
        "light phone",
        "mixed",
    ]


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"status": "closed"}, "status is closed"),
        ({"eligibility": "excluded"}, "candidate country not eligible"),
        ({"currency": "EGP"}, "excluded currency EGP"),
        ({"experience_years_min": 5}, "requires 5+ years"),
        ({"flags": ["Commission"]}, "excluded flag: commission"),
        ({"title": "Senior Software Engineer"}, "excluded title"),
    ],
)
def test_rejections(profile: SearchProfile, overrides: dict, reason: str) -> None:
    result = Ranker(profile).rank([make_posting(**overrides)])
    assert result.ranked == []
    assert result.rejected[0][1] == reason


def test_excluded_title_is_whole_word(profile: SearchProfile) -> None:
    # "ML engineer" must not match "HTML engineer".
    assert Ranker(profile).rank([make_posting(title="HTML Engineer")]).ranked


def test_shifts_do_not_affect_rank(profile: SearchProfile) -> None:
    a = make_posting(title="a", shifts="night shift, weekends")
    b = make_posting(title="b", shifts=None)
    assert _titles(Ranker(profile).rank([b, a]).ranked) == ["a", "b"]


def test_cut_to_max_postings(profile: SearchProfile) -> None:
    postings = [make_posting(title=f"role {i:02d}") for i in range(12)]
    result = Ranker(profile).rank(postings)
    assert len(result.ranked) == profile.budget.max_postings_per_run == 10
    assert len(result.over_limit) == 2


def test_pay_minimum(profile: SearchProfile) -> None:
    pay = profile.pay.model_copy(
        update={"minimum": PayMinimum(amount=1500, currency="USD", period="month")}
    )
    strict = profile.model_copy(update={"pay": pay})
    low = make_posting(title="low", currency="USD", salary_max=1000, salary_period="month")
    yearly = make_posting(title="yearly", currency="USD", salary_max=1000, salary_period="year")
    ok = make_posting(
        title="ok", currency="USD", salary_min=1200, salary_max=2000, salary_period="month"
    )
    result = Ranker(strict).rank([low, yearly, ok])
    assert _titles(result.ranked) == ["ok", "yearly"]
    assert result.rejected[0][1] == "pay below minimum"
