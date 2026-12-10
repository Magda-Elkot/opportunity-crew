"""A fake web for tests: fixed JSON answers per URL, served through httpx.MockTransport.

All companies, people and postings here are fictional. Payload shapes follow the real
public APIs checked in Phase 0.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any
from urllib.parse import urlsplit

import httpx

from opportunity_crew.tools.http import Http


class FakeWeb:
    def __init__(self, routes: dict[str, tuple[int, Any]] | None = None) -> None:
        self.routes: dict[str, tuple[int, Any]] = dict(routes or {})
        self.calls: Counter[str] = Counter()
        self.bodies: list[dict[str, Any]] = []
        self.searches: list[tuple[str, Any]] = []

    def add(self, url: str, data: Any, status: int = 200) -> None:
        self.routes[url] = (status, data)

    def add_search(self, contains: str, hits: list[tuple[str, str, str]]) -> None:
        """Answer Firecrawl searches whose query contains `contains`. First match wins.

        hits are (url, title, description).
        """
        rows = [{"url": u, "title": t, "description": d} for u, t, d in hits]
        self.searches.append((contains, {"success": True, "data": {"web": rows}}))

    def _handler(self, request: httpx.Request) -> httpx.Response:
        parts = urlsplit(str(request.url))
        base = f"{parts.scheme}://{parts.netloc}{parts.path}"
        self.calls[base] += 1
        body = json.loads(request.content) if request.content else None
        if body is not None:
            self.bodies.append(body)
        if body and parts.path.endswith("/search"):
            for contains, data in self.searches:
                if contains in str(body.get("query", "")):
                    return httpx.Response(200, json=data)
        for key in (str(request.url), base):
            if key in self.routes:
                status, data = self.routes[key]
                return httpx.Response(status, json=data)
        return httpx.Response(404, json={"error": "not found"})

    def http(self) -> Http:
        return Http(httpx.Client(transport=httpx.MockTransport(self._handler)))


GH = "https://boards-api.greenhouse.io/v1/boards"


def greenhouse_job(
    board: str,
    job_id: int,
    title: str,
    location: str,
    content: str,
    pay: tuple[int, int, str] | None = None,
) -> dict[str, Any]:
    job: dict[str, Any] = {
        "id": job_id,
        "title": title,
        "absolute_url": f"https://job-boards.greenhouse.io/{board}/jobs/{job_id}",
        "location": {"name": location},
        "company_name": board.title(),
        "first_published": "2026-12-01T09:00:00-05:00",
        "updated_at": "2026-12-02T09:00:00-05:00",
        "content": content,
    }
    if pay:
        job["pay_input_ranges"] = [
            {
                "min_cents": pay[0] * 100,
                "max_cents": pay[1] * 100,
                "currency_type": pay[2],
                "title": "Base salary",
            }
        ]
    return job


def add_greenhouse_board(web: FakeWeb, board: str, jobs: list[dict[str, Any]]) -> None:
    web.add(
        f"{GH}/{board}/jobs",
        {
            "jobs": [{k: v for k, v in j.items() if k != "content"} for j in jobs],
            "meta": {"total": len(jobs)},
        },
    )
    for j in jobs:
        web.add(f"{GH}/{board}/jobs/{j['id']}", j)


ELIGIBLE_HTML = (
    "&lt;h3&gt;About the role&lt;/h3&gt;&lt;p&gt;You will answer customer questions by email and "
    "chat.&lt;/p&gt;&lt;p&gt;We hire anywhere in EMEA, including Egypt.&lt;/p&gt;"
    "&lt;h3&gt;Requirements&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;1+ years of experience in SaaS "
    "support&lt;/li&gt;&lt;li&gt;Experience with Zendesk and SQL&lt;/li&gt;&lt;/ul&gt;"
)
RESTRICTED_HTML = (
    "<p>You will handle tickets by email.</p><p>Candidates must be based in the United States.</p>"
)
COMPANY_BLURB_HTML = (
    "<p>Our teams span Europe, the Middle East and Africa.</p><p>You will reply to tickets.</p>"
)


def fake_pdf_converter(pages: int):
    """A PageCountChecker converter that writes a PDF of `pages` blank A4 pages."""
    from pathlib import Path

    from pypdf import PdfWriter

    def convert(docx: Path, out_dir: Path) -> Path:
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=595.28, height=841.89)
        pdf = out_dir / (docx.stem + ".pdf")
        with pdf.open("wb") as fh:
            writer.write(fh)
        return pdf

    return convert
