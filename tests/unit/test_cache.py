from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from opportunity_crew.tools.cache import Cache


class Clock:
    def __init__(self, day: date) -> None:
        self.day = day

    def __call__(self) -> date:
        return self.day


def test_same_day_hit_then_miss_next_day() -> None:
    clock = Clock(date(2026, 12, 3))
    cache = Cache(today=clock)
    cache.set("page", "https://example.com/j/1", "<html>")
    assert cache.get("page", "https://example.com/j/1") == "<html>"
    assert cache.get("search", "https://example.com/j/1") is None
    clock.day = date(2026, 12, 4)
    assert cache.get("page", "https://example.com/j/1") is None


def test_max_age_days() -> None:
    clock = Clock(date(2026, 12, 1))
    cache = Cache(max_age_days=2, today=clock)
    cache.set("page", "k", "v")
    clock.day = date(2026, 12, 3)
    assert cache.get("page", "k") == "v"
    clock.day = date(2026, 12, 4)
    assert cache.get("page", "k") is None


def test_get_or_fetch_pays_once_and_skips_none() -> None:
    cache = Cache(today=lambda: date(2026, 12, 3))
    calls: list[str] = []

    def fetch() -> str:
        calls.append("x")
        return "body"

    assert cache.get_or_fetch("page", "k", fetch) == "body"
    assert cache.get_or_fetch("page", "k", fetch) == "body"
    assert calls == ["x"]
    assert cache.get_or_fetch("page", "none", lambda: None) is None
    assert cache.get("page", "none") is None


def test_persists_on_disk(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite"
    first = Cache(path, today=lambda: date(2026, 12, 3))
    first.set("page", "k", "v")
    first.close()
    assert Cache(path, today=lambda: date(2026, 12, 3)).get("page", "k") == "v"


def test_negative_age_rejected() -> None:
    with pytest.raises(ValueError):
        Cache(max_age_days=-1)
