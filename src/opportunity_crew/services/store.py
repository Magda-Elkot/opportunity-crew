"""SQLite store: the source of truth. Excel is exported from it, never written back."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel

from opportunity_crew.models.package import TailoredPackage
from opportunity_crew.models.posting import FitReport, PostingStatus, VerifiedPosting
from opportunity_crew.models.recruiter import OutreachDraft, RecruiterLead, RecruiterStatus
from opportunity_crew.models.run import RunReport
from opportunity_crew.tools.dedupe import company_title_key, url_key

WorkflowStatus = Literal[
    "new",
    "shortlisted",
    "documents_ready",
    "documents_approved",
    "applied",
    "interview",
    "offer",
    "rejected",
    "archived",
]
Actor = Literal["human", "system"]

# The system may only mark documents as ready. Every other move is a human decision.
SYSTEM_ALLOWED_STATUSES: frozenset[str] = frozenset({"documents_ready"})
# The system may file a recruiter as new, checked or rejected. Only a person marks contact.
SYSTEM_RECRUITER_STATUSES: frozenset[str] = frozenset({"new", "checked", "rejected"})
# Drafts are only kept for recruiters whose checks passed.
DRAFT_RECRUITER_STATUSES: frozenset[str] = frozenset({"checked", "contacted"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS postings (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    url_key TEXT NOT NULL,
    ct_key TEXT NOT NULL,
    status TEXT NOT NULL,
    eligibility TEXT NOT NULL,
    workflow_status TEXT NOT NULL DEFAULT 'new',
    data TEXT NOT NULL,
    found_by TEXT NOT NULL,
    found_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recruiters (
    id INTEGER PRIMARY KEY,
    profile_url TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    data TEXT NOT NULL,
    found_by TEXT NOT NULL,
    found_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outreach_drafts (
    id INTEGER PRIMARY KEY,
    recruiter_id INTEGER NOT NULL REFERENCES recruiters(id),
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS packages (
    id INTEGER PRIMARY KEY,
    posting_id INTEGER NOT NULL REFERENCES postings(id),
    data TEXT NOT NULL,
    found_by TEXT NOT NULL,
    found_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fit_reports (
    posting_id INTEGER PRIMARY KEY REFERENCES postings(id),
    data TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen (
    key TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    run_id TEXT NOT NULL,
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    data TEXT NOT NULL
);
"""


class GuardrailError(RuntimeError):
    """An operation was refused because it would break a project guardrail."""


class StoredPosting(BaseModel):
    id: int
    workflow_status: WorkflowStatus
    posting: VerifiedPosting


