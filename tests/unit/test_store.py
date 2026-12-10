from __future__ import annotations

from pathlib import Path

import pytest
from factories import NOW, make_posting

from opportunity_crew.models.package import TailoredPackage
from opportunity_crew.models.recruiter import OutreachDraft, RecruiterLead
from opportunity_crew.models.run import RunReport
from opportunity_crew.services.store import GuardrailError, Store
from opportunity_crew.tools.dedupe import url_key


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store(tmp_path / "crew.sqlite")
    yield s
    s.close()


def _package(posting_id: int) -> TailoredPackage:
    return TailoredPackage(
        posting_id=posting_id,
        cv_path=Path("outputs/cv.docx"),
        found_by="opportunity-crew/run-test",
        found_at=NOW,
    )


def test_upsert_keeps_provenance_and_workflow(store: Store) -> None:
    pid = store.upsert_posting(make_posting())
    store.set_workflow_status(pid, "shortlisted", actor="human")
    again = make_posting(found_by="opportunity-crew/run-2", salary_text="USD 2,000 a month")
    assert store.upsert_posting(again) == pid
    stored = store.get_posting(pid)
    assert stored is not None
    assert stored.workflow_status == "shortlisted"
    assert stored.posting.found_by == "opportunity-crew/run-test"
    assert stored.posting.salary_text == "USD 2,000 a month"


def test_closed_postings_not_listed_by_default(store: Store) -> None:
    store.upsert_posting(make_posting())
    store.upsert_posting(make_posting(url="https://example.com/j/2", status="closed"))
    assert len(store.list_postings()) == 1
    assert len(store.list_postings(status=None)) == 2


def test_known_keys_feed_dedupe(store: Store) -> None:
    store.upsert_posting(make_posting())
    assert url_key("https://job-boards.greenhouse.io/examplecorp/jobs/1001") in (
        store.known_dedupe_keys()
    )


def test_system_cannot_shortlist(store: Store) -> None:
    pid = store.upsert_posting(make_posting())
    with pytest.raises(GuardrailError, match="only a human"):
        store.set_workflow_status(pid, "shortlisted", actor="system")


def test_package_only_for_shortlisted_system_postings(store: Store) -> None:
    own = store.upsert_posting(make_posting())
    manual = store.upsert_posting(make_posting(url="https://example.com/j/3", found_by="manual"))

    with pytest.raises(GuardrailError, match="shortlisted"):
        store.add_package(_package(own))

    store.set_workflow_status(manual, "shortlisted", actor="human")
    with pytest.raises(GuardrailError, match="this system found"):
        store.add_package(_package(manual))

    store.set_workflow_status(own, "shortlisted", actor="human")
    assert [p.id for p in store.postings_ready_for_documents()] == [own]
    store.add_package(_package(own))
    assert store.get_posting(own).workflow_status == "documents_ready"
    assert len(store.list_packages(own)) == 1


def test_snapshot_removed_on_success_kept_on_failure(store: Store) -> None:
    store.upsert_posting(make_posting())
    assert store.snapshot_path is not None and not store.snapshot_path.exists()
    with pytest.raises(RuntimeError), store.transaction():
        store.upsert_posting(make_posting(url="https://example.com/j/9"))
        raise RuntimeError("boom")
    assert store.snapshot_path.exists()
    assert len(store.list_postings()) == 1  # rolled back


def test_recruiters_drafts_and_runs(store: Store) -> None:
    lead = RecruiterLead(
        name="Sam Recruiter",
        org="Example Talent",
        profile_url="https://example.com/recruiters/sam",
        found_by="opportunity-crew/run-test",
        found_at=NOW,
    )
    rid = store.upsert_recruiter(lead)
    assert store.upsert_recruiter(lead.model_copy(update={"status": "checked"})) == rid
    assert store.list_recruiters()[0].lead.status == "checked"

    draft = OutreachDraft(
        recruiter_id=rid,
        connection_note="Hi",
        message="Hello",
        found_by="opportunity-crew/run-test",
        found_at=NOW,
    )
    store.add_outreach_draft(draft)
    assert store.list_outreach_drafts(rid)[0].connection_note == "Hi"

    store.add_run(RunReport(run_id="run-test", started_at=NOW, budget_used={"firecrawl": 3}))
    assert store.list_runs()[0].budget_used == {"firecrawl": 3}


def _lead(**kw) -> RecruiterLead:
    data = dict(
        name="Sam Recruiter",
        org="Example Talent",
        profile_url="https://www.linkedin.com/in/sam-recruiter",
        source_url="https://www.linkedin.com/posts/sam-recruiter_hiring-activity-1",
        found_by="opportunity-crew/run-test",
        found_at=NOW,
    )
    data.update(kw)
    return RecruiterLead(**data)


def _draft(rid: int) -> OutreachDraft:
    return OutreachDraft(
        recruiter_id=rid, connection_note="Hi", message="Hello", found_by="x", found_at=NOW
    )


def test_only_a_person_marks_a_recruiter_contacted(store: Store) -> None:
    with pytest.raises(GuardrailError):
        store.upsert_recruiter(_lead(status="contacted"))
    rid = store.upsert_recruiter(_lead(status="checked"))
    with pytest.raises(GuardrailError):
        store.set_recruiter_status(rid, "contacted", actor="system")
    store.set_recruiter_status(rid, "contacted", actor="human")
    # A later run refreshes the record but keeps the person's status and the first finder.
    store.upsert_recruiter(_lead(status="new", found_by="opportunity-crew/run-2"))
    stored = store.get_recruiter(rid)
    assert stored.lead.status == "contacted" and stored.lead.found_by == "opportunity-crew/run-test"
    assert store.list_recruiters(status="contacted")[0].id == rid
    with pytest.raises(KeyError):
        store.set_recruiter_status(999, "rejected", actor="human")


def test_drafts_only_for_checked_recruiters(store: Store) -> None:
    rejected = store.upsert_recruiter(_lead(status="rejected"))
    new = store.upsert_recruiter(_lead(profile_url="https://example.com/r/2", status="new"))
    for rid in (rejected, new):
        with pytest.raises(GuardrailError):
            store.add_outreach_draft(_draft(rid))
    with pytest.raises(KeyError):
        store.add_outreach_draft(_draft(999))


def test_recruiter_keys_cover_profile_and_post(store: Store) -> None:
    store.upsert_recruiter(_lead())
    assert store.recruiter_keys() == {
        url_key("https://www.linkedin.com/in/sam-recruiter"),
        url_key("https://www.linkedin.com/posts/sam-recruiter_hiring-activity-1"),
    }


def test_unknown_posting(store: Store) -> None:
    with pytest.raises(KeyError):
        store.set_workflow_status(999, "archived", actor="human")
