"""The human gates: the workflow order a person's clicks must follow."""

from __future__ import annotations

from pathlib import Path

import pytest
from factories import seed_store

from opportunity_crew.controllers.shortlist_controller import (
    POSTING_MOVES,
    MoveRefused,
    StatusController,
)
from opportunity_crew.services.store import SYSTEM_ALLOWED_STATUSES, Store


@pytest.fixture
def seeded(tmp_path: Path):
    ids = seed_store(tmp_path / "crew.sqlite", tmp_path / "outputs")
    store = Store(tmp_path / "crew.sqlite")
    yield store, StatusController(store), ids
    store.close()


def status(store: Store, pid: int) -> str:
    return store.get_posting(pid).workflow_status


def test_a_role_goes_through_the_workflow_in_order(seeded) -> None:
    store, ctl, ids = seeded
    pid = ids["ready"]
    assert status(store, pid) == "documents_ready"
    assert "documents_approved" in ctl.move_posting(pid, "documents_approved")
    for target in ("applied", "interview", "offer", "archived"):
        ctl.move_posting(pid, target)
        assert status(store, pid) == target
    ctl.move_posting(pid, "new")  # un-archive
    assert status(store, pid) == "new"


def test_steps_cannot_be_skipped_or_undone_by_accident(seeded) -> None:
    store, ctl, ids = seeded
    new = ids["new"]
    for target in ("documents_approved", "interview", "offer", "rejected"):
        with pytest.raises(MoveRefused, match="not changed: it is new"):
            ctl.move_posting(new, target)
    ctl.move_posting(new, "applied")  # a person may apply with their own CV
    for target in ("shortlisted", "new"):
        with pytest.raises(MoveRefused, match="it is applied"):
            ctl.move_posting(new, target)
    assert status(store, new) == "applied"


def test_only_the_system_marks_documents_ready(seeded) -> None:
    _, ctl, ids = seeded
    assert set(POSTING_MOVES).isdisjoint(SYSTEM_ALLOWED_STATUSES)
    with pytest.raises(MoveRefused, match="cannot set 'documents_ready'"):
        ctl.move_posting(ids["new"], "documents_ready")
    with pytest.raises(MoveRefused, match="no such posting"):
        ctl.move_posting(999, "shortlisted")


def test_approval_needs_the_documents_on_disk(seeded, tmp_path: Path) -> None:
    store, ctl, ids = seeded
    (tmp_path / "outputs" / "1-ExampleCorp-docs-1" / "CV.docx").unlink()
    with pytest.raises(MoveRefused, match="missing on disk: CV.docx"):
        ctl.move_posting(ids["ready"], "documents_approved")
    assert status(store, ids["ready"]) == "documents_ready"


def test_targets_offered_match_the_moves(seeded) -> None:
    _, ctl, _ = seeded
    assert ctl.posting_targets("documents_ready") == [
        "shortlisted",
        "new",
        "documents_approved",
        "applied",
        "archived",
    ]
    assert ctl.recruiter_targets("checked") == ["contacted", "rejected"]
    assert ctl.recruiter_targets("rejected") == []


def test_recruiter_decisions(seeded) -> None:
    store, ctl, ids = seeded
    rid = ids["recruiter"]
    assert "contacted: Nadia Fictional" in ctl.move_recruiter(rid, "contacted")
    with pytest.raises(MoveRefused, match="it is contacted"):
        ctl.move_recruiter(rid, "rejected")
    with pytest.raises(MoveRefused, match="cannot set 'new'"):
        ctl.move_recruiter(rid, "new")
    assert store.get_recruiter(rid).lead.status == "contacted"


def test_a_later_run_keeps_a_recruiter_status_a_person_set(seeded) -> None:
    store, ctl, ids = seeded
    rid = ids["recruiter"]
    ctl.move_recruiter(rid, "rejected")
    lead = store.get_recruiter(rid).lead
    store.upsert_recruiter(lead.model_copy(update={"status": "checked"}))  # the system again
    assert store.get_recruiter(rid).lead.status == "rejected"


def test_a_system_status_is_still_refreshed(seeded) -> None:
    store, _, ids = seeded
    lead = store.get_recruiter(ids["recruiter"]).lead
    store.upsert_recruiter(lead.model_copy(update={"status": "rejected"}))
    assert store.get_recruiter(ids["recruiter"]).lead.status == "rejected"


def test_an_older_store_gains_the_status_by_column(tmp_path: Path) -> None:
    import sqlite3

    db = tmp_path / "old.sqlite"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE recruiters (id INTEGER PRIMARY KEY, profile_url TEXT NOT NULL UNIQUE, "
        "status TEXT NOT NULL, data TEXT NOT NULL, found_by TEXT NOT NULL, "
        "found_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO recruiters VALUES (1, 'https://x.example/a', 'contacted', '{}', 'r', 't', 't')"
    )
    conn.commit()
    conn.close()
    with Store(db) as store:
        row = store._conn.execute("SELECT status_by FROM recruiters WHERE id = 1").fetchone()
        assert row["status_by"] == "human"  # contact was always a person's
    Store(db).close()  # opening again changes nothing
