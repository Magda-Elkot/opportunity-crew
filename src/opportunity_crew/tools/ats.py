"""AtsBoardTool: free public job board APIs of ATS vendors (checked in Phase 0).

A posting counts as closed only when its board answers and the job is missing from it.
If the board itself does not answer, the status is unreachable, never closed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

from opportunity_crew.models.common import Provenance
from opportunity_crew.models.config import PayPeriod
from opportunity_crew.models.discovery import FetchedPage, Lead
from opportunity_crew.models.posting import RawPosting
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.http import Http, HttpResult
from opportunity_crew.utils.text import html_to_text

SUPPORTED = ("greenhouse", "lever", "ashby", "workable")

GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/{board}"
LEVER_API = {
    "global": "https://api.lever.co/v0/postings/{board}",
    "eu": "https://api.eu.lever.co/v0/postings/{board}",
}
ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
WORKABLE_API = "https://apply.workable.com/api/v1/widget/accounts/{board}?details=true"

_GREENHOUSE_HOSTS = {
    "job-boards.greenhouse.io",
    "boards.greenhouse.io",
    "job-boards.eu.greenhouse.io",
    "boards.eu.greenhouse.io",
}
_LEVER_PERIODS: dict[str, PayPeriod] = {
    "per-year-salary": "year",
    "per-month-salary": "month",
    "per-hour-wage": "hour",
}


@dataclass(frozen=True)
class AtsRef:
    vendor: str
    board: str
    job_id: str
    region: str = "global"


def parse_ats_url(url: str) -> AtsRef | None:
    """Recognise a job URL on a supported ATS. Returns None for any other URL."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    segs = [s for s in parts.path.split("/") if s]
    if host in _GREENHOUSE_HOSTS:
        if segs[:2] == ["embed", "job_app"]:
            q = parse_qs(parts.query)
            if q.get("for") and q.get("token"):
                return AtsRef("greenhouse", q["for"][0], q["token"][0])
        if len(segs) >= 3 and segs[1] == "jobs" and segs[2].isdigit():
            return AtsRef("greenhouse", segs[0], segs[2])
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and len(segs) >= 2:
        return AtsRef("lever", segs[0], segs[1], "eu" if ".eu." in host else "global")
    if host == "jobs.ashbyhq.com" and len(segs) >= 2:
        return AtsRef("ashby", segs[0], segs[1])
    if host == "apply.workable.com" and len(segs) >= 3 and segs[1] == "j":
        return AtsRef("workable", segs[0], segs[2])
    return None


def _dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, int | float) or (isinstance(value, str) and value.isdigit()):
            return datetime.fromtimestamp(int(value) / 1000, UTC)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OSError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _title_case_board(board: str) -> str:
    return re.sub(r"[-_]+", " ", board).strip().title()


