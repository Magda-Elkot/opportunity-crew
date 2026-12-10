from __future__ import annotations

from pathlib import Path

import pytest
from factories import make_posting
from test_discovery_service import build_profile, build_service, build_web
from test_recruiter_service import build_recruiters
from test_recruiter_service import build_web as build_recruiter_web

from opportunity_crew import cli
from opportunity_crew.controllers.run_controller import (
    ROOT,
    RunPaths,
    choose_judge,
    load_dotenv,
    run_discovery,
)
from opportunity_crew.flows.run_flow import RunFlow
from opportunity_crew.models.config import LlmRole
from opportunity_crew.models.posting import FitReport
from opportunity_crew.services.config_loader import load_llm_config
from opportunity_crew.services.llm_factory import build_llm, missing_llm_keys
from opportunity_crew.services.store import Store

LLM = ROOT / "config" / "llm.yaml"


def test_flow_runs_the_service_steps(profile, tmp_path: Path) -> None:
    with Store(tmp_path / "s.sqlite") as store:
        service = build_service(build_profile(profile), build_web(), store)
        flow = RunFlow(service, suppress_flow_events=True)
        flow.kickoff()
        report = flow.state.report
        assert report is not None and report.counts["listed"] == 3
        assert [r.run_id for r in store.list_runs()] == ["run-1"]


def test_flow_runs_recruiters_after_discovery(profile, candidate, registry, tmp_path: Path):
    from opportunity_crew.tasks.recruiter_tasks import OutreachContext

    with Store(tmp_path / "s.sqlite") as store:
        service = build_service(build_profile(profile), build_web(), store)
        outreach = OutreachContext(candidate, registry, profile.style)
        recruiters = build_recruiters(profile, build_recruiter_web(), store, outreach)
        flow = RunFlow(service, recruiters, suppress_flow_events=True)
        flow.kickoff()
        report = flow.state.report
        assert report.counts["listed"] == 3 and report.counts["recruiters_checked"] == 1
        assert report.budget_used == {"firecrawl": 10}
        assert len(store.list_runs()) == 1 and len(store.list_recruiters()) == 3


