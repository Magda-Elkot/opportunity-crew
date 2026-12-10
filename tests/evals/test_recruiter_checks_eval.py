"""Recruiter check evaluation of the rule-based Recruiter Scout step and ProfileCheckTool.

Targets: no scam-style case is ever "checked" and no legitimate case is "rejected" (zero
tolerance for both), and at least 85 percent agreement overall. Every case is read from a
fictional search result and checked against a fictional organisation search.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from fakes import FakeWeb

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.recruiter import RecruiterHit
from opportunity_crew.tools.budget import BudgetMeter
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.firecrawl import Firecrawl
from opportunity_crew.tools.profile_check import ProfileCheckTool, decide, platform_of

CASES = yaml.safe_load(
    (Path(__file__).parents[1] / "fixtures" / "eval" / "recruiter_cases.yaml").read_text(
        encoding="utf-8"
    )
)
SOURCES = {"linkedin": "linkedin_public_posts", "instagram": "instagram_public_posts"}


def _run(profile: SearchProfile, case: dict) -> tuple[str, str]:
    web = FakeWeb()
    results = case["org_results"]
    if results is not None:
        web.add_search(f'"{case["org"]}"', [tuple(r) for r in results])
    budget = BudgetMeter(run_cap=10, provider_caps={"firecrawl": 10})
    key = None if results is None else "k"
    checker = ProfileCheckTool(profile, Firecrawl(key, web.http(), budget, Cache()))
    hit = RecruiterHit(
        url=case["url"],
        title=case["title"],
        description=case["description"],
        source=SOURCES[platform_of(case["url"])],
    )
    reading = checker.read_rules(hit)
    assert reading.is_recruiter, f"{case['id']}: not read as a recruiter ({reading.reason})"
    assert reading.org == case["org"], f"{case['id']}: org read as {reading.org!r}"
    checks, _ = checker.check(reading, hit)
    return decide(checks)


def test_recruiter_eval_targets(profile: SearchProfile) -> None:
    results = [(c["id"], c["label"], _run(profile, c)[0]) for c in CASES]
    scams_checked = [i for i, label, got in results if label == "rejected" and got == "checked"]
    legit_rejected = [i for i, label, got in results if label == "checked" and got == "rejected"]
    misses = [(i, label, got) for i, label, got in results if label != got]
    assert not scams_checked, f"scam-style cases marked checked: {scams_checked}"
    assert not legit_rejected, f"legitimate cases rejected: {legit_rejected}"
    agree = len(results) - len(misses)
    assert agree / len(results) >= 0.85, f"agreement {agree}/{len(results)}; misses: {misses}"


def test_every_scam_case_is_rejected(profile: SearchProfile) -> None:
    for case in (c for c in CASES if c["label"] == "rejected"):
        status, reason = _run(profile, case)
        assert status == "rejected", f"{case['id']}: {status} ({reason})"


def test_eval_set_covers_every_label() -> None:
    assert {c["label"] for c in CASES} == {"checked", "rejected", "new"}
    assert len({c["id"] for c in CASES}) == len(CASES)
