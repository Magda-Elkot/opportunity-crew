"""Run controller: builds the tools from config and runs the Flows.

Discovery (then recruiters), documents, the daily scheduled run and the Excel export. The only
caller of the Flows: swapping a Flow for a plain orchestrator changes this file only. Every run
holds a lock on the store, so a scheduled run and a click in the UI never overlap.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from opportunity_crew.crews.discovery_crew import CrewJudge, Judge, RulesOnlyJudge
from opportunity_crew.models.config import CandidateConfig, LlmConfig, SearchProfile
from opportunity_crew.models.run import RunReport
from opportunity_crew.services.application import (
    ApplicationResult,
    ApplicationService,
    ApplicationTools,
)
from opportunity_crew.services.config_loader import (
    ConfigError,
    load_candidate,
    load_fact_registry,
    load_llm_config,
    load_search_profile,
)
from opportunity_crew.services.discovery import DiscoveryResult, DiscoveryService, DiscoveryTools
from opportunity_crew.services.exporter import export_workbook
from opportunity_crew.services.llm_factory import TokenMeter, missing_llm_keys
from opportunity_crew.services.recruiters import RecruiterResult, RecruiterService, RecruiterTools
from opportunity_crew.services.store import Store
from opportunity_crew.tasks.recruiter_tasks import OutreachContext
from opportunity_crew.tools.ats import AtsBoardTool
from opportunity_crew.tools.boards import BoardFeeds
from opportunity_crew.tools.budget import BudgetMeter
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.claim_lint import profile_vocabulary
from opportunity_crew.tools.fetch import PageFetchTool
from opportunity_crew.tools.firecrawl import Firecrawl
from opportunity_crew.tools.http import Http
from opportunity_crew.tools.page_count import PageCountChecker
from opportunity_crew.tools.profile_check import ProfileCheckTool
from opportunity_crew.utils.cv_reader import read_cv
from opportunity_crew.utils.run_lock import RunLock

ROOT = Path(__file__).resolve().parents[3]
# Environment variables that point the Streamlit app at the same files as the CLI.
UI_ENV = {
    "profile": "OPPORTUNITY_CREW_PROFILE",
    "candidate": "OPPORTUNITY_CREW_CANDIDATE",
    "llm": "OPPORTUNITY_CREW_LLM",
    "db": "OPPORTUNITY_CREW_DB",
}


@dataclass
class RunPaths:
    profile: Path = ROOT / "config" / "search_profile.yaml"
    candidate: Path = ROOT / "config" / "candidate.yaml"
    llm: Path = ROOT / "config" / "llm.yaml"
    db: Path = ROOT / "data" / "opportunity_crew.sqlite"
    cache: Path = ROOT / "data" / "cache.sqlite"
    outputs: Path = ROOT / "data" / "outputs"
    exports: Path = ROOT / "data" / "exports"

    @classmethod
    def for_files(
        cls,
        profile: str | Path | None = None,
        candidate: str | Path | None = None,
        llm: str | Path | None = None,
        db: str | Path | None = None,
    ) -> RunPaths:
        """Defaults, with any file given. A store given elsewhere keeps its cache, documents
        and exports next to it, never in the repository."""
        d = cls()
        paths = cls(
            profile=Path(profile) if profile else d.profile,
            candidate=Path(candidate) if candidate else d.candidate,
            llm=Path(llm) if llm else d.llm,
        )
        if db:
            db = Path(db)
            paths = replace(
                paths,
                db=db,
                cache=db.with_name("cache.sqlite"),
                outputs=db.parent / "outputs",
                exports=db.parent / "exports",
            )
        return paths

    @property
    def lock(self) -> Path:
        return self.db.with_name(self.db.name + ".lock")

    @property
    def workbook(self) -> Path:
        return self.exports / "opportunity_crew.xlsx"

    def with_examples(self) -> RunPaths:
        """Fall back to the example config files when the real ones do not exist."""
        profile = (
            self.profile
            if self.profile.exists()
            else ROOT / "config" / "search_profile.example.yaml"
        )
        candidate = (
            self.candidate
            if self.candidate.exists()
            else ROOT / "config" / "candidate.example.yaml"
        )
        return replace(self, profile=profile, candidate=candidate)


def load_dotenv(path: Path, env: dict[str, str] | None = None) -> None:
    """Read KEY=VALUE lines into the environment. Existing variables win."""
    env = os.environ if env is None else env  # type: ignore[assignment]
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value and key.strip() not in env:
            env[key.strip()] = value


def choose_judge(config: LlmConfig, rules_only: bool, env: Mapping[str, str]) -> tuple[Judge, str]:
    if rules_only:
        return RulesOnlyJudge(), "rules only (asked for)"
    missing = missing_llm_keys(config.roles["extraction"].model, env)
    if missing:
        judge = RulesOnlyJudge()
        judge.problems.append(f"agents skipped: {', '.join(missing)} not set; rules used")
        return judge, "rules only (no API key)"
    return CrewJudge(config, TokenMeter.from_config(config)), config.roles["extraction"].model


@dataclass
class RunOutcome:
    report: RunReport
    result: DiscoveryResult
    judge: str
    profile_path: Path
    recruiters: RecruiterResult | None = None


def outreach_context(candidate: CandidateConfig, profile: SearchProfile) -> OutreachContext | None:
    """Drafts need the fact registry; without it the recruiter step stores no drafts."""
    try:
        registry = load_fact_registry(candidate)
    except ConfigError:
        return None
    return OutreachContext(candidate, registry, profile.style, tuple(profile_vocabulary(profile)))


def run_steps(service: DiscoveryService, recruiters: RecruiterService | None) -> RunReport:
    """The Flow's steps in order, without CrewAI's Flow."""
    started = datetime.now(UTC)
    leads = service.triage(service.screen(service.collect()))
    service.rank_and_store(service.verify(leads))
    if recruiters is not None:
        recruiters.run()
    report = service.report(started)
    if recruiters is not None:
        report = recruiters.extend_report(report)
    service.tools.store.add_run(report)
    return report


def run_discovery(
    paths: RunPaths,
    rules_only: bool = False,
    use_flow: bool = True,
    http: Http | None = None,
    find_recruiters: bool = True,
) -> RunOutcome:
    """Find, verify and rank roles, then recruiters. Raises RunLocked if a run is going."""
    with RunLock(paths.lock):
        return _discover(paths, rules_only, use_flow, http, find_recruiters)


def _discover(
    paths: RunPaths,
    rules_only: bool,
    use_flow: bool,
    http: Http | None,
    find_recruiters: bool,
) -> RunOutcome:
    os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
    load_dotenv(ROOT / ".env")
    paths = paths.with_examples()
    profile = load_search_profile(paths.profile)
    candidate = load_candidate(paths.candidate)
    llm_config = load_llm_config(paths.llm)
    cv_text = read_cv(candidate.master_cv_path) if candidate.master_cv_path.is_file() else ""

    paths.db.parent.mkdir(parents=True, exist_ok=True)
    run_id = "run-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    http = http or Http()
    cache = Cache(paths.cache)
    store = Store(paths.db)
    try:
        budget = BudgetMeter.from_config(profile.budget)
        key = os.environ.get("FIRECRAWL_API_KEY")
        # Hold back the recruiter share first, so discovery cannot spend it.
        recruiter_budget = (
            budget.split(profile.recruiters.credits_per_run) if find_recruiters else None
        )
        firecrawl = Firecrawl(key, http, budget, cache)
        ats = AtsBoardTool(http, cache, list(profile.sources.ats))
        judge, judge_name = choose_judge(llm_config, rules_only, os.environ)
        tools = DiscoveryTools(
            ats=ats,
            boards=BoardFeeds(http, cache),
            firecrawl=firecrawl,
            fetcher=PageFetchTool(ats, firecrawl),
            budget=budget,
            store=store,
            judge=judge,
            cv_text=cv_text,
        )
        service = DiscoveryService(profile, tools, run_id)
        recruiters = None
        if recruiter_budget is not None:
            recruiter_fc = Firecrawl(key, http, recruiter_budget, cache)
            recruiters = RecruiterService(
                profile,
                RecruiterTools(
                    firecrawl=recruiter_fc,
                    budget=recruiter_budget,
                    store=store,
                    judge=judge,
                    checker=ProfileCheckTool(profile, recruiter_fc),
                ),
                run_id,
                outreach_context(candidate, profile),
            )
        if use_flow:
            from opportunity_crew.flows.run_flow import RunFlow

            flow = RunFlow(service, recruiters, suppress_flow_events=True)
            flow.kickoff()
            report = flow.state.report
            assert report is not None
        else:
            report = run_steps(service, recruiters)
        return RunOutcome(
            report,
            service.result,
            judge_name,
            paths.profile,
            recruiters.result if recruiters else None,
        )
    finally:
        store.close()
        cache.close()
        http.close()


@dataclass
class DocumentsOutcome:
    report: RunReport
    result: ApplicationResult
    judge: str


def run_documents(
    paths: RunPaths,
    posting_ids: list[int] | None = None,
    rules_only: bool = False,
    use_flow: bool = True,
    pages: PageCountChecker | None = None,
) -> DocumentsOutcome:
    """Build documents for shortlisted postings. Raises ConfigError without a fact registry,
    RunLocked if a run is going."""
    with RunLock(paths.lock):
        return _documents(paths, posting_ids, rules_only, use_flow, pages)


def _documents(
    paths: RunPaths,
    posting_ids: list[int] | None,
    rules_only: bool,
    use_flow: bool,
    pages: PageCountChecker | None,
) -> DocumentsOutcome:
    os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
    load_dotenv(ROOT / ".env")
    paths = paths.with_examples()
    profile = load_search_profile(paths.profile)
    candidate = load_candidate(paths.candidate)
    registry = load_fact_registry(candidate)
    llm_config = load_llm_config(paths.llm)
    run_id = "docs-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    paths.db.parent.mkdir(parents=True, exist_ok=True)
    store = Store(paths.db)
    try:
        judge, judge_name = choose_judge(llm_config, rules_only, os.environ)
        tools = ApplicationTools(
            store=store,
            judge=judge,
            out_dir=paths.outputs,
            pages=pages or PageCountChecker(),
        )
        service = ApplicationService(profile, candidate, registry, tools, run_id)
        if use_flow:
            from opportunity_crew.flows.application_flow import ApplicationFlow

            flow = ApplicationFlow(service, posting_ids, suppress_flow_events=True)
            flow.kickoff()
            report = flow.state.report
            assert report is not None
        else:
            started = datetime.now(UTC)
            service.run(posting_ids)
            report = service.report(started)
            store.add_run(report)
        return DocumentsOutcome(report, service.result, judge_name)
    finally:
        store.close()


def export_excel(paths: RunPaths) -> Path:
    """Write the read-only workbook from the store; ranked by the search profile."""
    paths = paths.with_examples()
    profile = load_search_profile(paths.profile)
    with Store(paths.db) as store:
        return export_workbook(store, paths.workbook, profile)


@dataclass
class DailyOutcome:
    run: RunOutcome
    workbook: Path | None
    export_problem: str | None = None


def run_daily(paths: RunPaths, rules_only: bool = False, http: Http | None = None) -> DailyOutcome:
    """The scheduled run: find roles and recruiters, then refresh the Excel export.

    It never builds documents and never changes a status: those wait for a person.
    """
    outcome = run_discovery(paths, rules_only=rules_only, http=http)
    try:
        return DailyOutcome(outcome, export_excel(paths))
    except (OSError, ConfigError) as exc:  # e.g. the workbook is open in Excel on Windows
        return DailyOutcome(outcome, None, f"Excel export failed: {exc}")