def test_load_dotenv_keeps_existing_values(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nA=1\nB='two'\nC=\nEXISTING=new\n", encoding="utf-8")
    env = {"EXISTING": "old"}
    load_dotenv(env_file, env)
    assert env == {"EXISTING": "old", "A": "1", "B": "two"}


def test_choose_judge() -> None:
    config = load_llm_config(LLM, env={})
    assert missing_llm_keys(config.roles["extraction"].model, {}) == ["AIML_API_KEY"]
    judge, name = choose_judge(config, rules_only=False, env={})
    assert judge.name == "rules" and "no API key" in name and judge.problems
    judge, _ = choose_judge(config, rules_only=False, env={"AIML_API_KEY": "k"})
    assert judge.name == "crew"
    judge, name = choose_judge(config, rules_only=True, env={"AIML_API_KEY": "k"})
    assert judge.name == "rules" and "asked for" in name
    assert missing_llm_keys("openai/gpt-x", {}) == ["OPENAI_API_KEY"]
    assert missing_llm_keys("anthropic/claude-x", {}) == ["ANTHROPIC_API_KEY"]
    assert missing_llm_keys("ollama/llama3", {}) == []  # local, no key


def test_build_llm_routes_gateway_models_to_its_endpoint() -> None:
    role = LlmRole(
        model="aimlapi/anthropic/claude-haiku-5.5",
        temperature=0.0,
        max_tokens=64,
        context_window=200_000,
        reasoning_effort="none",
    )
    llm = build_llm(role, env={"AIML_API_KEY": "k"})
    assert llm.get_context_window_size() > 8192
    assert llm.reasoning_effort == "none"
    assert llm.model == "anthropic/claude-haiku-5.5"
    assert str(llm.base_url).rstrip("/") == "https://api.aimlapi.com/v1"
    assert llm.api_key == "k"


@pytest.fixture
def offline(monkeypatch) -> None:
    """No keys from the developer's .env or shell: these runs must stay offline."""
    from opportunity_crew.controllers import run_controller

    monkeypatch.setattr(run_controller, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)


def test_run_discovery_offline_with_example_config(tmp_path: Path, capsys, offline) -> None:
    from fakes import FakeWeb

    paths = RunPaths(
        profile=tmp_path / "missing.yaml",  # falls back to the example profile
        candidate=tmp_path / "missing.yaml",
        llm=LLM,
        db=tmp_path / "crew.sqlite",
        cache=tmp_path / "cache.sqlite",
    )
    outcome = run_discovery(paths, rules_only=True, http=FakeWeb().http())
    assert outcome.profile_path.name == "search_profile.example.yaml"
    assert outcome.report.counts["leads"] == 0
    assert any("did not answer" in p for p in outcome.report.problems)
    text = cli.summary(outcome)
    assert "Listed 0" in text and "Problems:" in text
    assert "Recruiters: results 0" in text
    assert any("recruiter search skipped" in p for p in outcome.report.problems)
    with Store(paths.db) as store:
        assert len(store.list_runs()) == 1


def test_run_without_flow_or_recruiters(tmp_path: Path, offline) -> None:
    from fakes import FakeWeb

    paths = RunPaths(
        profile=tmp_path / "missing.yaml",
        candidate=tmp_path / "missing.yaml",
        llm=LLM,
        db=tmp_path / "crew.sqlite",
        cache=tmp_path / "cache.sqlite",
    )
    outcome = run_discovery(
        paths, rules_only=True, use_flow=False, http=FakeWeb().http(), find_recruiters=False
    )
    assert outcome.recruiters is None
    assert not any("recruiter" in p for p in outcome.report.problems)
    with_recruiters = run_discovery(paths, rules_only=True, use_flow=False, http=FakeWeb().http())
    assert with_recruiters.recruiters is not None
    assert any("recruiter search skipped" in p for p in with_recruiters.report.problems)


def test_cli_recruiters(tmp_path: Path, capsys) -> None:
    from factories import NOW

    from opportunity_crew.models.recruiter import OutreachDraft, RecruiterChecks, RecruiterLead

    db = tmp_path / "crew.sqlite"
    assert cli.main(["recruiters", "--db", str(db)]) == 1
    with Store(db) as store:
        rid = store.upsert_recruiter(
            RecruiterLead(
                name="Nadia Fictional",
                org="Northstar Talent",
                profile_url="https://www.linkedin.com/in/nadia-fictional",
                checks=RecruiterChecks(person_real=True, org_real=True, notes="all good"),
                status="checked",
                found_by="opportunity-crew/run-1",
                found_at=NOW,
            )
        )
        store.add_outreach_draft(
            OutreachDraft(
                recruiter_id=rid,
                connection_note="Hi Nadia",
                message="Hello Nadia,\nBest regards",
                found_by="opportunity-crew/run-1",
                found_at=NOW,
            )
        )
    assert cli.main(["recruiters", "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "Nadia Fictional, title not stated, Northstar Talent" in out
    assert "person yes, organisation yes, charges candidates unknown" in out
    assert "Note: Hi Nadia" in out and "Best regards" in out
    assert cli.main(["recruiters", "--db", str(db), "--status", "rejected"]) == 0
    assert "No recruiters stored." in capsys.readouterr().out


def test_cli_list(tmp_path: Path, capsys) -> None:
    db = tmp_path / "crew.sqlite"
    assert cli.main(["list", "--db", str(db)]) == 1
    with Store(db) as store:
        pid = store.upsert_posting(make_posting())
        store.upsert_fit_report(FitReport(posting_id=pid, score=55))
    assert cli.main(["list", "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "Technical Support Engineer at ExampleCorp" in out and "fit 55" in out


def test_store_fit_reports_and_seen(tmp_path: Path) -> None:
    with Store(tmp_path / "s.sqlite") as store:
        with pytest.raises(KeyError):
            store.upsert_fit_report(FitReport(posting_id=99, score=1))
        pid = store.upsert_posting(make_posting())
        store.upsert_fit_report(FitReport(posting_id=pid, score=10))
        store.upsert_fit_report(FitReport(posting_id=pid, score=20))
        assert store.get_fit_report(pid).score == 20
        store.mark_seen(["url:a", "ct:b"], "closed", "run-1")
        store.mark_seen(["url:a"], "other", "run-2")
        assert store.seen_keys() == {"url:a", "ct:b"}