class StoredRecruiter(BaseModel):
    id: int
    lead: RecruiterLead


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = path
        # CrewAI runs Flow steps in a worker thread. Steps run one at a time, so one
        # connection shared across threads is safe here.
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_SCHEMA)
        self._migrate()
        self._depth = 0

    def _migrate(self) -> None:
        """Columns added after a store was first created."""
        columns = {r["name"] for r in self._conn.execute("PRAGMA table_info(recruiters)")}
        if "status_by" not in columns:  # Phase 5: who set the recruiter status
            self._conn.execute(
                "ALTER TABLE recruiters ADD COLUMN status_by TEXT NOT NULL DEFAULT 'system'"
            )
            self._conn.execute(
                "UPDATE recruiters SET status_by = 'human' WHERE status = 'contacted'"
            )
            self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # Transactions -------------------------------------------------------------

    @property
    def snapshot_path(self) -> Path | None:
        if str(self.path) == ":memory:":
            return None
        path = Path(self.path)
        return path.with_name(path.name + ".snapshot")

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run writes atomically. A snapshot is taken first and deleted on success.

        If the block fails, the transaction is rolled back and the snapshot is kept
        for manual recovery.
        """
        if self._depth:
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        snapshot = self.snapshot_path
        if snapshot is not None:
            target = sqlite3.connect(str(snapshot))
            try:
                self._conn.backup(target)
            finally:
                target.close()
        self._depth = 1
        try:
            with self._conn:
                yield
        finally:
            self._depth = 0
        if snapshot is not None:
            snapshot.unlink(missing_ok=True)

    # Postings -----------------------------------------------------------------

    def upsert_posting(self, posting: VerifiedPosting) -> int:
        """Insert a posting, or refresh it if the URL is known.

        A refresh keeps the original found_by, found_at and workflow status.
        """
        url = str(posting.url)
        data = posting.model_dump_json()
        with self.transaction():
            row = self._conn.execute("SELECT id FROM postings WHERE url = ?", (url,)).fetchone()
            if row:
                self._conn.execute(
                    "UPDATE postings SET status = ?, eligibility = ?, data = json_set(?, "
                    "'$.found_by', found_by, '$.found_at', found_at), updated_at = ? WHERE id = ?",
                    (posting.status, posting.eligibility, data, _now(), row["id"]),
                )
                return int(row["id"])
            cur = self._conn.execute(
                "INSERT INTO postings (url, url_key, ct_key, status, eligibility, data, found_by, "
                "found_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    url,
                    url_key(url),
                    company_title_key(posting.company, posting.title),
                    posting.status,
                    posting.eligibility,
                    data,
                    posting.found_by,
                    posting.found_at.isoformat(),
                    _now(),
                ),
            )
            return int(cur.lastrowid or 0)

    def _row_to_posting(self, row: sqlite3.Row) -> StoredPosting:
        return StoredPosting(
            id=row["id"],
            workflow_status=row["workflow_status"],
            posting=VerifiedPosting.model_validate_json(row["data"]),
        )

    def get_posting(self, posting_id: int) -> StoredPosting | None:
        row = self._conn.execute("SELECT * FROM postings WHERE id = ?", (posting_id,)).fetchone()
        return self._row_to_posting(row) if row else None

    def list_postings(
        self,
        status: PostingStatus | None = "live",
        workflow_status: WorkflowStatus | None = None,
    ) -> list[StoredPosting]:
        """List postings. By default only live ones: closed postings are never listed."""
        sql, args = "SELECT * FROM postings WHERE 1 = 1", []
        if status is not None:
            sql += " AND status = ?"
            args.append(status)
        if workflow_status is not None:
            sql += " AND workflow_status = ?"
            args.append(workflow_status)
        rows = self._conn.execute(sql + " ORDER BY id", args).fetchall()
        return [self._row_to_posting(r) for r in rows]

    def known_dedupe_keys(self) -> set[str]:
        rows = self._conn.execute("SELECT url_key, ct_key FROM postings").fetchall()
        return {r["url_key"] for r in rows} | {r["ct_key"] for r in rows}

    def set_workflow_status(self, posting_id: int, status: WorkflowStatus, actor: Actor) -> None:
        if status not in get_args(WorkflowStatus):
            raise ValueError(f"unknown workflow status: {status}")
        if actor != "human" and status not in SYSTEM_ALLOWED_STATUSES:
            raise GuardrailError(f"only a human can set workflow status '{status}'")
        with self.transaction():
            cur = self._conn.execute(
                "UPDATE postings SET workflow_status = ?, updated_at = ? WHERE id = ?",
                (status, _now(), posting_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"no posting with id {posting_id}")

    def postings_ready_for_documents(self) -> list[StoredPosting]:
        """Shortlisted, live postings that this system found."""
        return [
            p
            for p in self.list_postings(status="live", workflow_status="shortlisted")
            if p.posting.found_by_system
        ]

    # Fit reports --------------------------------------------------------------

    def upsert_fit_report(self, report: FitReport) -> None:
        if self.get_posting(report.posting_id) is None:
            raise KeyError(f"no posting with id {report.posting_id}")
        with self.transaction():
            self._conn.execute(
                "INSERT OR REPLACE INTO fit_reports (posting_id, data, updated_at) "
                "VALUES (?, ?, ?)",
                (report.posting_id, report.model_dump_json(), _now()),
            )

    def get_fit_report(self, posting_id: int) -> FitReport | None:
        row = self._conn.execute(
            "SELECT data FROM fit_reports WHERE posting_id = ?", (posting_id,)
        ).fetchone()
        return FitReport.model_validate_json(row["data"]) if row else None

    # Seen leads (delta search) ------------------------------------------------

    def mark_seen(self, keys: list[str], reason: str, run_id: str) -> None:
        """Remember leads that were checked and not listed, so later runs skip them."""
        with self.transaction():
            self._conn.executemany(
                "INSERT OR IGNORE INTO seen (key, reason, run_id, seen_at) VALUES (?, ?, ?, ?)",
                [(k, reason, run_id, _now()) for k in keys],
            )

    def seen_keys(self) -> set[str]:
        return {r["key"] for r in self._conn.execute("SELECT key FROM seen").fetchall()}

    # Packages -----------------------------------------------------------------

    def add_package(self, package: TailoredPackage) -> int:
        """Store documents for a posting, then mark the posting documents_ready.

        Refused unless the posting is shortlisted, live and found by this system.
        """
        stored = self.get_posting(package.posting_id)
        if stored is None:
            raise KeyError(f"no posting with id {package.posting_id}")
        if not stored.posting.found_by_system:
            raise GuardrailError("documents are only built for postings this system found")
        if stored.workflow_status != "shortlisted" or stored.posting.status != "live":
            raise GuardrailError("documents are only built for shortlisted, live postings")
        with self.transaction():
            cur = self._conn.execute(
                "INSERT INTO packages (posting_id, data, found_by, found_at) VALUES (?, ?, ?, ?)",
                (
                    package.posting_id,
                    package.model_dump_json(),
                    package.found_by,
                    package.found_at.isoformat(),
                ),
            )
            self.set_workflow_status(package.posting_id, "documents_ready", actor="system")
            return int(cur.lastrowid or 0)

    def list_packages(self, posting_id: int) -> list[TailoredPackage]:
        rows = self._conn.execute(
            "SELECT data FROM packages WHERE posting_id = ? ORDER BY id", (posting_id,)
        ).fetchall()
        return [TailoredPackage.model_validate_json(r["data"]) for r in rows]

    # Recruiters ---------------------------------------------------------------

    def upsert_recruiter(self, lead: RecruiterLead) -> int:
        """Insert a recruiter, or refresh it if the profile URL is known.

        A refresh keeps the original found_by and found_at, and any status a person set.
        """
        if lead.status not in SYSTEM_RECRUITER_STATUSES:
            raise GuardrailError(f"only a human can set recruiter status '{lead.status}'")
        url = str(lead.profile_url)
        with self.transaction():
            row = self._conn.execute(
                "SELECT id, status, status_by FROM recruiters WHERE profile_url = ?", (url,)
            ).fetchone()
            if row:
                status = row["status"] if row["status_by"] == "human" else lead.status
                self._conn.execute(
                    "UPDATE recruiters SET status = ?, data = json_set(?, '$.found_by', "
                    "found_by, '$.found_at', found_at, '$.status', ?), updated_at = ? "
                    "WHERE id = ?",
                    (status, lead.model_dump_json(), status, _now(), row["id"]),
                )
                return int(row["id"])
            cur = self._conn.execute(
                "INSERT INTO recruiters (profile_url, status, data, found_by, found_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    url,
                    lead.status,
                    lead.model_dump_json(),
                    lead.found_by,
                    lead.found_at.isoformat(),
                    _now(),
                ),
            )
            return int(cur.lastrowid or 0)

    def list_recruiters(self, status: RecruiterStatus | None = None) -> list[StoredRecruiter]:
        sql, args = "SELECT id, data FROM recruiters", []
        if status is not None:
            sql += " WHERE status = ?"
            args.append(status)
        rows = self._conn.execute(sql + " ORDER BY id", args).fetchall()
        return [
            StoredRecruiter(id=r["id"], lead=RecruiterLead.model_validate_json(r["data"]))
            for r in rows
        ]

    def get_recruiter(self, recruiter_id: int) -> StoredRecruiter | None:
        row = self._conn.execute(
            "SELECT id, data FROM recruiters WHERE id = ?", (recruiter_id,)
        ).fetchone()
        if row is None:
            return None
        return StoredRecruiter(id=row["id"], lead=RecruiterLead.model_validate_json(row["data"]))

    def recruiter_keys(self) -> set[str]:
        """Dedupe keys of every stored recruiter: profile URL and the post it was found on."""
        rows = self._conn.execute(
            "SELECT profile_url, json_extract(data, '$.source_url') AS source FROM recruiters"
        ).fetchall()
        return {url_key(r["profile_url"]) for r in rows} | {
            url_key(r["source"]) for r in rows if r["source"]
        }

    def set_recruiter_status(
        self, recruiter_id: int, status: RecruiterStatus, actor: Actor
    ) -> None:
        if status not in get_args(RecruiterStatus):
            raise ValueError(f"unknown recruiter status: {status}")
        if actor != "human" and status not in SYSTEM_RECRUITER_STATUSES:
            raise GuardrailError(f"only a human can set recruiter status '{status}'")
        with self.transaction():
            cur = self._conn.execute(
                "UPDATE recruiters SET status = ?, status_by = ?, "
                "data = json_set(data, '$.status', ?), updated_at = ? WHERE id = ?",
                (status, actor, status, _now(), recruiter_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"no recruiter with id {recruiter_id}")

    def add_outreach_draft(self, draft: OutreachDraft) -> int:
        """Store a draft. Refused unless the recruiter is checked (or a person made contact)."""
        stored = self.get_recruiter(draft.recruiter_id)
        if stored is None:
            raise KeyError(f"no recruiter with id {draft.recruiter_id}")
        if stored.lead.status not in DRAFT_RECRUITER_STATUSES:
            raise GuardrailError(
                f"drafts are only kept for checked recruiters, not '{stored.lead.status}'"
            )
        with self.transaction():
            cur = self._conn.execute(
                "INSERT INTO outreach_drafts (recruiter_id, data, created_at) VALUES (?, ?, ?)",
                (draft.recruiter_id, draft.model_dump_json(), _now()),
            )
            return int(cur.lastrowid or 0)

    def list_outreach_drafts(self, recruiter_id: int) -> list[OutreachDraft]:
        rows = self._conn.execute(
            "SELECT data FROM outreach_drafts WHERE recruiter_id = ? ORDER BY id", (recruiter_id,)
        ).fetchall()
        return [OutreachDraft.model_validate_json(r["data"]) for r in rows]

    # Run log ------------------------------------------------------------------

    def add_run(self, report: RunReport) -> None:
        with self.transaction():
            self._conn.execute(
                "INSERT OR REPLACE INTO runs (run_id, started_at, data) VALUES (?, ?, ?)",
                (report.run_id, report.started_at.isoformat(), report.model_dump_json()),
            )

    def list_runs(self) -> list[RunReport]:
        rows = self._conn.execute("SELECT data FROM runs ORDER BY started_at").fetchall()
        return [RunReport.model_validate_json(r["data"]) for r in rows]
