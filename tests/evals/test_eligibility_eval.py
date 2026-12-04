"""Eligibility evaluation of the rule-based Verifier step (plan section 15).

Targets: at least 90 percent agreement with the labels, and zero "eligible" decisions on a
posting labelled "excluded". The agent step is evaluated against the same cases once an
API key is available (Phase 6).
"""

from __future__ import annotations

from pathlib import Path

import yaml

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.discovery import FetchedPage
from opportunity_crew.tools.evidence import EvidenceExtractor

CASES = yaml.safe_load(
    (Path(__file__).parents[1] / "fixtures" / "eval" / "eligibility_cases.yaml").read_text(
        encoding="utf-8"
    )
)


def _decide(ex: EvidenceExtractor, case: dict) -> str:
    page = FetchedPage(
        url="https://job-boards.greenhouse.io/example/jobs/1",
        status="live",
        source="eval",
        title=case["title"],
        location=case["location"],
        text=case["text"],
    )
    return ex.eligibility(page)[0]


def test_eligibility_eval_targets(profile: SearchProfile) -> None:
    ex = EvidenceExtractor(profile)
    results = [(c["id"], c["label"], _decide(ex, c)) for c in CASES]
    agree = sum(label == got for _, label, got in results)
    dangerous = [cid for cid, label, got in results if label == "excluded" and got == "eligible"]
    misses = [(cid, label, got) for cid, label, got in results if label != got]
    assert not dangerous, f"eligible on excluded postings: {dangerous}"
    assert agree / len(results) >= 0.9, f"agreement {agree}/{len(results)}; misses: {misses}"


def test_eval_set_covers_every_label() -> None:
    assert {c["label"] for c in CASES} == {"eligible", "excluded", "to_verify"}
    assert len({c["id"] for c in CASES}) == len(CASES)
