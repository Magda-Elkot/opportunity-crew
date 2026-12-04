"""Cache for fetched pages and search results, keyed by kind, key and day.

A hit means the same thing was already paid for on that day, so it is not fetched again.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    day TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (kind, key, day)
);
"""


def _today_utc() -> date:
    return datetime.now(UTC).date()


class Cache:
    def __init__(
        self,
        path: Path | str = ":memory:",
        max_age_days: int = 0,
        today: Callable[[], date] = _today_utc,
    ) -> None:
        """max_age_days=0 means only entries from today count as hits."""
        if max_age_days < 0:
            raise ValueError("max_age_days must be >= 0")
        # CrewAI runs Flow steps in a worker thread. Steps run one at a time, so one
        # connection shared across threads is safe here.
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.executescript(_SCHEMA)
        self.max_age_days = max_age_days
        self._today = today

    def close(self) -> None:
        self._conn.close()

    def get(self, kind: str, key: str) -> str | None:
        oldest = (self._today() - timedelta(days=self.max_age_days)).isoformat()
        row = self._conn.execute(
            "SELECT value FROM cache WHERE kind = ? AND key = ? AND day >= ? "
            "ORDER BY day DESC LIMIT 1",
            (kind, key, oldest),
        ).fetchone()
        return row[0] if row else None

    def set(self, kind: str, key: str, value: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO cache (kind, key, day, value) VALUES (?, ?, ?, ?)",
                (kind, key, self._today().isoformat(), value),
            )

    def get_or_fetch(self, kind: str, key: str, fetch: Callable[[], str | None]) -> str | None:
        """Return the cached value, or call fetch and cache a non-None result."""
        cached = self.get(kind, key)
        if cached is not None:
            return cached
        value = fetch()
        if value is not None:
            self.set(kind, key, value)
        return value
