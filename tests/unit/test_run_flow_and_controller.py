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


def test_shortlist_then_documents(tmp_path: Path, capsys, offline) -> None:
    from fakes import fake_pdf_converter

    from opportunity_crew.controllers.run_controller import run_documents
    from opportunity_crew.tools.page_count import PageCountChecker

    db = tmp_path / "crew.sqlite"
    with Store(db) as store:
        pid = store.upsert_posting(make_posting(requirements=["Zendesk", "Salesforce"]))
    assert cli.main(["shortlist", str(pid), "999", "--db", str(db)]) == 1  # 999 does not exist
    assert f"[{pid}] shortlisted: Technical Support Engineer" in capsys.readouterr().out
    paths = RunPaths(
        profile=tmp_path / "missing.yaml",
        candidate=tmp_path / "missing.yaml",
        llm=LLM,
        db=db,
        cache=tmp_path / "cache.sqlite",
        outputs=tmp_path / "outputs",
    )
    for use_flow in (True, False):
        outcome = run_documents(
            paths,
            rules_only=True,
            use_flow=use_flow,
            pages=PageCountChecker(fake_pdf_converter(1)),
        )
        if use_flow:
            assert outcome.report.counts["packages"] == 1
            assert outcome.result.built[0].package.cv_path.parent.parent == tmp_path / "outputs"
        else:  # the posting is documents_ready now: nothing left to build
            assert outcome.result.built == []
    with Store(db) as store:
        assert store.get_posting(pid).workflow_status == "documents_ready"
        # Two runs in the same second share an id, so there are one or two log rows.
        assert {r.run_id[:5] for r in store.list_runs()} == {"docs-"}
    assert cli.main(["shortlist", str(pid), "--undo", "--db", str(db)]) == 0
    assert "new: Technical Support Engineer" in capsys.readouterr().out
    # A role further along is never reset by shortlist.
    with Store(db) as store:
        store.set_workflow_status(pid, "applied", actor="human")
    assert cli.main(["shortlist", str(pid), "--db", str(db)]) == 1
    assert cli.main(["shortlist", str(pid), "--undo", "--db", str(db)]) == 1
    assert "not changed: it is applied" in capsys.readouterr().out
    with Store(db) as store:
        assert store.get_posting(pid).workflow_status == "applied"


def test_cli_documents(tmp_path: Path, capsys, offline) -> None:
    db = tmp_path / "crew.sqlite"
    with Store(db) as store:
        pid = store.upsert_posting(make_posting())
        store.set_workflow_status(pid, "shortlisted", actor="human")
    assert cli.main(["documents", "--db", str(db), "--rules-only", "--no-flow"]) == 0
    out = capsys.readouterr().out
    assert "packages 1" in out and "CV:" in out and "Check both documents" in out
    assert (tmp_path / "outputs").is_dir()  # next to the store, not in the repo


def test_daily_run_finds_roles_then_exports(tmp_path: Path, offline) -> None:
    from fakes import FakeWeb

    from opportunity_crew.controllers.run_controller import run_daily

    paths = RunPaths.for_files(
        profile=tmp_path / "missing.yaml", candidate=tmp_path / "missing.yaml", db=tmp_path / "c.db"
    )
    daily = run_daily(paths, rules_only=True, http=FakeWeb().http())
    assert daily.workbook == tmp_path / "exports" / "opportunity_crew.xlsx"
    assert daily.workbook.is_file() and daily.export_problem is None
    assert daily.run.report.run_id.startswith("run-")
    assert not paths.lock.exists()
    with Store(paths.db) as store:  # it changed no status: documents wait for a person
        assert store.postings_ready_for_documents() == []


def test_cli_daily_skips_quietly_while_another_run_holds_the_lock(tmp_path: Path, capsys):
    from opportunity_crew.utils.run_lock import RunLock

    db = tmp_path / "crew.sqlite"
    with RunLock(RunPaths.for_files(db=db).lock):
        assert cli.main(["daily", "--db", str(db), "--rules-only"]) == 0
        assert cli.main(["discover", "--db", str(db), "--rules-only"]) == 1
    out = capsys.readouterr().out
    assert "Skipped: another run is in progress" in out and "Not started:" in out


def test_cli_mark_recruiter_and_export(tmp_path: Path, capsys) -> None:
    from factories import seed_store

    db = tmp_path / "crew.sqlite"
    assert cli.main(["export", "--db", str(db)]) == 1  # no store yet
    ids = seed_store(db, tmp_path / "outputs")
    ready, new = str(ids["ready"]), str(ids["new"])
    assert cli.main(["mark", "documents_approved", ready, "--db", str(db)]) == 0
    assert cli.main(["mark", "applied", ready, new, "--db", str(db)]) == 0
    assert cli.main(["mark", "offer", ready, "--db", str(db)]) == 1  # no interview yet
    assert cli.main(["recruiter", "contacted", str(ids["recruiter"]), "--db", str(db)]) == 0
    assert cli.main(["export", "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert f"[{ready}] documents_approved" in out and f"[{new}] applied" in out
    assert "not changed: it is applied" in out and "contacted: Nadia Fictional" in out
    assert "Exported (read only):" in out
    assert (tmp_path / "exports" / "opportunity_crew.xlsx").is_file()
    with pytest.raises(SystemExit):  # the system-only status is not even offered
        cli.main(["mark", "documents_ready", ready, "--db", str(db)])


def test_collecting_the_live_evals_leaves_the_environment_alone(tmp_path, monkeypatch) -> None:
    """Importing the live-eval module must not copy .env keys into this test session."""
    import importlib
    import os
    import sys

    sys.path.insert(0, str(ROOT / "tests" / "evals"))
    monkeypatch.setattr(run_controller_module(), "ROOT", tmp_path)  # a .env with a fake key
    (tmp_path / ".env").write_text("FIRECRAWL_API_KEY=fc-should-not-leak\n")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "llm.yaml").write_text((ROOT / "config" / "llm.yaml").read_text())
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    sys.modules.pop("test_live_agent_eval", None)
    module = importlib.import_module("test_live_agent_eval")
    assert os.environ.get("FIRECRAWL_API_KEY") is None
    assert module.ENV["FIRECRAWL_API_KEY"] == "fc-should-not-leak"
    sys.modules.pop("test_live_agent_eval", None)


def run_controller_module():
    from opportunity_crew.controllers import run_controller

    return run_controller
