"""Recruiter service: search public results, read, check, store, draft outreach.

Plain Python with no Flow imports, so it is tested without CrewAI. Search runs on its own
credit share (recruiters.credits_per_run), split from the run budget before discovery starts.
Nothing is sent: drafts wait in the store for a person.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from urllib.parse import urlsplit

from opportunity_crew.crews.recruiter_crew import RecruiterJudge
from opportunity_crew.models.common import Provenance
from opportunity_crew.models.config import RecruiterSource, SearchProfile
from opportunity_crew.models.recruiter import (
    OutreachDraft,
    RecruiterHit,
    RecruiterLead,
    RecruiterReading,
)
from opportunity_crew.models.run import RunReport
from opportunity_crew.services.discovery import run_found_by
from opportunity_crew.services.store import Store
from opportunity_crew.tasks.recruiter_tasks import (
    OutreachContext,
    lint_problems,
    outreach_template,
)
from opportunity_crew.tools.budget import BudgetExhausted, BudgetMeter
from opportunity_crew.tools.dedupe import url_key
from opportunity_crew.tools.evidence import INJECTION
from opportunity_crew.tools.firecrawl import Firecrawl, search_credits
from opportunity_crew.tools.profile_check import (
    ORG_SEARCH_RESULTS,
    RULES_CANNOT_READ,
    ProfileCheckTool,
    decide,
    platform_of,
)
from opportunity_crew.utils.profile_terms import search_region

log = logging.getLogger(__name__)

SEARCH_RESULTS = 10
# Site filters per allowed public source. Search results only: these pages are never opened.
# Job boards and remote-job aggregators: their pages are job ads, never a named recruiter, and
# they filled every web result of the first live run. Results from them are dropped before any
# agent reads them; the first few are also kept out of the web search itself (a search engine
# reads only about 32 words, so the query cannot name them all).
JOB_BOARDS = (
    "indeed.com",
    "glassdoor.com",
    "jobgether.com",
    "weworkremotely.com",
    "remoterocketship.com",
    "dailyremote.com",
    "workingnomads.com",
    "dynamitejobs.com",
    "euremotejobs.com",
    "crossover.com",
    "monster.com",
    "builtin.com",
    "himalayas.app",
    "remote.co",
    "remote.io",
    "remoteok.com",
    "remotive.com",
    "ziprecruiter.com",
    "wuzzuf.net",
    "bayt.com",
)
SOURCE_FILTERS: dict[RecruiterSource, str] = {
    "linkedin_public_posts": "site:linkedin.com/posts",
    "instagram_public_posts": "site:instagram.com",
    "web": " ".join(
        ["-site:linkedin.com", "-site:instagram.com", *(f"-site:{d}" for d in JOB_BOARDS[:5])]
    ),
}


def _skip_kind(reason: str) -> str:
    """A skip reason for the report: fixed reasons as they are, an agent's own words grouped."""
    if reason == "job board" or reason == RULES_CANNOT_READ or reason.startswith("source '"):
        return reason
    return "not a recruiter"


