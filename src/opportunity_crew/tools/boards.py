"""Free job board feeds. A board is a place to find leads, never proof that a job is live.

Board terms (checked in Phase 0):
- Remotive: credit Remotive and link back, about 4 calls a day at most, jobs are delayed 24 hours.
- Remote OK: credit Remote OK and link back.
Each feed is fetched at most once a day (the Cache), and the board URL is kept on the lead.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime

from opportunity_crew.models.common import Provenance
from opportunity_crew.models.discovery import Lead
from opportunity_crew.models.posting import RawPosting
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.http import Http
from opportunity_crew.utils.text import html_to_text, links_in

REMOTIVE_API = "https://remotive.com/api/remote-jobs"
REMOTE_OK_API = "https://remoteok.com/api"


def _dt(value: object) -> datetime | None:
    if not value:
        return None
    try:
        if isinstance(value, int | float) or str(value).isdigit():
            return datetime.fromtimestamp(int(value), UTC)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OSError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class BoardFeeds:
    def __init__(self, http: Http, cache: Cache) -> None:
        self.http = http
        self.cache = cache
        self.readers: dict[str, Callable[[Provenance], list[Lead] | None]] = {
            "remotive": self.remotive,
            "remote-ok": self.remote_ok,
        }

    def supports(self, board: str) -> bool:
        return board in self.readers

    def read(self, board: str, provenance: Provenance) -> list[Lead] | None:
        """Leads from one board, or None when the board did not answer."""
        return self.readers[board](provenance)

    def _feed(self, url: str) -> object | None:
        cached = self.cache.get("board", url)
        if cached is not None:
            return json.loads(cached)
        result = self.http.get_json(url)
        if not result.ok:
            return None
        self.cache.set("board", url, json.dumps(result.data))
        return result.data

    def remotive(self, provenance: Provenance) -> list[Lead] | None:
        data = self._feed(REMOTIVE_API)
        if not isinstance(data, dict):
            return None
        leads = []
        for job in data.get("jobs") or []:
            if not (job.get("url") and job.get("title") and job.get("company_name")):
                continue
            leads.append(
                Lead(
                    raw=RawPosting(
                        url=job["url"],
                        title=job["title"].strip(),
                        company=job["company_name"].strip(),
                        source="remotive",
                        found_by=provenance.found_by,
                        found_at=provenance.found_at,
                    ),
                    location=job.get("candidate_required_location") or None,
                    description=html_to_text(job.get("description")),
                    salary_text=job.get("salary") or None,
                    employment_type=job.get("job_type") or None,
                    posted_at=_dt(job.get("publication_date")),
                    links=links_in(job.get("description")),
                )
            )
        return leads

    def remote_ok(self, provenance: Provenance) -> list[Lead] | None:
        data = self._feed(REMOTE_OK_API)
        if not isinstance(data, list):
            return None
        leads = []
        for job in data:
            if not isinstance(job, dict) or not (job.get("url") and job.get("position")):
                continue
            if not job.get("company"):
                continue
            low, high = job.get("salary_min"), job.get("salary_max")
            salary = f"USD {low} to {high} a year" if low and high and str(low) != "0" else None
            links = links_in(job.get("description"))
            if job.get("apply_url"):
                links.append(str(job["apply_url"]))
            leads.append(
                Lead(
                    raw=RawPosting(
                        url=job["url"],
                        title=str(job["position"]).strip(),
                        company=str(job["company"]).strip(),
                        source="remote-ok",
                        found_by=provenance.found_by,
                        found_at=provenance.found_at,
                    ),
                    location=job.get("location") or None,
                    description=html_to_text(job.get("description")),
                    salary_text=salary,
                    posted_at=_dt(job.get("epoch") or job.get("date")),
                    links=list(dict.fromkeys(links)),
                )
            )
        return leads
