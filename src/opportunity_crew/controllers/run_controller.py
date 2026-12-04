"""Run controller: builds the tools from config and runs one discovery Flow.

The only caller of the Flow. Swapping the Flow for a plain orchestrator changes this file only.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from opportunity_crew.crews.discovery_crew import CrewJudge, Judge, RulesOnlyJudge
from opportunity_crew.models.config import LlmConfig
from opportunity_crew.models.run import RunReport
from opportunity_crew.services.config_loader import (
    load_candidate,
    load_llm_config,
    load_search_profile,
)
from opportunity_crew.services.discovery import DiscoveryResult, DiscoveryService, DiscoveryTools
from opportunity_crew.services.llm_factory import TokenMeter
from opportunity_crew.services.store import Store
from opportunity_crew.tools.ats import AtsBoardTool
from opportunity_crew.tools.boards import BoardFeeds
from opportunity_crew.tools.budget import BudgetMeter
from opportunity_crew.tools.cache import Cache
from opportunity_crew.tools.fetch import PageFetchTool
from opportunity_crew.tools.firecrawl import Firecrawl
from opportunity_crew.tools.http import Http
from opportunity_crew.utils.cv_reader import read_cv

ROOT = Path(__file__).resolve().parents[3]
PROVIDER_KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}


@dataclass
class RunPaths:
    profile: Path = ROOT / "config" / "search_profile.yaml"
    candidate: Path = ROOT / "config" / "candidate.yaml"
    llm: Path = ROOT / "config" / "llm.yaml"
    db: Path = ROOT / "data" / "opportunity_crew.sqlite"
    cache: Path = ROOT / "data" / "cache.sqlite"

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
        return RunPaths(profile, candidate, self.llm, self.db, self.cache)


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


def missing_llm_keys(config: LlmConfig, env: Mapping[str, str]) -> list[str]:
    """API key variables that the extraction role's provider needs and that are not set."""
    provider = config.roles["extraction"].model.split("/", 1)[0]
    key = PROVIDER_KEYS.get(provider)
    return [key] if key and not env.get(key) else []


def choose_judge(config: LlmConfig, rules_only: bool, env: Mapping[str, str]) -> tuple[Judge, str]:
    if rules_only:
        return RulesOnlyJudge(), "rules only (asked for)"
    missing = missing_llm_keys(config, env)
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


def run_discovery(
    paths: RunPaths,
    rules_only: bool = False,
    use_flow: bool = True,
    http: Http | None = None,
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
        firecrawl = Firecrawl(os.environ.get("FIRECRAWL_API_KEY"), http, budget, cache)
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
        if use_flow:
            from opportunity_crew.flows.run_flow import RunFlow

            flow = RunFlow(service, suppress_flow_events=True)
            flow.kickoff()
            report = flow.state.report
            assert report is not None
        else:
            report = service.run()
        return RunOutcome(report, service.result, judge_name, paths.profile)
    finally:
        store.close()
        cache.close()
        http.close()