def is_job_board(url: str) -> bool:
    """True for a page on a known job board or remote-job aggregator, subdomains included."""
    host = (urlsplit(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in JOB_BOARDS)


# Who wrote the post. Plain "hiring" also finds every company job ad, so the searches ask for
# the person: a recruiter on social posts, an agency or its consultant on the open web.
PERSON_WORDS: dict[RecruiterSource, str] = {
    "linkedin_public_posts": '("recruiter" OR "talent acquisition" OR "talent partner")',
    "instagram_public_posts": '("recruiter" OR "talent acquisition" OR "headhunter")',
    "web": '("recruitment agency" OR "staffing agency" OR "recruitment consultant")',
}
_SOURCE_OF_PLATFORM: dict[str, RecruiterSource] = {
    "linkedin": "linkedin_public_posts",
    "instagram": "instagram_public_posts",
    "web": "web",
}


@dataclass
class RecruiterTools:
    firecrawl: Firecrawl
    budget: BudgetMeter
    store: Store
    judge: RecruiterJudge
    checker: ProfileCheckTool


@dataclass(frozen=True)
class Query:
    source: RecruiterSource
    text: str


@dataclass
class FoundRecruiter:
    recruiter_id: int
    lead: RecruiterLead
    reason: str
    drafted: bool = False


@dataclass
class RecruiterResult:
    found: list[FoundRecruiter] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    @property
    def usable(self) -> list[FoundRecruiter]:
        return [f for f in self.found if f.lead.status != "rejected"]


class RecruiterService:
    def __init__(
        self,
        profile: SearchProfile,
        tools: RecruiterTools,
        run_id: str,
        outreach: OutreachContext | None,
        now: datetime | None = None,
        today: date | None = None,
    ) -> None:
        self.profile = profile
        self.tools = tools
        self.run_id = run_id
        self.outreach = outreach
        self.provenance = Provenance(
            found_by=run_found_by(run_id), found_at=now or datetime.now(UTC)
        )
        self.today = today or self.provenance.found_at.date()
        self.result = RecruiterResult()
        self._allowed = set(profile.recruiters.allowed_public_sources)

    def _count(self, name: str, n: int = 1) -> None:
        self.result.counts[name] = self.result.counts.get(name, 0) + n

    def _problem(self, text: str) -> None:
        if text not in self.result.problems:
            self.result.problems.append(text)

    def _skip(self, url: str, reason: str) -> None:
        self.result.skipped.append((url, reason))

    # Queries --------------------------------------------------------------------------------

    def queries(self) -> list[Query]:
        """One query per allowed source and role family, rotated daily so each source leads."""
        region = " OR ".join(f'"{t}"' for t in search_region(self.profile))
        out = []
        for source in self.profile.recruiters.allowed_public_sources:
            for family in self.profile.role_families:
                topics = [family.name.replace("_", " "), *family.priority_titles[:1]]
                topic = " OR ".join(f'"{t}"' for t in dict.fromkeys(t.lower() for t in topics))
                text = (
                    f"{PERSON_WORDS[source]} hiring remote ({topic}) ({region}) "
                    f"{SOURCE_FILTERS[source]}"
                )
                out.append(Query(source, text))
        if not out:
            return out
        start = self.today.toordinal() % len(out)
        return out[start:] + out[:start]

    # Reading --------------------------------------------------------------------------------

    def read(self, hit: RecruiterHit) -> RecruiterReading:
        """The agent's reading when it passed its guardrail (every value quoted), else the rules.

        Fee and scam signals do not depend on this choice: the checks scan the result text
        with rules either way, and the agent can only add quoted signals.
        """
        rules = self.tools.checker.read_rules(hit)
        if INJECTION.search(hit.text):
            # The result talks to its reader: the agent's reading cannot be trusted.
            return rules
        agent = self.tools.judge.read_recruiter(hit, self.profile)
        return rules if agent is None else agent

    # Run ------------------------------------------------------------------------------------

    def run(self) -> RecruiterResult:
        low, high = self.profile.recruiters.per_run
        fc = self.tools.firecrawl
        if not fc.available:
            if fc.api_key is None:
                self._problem("recruiter search skipped: FIRECRAWL_API_KEY is not set")
            else:
                self._problem("recruiter search skipped: no credits in recruiters.credits_per_run")
            return self.result
        if self.outreach is None:
            self._problem("outreach drafts skipped: the fact registry could not be loaded")
        store = self.tools.store
        known = store.recruiter_keys() | store.seen_keys()
        try:
            self._search(high, known)
        except BudgetExhausted as exc:
            self._problem(f"recruiter step stopped: {exc}")
        except Exception as exc:  # roles are already stored: keep the run report
            log.exception("recruiter step failed")
            self._problem(f"recruiter step failed ({type(exc).__name__}: {exc})")
        usable = len(self.result.usable)
        if usable < low:
            self._problem(
                f"found {usable} usable recruiters, fewer than recruiters.per_run minimum {low}"
            )
        return self.result

    def _search(self, high: int, known: set[str]) -> None:
        fc = self.tools.firecrawl
        # A recruiter found without credits left for the organisation check stays unchecked and
        # gets no draft, so every search after the first leaves room for one check.
        room = search_credits(SEARCH_RESULTS) + search_credits(ORG_SEARCH_RESULTS)
        for n, query in enumerate(self.queries()):
            if len(self.result.usable) >= high or not fc.available:
                break
            if n and self.tools.budget.remaining("firecrawl") < room:
                self._count("recruiter_queries_held_back", len(self.queries()) - n)
                break
            hits = fc.search(query.text, SEARCH_RESULTS)
            self._count("recruiter_hits", len(hits))
            for raw in hits:
                if len(self.result.usable) >= high:
                    break
                self._handle(raw.url, raw.title, raw.description, query, known)

    def _handle(
        self, url: str, title: str, description: str, query: Query, known: set[str]
    ) -> None:
        source = _SOURCE_OF_PLATFORM[platform_of(url)]
        if source not in self._allowed:
            self._skip(url, f"source '{source}' is not in recruiters.allowed_public_sources")
            return
        key = url_key(url)
        if key in known:
            self._count("recruiter_duplicates")
            return
        if is_job_board(url):  # a job ad: no agent call, and seen so it is not read again
            self._skip(url, "job board")
            self.tools.store.mark_seen([key], "job board", self.run_id)
            known.add(key)
            return
        hit = RecruiterHit(
            url=url, title=title, description=description, source=source, query=query.text
        )
        reading = self.read(hit)
        if not reading.is_recruiter:
            self._skip(url, reading.reason or "not a recruiter")
            if reading.reason != RULES_CANNOT_READ:  # left for a later run with agents
                self.tools.store.mark_seen([key], "not a recruiter", self.run_id)
            known.add(key)
            return
        profile_url = self.tools.checker.profile_url(hit, reading.name)
        profile_key = url_key(profile_url)
        if profile_key != key and profile_key in known:  # another post by a known recruiter
            known.add(key)
            self._count("recruiter_duplicates")
            return
        known.update({key, profile_key})
        checks, evidence = self.tools.checker.check(reading, hit)
        status, reason = decide(checks)
        notes = "; ".join(x for x in (reason, checks.notes) if x)
        lead = RecruiterLead(
            name=reading.name,
            title=reading.title,
            org=reading.org,
            profile_url=profile_url,
            source_url=url if url.startswith("http") else None,
            contact_method=reading.contact_method,
            why_relevant=reading.why_relevant,
            checks=checks.model_copy(update={"notes": notes}),
            evidence=evidence,
            status=status,
            found_by=self.provenance.found_by,
            found_at=self.provenance.found_at,
        )
        recruiter_id = self.tools.store.upsert_recruiter(lead)
        found = FoundRecruiter(recruiter_id, lead, reason)
        self.result.found.append(found)
        self._count(f"recruiters_{status}")
        if status == "checked":
            region = self.tools.checker.region_of(reading.region_quote)
            found.drafted = self.draft(
                found, hit, region or self.profile.eligibility.candidate_country
            )

    # Outreach -------------------------------------------------------------------------------

    def draft(self, found: FoundRecruiter, hit: RecruiterHit, region: str) -> bool:
        ctx = self.outreach
        if ctx is None:
            return False
        lead = found.lead
        text = self.tools.judge.write_outreach(lead, hit, ctx, region, self.profile)
        written_by = "agent"
        if text is None:
            text = outreach_template(lead, ctx, region, self.profile)
            written_by = "template"
            problems = lint_problems(ctx.lint_for(lead), text.connection_note, text.message)
            if problems:
                self._problem(f"template draft for {lead.name} failed ClaimLint: {problems[0]}")
                return False
        self.tools.store.add_outreach_draft(
            OutreachDraft(
                recruiter_id=found.recruiter_id,
                connection_note=text.connection_note,
                message=text.message,
                written_by=written_by,
                found_by=self.provenance.found_by,
                found_at=self.provenance.found_at,
            )
        )
        self._count("outreach_drafts")
        return True

    # Report ---------------------------------------------------------------------------------

    def skip_summary(self) -> list[str]:
        """One line naming why recruiter results were not stored, most common reason first."""
        reasons = Counter(_skip_kind(reason) for _, reason in self.result.skipped)
        if not reasons:
            return []
        parts = "; ".join(f"{reason} x{n}" for reason, n in reasons.most_common())
        return [f"recruiter results not stored: {parts}"]

    def extend_report(self, report: RunReport) -> RunReport:
        """Add this step's counts, problems and credits to the run report."""
        counts = {**report.counts, **self.result.counts}
        budget = dict(report.budget_used)
        for provider, credits in self.tools.budget.usage_by_provider().items():
            budget[provider] = budget.get(provider, 0) + credits
        skipped = [
            *report.skipped_providers,
            *(f"{p} (recruiters)" for p in sorted(self.tools.budget.skipped)),
        ]
        problems = [
            *report.problems,
            *self.result.problems,
            *self.tools.firecrawl.problems,
            *self.skip_summary(),
        ]
        top = [
            *report.top_roles,
            *(
                f"Recruiter: {f.lead.name}, {f.lead.org} ({f.lead.status}) {f.lead.profile_url}"
                for f in self.result.usable
            ),
        ]
        return report.model_copy(
            update={
                "counts": counts,
                "budget_used": budget,
                "skipped_providers": skipped,
                "problems": list(dict.fromkeys(problems))[:60],
                "top_roles": top,
                "finished_at": datetime.now(UTC),
            }
        )
