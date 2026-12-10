from __future__ import annotations

import pytest

from opportunity_crew.models.config import Budget
from opportunity_crew.tools.budget import BudgetExhausted, BudgetMeter


def _meter(on_empty: str = "skip_provider") -> BudgetMeter:
    budget = Budget(
        credits_per_run=10,
        per_provider={"firecrawl": 8, "other": 5},
        on_empty=on_empty,
        max_postings_per_run=5,
    )
    return BudgetMeter.from_config(budget)


def test_stops_at_provider_cap_and_skips_provider() -> None:
    meter = _meter()
    assert meter.spend("firecrawl", 5, "search")
    assert meter.spend("firecrawl", 3, "search")
    assert not meter.spend("firecrawl", 1, "search")
    assert "firecrawl" in meter.skipped
    assert not meter.spend("firecrawl", 0, "cached read")  # skipped stays skipped
    assert meter.used("firecrawl") == 8


def test_run_cap_applies_across_providers() -> None:
    meter = _meter()
    assert meter.spend("firecrawl", 8, "a")
    assert meter.remaining("other") == 2
    assert not meter.spend("other", 3, "b")
    assert meter.used() == 8
    assert meter.usage_by_provider() == {"firecrawl": 8}


def test_stop_run_raises() -> None:
    meter = _meter("stop_run")
    meter.spend("firecrawl", 8, "a")
    with pytest.raises(BudgetExhausted):
        meter.spend("firecrawl", 1, "b")


def test_uncapped_paid_provider_refused() -> None:
    with pytest.raises(ValueError, match="no cap"):
        _meter().spend("unknown_paid", 1, "x")
    assert _meter().spend("greenhouse", 0, "free api")


def test_guarded_call_returns_none_without_calling() -> None:
    meter = _meter()
    calls: list[int] = []
    assert meter.guarded_call("firecrawl", 9, "big", lambda: calls.append(1)) is None
    assert calls == []
    assert meter.guarded_call("other", 1, "small", lambda: "result") == "result"


def test_every_attempt_is_logged() -> None:
    meter = _meter()
    meter.spend("firecrawl", 2, "search")
    meter.spend("firecrawl", 20, "too big")
    assert [(e.credits, e.allowed) for e in meter.log] == [(2, True), (20, False)]


def test_negative_credits_rejected() -> None:
    with pytest.raises(ValueError):
        _meter().spend("firecrawl", -1, "x")


def test_split_holds_credits_back_for_a_later_step() -> None:
    meter = _meter()  # run 10, firecrawl 8, other 5
    child = meter.split(4)
    assert (child.run_cap, child.provider_caps) == (4, {"firecrawl": 4, "other": 4})
    assert (meter.run_cap, meter.provider_caps) == (6, {"firecrawl": 4, "other": 1})
    # The first step cannot spend the held-back share.
    assert meter.spend("firecrawl", 4, "search")
    assert not meter.spend("firecrawl", 1, "search")
    assert child.spend("firecrawl", 4, "recruiter search")
    assert meter.used() + child.used() <= 10
    assert meter.used("firecrawl") + child.used("firecrawl") <= 8


def test_split_cannot_exceed_what_is_left() -> None:
    meter = _meter()
    meter.spend("firecrawl", 7, "search")
    with pytest.raises(ValueError):
        meter.split(4)
    assert meter.split(0).run_cap == 0
