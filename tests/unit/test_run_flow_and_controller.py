from __future__ import annotations

from pathlib import Path

import pytest
from factories import make_posting
from test_discovery_service import build_profile, build_service, build_web

from opportunity_crew import cli
from opportunity_crew.controllers.run_controller import (
    ROOT,
    RunPaths,
    choose_judge,
    load_dotenv,
    missing_llm_keys,
    run_discovery,
)
from opportunity_crew.flows.run_flow import RunFlow
from opportunity_crew.models.posting import FitReport
from opportunity_crew.services.config_loader import load_llm_config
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


def test_load_dotenv_keeps_existing_values(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nA=1\nB='two'\nC=\nEXISTING=new\n", encoding="utf-8")
    env = {"EXISTING": "old"}
    load_dotenv(env_file, env)
    assert env == {"EXISTING": "old", "A": "1", "B": "two"}


def test_choose_judge() -> None:
    config = load_llm_config(LLM, env={})
    assert missing_llm_keys(config, {}) == ["ANTHROPIC_API_KEY"]
    judge, name = choose_judge(config, rules_only=False, env={})
    assert judge.name == "rules" and "no API key" in name and judge.problems
    judge, _ = choose_judge(config, rules_only=False, env={"ANTHROPIC_API_KEY": "k"})
    assert judge.name == "crew"
    judge, name = choose_judge(config, rules_only=True, env={"ANTHROPIC_API_KEY": "k"})
    assert judge.name == "rules" and "asked for" in name
    openai = load_llm_config(LLM, env={"OPPORTUNITY_CREW_MODEL": "openai/gpt-x"})
    assert missing_llm_keys(openai, {}) == ["OPENAI_API_KEY"]


def test_run_discovery_offline_with_example_config(tmp_path: Path, capsys) -> None:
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
    with Store(paths.db) as store:
        assert len(store.list_runs()) == 1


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
