from __future__ import annotations

from datetime import datetime

import pytest
from factories import NOW, make_posting
from pydantic import ValidationError

from opportunity_crew.models.candidate import Fact, FactRegistry
from opportunity_crew.models.recruiter import OutreachDraft


def test_eligible_requires_quote() -> None:
    with pytest.raises(ValidationError, match="eligibility_quote"):
        make_posting(eligibility="eligible")
    ok = make_posting(eligibility="eligible", eligibility_quote="Open to candidates in EMEA")
    assert ok.eligibility == "eligible"


def test_default_eligibility_is_to_verify() -> None:
    assert make_posting().eligibility == "to_verify"


def test_provenance_required_and_timezone_aware() -> None:
    with pytest.raises(ValidationError):
        make_posting(found_by="")
    with pytest.raises(ValidationError):
        make_posting(found_at=datetime(2026, 12, 3, 9, 0))  # naive
    assert make_posting(found_at=NOW).found_by_system


def test_found_by_other_source_is_not_system() -> None:
    assert not make_posting(found_by="manual").found_by_system


def test_unknown_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        make_posting(salary="lots")


def test_fact_ids_unique() -> None:
    fact = Fact(id="a", text="x", source_section="s", kind="skill")
    with pytest.raises(ValidationError, match="unique"):
        FactRegistry(facts=[fact, fact])


def test_connection_note_limit() -> None:
    with pytest.raises(ValidationError):
        OutreachDraft(recruiter_id=1, connection_note="x" * 301, message="hi")
