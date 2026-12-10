"""Builders for fictional test records."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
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


def seed_store(db: Path, out_dir: Path) -> dict[str, int]:
    """A store with one of everything the UI and the export show. All fictional."""
    from opportunity_crew.models.package import KeywordRow, TailoredPackage
    from opportunity_crew.models.posting import FitReport
    from opportunity_crew.models.recruiter import OutreachDraft, RecruiterChecks, RecruiterLead
    from opportunity_crew.models.run import RunReport
    from opportunity_crew.services.store import Store

    with Store(db) as store:
        ready = store.upsert_posting(make_posting(requirements=["Zendesk"]))
        store.upsert_fit_report(FitReport(posting_id=ready, score=72, concerns=["night shifts"]))
        store.set_workflow_status(ready, "shortlisted", actor="human")
        folder = out_dir / "1-ExampleCorp-docs-1"
        folder.mkdir(parents=True, exist_ok=True)
        cv, letter = folder / "CV.docx", folder / "Cover letter.docx"
        cv.write_bytes(b"cv")
        letter.write_bytes(b"letter")
        store.add_package(
            TailoredPackage(
                posting_id=ready,
                cv_path=cv,
                cover_letter_path=letter,
                analysis="Technical Support Engineer at ExampleCorp. Fit score 72.",
                keyword_table=[KeywordRow(keyword="Zendesk", in_job_ad=True, in_cv=True)],
                change_log=["Rules: facts copied word for word."],
                gap_alerts=["Must learn Salesforce: asked in this ad and in 2 of 3 others."],
                found_by="opportunity-crew/docs-1",
                found_at=NOW,
            )
        )
        new = store.upsert_posting(
            make_posting(
                url="https://jobs.lever.co/acme/2002",
                title='=HYPERLINK("https://evil.example")',
                company="Acme",
            )
        )
        closed = store.upsert_posting(
            make_posting(url="https://jobs.lever.co/acme/3003", title="Old Role", status="closed")
        )
        rid = store.upsert_recruiter(
            RecruiterLead(
                name="Nadia Fictional",
                org="Northstar Talent",
                profile_url="https://www.linkedin.com/in/nadia-fictional",
                checks=RecruiterChecks(person_real=True, org_real=True, notes="all good"),
                status="checked",
                found_by="opportunity-crew/run-1",
                found_at=NOW,
            )
        )
        store.add_outreach_draft(
            OutreachDraft(
                recruiter_id=rid,
                connection_note="Hi Nadia",
                message="Hello Nadia,\nBest regards",
                found_by="opportunity-crew/run-1",
                found_at=NOW,
            )
        )
        store.add_run(
            RunReport(
                run_id="run-1",
                started_at=NOW,
                finished_at=NOW,
                counts={"listed": 2},
                problems=["board did not answer"],
            )
        )
    return {"ready": ready, "new": new, "closed": closed, "recruiter": rid}
