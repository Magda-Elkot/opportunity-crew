"""Phase 7: two fields of work and two candidates run through the same code, config only.

The support example (Egypt) and the technical writer example (Kenya) read the same fake job
board. Each lists only its own field, builds documents from its own facts, and never claims
the tools its ads ask for and its registry lacks. The test only points the watchlist at the
fake board; everything else is the example config as shipped.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fakes import FakeWeb, add_greenhouse_board, fake_pdf_converter, greenhouse_job

from opportunity_crew.controllers import run_controller
from opportunity_crew.controllers.run_controller import (
    ROOT,
    RunPaths,
    run_discovery,
    run_documents,
)
from opportunity_crew.models.package import CvLine
from opportunity_crew.services.config_loader import (
    load_candidate,
    load_fact_registry,
    load_search_profile,
)
from opportunity_crew.services.store import Store
from opportunity_crew.tools.claim_lint import default_vocabulary, profile_vocabulary
from opportunity_crew.tools.claim_trace import ClaimTracer
from opportunity_crew.tools.docx_builder import docx_text
from opportunity_crew.tools.page_count import PageCountChecker
from opportunity_crew.utils.profile_terms import search_region

WRITER = ROOT / "config" / "examples" / "technical_writer"
CONFIGS = {
    "support-egypt": (
        ROOT / "config" / "search_profile.example.yaml",
        ROOT / "config" / "candidate.example.yaml",
    ),
    "writer-kenya": (WRITER / "search_profile.yaml", WRITER / "candidate.yaml"),
}
SUPPORT_AD = (
    "<p>You will answer customer tickets by email and chat.</p>"
    "<p>We hire anywhere in EMEA, including Egypt and Kenya.</p>"
    "<h3>Requirements</h3><ul><li>1+ years of SaaS support</li>"
    "<li>Experience with Zendesk, Salesforce and SQL</li></ul>"
)
WRITER_AD = (
    "<p>You will write API references and developer guides.</p>"
    "<p>We hire anywhere in Africa, including Kenya and Egypt.</p>"
    "<h3>Requirements</h3><ul><li>2+ years writing developer documentation</li>"
    "<li>Experience with Markdown, OpenAPI and Paligo</li></ul>"
)


def board() -> FakeWeb:
    web = FakeWeb()
    jobs = [
        greenhouse_job("mixed", 1, "Technical Support Specialist", "Remote", SUPPORT_AD),
        greenhouse_job("mixed", 2, "Technical Writer", "Remote", WRITER_AD),
        greenhouse_job("mixed", 3, "Senior Technical Writer", "Remote", WRITER_AD),
        greenhouse_job("mixed", 4, "Marketing Copywriter", "Remote", WRITER_AD),
    ]
    add_greenhouse_board(web, "mixed", jobs)
    return web


def paths_for(name: str, tmp_path: Path) -> RunPaths:
    profile, candidate = CONFIGS[name]
    data = yaml.safe_load(profile.read_text(encoding="utf-8"))
    data["sources"].update(
        watchlist=[{"ats": "greenhouse", "board": "mixed"}], boards=[], web_search=False
    )
    local = tmp_path / name / "search_profile.yaml"
    local.parent.mkdir(parents=True)
    local.write_text(yaml.safe_dump(data), encoding="utf-8")
    return RunPaths.for_files(profile=local, candidate=candidate, db=tmp_path / name / "c.sqlite")


@pytest.fixture
def offline(monkeypatch) -> None:
    monkeypatch.setattr(run_controller, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)


@pytest.mark.parametrize(
    ("name", "role", "facts_word", "gap"),
    [
        ("support-egypt", "Technical Support Specialist", "Zendesk", "Salesforce"),
        ("writer-kenya", "Technical Writer", "MadCap Flare", "Paligo"),
    ],
)
def test_same_code_two_fields_two_candidates(
    name, role, facts_word, gap, tmp_path: Path, offline
) -> None:
    paths = paths_for(name, tmp_path)
    found = run_discovery(paths, rules_only=True, http=board().http(), find_recruiters=False)
    listed = [p for _, p, _ in found.result.listed]
    assert [p.title for p in listed] == [role]  # its own field only; seniority screened out
    assert listed[0].eligibility == "eligible"  # proof for this candidate's country

    with Store(paths.db) as store:
        pid = store.list_postings()[0].id
        store.set_workflow_status(pid, "shortlisted", actor="human")
    docs = run_documents(
        paths, rules_only=True, use_flow=False, pages=PageCountChecker(fake_pdf_converter(1))
    )
    [built] = docs.result.built
    cv = docx_text(built.package.cv_path)
    assert facts_word in cv
    assert gap not in cv  # asked for by the ad, absent from the registry: never claimed
    assert gap in built.package.analysis  # reported as a gap instead
    assert load_candidate(CONFIGS[name][1]).name in cv


def test_a_family_tool_list_extends_the_claim_check() -> None:
    """Without the writer family's tools, a claim to know Paligo would pass the tracer."""
    profile = load_search_profile(WRITER / "search_profile.yaml")
    registry = load_fact_registry(load_candidate(WRITER / "candidate.yaml"))
    line = CvLine(text="Published guides with Paligo", fact_ids=["tool-1"])
    bundled = ClaimTracer(registry, profile.style, default_vocabulary())
    configured = ClaimTracer(registry, profile.style, profile_vocabulary(profile))
    assert bundled.trace(line).ok
    assert not configured.trace(line).ok
    assert "Paligo" in configured.trace(line).problems[0]


def test_search_queries_use_the_candidates_region(tmp_path: Path) -> None:
    from fakes import FakeWeb as Web

    from opportunity_crew.crews.discovery_crew import RulesOnlyJudge
    from opportunity_crew.services.discovery import DiscoveryService, DiscoveryTools
    from opportunity_crew.tools.ats import AtsBoardTool
    from opportunity_crew.tools.boards import BoardFeeds
    from opportunity_crew.tools.budget import BudgetMeter
    from opportunity_crew.tools.cache import Cache
    from opportunity_crew.tools.fetch import PageFetchTool
    from opportunity_crew.tools.firecrawl import Firecrawl

    profile = load_search_profile(WRITER / "search_profile.yaml")
    http, cache, budget = Web().http(), Cache(), BudgetMeter.from_config(profile.budget)
    ats, fc = AtsBoardTool(http, cache, ["greenhouse"]), Firecrawl(None, http, budget, cache)
    with Store(tmp_path / "s.sqlite") as store:
        tools = DiscoveryTools(
            ats=ats,
            boards=BoardFeeds(http, cache),
            firecrawl=fc,
            fetcher=PageFetchTool(ats, fc),
            budget=budget,
            store=store,
            judge=RulesOnlyJudge(),
            cv_text="",
        )
        queries = DiscoveryService(profile, tools, "run-q").search_queries()
    assert queries[0].startswith('"Technical Writer" remote (Kenya OR Africa OR worldwide)')
    assert not any("Egypt" in q for q in queries)


def test_support_search_query_is_unchanged_and_the_fallback_works() -> None:
    profile = load_search_profile(ROOT / "config" / "search_profile.example.yaml")
    assert search_region(profile) == ["Egypt", "EMEA", "worldwide"]  # as before Phase 7
    rules = profile.eligibility.model_copy(update={"search_terms": []})
    bare = profile.model_copy(update={"eligibility": rules})
    assert search_region(bare) == ["Egypt", "MENA", "Middle East"]
