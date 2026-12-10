"""The Streamlit pages: thin views over the controllers and the store.

Pages never write to the store themselves. Every decision goes through StatusController, and
every run through the run controller, which holds the run lock. Nothing here sends a message,
applies for a role or opens a job page: the app prepares, the person decides and acts.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

import streamlit as st

from opportunity_crew.controllers.run_controller import (
    ROOT,
    UI_ENV,
    RunPaths,
    export_excel,
    load_dotenv,
    run_discovery,
    run_documents,
)
from opportunity_crew.controllers.shortlist_controller import (
    POSTING_MOVES,
    RECRUITER_MOVES,
    MoveRefused,
    StatusController,
)
from opportunity_crew.models.config import SearchProfile
from opportunity_crew.services import views
from opportunity_crew.services.config_loader import (
    ConfigError,
    load_candidate,
    load_fact_registry,
    load_llm_config,
    load_search_profile,
)
from opportunity_crew.services.llm_factory import missing_llm_keys
from opportunity_crew.services.store import GuardrailError, Store
from opportunity_crew.tools.page_count import find_soffice
from opportunity_crew.utils.run_lock import RunLocked

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~$:])")


def esc(text: object) -> str:
    """Show text from job pages, recruiters and agents literally: Streamlit renders Markdown
    (links, images, HTML-like tags) in most elements, and that text is data, not markup."""
    return _MARKDOWN.sub(r"\\\1", str(text))


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def ui_paths(env: Mapping[str, str] | None = None) -> RunPaths:
    """The same files the CLI uses; `opportunity-crew ui --db ...` passes them through env."""
    env = os.environ if env is None else env
    return RunPaths.for_files(**{key: env.get(var) for key, var in UI_ENV.items()})


def _profile(paths: RunPaths) -> SearchProfile | None:
    try:
        return load_search_profile(paths.with_examples().profile)
    except ConfigError as exc:
        st.error(f"Search profile: {exc}")
        return None


def _require_store(paths: RunPaths) -> None:
    if not paths.db.exists():
        st.info("No roles yet. Open **Run** and find roles first.")
        st.stop()


def _flash(message: str, kind: str = "success") -> None:
    """Keep a message across the rerun that refreshes the tables."""
    st.session_state.setdefault("flash", []).append((kind, message))


def _show_flash() -> None:
    for kind, message in st.session_state.pop("flash", []):
        getattr(st, kind)(esc(message))


def _apply_moves(ids: list[int], target: str, recruiter: bool, controller: StatusController):
    for i in ids:
        try:
            if recruiter:
                _flash(controller.move_recruiter(i, target))  # type: ignore[arg-type]
            else:
                _flash(controller.move_posting(i, target))  # type: ignore[arg-type]
        except MoveRefused as exc:
            _flash(str(exc), "warning")
    st.rerun()


# Opportunities ------------------------------------------------------------------------------

POSTING_COLUMNS = [
    "id", "status", "title", "company", "eligibility", "channel", "pay", "experience", "fit",
    "flags", "posted", "url",
]  # fmt: skip


def opportunities_page() -> None:
    st.title("Opportunities")
    st.caption("Live roles only, best first. Shortlisting is your decision: it is the gate "
               "before any document is built.")  # fmt: skip
    _show_flash()
    paths = ui_paths()
    _require_store(paths)
    profile = _profile(paths)
    with Store(paths.db) as store:
        rows = views.posting_rows(store, profile)
        if not rows:
            st.info("No live roles in the store yet.")
            return
        statuses = sorted({r["status"] for r in rows})
        wanted = st.multiselect("Show status", statuses, key="posting_filter")
        shown = [r for r in rows if not wanted or r["status"] in wanted]
        st.dataframe(
            shown,
            column_order=POSTING_COLUMNS,
            column_config={
                "url": st.column_config.LinkColumn("page", display_text="open"),
                "fit": st.column_config.NumberColumn(format="%.0f"),
            },
            hide_index=True,
        )

        st.subheader("Your decision")
        labels = {
            r["id"]: f"[{r['id']}] {r['title']} at {r['company']} ({r['status']})" for r in rows
        }
        picked = st.multiselect("Roles", list(labels), format_func=labels.get, key="postings")
        target = st.selectbox(
            "Move to",
            list(POSTING_MOVES),
            format_func=lambda t: f"{POSTING_MOVES[t].label} ({t})",
            key="posting_target",
        )
        if st.button("Apply", key="move_postings", disabled=not picked):
            _apply_moves(picked, target, False, StatusController(store, _approvals(profile)))

        st.subheader("Details")
        pid = st.selectbox("Role", list(labels), format_func=labels.get, key="posting_detail")
        _posting_details(store, pid)


def _approvals(profile: SearchProfile | None):
    return profile.approvals if profile else None


def _posting_details(store: Store, pid: int | None) -> None:
    stored = store.get_posting(pid) if pid is not None else None
    if stored is None:
        return
    p = stored.posting
    st.markdown(f"**{esc(p.title)}** at **{esc(p.company)}**, found by {esc(p.found_by)}")
    st.link_button("Open the employer page", str(p.url))
    if p.eligibility_quote:
        st.markdown(f"Eligibility ({esc(p.eligibility)}): {esc(p.eligibility_quote)}")
    fit = store.get_fit_report(stored.id)
    if fit:
        st.markdown(f"Fit {fit.score:g}. {esc(fit.notes)}")
        if fit.must_have_gaps:
            st.markdown("Gaps: " + esc("; ".join(fit.must_have_gaps)))
        if fit.concerns:
            st.markdown("Concerns: " + esc("; ".join(fit.concerns)))
    if p.requirements:
        st.markdown("Requirements:\n" + "\n".join(f"- {esc(r)}" for r in p.requirements))
    if p.evidence:
        st.markdown("Evidence:")
        st.dataframe(
            [{"field": e.field, "quote": e.quote, "url": str(e.url)} for e in p.evidence],
            hide_index=True,
        )


# Recruiters ---------------------------------------------------------------------------------

RECRUITER_COLUMNS = [
    "id", "status", "name", "title", "org", "person_real", "org_real", "charges_candidates",
    "signals", "drafts", "profile_url",
]  # fmt: skip


def recruiters_page() -> None:
    st.title("Recruiters")
    st.caption("Drafts are for you to edit and send yourself. The app never sends, connects "
               "or follows.")  # fmt: skip
    _show_flash()
    paths = ui_paths()
    _require_store(paths)
    profile = _profile(paths)
    with Store(paths.db) as store:
        rows = views.recruiter_rows(store)
        if not rows:
            st.info("No recruiters stored yet.")
            return
        st.dataframe(
            rows,
            column_order=RECRUITER_COLUMNS,
            column_config={"profile_url": st.column_config.LinkColumn("profile")},
            hide_index=True,
        )
        st.subheader("Your decision")
        labels = {r["id"]: f"[{r['id']}] {r['name']}, {r['org']} ({r['status']})" for r in rows}
        picked = st.multiselect("Recruiters", list(labels), format_func=labels.get, key="recs")
        target = st.selectbox(
            "Move to",
            list(RECRUITER_MOVES),
            format_func=lambda t: f"{RECRUITER_MOVES[t].label} ({t})",
            key="recruiter_target",
        )
        if st.button("Apply", key="move_recruiters", disabled=not picked):
            _apply_moves(picked, target, True, StatusController(store, _approvals(profile)))

        st.subheader("Drafts")
        for row in rows:
            drafts = store.list_outreach_drafts(row["id"])
            if not drafts:
                continue
            with st.expander(esc(labels[row["id"]])):
                if row["notes"]:
                    st.caption(esc(row["notes"]))
                for d in drafts:
                    st.markdown(f"Written by {d.written_by}. Connection note:")
                    st.code(d.connection_note, language=None, wrap_lines=True)
                    st.markdown("Message:")
                    st.code(d.message, language=None, wrap_lines=True)


# Documents ----------------------------------------------------------------------------------


def documents_page() -> None:
    st.title("Documents")
    st.caption("Check every line against your master CV before you send anything. Approving "
               "records your decision; it sends nothing.")  # fmt: skip
    _show_flash()
    paths = ui_paths()
    _require_store(paths)
    profile = _profile(paths)
    with Store(paths.db) as store:
        pairs = views.latest_packages(store)
        if not pairs:
            st.info("No documents yet. Shortlist roles, then build documents on the Run page.")
            return
        controller = StatusController(store, _approvals(profile))
        for sp, pkg in pairs:
            p = sp.posting
            with st.expander(esc(f"[{sp.id}] {p.title} at {p.company} ({sp.workflow_status})")):
                st.markdown(esc(pkg.analysis))
                for alert in pkg.gap_alerts:
                    st.warning(esc(alert))
                cols = st.columns(2)
                for col, path, label in (
                    (cols[0], pkg.cv_path, "CV"),
                    (cols[1], pkg.cover_letter_path, "Cover letter"),
                ):
                    _download(col, path, label, f"{label}-{sp.id}")
                if pkg.keyword_table:
                    st.markdown("Job ad tools:")
                    st.dataframe([r.model_dump() for r in pkg.keyword_table], hide_index=True)
                if pkg.change_log:
                    st.markdown("What changed and why:")
                    st.markdown("\n".join(f"- {esc(c)}" for c in pkg.change_log))
                if sp.workflow_status == "documents_ready" and st.button(
                    "I checked them: approve", key=f"approve-{sp.id}"
                ):
                    _apply_moves([sp.id], "documents_approved", False, controller)


def _download(col, path: Path | None, label: str, key: str) -> None:
    if path is None:
        return
    if not path.is_file():
        col.warning(f"{label} missing on disk: {path.name}")
        return
    col.download_button(
        f"Download {label}", path.read_bytes(), file_name=path.name, mime=DOCX_MIME, key=key
    )


# Run ----------------------------------------------------------------------------------------


def run_page() -> None:
    from opportunity_crew.cli import summary

    st.title("Run")
    st.caption("Runs one at a time. A scheduled daily run uses the same lock.")
    paths = ui_paths()
    rules_only = st.toggle("Rules only (no LLM calls)", key="rules_only")
    skip_recruiters = st.toggle("Roles only, no recruiter search", key="skip_recruiters")

    if st.button("Find roles now", key="discover", type="primary"):
        with st.spinner("Finding and verifying roles..."):
            try:
                outcome = run_discovery(
                    paths, rules_only=rules_only, find_recruiters=not skip_recruiters
                )
            except (RunLocked, ConfigError) as exc:
                st.error(str(exc))
            else:
                st.success(f"Run {outcome.report.run_id} finished.")
                st.code(summary(outcome), language=None)

    if st.button("Build documents for shortlisted roles", key="documents"):
        with st.spinner("Writing and checking documents..."):
            try:
                docs = run_documents(paths, rules_only=rules_only)
            except (RunLocked, ConfigError, GuardrailError) as exc:
                st.error(str(exc))
            else:
                built = docs.result.built
                st.success(f"{len(built)} package(s) built. Review them on the Documents page.")
                for problem in docs.report.problems[:15]:
                    st.warning(esc(problem))

    if st.button("Export to Excel", key="export", disabled=not paths.db.exists()):
        try:
            path = export_excel(paths)
        except (OSError, ConfigError) as exc:
            st.error(f"Export failed: {exc}")
        else:
            st.success(esc(f"Exported (read only): {path}"))
            st.download_button(
                "Download the workbook", path.read_bytes(), file_name=path.name, mime=XLSX_MIME
            )


# Setup --------------------------------------------------------------------------------------


def setup_page() -> None:
    st.title("Setup")
    st.caption("Edit the files in `config/`; this page only checks them.")
    load_dotenv(ROOT / ".env")
    paths = ui_paths().with_examples()
    rows: list[dict[str, str]] = []

    def add(item: str, ok: bool, detail: str) -> None:
        rows.append({"check": item, "ok": "yes" if ok else "no", "detail": detail})

    example = "example" in paths.profile.name
    try:
        profile = load_search_profile(paths.profile)
        add("Search profile", not example, f"{paths.profile}" + (" (example)" if example else ""))
        add("Approvals", True, ", ".join(f"{k}: {v}" for k, v in profile.approvals))
    except ConfigError as exc:
        add("Search profile", False, str(exc))
    try:
        candidate = load_candidate(paths.candidate)
        add("Candidate", "example" not in paths.candidate.name, str(paths.candidate))
        add("Master CV", candidate.master_cv_path.is_file(), str(candidate.master_cv_path))
        try:
            registry = load_fact_registry(candidate)
            add(
                "Fact registry",
                registry.confirmed,
                f"{len(registry.facts)} facts, "
                + ("confirmed" if registry.confirmed else "not confirmed: no documents yet"),
            )
        except ConfigError as exc:
            add("Fact registry", False, str(exc))
    except ConfigError as exc:
        add("Candidate", False, str(exc))
    try:
        llm = load_llm_config(paths.llm)
        for role, cfg in llm.roles.items():
            missing = missing_llm_keys(cfg.model, os.environ)
            detail = cfg.model + (f": {missing[0]} not set" if missing else "")
            add(f"LLM {role}", not missing, detail)
    except ConfigError as exc:
        add("LLM config", False, str(exc))
    add(
        "Web search key",
        bool(os.environ.get("FIRECRAWL_API_KEY")),
        "FIRECRAWL_API_KEY " + ("set" if os.environ.get("FIRECRAWL_API_KEY") else "not set"),
    )
    soffice = find_soffice()
    add("LibreOffice", soffice is not None, soffice or "not found: page count not checked")
    add("Store", paths.db.exists(), str(paths.db))
    st.dataframe(rows, hide_index=True)


# Run log ------------------------------------------------------------------------------------


def run_log_page() -> None:
    st.title("Run log")
    paths = ui_paths()
    _require_store(paths)
    with Store(paths.db) as store:
        rows = views.run_rows(store)
        if not rows:
            st.info("No runs yet.")
            return
        st.dataframe(rows, hide_index=True)
        runs = {r.run_id: r for r in store.list_runs()}
    run_id = st.selectbox("Run", [r["run_id"] for r in rows], key="run_detail")
    report = runs[run_id]
    st.json(report.counts, expanded=False)
    if report.budget_used:
        st.markdown(esc("Credits: " + ", ".join(f"{k} {v}" for k, v in report.budget_used.items())))
    for line in report.top_roles:
        st.markdown(f"- {esc(line)}")
    for problem in report.problems:
        st.warning(esc(problem))


def sidebar(paths: RunPaths) -> None:
    st.sidebar.caption(f"Store: {paths.db}")
    st.sidebar.caption("The app prepares. You shortlist, approve, apply and send.")
