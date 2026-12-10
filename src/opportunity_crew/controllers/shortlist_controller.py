"""The human gates: every status change a person makes, from the CLI or the UI.

The store already refuses a system actor for any decision. This controller adds the order of
the workflow, so a click cannot skip a step or undo one by accident: a role you applied for is
never sent back to "shortlisted", and documents are approved only when they exist.

Each move names the approval in `approvals` (search profile) that covers it. Only "human" is
accepted there, so the check is a second lock, not a setting.
"""

from __future__ import annotations

from dataclasses import dataclass

from opportunity_crew.models.config import Approvals
from opportunity_crew.models.recruiter import RecruiterStatus
from opportunity_crew.services.store import GuardrailError, Store, WorkflowStatus


class MoveRefused(GuardrailError):
    """A status change that the workflow does not allow from where the record is now."""


@dataclass(frozen=True)
class Move:
    sources: frozenset[str]
    approval: str
    label: str


_OPEN = frozenset({"new", "shortlisted", "documents_ready", "documents_approved"})

# target status: where it may come from, the approval that covers it, and a label for people.
POSTING_MOVES: dict[str, Move] = {
    "shortlisted": Move(frozenset({"new", "documents_ready"}), "shortlist", "Shortlist"),
    "new": Move(
        frozenset({"shortlisted", "documents_ready", "archived"}), "shortlist", "Back to new"
    ),
    "documents_approved": Move(frozenset({"documents_ready"}), "documents", "Approve documents"),
    "applied": Move(_OPEN, "apply", "I applied"),
    "interview": Move(frozenset({"applied"}), "apply", "Interview"),
    "offer": Move(frozenset({"interview"}), "apply", "Offer"),
    "rejected": Move(frozenset({"applied", "interview", "offer"}), "apply", "Employer said no"),
    "archived": Move(
        frozenset({*_OPEN, "applied", "interview", "offer", "rejected"}), "shortlist", "Archive"
    ),
}

RECRUITER_MOVES: dict[str, Move] = {
    "checked": Move(frozenset({"new"}), "send_messages", "I checked them myself"),
    "contacted": Move(frozenset({"checked"}), "send_messages", "I contacted them"),
    "rejected": Move(frozenset({"new", "checked"}), "send_messages", "Reject"),
}


class StatusController:
    def __init__(self, store: Store, approvals: Approvals | None = None) -> None:
        self.store = store
        approvals = approvals or Approvals()
        self._approvals = {
            "shortlist": approvals.shortlist,
            "documents": approvals.documents,
            "send_messages": approvals.send_messages,
            "apply": approvals.apply,
        }

    def _require_human(self, approval: str) -> None:
        if self._approvals[approval] != "human":
            raise MoveRefused(f"approvals.{approval} must be 'human'")

    # Postings -------------------------------------------------------------------------------

    def posting_targets(self, current: str) -> list[str]:
        """Statuses a person may move a posting to from `current`."""
        return [t for t, m in POSTING_MOVES.items() if current in m.sources]

    def move_posting(self, posting_id: int, target: WorkflowStatus) -> str:
        stored = self.store.get_posting(posting_id)
        if stored is None:
            raise MoveRefused(f"[{posting_id}] no such posting")
        move = POSTING_MOVES.get(target)
        if move is None:
            raise MoveRefused(f"[{posting_id}] a person cannot set '{target}'")
        current = stored.workflow_status
        if current not in move.sources:
            raise MoveRefused(f"[{posting_id}] not changed: it is {current}")
        self._require_human(move.approval)
        if target == "documents_approved":
            self._check_documents(posting_id)
        self.store.set_workflow_status(posting_id, target, actor="human")
        p = stored.posting
        return f"[{posting_id}] {target}: {p.title} at {p.company}"

    def _check_documents(self, posting_id: int) -> None:
        packages = self.store.list_packages(posting_id)
        if not packages:
            raise MoveRefused(f"[{posting_id}] no documents to approve")
        latest = packages[-1]
        missing = [
            p.name for p in (latest.cv_path, latest.cover_letter_path) if p and not p.is_file()
        ]
        if missing:
            raise MoveRefused(
                f"[{posting_id}] documents missing on disk: {', '.join(missing)}; "
                "shortlist the role again to rebuild them"
            )

    # Recruiters -----------------------------------------------------------------------------

    def recruiter_targets(self, current: str) -> list[str]:
        return [t for t, m in RECRUITER_MOVES.items() if current in m.sources]

    def move_recruiter(self, recruiter_id: int, target: RecruiterStatus) -> str:
        stored = self.store.get_recruiter(recruiter_id)
        if stored is None:
            raise MoveRefused(f"[{recruiter_id}] no such recruiter")
        move = RECRUITER_MOVES.get(target)
        if move is None:
            raise MoveRefused(f"[{recruiter_id}] a person cannot set '{target}'")
        current = stored.lead.status
        if current not in move.sources:
            raise MoveRefused(f"[{recruiter_id}] not changed: it is {current}")
        self._require_human(move.approval)
        self.store.set_recruiter_status(recruiter_id, target, actor="human")
        return f"[{recruiter_id}] {target}: {stored.lead.name}, {stored.lead.org}"
