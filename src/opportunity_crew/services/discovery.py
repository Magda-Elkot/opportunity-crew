"""Discovery service: collect leads, screen, verify, rank, store, report.

Plain Python with no Flow imports, so it is tested without CrewAI. Deterministic steps are code;
the Judge (agents) only refines triage, page reading and fit. Code merges agent answers with
rule answers and keeps the more careful one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from opportunity_crew.crews.discovery_crew import Judge
from opportunity_crew.models.common import SYSTEM_FOUND_BY_PREFIX, Provenance
from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.discovery import Extracted, FetchedPage, Lead, VerifierReview
from opportunity_crew.models.posting import Evidence, FitReport, RawPosting, VerifiedPosting
from opportunity_crew.models.run import RunReport
from opportunity_crew.services.store import Store
from opportunity_crew.tasks.discovery_tasks import page_text
from opportunity_crew.tools.ats import AtsBoardTool, parse_ats_url
from opportunity_crew.tools.boards import BoardFeeds
from opportunity_crew.tools.budget import BudgetMeter
from opportunity_crew.tools.dedupe import company_title_key, dedupe, url_key
from opportunity_crew.tools.evidence import INJECTION_FLAG, EvidenceExtractor
from opportunity_crew.tools.fetch import PageFetchTool, host_of, is_board_url
from opportunity_crew.tools.firecrawl import Firecrawl
from opportunity_crew.tools.fit_rules import FitRules
from opportunity_crew.tools.rank import Ranker
from opportunity_crew.tools.title_match import TitleMatcher, words
from opportunity_crew.utils.profile_terms import search_region

ATS_SITES = {
    "greenhouse": "job-boards.greenhouse.io",
    "lever": "jobs.lever.co",
    "ashby": "jobs.ashbyhq.com",
    "workable": "apply.workable.com",
}
MAX_TRIAGE_LEADS = 80
SEARCH_RESULTS = 10


@dataclass
class DiscoveryTools:
    ats: AtsBoardTool
    boards: BoardFeeds
    firecrawl: Firecrawl
    fetcher: PageFetchTool
    budget: BudgetMeter
    store: Store
    judge: Judge
    cv_text: str = ""


@dataclass
class Dropped:
    title: str
    company: str
    url: str
    reason: str


@dataclass
class DiscoveryResult:
    run_id: str
    listed: list[tuple[int, VerifiedPosting, FitReport]] = field(default_factory=list)
    over_limit: list[VerifiedPosting] = field(default_factory=list)
    rejected: list[tuple[VerifiedPosting, str]] = field(default_factory=list)
    dropped: list[Dropped] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def run_found_by(run_id: str) -> str:
    return f"{SYSTEM_FOUND_BY_PREFIX}{run_id}"


class DiscoveryService:
    def __init__(
        self,
        profile: SearchProfile,
        tools: DiscoveryTools,
        run_id: str,
        now: datetime | None = None,
    ) -> None:
        self.profile = profile
        self.tools = tools
        self.run_id = run_id
        self.provenance = Provenance(
            found_by=run_found_by(run_id), found_at=now or datetime.now(UTC)
        )
        self.extractor = EvidenceExtractor(profile)
        self.matcher = TitleMatcher(profile)
        self.ranker = Ranker(profile)
        self.fit_rules = FitRules(profile, tools.cv_text)
        self.result = DiscoveryResult(run_id=run_id)
        self._forbidden = [f.lower() for f in profile.sources.forbidden_for_roles]

    # Helpers --------------------------------------------------------------------------------

    def _count(self, name: str, n: int = 1) -> None:
        self.result.counts[name] = self.result.counts.get(name, 0) + n

    def _problem(self, text: str) -> None:
        if text not in self.result.problems:
            self.result.problems.append(text)

    def _drop(self, lead: Lead, reason: str) -> None:
        r = lead.raw
        self.result.dropped.append(Dropped(r.title, r.company, str(r.url), reason))

    def is_forbidden(self, url: str) -> bool:
        host = host_of(url)
        return any(
            host == f"{f}.com" or host.startswith(f"{f}.") or f".{f}." in f".{host}"
            for f in self._forbidden
        )

    # 1. Collect -----------------------------------------------------------------------------

    def collect(self) -> list[Lead]:
        sources = self.profile.sources
        leads: list[Lead] = []
        for vendor in self.tools.ats.unsupported:
            self._problem(f"ATS '{vendor}' has no free API reader yet; its URLs use a paid scrape")
        for watched in sources.watchlist:
            if watched.ats not in self.tools.ats.vendors:
                self._problem(f"watchlist board {watched.ats}/{watched.board}: ATS not supported")
                continue
            found = self.tools.ats.list_board(watched.ats, watched.board, self.provenance)
            if found is None:
                self._problem(f"watchlist board {watched.ats}/{watched.board} did not answer")
                continue
            self._count("leads_watchlist", len(found))
            leads.extend(found)
        for board in sources.boards:
            if board in sources.forbidden_for_roles:
                continue
            if not self.tools.boards.supports(board):
                self._problem(f"board '{board}' has no free API; skipped")
                continue
            found = self.tools.boards.read(board, self.provenance)
            if found is None:
                self._problem(f"board '{board}' did not answer")
                continue
            self._count(f"leads_{board}", len(found))
            leads.extend(found)
        if sources.web_search:
            leads.extend(self._search_leads())
        kept = []
        for lead in leads:
            if self.is_forbidden(str(lead.raw.url)):
                self._drop(lead, "source is forbidden for roles")
            else:
                kept.append(lead)
        self._count("leads", len(kept))
        return kept

    def search_queries(self) -> list[str]:
        sites = " OR ".join(
            f"site:{ATS_SITES[v]}" for v in self.tools.ats.vendors if v in ATS_SITES
        )
        region = " OR ".join(search_region(self.profile))
        out = []
        for family in self.profile.role_families:
            for title in family.priority_titles:
                out.append(f'"{title}" remote ({region}) {sites}'.strip())
        return out

    def _search_leads(self) -> list[Lead]:
        fc = self.tools.firecrawl
        if not fc.available:
            if fc.api_key is None:
                self._problem("web search skipped: FIRECRAWL_API_KEY is not set")
            return []
        leads: list[Lead] = []
        for query in self.search_queries():
            if not fc.available:
                break
            for hit in fc.search(query, SEARCH_RESULTS):
                ref = parse_ats_url(hit.url)
                if not self.tools.ats.supports(ref):
                    continue
                assert ref is not None
                title = hit.title.split(" - ")[0].split(" | ")[0].strip() or "Untitled role"
                title = title.removeprefix("Job Application for ").split(" at ")[0].strip()
                leads.append(
                    Lead(
                        raw=RawPosting(
                            url=hit.url,
                            title=title,
                            company=ref.board.replace("-", " ").title(),
                            source="search:firecrawl",
                            found_by=self.provenance.found_by,
                            found_at=self.provenance.found_at,
                        ),
                        description=hit.description,
                    )
                )
        self._count("leads_search", len(leads))
        return leads

    # 2. Screen: title fit and deduplication -------------------------------------------------

    def screen(self, leads: list[Lead]) -> list[Lead]:
        fitting: list[Lead] = []
        for lead in leads:
            match = self.matcher.match(lead.raw.title)
            if match is None:
                self._drop(lead, "title does not fit a role family")
                continue
            fitting.append(
                lead.model_copy(update={"family": match.family, "title_score": match.score})
            )
        self._count("title_fit", len(fitting))
        known = self.tools.store.known_dedupe_keys() | self.tools.store.seen_keys()
        by_id = {id(lead.raw): lead for lead in fitting}
        result = dedupe([lead.raw for lead in fitting], known_keys=known)
        for raw, reason in result.duplicates:
            self._drop(by_id[id(raw)], f"duplicate ({reason}) or already checked")
        self._count("duplicates", len(result.duplicates))
        unique = [by_id[id(raw)] for raw in result.unique]
        unique.sort(
            key=lambda lead: (
                -lead.title_score,
                -(lead.posted_at.timestamp() if lead.posted_at else 0.0),
            )
        )
        return unique

    # 3. Triage: which leads are worth opening -----------------------------------------------

    def triage(self, leads: list[Lead]) -> list[Lead]:
        limit = self.profile.budget.max_verifications_per_run
        pool = leads[:MAX_TRIAGE_LEADS]
        for lead in leads[MAX_TRIAGE_LEADS:]:
            self._drop(lead, "over the triage limit for this run")
        decision = self.tools.judge.triage(pool, self.profile, limit) if pool else None
        if decision is None:
            chosen, rest = pool[:limit], pool[limit:]
            for lead in rest:
                self._drop(lead, "over the verification limit for this run")
        else:
            keep = [k.index for k in decision.keep]
            chosen = [
                pool[i].model_copy(update={"family": decision.keep[n].family})
                for n, i in enumerate(keep)
            ]
            for i, lead in enumerate(pool):
                if i not in set(keep):
                    self._drop(lead, "scout: title is not a fit")
        self._count("triaged", len(chosen))
        return chosen

    # 4. Verify: open the employer page ------------------------------------------------------

    def employer_url(self, lead: Lead) -> str | None:
        url = str(lead.raw.url)
        if self.tools.ats.supports(parse_ats_url(url)):
            return url
        if not is_board_url(url):
            return url if self.tools.fetcher.can_fetch(url) else None
        for link in lead.links:
            if self.tools.ats.supports(parse_ats_url(link)) and not self.is_forbidden(link):
                return link
        fc = self.tools.firecrawl
        if fc.available:
            query = f'"{lead.raw.company}" "{lead.raw.title}"'
            for hit in fc.search(query, SEARCH_RESULTS):
                if self.tools.ats.supports(parse_ats_url(hit.url)):
                    return hit.url
        return None

    def _same_role(self, lead: Lead, page: FetchedPage) -> bool:
        if lead.raw.source == "search:firecrawl" or not page.title:
            return True
        a, b = set(words(lead.raw.title)), set(words(page.title))
        return bool(a and b) and len(a & b) / min(len(a), len(b)) >= 0.5

    def verify(self, leads: list[Lead]) -> list[VerifiedPosting]:
        postings: list[VerifiedPosting] = []
        for lead in leads:
            url = self.employer_url(lead)
            if url is None:
                self._drop(lead, "employer page not found (board listing only)")
                self._count("no_employer_page")
                if self.tools.firecrawl.available:
                    # A paid search was tried: do not pay for the same lead again. Without a
                    # key, nothing was tried, so the lead is retried once a key is set.
                    self.tools.store.mark_seen(self._keys(lead), "no employer page", self.run_id)
                continue
            page = self.tools.fetcher.fetch(url)
            if page.problem:
                self._problem(f"{lead.raw.company}: {page.problem}")
            self._count(page.status)
            if page.status != "live":
                self._drop(lead, f"employer page is {page.status}")
                if page.status == "closed":
                    self.tools.store.mark_seen(self._keys(lead), "closed", self.run_id)
                continue
            if not self._same_role(lead, page):
                self._drop(lead, f"employer page shows another role: {page.title}")
                continue
            extracted = self.extractor.extract(page)
            text = page_text(page.title, page.location, page.text)
            review = self.tools.judge.review(
                page.title or lead.raw.title, lead.raw.company, text, extracted, self.profile
            )
            postings.append(self.merge(lead, page, extracted, review))
        self._count("verified", len(postings))
        return postings

    def _keys(self, lead: Lead) -> list[str]:
        return [url_key(str(lead.raw.url)), company_title_key(lead.raw.company, lead.raw.title)]

    def merge(
        self, lead: Lead, page: FetchedPage, ex: Extracted, review: VerifierReview | None
    ) -> VerifiedPosting:
        eligibility, quote = ex.eligibility, ex.eligibility_quote
        evidence = list(ex.evidence)
        flags = list(ex.flags)
        channel, years, exp_text, shifts = (
            ex.channel,
            ex.experience_years_min,
            ex.experience_required,
            ex.shifts,
        )
        requirements = ex.requirements
        if review is not None:
            eligibility, quote = self._merge_eligibility(ex, review)
            channel = review.channel or channel
            if review.experience_years_min is not None:
                years, exp_text = review.experience_years_min, review.experience_quote
            shifts = review.shifts_quote or shifts
            flags = list(dict.fromkeys([*flags, *(f.value for f in review.flags)]))
            requirements = review.requirements or requirements
            for name, q in (
                ("eligibility", review.eligibility_quote),
                ("channel", review.channel_quote),
                ("experience", review.experience_quote),
                *((f"flag:{f.value}", f.quote) for f in review.flags),
            ):
                if q and page.url.startswith("http"):
                    evidence.append(
                        Evidence(field=f"{name} (verifier)", quote=q[:500], url=page.url)
                    )
        if is_board_url(str(lead.raw.url)):
            evidence.append(
                Evidence(field="found_on", quote=f"Listed on {lead.raw.source}", url=lead.raw.url)
            )
        posted = page.posted_at or lead.posted_at
        fresh = f"{page.source}: published {posted:%Y-%m-%d}" if posted else None
        company = (
            page.company
            if lead.raw.source == "search:firecrawl" and page.company
            else lead.raw.company
        )
        return VerifiedPosting(
            url=page.url,
            title=page.title or lead.raw.title,
            company=company,
            source=lead.raw.source,
            status=page.status,
            posted_at=posted,
            posted_or_fresh_evidence=fresh,
            eligibility=eligibility,
            eligibility_quote=quote,
            employment_type=ex.employment_type or lead.employment_type,
            experience_required=exp_text,
            experience_years_min=years,
            channel=channel,
            shifts=shifts,
            salary_text=ex.salary_text or lead.salary_text,
            salary_min=ex.salary_min,
            salary_max=ex.salary_max,
            salary_period=ex.salary_period,
            currency=ex.currency,
            flags=flags,
            requirements=requirements,
            evidence=evidence,
            found_by=self.provenance.found_by,
            found_at=self.provenance.found_at,
        )

    def _merge_eligibility(self, ex: Extracted, review: VerifierReview) -> tuple[str, str | None]:
        """Keep the more careful answer. 'eligible' needs a quote that proves it by the rules."""
        if INJECTION_FLAG in ex.flags:
            # The page talks to its reader: the agent's "eligible" cannot be trusted.
            if review.eligibility == "excluded" and review.eligibility_quote:
                return "excluded", review.eligibility_quote
            return ex.eligibility, ex.eligibility_quote
        if review.eligibility == "excluded" and review.eligibility_quote:
            return "excluded", review.eligibility_quote
        if review.eligibility == "eligible":
            q = review.eligibility_quote or ""
            if not self.extractor.proves(q):
                # The agent's quote proves nothing (no proof term, or not about hiring, such as
                # a company description): the rules' answer and quote stand.
                return ex.eligibility, ex.eligibility_quote
            if ex.eligibility == "excluded" or ex.restriction_quotes:
                return "to_verify", None
            return "eligible", q
        # The agent says to_verify.
        if ex.eligibility == "excluded":
            return "excluded", ex.eligibility_quote
        return "to_verify", None

    # 5. Rank, assess fit, store -------------------------------------------------------------

    def rank_and_store(self, postings: list[VerifiedPosting]) -> None:
        ranked = self.ranker.rank(postings)
        store = self.tools.store
        for posting, reason in ranked.rejected:
            self.result.rejected.append((posting, reason))
            store.mark_seen(
                [url_key(str(posting.url)), company_title_key(posting.company, posting.title)],
                reason,
                self.run_id,
            )
        self.result.over_limit = ranked.over_limit
        for posting in ranked.ranked:
            posting_id = store.upsert_posting(posting)
            fit = self.assess(posting_id, posting)
            store.upsert_fit_report(fit)
            self.result.listed.append((posting_id, posting, fit))
        self._count("listed", len(ranked.ranked))
        self._count("rejected", len(ranked.rejected))
        self._count("over_limit", len(ranked.over_limit))

    def assess(self, posting_id: int, posting: VerifiedPosting) -> FitReport:
        base = self.fit_rules.assess(posting)
        agent = (
            self.tools.judge.assess(posting, self.tools.cv_text, self.profile)
            if self.tools.cv_text
            else None
        )
        if agent is None:
            chosen, notes = base, base.notes
        else:
            chosen = agent
            notes = agent.notes
            if agent.nice_to_have_gaps:
                notes += " Nice to have: " + ", ".join(agent.nice_to_have_gaps) + "."
        concerns = list(dict.fromkeys([*base.concerns, *chosen.concerns]))[:8]
        return FitReport(
            posting_id=posting_id,
            score=chosen.score,
            must_have_gaps=chosen.must_have_gaps,
            concerns=concerns,
            notes=notes.strip(),
        )

    # 6. Report ------------------------------------------------------------------------------

    def report(self, started_at: datetime) -> RunReport:
        problems = [
            *self.result.problems,
            *self.tools.firecrawl.problems,
            *self.tools.judge.problems,
        ]
        top = [
            f"{p.title} at {p.company} ({p.eligibility.replace('_', ' ')}, fit {f.score:g}) {p.url}"
            for _, p, f in self.result.listed[:5]
        ]
        counts = dict(self.result.counts)
        tokens = getattr(self.tools.judge, "tokens", None)
        if tokens is not None:
            counts["agent_calls"] = len(tokens.calls)
            counts["agent_tokens"] = tokens.used
        return RunReport(
            run_id=self.run_id,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            counts=counts,
            top_roles=top,
            problems=list(dict.fromkeys(problems))[:50],
            budget_used=self.tools.budget.usage_by_provider(),
            skipped_providers=sorted(self.tools.budget.skipped),
        )

    def run(self) -> RunReport:
        """All steps in order. The Flow calls the same steps one by one."""
        started = datetime.now(UTC)
        leads = self.collect()
        leads = self.screen(leads)
        leads = self.triage(leads)
        postings = self.verify(leads)
        self.rank_and_store(postings)
        report = self.report(started)
        self.tools.store.add_run(report)
        return report
