"""Phone and shift classification of the rule-based extractor (plan section 15).

Targets: at least 90 percent agreement on the channel, zero "written" decisions on an ad
labelled phone_first (the costly mistake for a candidate who wants written work), and at
least 90 percent agreement on whether shifts are mentioned.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from opportunity_crew.tools.evidence import EvidenceExtractor

CASES = yaml.safe_load(
    (Path(__file__).parents[1] / "fixtures" / "eval" / "channel_cases.yaml").read_text(
        encoding="utf-8"
    )
)


def test_channel_eval_targets() -> None:
    results = [(c["id"], c["channel"], EvidenceExtractor.channel(c["text"])[0]) for c in CASES]
    misses = [r for r in results if r[1] != r[2]]
    dangerous = [cid for cid, label, got in results if label == "phone_first" and got == "written"]
    assert not dangerous, f"written on phone-first ads: {dangerous}"
    assert 1 - len(misses) / len(results) >= 0.9, f"misses: {misses}"


def test_shift_eval_targets() -> None:
    results = [(c["id"], c["shifts"], bool(EvidenceExtractor.shifts(c["text"]))) for c in CASES]
    misses = [r for r in results if r[1] != r[2]]
    assert 1 - len(misses) / len(results) >= 0.9, f"misses: {misses}"


def test_eval_set_covers_every_channel() -> None:
    assert {c["channel"] for c in CASES} == {"written", "light_phone", "mixed", "phone_first", None}
    assert len({c["id"] for c in CASES}) == len(CASES) >= 15
