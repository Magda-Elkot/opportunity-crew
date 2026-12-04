"""PageFetchTool: open the employer page for one posting and say whether it is live.

Free ATS APIs first. A paid, fresh (maxAge 0) scrape only for other employer pages.
Board pages are never treated as the employer page.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from opportunity_crew.models.discovery import FetchedPage
from opportunity_crew.tools.ats import AtsBoardTool, parse_ats_url
from opportunity_crew.tools.firecrawl import Firecrawl

# Hosts of job boards and aggregators: their pages are leads, not employer pages.
BOARD_HOSTS = {
    "remotive.com",
    "remoteok.com",
    "remoterocketship.com",
    "builtin.com",
    "wellfound.com",
    "weworkremotely.com",
    "linkedin.com",
    "indeed.com",
    "glassdoor.com",
}
_CLOSED_WORDS = re.compile(
    r"(no longer (accepting|available|open)|position (has been )?(filled|closed)|"
    r"job (is )?(closed|expired|not found)|this job has expired|page not found)",
    re.IGNORECASE,
)


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


def is_board_url(url: str) -> bool:
    host = host_of(url)
    return any(host == h or host.endswith("." + h) for h in BOARD_HOSTS)


class PageFetchTool:
    def __init__(self, ats: AtsBoardTool, firecrawl: Firecrawl) -> None:
        self.ats = ats
        self.firecrawl = firecrawl

    def can_fetch(self, url: str) -> bool:
        if is_board_url(url):
            return False
        return self.ats.supports(parse_ats_url(url)) or self.firecrawl.available

    def fetch(self, url: str) -> FetchedPage:
        if is_board_url(url):
            return FetchedPage(
                url=url,
                status="unreachable",
                source="none",
                problem="board page, not an employer page",
            )
        ref = parse_ats_url(url)
        if self.ats.supports(ref):
            assert ref is not None
            page = self.ats.fetch(ref)
            return page if page.status == "live" else page.model_copy(update={"url": url})
        scrape = self.firecrawl.scrape_live(url)
        if scrape is None:
            return FetchedPage(
                url=url,
                status="unreachable",
                source="firecrawl",
                problem="no free API for this page and no paid scrape available",
            )
        if scrape.status_code in (404, 410):
            return FetchedPage(url=url, status="closed", source="firecrawl")
        if scrape.status_code != 200 or not scrape.markdown.strip():
            return FetchedPage(
                url=url,
                status="unreachable",
                source="firecrawl",
                problem=f"scrape returned status {scrape.status_code}",
            )
        head = scrape.markdown[:1500]
        if _CLOSED_WORDS.search(head):
            return FetchedPage(url=url, status="closed", source="firecrawl", text=scrape.markdown)
        return FetchedPage(
            url=url, status="live", source="firecrawl", title=scrape.title, text=scrape.markdown
        )
