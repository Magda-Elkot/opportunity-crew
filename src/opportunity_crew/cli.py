"""Command line. Runs: `discover`, `documents`, `daily`. Your decisions: `shortlist`, `mark`,
`recruiter`. Views: `list`, `recruiters`, `export`, `ui`."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from opportunity_crew.controllers.run_controller import (
    ROOT,
    UI_ENV,
    RunOutcome,
    RunPaths,
    export_excel,
    run_daily,
    run_discovery,
    run_documents,
)
from opportunity_crew.controllers.shortlist_controller import (
    POSTING_MOVES,
    RECRUITER_MOVES,
    MoveRefused,
    StatusController,
)
from opportunity_crew.services.config_loader import ConfigError, load_search_profile
from opportunity_crew.services.store import GuardrailError, Store
from opportunity_crew.utils.run_lock import RunLocked


def _paths(args: argparse.Namespace) -> RunPaths:
    return RunPaths.for_files(args.profile, args.candidate, args.llm, args.db)


def _controller(store: Store, paths: RunPaths) -> StatusController:
    return StatusController(store, load_search_profile(paths.with_examples().profile).approvals)


def _move(args: argparse.Namespace, ids: list[int], target: str, recruiter: bool = False) -> int:
    paths = _paths(args)
    if not paths.db.exists():
        print(f"No store yet at {paths.db}. Run `opportunity-crew discover` first.")
        return 1
    code = 0
    with Store(paths.db) as store:
        try:
            controller = _controller(store, paths)
        except ConfigError as exc:
            print(f"Not changed: {exc}")
            return 1
        for i in ids:
            try:
                if recruiter:
                    print(controller.move_recruiter(i, target))  # type: ignore[arg-type]
                else:
                    print(controller.move_posting(i, target))  # type: ignore[arg-type]
            except MoveRefused as exc:
                print(exc)
                code = 1
    return code


def summary(outcome: RunOutcome) -> str:
    r, res = outcome.report, outcome.result
    c = r.counts
    lines = [
        f"Run {r.run_id} ({outcome.judge}), profile {outcome.profile_path.name}",
        f"Leads {c.get('leads', 0)}, title fit {c.get('title_fit', 0)}, "
        f"new {c.get('title_fit', 0) - c.get('duplicates', 0)}, opened {c.get('triaged', 0)}, "
        f"live {c.get('live', 0)}, closed {c.get('closed', 0)}, "
        f"unreachable {c.get('unreachable', 0)}, no employer page {c.get('no_employer_page', 0)}",
        f"Listed {c.get('listed', 0)}, rejected {c.get('rejected', 0)}, "
        f"over limit {c.get('over_limit', 0)}",
        f"Agent calls {c.get('agent_calls', 0)}, tokens {c.get('agent_tokens', 0)}",
        f"Credits used: {r.budget_used or 'none'}"
        + (f"; skipped: {', '.join(r.skipped_providers)}" if r.skipped_providers else ""),
    ]
    if res.listed:
        lines.append("")
        lines.append("Listed roles, best first:")
        for pid, p, fit in res.listed:
            pay = p.salary_text or "pay not stated"
            lines.append(
                f"  [{pid}] {p.title} at {p.company} | {p.eligibility.replace('_', ' ')} | "
                f"{p.channel or 'channel not stated'} | {pay[:60]} | fit {fit.score:g}"
            )
            lines.append(f"       {p.url}")
    if res.rejected:
        lines.append("")
        lines.append("Rejected after verification:")
        for p, reason in res.rejected[:10]:
            lines.append(f"  {p.title} at {p.company}: {reason}")
    rec = outcome.recruiters
    if rec is not None:
        lines.append("")
        lines.append(
            f"Recruiters: results {c.get('recruiter_hits', 0)}, "
            f"checked {c.get('recruiters_checked', 0)}, to verify {c.get('recruiters_new', 0)}, "
            f"rejected {c.get('recruiters_rejected', 0)}, drafts {c.get('outreach_drafts', 0)}"
        )
        for f in rec.found:
            lines.append(f"  [{f.recruiter_id}] {f.lead.name}, {f.lead.org} | {f.lead.status}")
            lines.append(f"       {f.reason}")
            lines.append(f"       {f.lead.profile_url}")
    if r.problems:
        lines.append("")
        lines.append("Problems:")
        lines.extend(f"  - {p}" for p in r.problems[:15])
    return "\n".join(lines)


def cmd_discover(args: argparse.Namespace) -> int:
    try:
        outcome = run_discovery(
            _paths(args),
            rules_only=args.rules_only,
            use_flow=not args.no_flow,
            find_recruiters=not args.skip_recruiters,
        )
    except RunLocked as exc:
        print(f"Not started: {exc}")
        return 1
    print(summary(outcome))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    db = _paths(args).db
    if not db.exists():
        print(f"No store yet at {db}. Run `opportunity-crew discover` first.")
        return 1
    with Store(db) as store:
        for sp in store.list_postings():
            p = sp.posting
            fit = store.get_fit_report(sp.id)
            score = f"fit {fit.score:g}" if fit else "no fit report"
            print(
                f"[{sp.id}] {sp.workflow_status:<12} {p.title} at {p.company} | "
                f"{p.eligibility} | {score}\n      {p.url}"
            )
    return 0


def cmd_recruiters(args: argparse.Namespace) -> int:
    db = _paths(args).db
    if not db.exists():
        print(f"No store yet at {db}. Run `opportunity-crew discover` first.")
        return 1
    with Store(db) as store:
        stored = store.list_recruiters(status=args.status)
        if not stored:
            print("No recruiters stored.")
        for sr in stored:
            lead, ch = sr.lead, sr.lead.checks
            print(
                f"[{sr.id}] {lead.status:<9} {lead.name}, {lead.title or 'title not stated'}, "
                f"{lead.org}"
            )
            print(f"      profile {lead.profile_url}")
            if lead.source_url:
                print(f"      found on {lead.source_url}")
            print(
                f"      person {_tri(ch.person_real)}, organisation {_tri(ch.org_real)}, "
                f"charges candidates {_tri(ch.charges_candidates)}"
            )
            if ch.scam_signals:
                print(f"      signals: {'; '.join(ch.scam_signals)}")
            if ch.notes:
                print(f"      {ch.notes}")
            for d in store.list_outreach_drafts(sr.id):
                print(f"      Draft ({d.written_by}), for you to edit and send yourself:")
                print(f"        Note: {d.connection_note}")
                for line in d.message.splitlines():
                    print(f"        {line}")
    return 0


def cmd_shortlist(args: argparse.Namespace) -> int:
    """A person shortlists roles: the gate before documents are built.

    Shortlisting a documents_ready role again builds its documents afresh on the next run.
    A role further along (approved, applied, interview...) is never reset.
    """
    return _move(args, args.ids, "new" if args.undo else "shortlisted")


def cmd_mark(args: argparse.Namespace) -> int:
    """Record your own decisions and progress: approved documents, applied, interview..."""
    return _move(args, args.ids, args.status)


def cmd_recruiter(args: argparse.Namespace) -> int:
    return _move(args, args.ids, args.status, recruiter=True)


def cmd_export(args: argparse.Namespace) -> int:
    paths = _paths(args)
    if not paths.db.exists():
        print(f"No store yet at {paths.db}. Run `opportunity-crew discover` first.")
        return 1
    try:
        path = export_excel(paths)
    except (OSError, ConfigError) as exc:
        print(f"Export failed: {exc}")
        return 1
    print(f"Exported (read only): {path}")
    return 0


def cmd_daily(args: argparse.Namespace) -> int:
    """For cron: find roles and recruiters, refresh the Excel file, print a short summary."""
    try:
        daily = run_daily(_paths(args), rules_only=args.rules_only)
    except RunLocked as exc:
        print(f"Skipped: {exc}")
        return 0  # not an error for a scheduler: the other run is doing the work
    except ConfigError as exc:
        print(f"Daily run failed: {exc}")
        return 1
    print(summary(daily.run))
    print("")
    print(f"Excel: {daily.workbook}" if daily.workbook else daily.export_problem)
    print("Next: review the roles, shortlist the ones you want, then build documents.")
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    """Start the Streamlit app on this computer only."""
    env = dict(os.environ)
    for key, var in UI_ENV.items():
        value = getattr(args, key)
        if value:
            env[var] = str(os.path.abspath(value))
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(ROOT / "app" / "main.py"),
        "--server.address", args.address, "--server.port", str(args.port),
        "--browser.gatherUsageStats", "false",
    ]  # fmt: skip
    return subprocess.call(cmd, env=env)


def cmd_documents(args: argparse.Namespace) -> int:
    try:
        outcome = run_documents(
            _paths(args),
            posting_ids=args.posting or None,
            rules_only=args.rules_only,
            use_flow=not args.no_flow,
        )
    except (ConfigError, GuardrailError, RunLocked) as exc:
        print(f"Documents not built: {exc}")
        return 1
    r, res = outcome.report, outcome.result
    print(f"Run {r.run_id} ({outcome.judge})")
    print(
        f"Shortlisted {r.counts.get('shortlisted', 0)}, packages {r.counts.get('packages', 0)}, "
        f"lines removed by checks {r.counts.get('lines_removed', 0)}, "
        f"cut for length {r.counts.get('lines_cut_for_length', 0)}"
    )
    for b in res.built:
        pkg = b.package
        print(f"\n[{b.posting_id}] {b.title} at {b.company} ({b.writer}, {b.page_fit})")
        print(f"  CV:           {pkg.cv_path}")
        print(f"  Cover letter: {pkg.cover_letter_path}")
        print(f"  {pkg.analysis}")
        for alert in pkg.gap_alerts:
            print(f"  Alert: {alert}")
        print("  Check both documents against your master CV before you send them.")
    if r.problems:
        print("\nProblems:")
        for p in r.problems[:15]:
            print(f"  - {p}")
    return 0


def _tri(value: bool | None) -> str:
    return "unknown" if value is None else ("yes" if value else "no")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="opportunity-crew")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func, help_text in (
        ("discover", cmd_discover, "find, verify and rank roles"),
        ("list", cmd_list, "list live roles in the store"),
        ("recruiters", cmd_recruiters, "list recruiters, their checks and outreach drafts"),
        ("shortlist", cmd_shortlist, "shortlist roles by id (your decision, the documents gate)"),
        ("documents", cmd_documents, "build CV and cover letter for shortlisted roles"),
        ("mark", cmd_mark, "record your progress on roles: approved, applied, interview..."),
        ("recruiter", cmd_recruiter, "record your decision on recruiters: contacted, rejected"),
        ("export", cmd_export, "write the read-only Excel copy of the store"),
        ("daily", cmd_daily, "scheduled run: discover, then export (for cron)"),
        ("ui", cmd_ui, "open the app in your browser (this computer only)"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--profile", help="search profile YAML (default config/search_profile.yaml)")
        p.add_argument("--candidate", help="candidate YAML (default config/candidate.yaml)")
        p.add_argument("--llm", help="LLM config YAML (default config/llm.yaml)")
        p.add_argument("--db", help="SQLite store (default data/opportunity_crew.sqlite)")
        p.set_defaults(func=func)
        if name in ("discover", "daily"):
            p.add_argument("--rules-only", action="store_true", help="no agents, rules only")
        if name == "discover":
            p.add_argument("--no-flow", action="store_true", help="run steps without the Flow")
            p.add_argument(
                "--skip-recruiters", action="store_true", help="roles only, no recruiter search"
            )
        if name == "shortlist":
            p.add_argument("ids", type=int, nargs="+", help="posting ids from `list`")
            p.add_argument("--undo", action="store_true", help="move back to new")
        if name == "documents":
            p.add_argument("--posting", type=int, action="append", help="only this id (repeat)")
            p.add_argument("--rules-only", action="store_true", help="no agents, rules only")
            p.add_argument("--no-flow", action="store_true", help="run without the Flow")
        if name == "mark":
            p.add_argument("status", choices=[t for t in POSTING_MOVES if t != "shortlisted"])
            p.add_argument("ids", type=int, nargs="+", help="posting ids from `list`")
        if name == "recruiter":
            p.add_argument("status", choices=list(RECRUITER_MOVES))
            p.add_argument("ids", type=int, nargs="+", help="recruiter ids from `recruiters`")
        if name == "ui":
            p.add_argument("--port", type=int, default=8501)
            p.add_argument(
                "--address",
                default="127.0.0.1",
                help="interface to listen on; 0.0.0.0 only inside a container (there is no login)",
            )
        if name == "recruiters":
            p.add_argument(
                "--status", choices=["new", "checked", "rejected", "contacted"], help="filter"
            )
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
