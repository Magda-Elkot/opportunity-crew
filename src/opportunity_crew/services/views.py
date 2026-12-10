"""Flat rows read from the store, shared by the Streamlit pages and the Excel export.

Read only: nothing here writes to the store. Closed postings are never listed.
"""

from __future__ import annotations

from typing import Any

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.package import TailoredPackage
from opportunity_crew.services.store import Store, StoredPosting
from opportunity_crew.tools.rank import Ranker

Row = dict[str, Any]


def _tri(value: bool | None) -> str:
    return "unknown" if value is None else ("yes" if value else "no")


def _ordered(store: Store, profile: SearchProfile | None) -> list[StoredPosting]:
    """Live postings, best first by the profile's ranking (or by id without a profile)."""
    postings = store.list_postings()
    if profile is None:
        return postings
    ranker = Ranker(profile)
    return sorted(postings, key=lambda sp: ranker.sort_key(sp.posting))


def posting_rows(store: Store, profile: SearchProfile | None = None) -> list[Row]:
    rows = []
    for sp in _ordered(store, profile):
        p = sp.posting
        fit = store.get_fit_report(sp.id)
        packages = store.list_packages(sp.id)
        rows.append(
            {
                "id": sp.id,
                "status": sp.workflow_status,
                "title": p.title,
                "company": p.company,
                "eligibility": p.eligibility.replace("_", " "),
                "eligibility_quote": p.eligibility_quote or "",
                "channel": p.channel or "",
                "pay": p.salary_text or "",
                "experience": p.experience_required or "",
                "shifts": p.shifts or "",
                "fit": fit.score if fit else None,
                "gaps": "; ".join(fit.must_have_gaps) if fit else "",
                "concerns": "; ".join(fit.concerns) if fit else "",
                "flags": ", ".join(p.flags),
                "posted": p.posted_at.date().isoformat() if p.posted_at else "",
                "documents": str(packages[-1].cv_path.parent) if packages else "",
                "url": str(p.url),
                "found_by": p.found_by,
                "found_at": p.found_at.isoformat(timespec="minutes"),
            }
        )
    return rows


def recruiter_rows(store: Store) -> list[Row]:
    rows = []
    for sr in store.list_recruiters():
        lead, ch = sr.lead, sr.lead.checks
        drafts = store.list_outreach_drafts(sr.id)
        rows.append(
            {
                "id": sr.id,
                "status": lead.status,
                "name": lead.name,
                "title": lead.title,
                "org": lead.org,
                "person_real": _tri(ch.person_real),
                "org_real": _tri(ch.org_real),
                "charges_candidates": _tri(ch.charges_candidates),
                "signals": "; ".join(ch.scam_signals),
                "notes": ch.notes,
                "why_relevant": lead.why_relevant,
                "drafts": len(drafts),
                "profile_url": str(lead.profile_url),
                "found_on": str(lead.source_url) if lead.source_url else "",
                "found_by": lead.found_by,
                "found_at": lead.found_at.isoformat(timespec="minutes"),
            }
        )
    return rows


def latest_packages(store: Store) -> list[tuple[StoredPosting, TailoredPackage]]:
    """The newest package of every live posting that has one, newest first."""
    out = []
    for sp in store.list_postings():
        packages = store.list_packages(sp.id)
        if packages:
            out.append((sp, packages[-1]))
    return sorted(out, key=lambda pair: pair[1].found_at, reverse=True)


def package_rows(store: Store) -> list[Row]:
    return [
        {
            "posting_id": sp.id,
            "status": sp.workflow_status,
            "title": sp.posting.title,
            "company": sp.posting.company,
            "cv": str(pkg.cv_path),
            "cover_letter": str(pkg.cover_letter_path or ""),
            "analysis": pkg.analysis,
            "alerts": " | ".join(pkg.gap_alerts),
            "built_at": pkg.found_at.isoformat(timespec="minutes"),
        }
        for sp, pkg in latest_packages(store)
    ]


def run_rows(store: Store) -> list[Row]:
    rows = []
    for r in reversed(store.list_runs()):
        seconds = (r.finished_at - r.started_at).total_seconds() if r.finished_at else None
        rows.append(
            {
                "run_id": r.run_id,
                "started": r.started_at.isoformat(timespec="minutes"),
                "seconds": round(seconds) if seconds is not None else None,
                "listed": r.counts.get("listed", 0),
                "packages": r.counts.get("packages", 0),
                "recruiters": r.counts.get("recruiters_checked", 0),
                "agent_tokens": r.counts.get("agent_tokens", 0),
                "credits": sum(r.budget_used.values()),
                "problems": len(r.problems),
            }
        )
    return rows
