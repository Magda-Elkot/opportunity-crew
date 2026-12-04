"""Firecrawl client for search and page scrapes. Every call goes through the BudgetMeter.

Credit costs (checked in Phase 0): a search costs 2 credits per 10 results, a scrape 1 credit.
Scrapes used to check a posting's status pass maxAge 0: a cached page cannot prove it is live.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

from opportunity_crew.tools.budget import BudgetMeter
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.http import Http
from opportunity_crew.utils.text import repair_mojibake

PROVIDER = "firecrawl"
API = "https://api.firecrawl.dev/v2"
SCRAPE_CREDITS = 1


def search_credits(limit: int) -> int:
    return 2 * math.ceil(limit / 10)


@dataclass(frozen=True)
class SearchHit:
    url: str
    title: str
    description: str


@dataclass(frozen=True)
class Scrape:
    url: str
    status_code: int
    markdown: str
    title: str


class Firecrawl:
    def __init__(self, api_key: str | None, http: Http, budget: BudgetMeter, cache: Cache) -> None:
        self.api_key = api_key or None
        self.http = http
        self.budget = budget
        self.cache = cache
        self.problems: list[str] = []

    @property
    def available(self) -> bool:
        return self.api_key is not None and PROVIDER not in self.budget.skipped

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        """Search the web. Returns [] ("no result") when unavailable, over budget or failing."""
        cached = self.cache.get("firecrawl-search", f"{limit}|{query}")
        if cached is not None:
            return [SearchHit(**h) for h in json.loads(cached)]
        if not self.available:
            return []
        if not self.budget.spend(PROVIDER, search_credits(limit), f"search: {query}"):
            self.problems.append(f"firecrawl budget reached before search: {query}")
            return []
        result = self.http.post_json(
            f"{API}/search", {"query": query, "limit": limit}, headers=self._headers()
        )
        if not result.ok:
            self.problems.append(f"firecrawl search failed ({result.error}): {query}")
            return []
        data = (result.data or {}).get("data") or {}
        rows = data.get("web", []) if isinstance(data, dict) else data
        hits = [
            SearchHit(
                url=str(r.get("url", "")),
                title=str(r.get("title") or ""),
                description=str(r.get("description") or ""),
            )
            for r in rows
            if r.get("url")
        ]
        self.cache.set(
            "firecrawl-search", f"{limit}|{query}", json.dumps([h.__dict__ for h in hits])
        )
        return hits

    def scrape_live(self, url: str) -> Scrape | None:
        """Fetch one page fresh (maxAge 0). None means no result: unavailable or over budget."""
        cached = self.cache.get("firecrawl-scrape", url)
        if cached is not None:
            data = json.loads(cached)
            return Scrape(**{**data, "markdown": repair_mojibake(data["markdown"])})
        if not self.available:
            return None
        if not self.budget.spend(PROVIDER, SCRAPE_CREDITS, f"scrape: {url}"):
            self.problems.append(f"firecrawl budget reached before scrape: {url}")
            return None
        result = self.http.post_json(
            f"{API}/scrape",
            {"url": url, "formats": ["markdown"], "maxAge": 0, "onlyMainContent": True},
            headers=self._headers(),
        )
        if not result.ok:
            self.problems.append(f"firecrawl scrape failed ({result.error}): {url}")
            return None
        data = (result.data or {}).get("data") or {}
        meta = data.get("metadata") or {}
        scrape = Scrape(
            url=url,
            status_code=int(meta.get("statusCode") or 0),
            markdown=repair_mojibake(str(data.get("markdown") or "")),
            title=str(meta.get("title") or ""),
        )
        self.cache.set("firecrawl-scrape", url, json.dumps(scrape.__dict__))
        return scrape