class AtsBoardTool:
    def __init__(self, http: Http, cache: Cache, vendors: list[str]) -> None:
        self.http = http
        self.cache = cache
        self.vendors = [v for v in vendors if v in SUPPORTED]
        self.unsupported = [v for v in vendors if v not in SUPPORTED]

    def supports(self, ref: AtsRef | None) -> bool:
        return ref is not None and ref.vendor in self.vendors

    # Board-level calls (cached per day) -----------------------------------------------------

    def _cached_json(self, url: str) -> HttpResult:
        cached = self.cache.get("ats", url)
        if cached is not None:
            return HttpResult(200, json.loads(cached))
        result = self.http.get_json(url)
        if result.ok:
            self.cache.set("ats", url, json.dumps(result.data))
        return result

    def _board_url(self, vendor: str, board: str, region: str = "global") -> str:
        if vendor == "greenhouse":
            return GREENHOUSE_API.format(board=board) + "/jobs"
        if vendor == "lever":
            return LEVER_API[region].format(board=board) + "?mode=json"
        if vendor == "ashby":
            return ASHBY_API.format(board=board)
        if vendor == "workable":
            return WORKABLE_API.format(board=board)
        raise ValueError(f"unsupported ATS vendor: {vendor}")

    def _board_jobs(self, vendor: str, board: str, region: str = "global") -> list[dict] | None:
        """All jobs on a board, or None when the board does not answer."""
        result = self._cached_json(self._board_url(vendor, board, region))
        if not result.ok:
            return None
        data = result.data
        if isinstance(data, list):
            return data
        return list((data or {}).get("jobs") or [])

    def list_board(self, vendor: str, board: str, provenance: Provenance) -> list[Lead] | None:
        """Leads from one company board (the watchlist). None when the board does not answer."""
        jobs = self._board_jobs(vendor, board)
        if jobs is None:
            return None
        leads: list[Lead] = []
        for job in jobs:
            page = self._page_from_job(vendor, board, job)
            if page is None:
                continue
            raw = RawPosting(
                url=page.url,
                title=page.title,
                company=page.company or _title_case_board(board),
                source=vendor,
                found_by=provenance.found_by,
                found_at=provenance.found_at,
            )
            leads.append(
                Lead(
                    raw=raw,
                    location=page.location,
                    description=page.text,
                    salary_text=page.salary_text,
                    employment_type=page.employment_type,
                    posted_at=page.posted_at,
                )
            )
        return leads

    # One posting ----------------------------------------------------------------------------

    def fetch(self, ref: AtsRef) -> FetchedPage:
        """Fetch one posting. Status is live, closed (board answers, job missing) or unreachable."""
        url_hint = f"{ref.vendor}:{ref.board}/{ref.job_id}"
        if ref.vendor == "greenhouse":
            return self._fetch_greenhouse(ref)
        if ref.vendor == "lever":
            return self._fetch_lever(ref)
        jobs = self._board_jobs(ref.vendor, ref.board, ref.region)
        if jobs is None:
            return FetchedPage(
                url=url_hint,
                status="unreachable",
                source=f"{ref.vendor}-api",
                problem=f"{ref.vendor} board '{ref.board}' did not answer",
            )
        key = "id" if ref.vendor == "ashby" else "shortcode"
        for job in jobs:
            if str(job.get(key, "")).lower() == ref.job_id.lower():
                page = self._page_from_job(ref.vendor, ref.board, job)
                if page is not None:
                    return page
        return FetchedPage(url=url_hint, status="closed", source=f"{ref.vendor}-api")

    def _missing(self, ref: AtsRef, source: str) -> FetchedPage:
        """A job returned 404: closed if the board answers, unreachable otherwise."""
        url_hint = f"{ref.vendor}:{ref.board}/{ref.job_id}"
        if self._board_jobs(ref.vendor, ref.board, ref.region) is None:
            return FetchedPage(
                url=url_hint,
                status="unreachable",
                source=source,
                problem=f"{ref.vendor} board '{ref.board}' did not answer",
            )
        return FetchedPage(url=url_hint, status="closed", source=source)

    def _fetch_greenhouse(self, ref: AtsRef) -> FetchedPage:
        url = GREENHOUSE_API.format(board=ref.board) + f"/jobs/{ref.job_id}?pay_transparency=true"
        result = self.http.get_json(url)
        if result.status == 404:
            return self._missing(ref, "greenhouse-api")
        if not result.ok:
            return FetchedPage(
                url=url, status="unreachable", source="greenhouse-api", problem=result.error
            )
        page = self._page_from_job("greenhouse", ref.board, result.data)
        assert page is not None
        return page

    def _fetch_lever(self, ref: AtsRef) -> FetchedPage:
        url = LEVER_API[ref.region].format(board=ref.board) + f"/{ref.job_id}?mode=json"
        result = self.http.get_json(url)
        if result.status == 404:
            return self._missing(ref, "lever-api")
        if not result.ok:
            return FetchedPage(
                url=url, status="unreachable", source="lever-api", problem=result.error
            )
        page = self._page_from_job("lever", ref.board, result.data)
        assert page is not None
        return page

    # Mapping vendor JSON to FetchedPage -----------------------------------------------------

    def _page_from_job(self, vendor: str, board: str, job: dict) -> FetchedPage | None:
        if vendor == "greenhouse":
            return _greenhouse_page(board, job)
        if vendor == "lever":
            return _lever_page(board, job)
        if vendor == "ashby":
            return _ashby_page(board, job)
        if vendor == "workable":
            return _workable_page(board, job)
        return None


