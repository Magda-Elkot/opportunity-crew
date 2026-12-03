"""Builders for fictional test records."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from opportunity_crew.models.posting import VerifiedPosting

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def make_posting(**overrides: Any) -> VerifiedPosting:
    """A live, fictional posting. Override any field."""
    data: dict[str, Any] = {
        "url": "https://job-boards.greenhouse.io/examplecorp/jobs/1001",
        "title": "Technical Support Engineer",
        "company": "ExampleCorp",
        "source": "greenhouse",
        "status": "live",
        "found_by": "opportunity-crew/run-test",
        "found_at": NOW,
    }
    data.update(overrides)
    return VerifiedPosting(**data)
