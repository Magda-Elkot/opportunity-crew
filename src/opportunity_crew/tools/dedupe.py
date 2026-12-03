"""Deterministic deduplication: on URL, then on company plus title.

Runs before any agent sees postings, across sources and against stored records.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Generic, Protocol, TypeVar
from urllib.parse import parse_qsl, urlencode, urlsplit

# Query parameters that only track where a click came from.
_TRACKING_PARAMS = re.compile(
    r"^(utm_\w+|ref|refs|source|src|gh_src|lever-source|lever-origin|fbclid|gclid|trk|"
    r"trackingid|mc_cid|mc_eid|_hsenc|_hsmi)$",
    re.IGNORECASE,
)
# Host aliases that serve the same job page.
_HOST_ALIASES = {
    "boards.greenhouse.io": "job-boards.greenhouse.io",
    "job-boards.eu.greenhouse.io": "job-boards.greenhouse.io",
    "boards.eu.greenhouse.io": "job-boards.greenhouse.io",
}
# Path suffixes that point at the application form of the same job.
_APPLY_SUFFIXES = ("/apply", "/application")
_COMPANY_SUFFIXES = re.compile(
    r"\b(inc|incorporated|llc|ltd|limited|gmbh|ag|sa|bv|plc|co|corp|corporation)\b"
)


def url_key(url: str) -> str:
    """Canonical form of a job URL, prefixed with 'url:'."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    host = _HOST_ALIASES.get(host, host)
    path = re.sub(r"/{2,}", "/", parts.path).rstrip("/")
    for suffix in _APPLY_SUFFIXES:
        if path.lower().endswith(suffix):
            path = path[: -len(suffix)]
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not _TRACKING_PARAMS.match(k)
    )
    canonical = host + path
    if query:
        canonical += "?" + urlencode(query)
    return "url:" + canonical


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9+#]+", " ", text.lower())
    return " ".join(text.split())


def company_title_key(company: str, title: str) -> str:
    """Key for the same role posted at several URLs, prefixed with 'ct:'."""
    company_norm = " ".join(_COMPANY_SUFFIXES.sub(" ", _normalise(company)).split())
    return f"ct:{company_norm}|{_normalise(title)}"


class Dedupable(Protocol):
    @property
    def url(self) -> object: ...

    @property
    def company(self) -> str: ...

    @property
    def title(self) -> str: ...


T = TypeVar("T", bound=Dedupable)


@dataclass
class DedupeResult(Generic[T]):  # noqa: UP046 (Python 3.11 has no PEP 695 syntax)
    unique: list[T] = field(default_factory=list)
    duplicates: list[tuple[T, str]] = field(default_factory=list)


def dedupe(items: Iterable[T], known_keys: Iterable[str] = ()) -> DedupeResult[T]:
    """Keep the first of each posting. Duplicates are returned with the reason."""
    seen = set(known_keys)
    result: DedupeResult[T] = DedupeResult()
    for item in items:
        ukey = url_key(str(item.url))
        ckey = company_title_key(item.company, item.title)
        if ukey in seen:
            result.duplicates.append((item, "same url"))
        elif ckey in seen:
            result.duplicates.append((item, "same company and title"))
        else:
            result.unique.append(item)
            seen.update((ukey, ckey))
    return result