def _greenhouse_page(board: str, job: dict) -> FetchedPage | None:
    url = job.get("absolute_url")
    if not url or not job.get("title"):
        return None
    ranges = job.get("pay_input_ranges") or []
    salary: dict[str, Any] = {}
    if ranges:
        r = ranges[0]
        low = (r.get("min_cents") or 0) / 100 or None
        high = (r.get("max_cents") or 0) / 100 or None
        currency = r.get("currency_type") or None
        amounts = " to ".join(f"{v:,.0f}" for v in (low, high) if v)
        label = f" ({r['title']})" if r.get("title") else ""
        salary = {
            "salary_min": low,
            "salary_max": high,
            "currency": currency,
            "salary_text": f"{currency or ''} {amounts}{label}".strip() or None,
        }
    return FetchedPage(
        url=url,
        status="live",
        source="greenhouse-api",
        title=job["title"].strip(),
        company=job.get("company_name") or _title_case_board(board),
        location=(job.get("location") or {}).get("name"),
        text=html_to_text(job.get("content")),
        posted_at=_dt(job.get("first_published") or job.get("updated_at")),
        **salary,
    )


def _lever_page(board: str, job: dict) -> FetchedPage | None:
    url = job.get("hostedUrl")
    if not url or not job.get("text"):
        return None
    cats = job.get("categories") or {}
    lists = "\n".join(
        f"{item.get('text', '')}\n{html_to_text(item.get('content'))}"
        for item in job.get("lists") or []
    )
    text = "\n".join(
        part
        for part in (
            job.get("descriptionPlain") or html_to_text(job.get("description")),
            lists,
            job.get("additionalPlain") or html_to_text(job.get("additional")),
        )
        if part
    )
    salary = job.get("salaryRange") or {}
    workplace = job.get("workplaceType")
    location = cats.get("location")
    if workplace and location:
        location = f"{location} ({workplace})"
    return FetchedPage(
        url=url,
        status="live",
        source="lever-api",
        title=job["text"].strip(),
        company=_title_case_board(board),
        location=location,
        text=text,
        posted_at=_dt(job.get("createdAt")),
        employment_type=cats.get("commitment"),
        salary_min=salary.get("min"),
        salary_max=salary.get("max"),
        currency=salary.get("currency"),
        salary_period=_LEVER_PERIODS.get(str(salary.get("interval"))),
    )


def _ashby_page(board: str, job: dict) -> FetchedPage | None:
    url = job.get("jobUrl")
    if not url or not job.get("title") or job.get("isListed") is False:
        return None
    places = [job.get("location") or ""] + [
        s.get("location", "") for s in job.get("secondaryLocations") or [] if isinstance(s, dict)
    ]
    location = "; ".join(p for p in places if p)
    if job.get("workplaceType"):
        location = f"{location} ({job['workplaceType']})" if location else job["workplaceType"]
    comp = job.get("compensation") or {}
    return FetchedPage(
        url=url,
        status="live",
        source="ashby-api",
        title=job["title"].strip(),
        company=_title_case_board(board),
        location=location or None,
        text=html_to_text(job.get("descriptionHtml")) or job.get("descriptionPlain") or "",
        posted_at=_dt(job.get("publishedAt")),
        employment_type=job.get("employmentType"),
        salary_text=comp.get("scrapeableCompensationSalarySummary")
        or comp.get("compensationTierSummary"),
    )


def _workable_page(board: str, job: dict) -> FetchedPage | None:
    code = job.get("shortcode")
    if not code or not job.get("title"):
        return None
    place = ", ".join(p for p in (job.get("city"), job.get("state"), job.get("country")) if p)
    if job.get("telecommuting"):
        place = f"{place} (remote)" if place else "Remote"
    return FetchedPage(
        url=f"https://apply.workable.com/{board}/j/{code}",
        status="live",
        source="workable-api",
        title=job["title"].strip(),
        company=_title_case_board(board),
        location=place or None,
        text=html_to_text(job.get("description")),
        posted_at=_dt(job.get("published_on") or job.get("created_at")),
        employment_type=job.get("employment_type"),
    )
