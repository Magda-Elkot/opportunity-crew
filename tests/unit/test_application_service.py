"""The application step end to end: store gates, claim checks, one-page fit, final ClaimLint.

Page counts come from a fake converter, so no test needs LibreOffice. All data is fictional.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from factories import NOW, make_posting
from fakes import fake_pdf_converter

from opportunity_crew.crews.discovery_crew import RulesOnlyJudge
from opportunity_crew.models.package import ClaimCheckReport, ClaimIssue, CvDraft, CvLine, CvSection
from opportunity_crew.models.posting import FitReport
from opportunity_crew.services.application import ApplicationService, ApplicationTools
from opportunity_crew.services.store import Store
from opportunity_crew.tools.docx_builder import docx_text
from opportunity_crew.tools.page_count import PageCheckError, PageCountChecker

REQS = ["2+ years in SaaS support", "Zendesk and Salesforce", "SQL for account data"]


class AgentJudge(RulesOnlyJudge):
    """A CV Tailor that returns a fixed draft, and a Fact Checker with a fixed report."""

    name = "crew"

    def __init__(self, draft: CvDraft | None, report: ClaimCheckReport | None) -> None:
        super().__init__()
        self.draft, self.report = draft, report
        self.checked: list[list[CvLine]] = []

    def tailor_cv(self, *args: Any, **kwargs: Any) -> CvDraft | None:
        return self.draft

    def check_claims(self, lines: list[CvLine], tracer: Any) -> ClaimCheckReport | None:
        self.checked.append(lines)
        return self.report


def pages(n: int = 1) -> PageCountChecker:
    return PageCountChecker(fake_pdf_converter(n))


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store(tmp_path / "crew.sqlite")
    yield s
    s.close()


def shortlist(store: Store, **overrides: Any) -> int:
    pid = store.upsert_posting(make_posting(**{"requirements": REQS, **overrides}))
    store.set_workflow_status(pid, "shortlisted", actor="human")
    return pid


def service(
    profile, candidate, registry, store: Store, tmp_path: Path, judge=None, checker=None
) -> ApplicationService:
    tools = ApplicationTools(
        store=store,
        judge=judge or RulesOnlyJudge(),
        out_dir=tmp_path / "outputs",
        pages=checker or pages(1),
    )
    return ApplicationService(profile, candidate, registry, tools, "docs-1", now=NOW)


def test_rules_package_for_a_shortlisted_role(profile, candidate, registry, store, tmp_path):
    pid = shortlist(store)
    store.upsert_fit_report(FitReport(posting_id=pid, score=70, must_have_gaps=["Salesforce"]))
    other = store.upsert_posting(make_posting(url="https://example.com/j/2", requirements=REQS))
    assert other
    svc = service(profile, candidate, registry, store, tmp_path)
    result = svc.run()
    [built] = result.built
    pkg = built.package
    assert built.writer == "rules" and built.page_fit == "one_page"
    assert pkg.cv_path.is_file() and pkg.cover_letter_path.is_file()
    cv = docx_text(pkg.cv_path)
    assert cv.startswith("Layla Example\nCairo, Egypt | +20 100 000 0000")
    assert "Salesforce" not in cv and "Zendesk" in cv
    letter = docx_text(pkg.cover_letter_path)
    assert "I am writing to apply for the Technical Support Engineer role at ExampleCorp." in letter
    assert {r.keyword: r.in_cv for r in pkg.keyword_table} == {
        "Salesforce": False,
        "SQL": True,
        "Zendesk": True,
    }
    assert pkg.gap_alerts == [
        "Must learn Salesforce: asked in this ad and in 1 of 1 other stored roles (ExampleCorp)."
    ]
    assert "Gaps (not claimed): Salesforce" in pkg.analysis and "one A4 page" in pkg.analysis
    assert pkg.found_by == "opportunity-crew/docs-1"
    assert store.get_posting(pid).workflow_status == "documents_ready"
    assert store.list_packages(pid)[0].cv_path == pkg.cv_path
    report = svc.report(NOW)
    assert report.counts["packages"] == 1 and report.run_id == "docs-1"


def test_only_shortlisted_live_roles_found_by_the_system(
    profile, candidate, registry, store, tmp_path
) -> None:
    new = store.upsert_posting(make_posting(url="https://example.com/j/new"))
    pasted = shortlist(store, url="https://example.com/j/pasted", found_by="person/pasted")
    closed = shortlist(store, url="https://example.com/j/closed", status="closed")
    ok = shortlist(store, url="https://example.com/j/ok")
    result = service(profile, candidate, registry, store, tmp_path).run([new, pasted, closed, ok])
    assert [b.posting_id for b in result.built] == [ok]
    assert {pid for pid, _ in result.skipped} == {new, pasted, closed}


def test_unconfirmed_registry_builds_nothing(profile, candidate, registry, store, tmp_path):
    shortlist(store)
    unconfirmed = registry.model_copy(update={"confirmed": False})
    result = service(profile, candidate, unconfirmed, store, tmp_path).run()
    assert result.built == [] and "not confirmed" in result.problems[0]


def test_agent_lines_the_checks_do_not_support_are_removed(
    profile, candidate, registry, store, tmp_path
) -> None:
    pid = shortlist(store)
    agent = CvDraft(
        headline=CvLine(text="Technical Support Specialist", fact_ids=["role-1"]),
        summary=CvLine(
            text="Support specialist with Zendesk and SQL.", fact_ids=["tool-1", "skill-1"]
        ),
        sections=[
            CvSection(
                heading="Highlights",
                lines=[
                    CvLine(text="Used Zendesk and Jira for ticket tracking", fact_ids=["tool-1"]),
                    # Each of these would pass a whole-registry lint. Only tracing catches them.
                    CvLine(text="Salesforce power user", fact_ids=["tool-1"]),
                    CvLine(text="BSc graduate who cut response time by 30%", fact_ids=["edu-1"]),
                    # Passes tracing, but adds scope: the Fact Checker flags it.
                    CvLine(text="Led the support team at Northwind Helpdesk", fact_ids=["role-1"]),
                ],
            )
        ],
        cover_letter=[CvLine(text="I handled 40 tickets a day.", fact_ids=["role-1"])],
    )
    checker_report = ClaimCheckReport(unsupported=[ClaimIssue(index=3, reason="adds leadership")])
    judge = AgentJudge(agent, checker_report)
    result = service(profile, candidate, registry, store, tmp_path, judge=judge).run()
    [built] = result.built
    cv = docx_text(built.package.cv_path)
    assert built.writer == "agent"
    assert "Used Zendesk and Jira" in cv
    for removed in ("Salesforce", "30%", "Led the support team"):
        assert removed not in cv
    log = " ".join(built.package.change_log)
    assert "Salesforce power user" in log and "Fact Checker" in log
    # The Fact Checker only saw lines that passed tracing: line 3 there is "Led the ...".
    assert judge.checked[0][3].text.startswith("Led the support team")
    assert result.counts["lines_removed"] == 3
    assert store.get_posting(pid).workflow_status == "documents_ready"


def test_without_fact_checker_only_close_wording_is_kept(
    profile, candidate, registry, store, tmp_path
) -> None:
    shortlist(store)
    agent = CvDraft(
        headline=CvLine(text="Technical Support Specialist", fact_ids=["role-1"]),
        summary=CvLine(
            text="Wrote SQL queries to troubleshoot account data.", fact_ids=["skill-1"]
        ),
        sections=[
            CvSection(
                heading="Skills",
                lines=[
                    CvLine(
                        text="Designed the data warehouse strategy and mentored analysts",
                        fact_ids=["skill-1"],
                    )
                ],
            )
        ],
        cover_letter=[CvLine(text="I wrote SQL queries for account data.", fact_ids=["skill-1"])],
    )
    result = service(
        profile, candidate, registry, store, tmp_path, judge=AgentJudge(agent, None)
    ).run()
    cv = docx_text(result.built[0].package.cv_path)
    assert "data warehouse" not in cv
    assert any("Fact Checker did not run" in p for p in result.problems)
    # The empty sections fall back to the rule-based ones.
    assert "Experience" in cv


def test_too_long_cv_is_not_stored(profile, candidate, registry, store, tmp_path) -> None:
    pid = shortlist(store)
    svc = service(profile, candidate, registry, store, tmp_path, checker=pages(2))
    result = svc.run()
    assert result.built == [] and "does not fit one A4 page" in result.skipped[0][1]
    assert not list((tmp_path / "outputs").rglob("*.docx"))
    assert store.get_posting(pid).workflow_status == "shortlisted"


def test_cuts_least_relevant_lines_to_fit(profile, candidate, registry, store, tmp_path):
    shortlist(store)
    counts = iter([2, 2, 2, 2, 1])

    def converter(docx: Path, out: Path) -> Path:
        return fake_pdf_converter(next(counts))(docx, out)

    result = service(
        profile, candidate, registry, store, tmp_path, checker=PageCountChecker(converter)
    ).run()
    [built] = result.built
    assert built.page_fit == "one_page"
    assert result.counts["lines_cut_for_length"] == 2
    cut = [c for c in built.package.change_log if c.startswith("Removed to fit one page")]
    assert cut[0].startswith("Removed to fit one page (Languages)")


def test_without_libreoffice_the_package_says_so(profile, candidate, registry, store, tmp_path):
    shortlist(store)

    def missing(docx: Path, out: Path) -> Path:
        raise PageCheckError("LibreOffice not found")

    result = service(
        profile, candidate, registry, store, tmp_path, checker=PageCountChecker(missing)
    ).run()
    assert result.built[0].page_fit == "not_checked"
    assert "NOT checked" in result.built[0].package.analysis
    assert any("page count not checked" in p for p in result.problems)


def test_final_check_reads_the_finished_files(profile, candidate, registry, store, tmp_path):
    svc = service(profile, candidate, registry, store, tmp_path)
    from opportunity_crew.tools.docx_builder import CvDocument, DocxBuilder, LetterDocument

    cv = DocxBuilder().build_cv(
        CvDocument("Layla Example", svc.contact_line, "Support", "Salesforce expert", []),
        tmp_path / "cv.docx",
    )
    letter = LetterDocument(
        "Layla Example", svc.contact_line, "Dear Salesforce team,",
        "I am applying for the Salesforce Support role.", ["I know Zendesk."], "Thanks.",
    )  # fmt: skip
    path = DocxBuilder().build_letter(letter, tmp_path / "letter.docx")
    problems = svc.final_check(cv, path, letter, ["Salesforce"])
    # The CV claim is caught; the letter's greeting and opener only name the role.
    assert problems == ["CV: tool 'Salesforce'"]


def test_length_cuts_keep_what_the_ad_asks_for(profile, candidate, registry, store, tmp_path):
    shortlist(store, requirements=["Fluent Arabic and English", "Email and chat support"])
    counts = iter([2, 2, 2, 1])  # three layouts, then one cut

    def converter(docx: Path, out: Path) -> Path:
        return fake_pdf_converter(next(counts))(docx, out)

    result = service(
        profile, candidate, registry, store, tmp_path, checker=PageCountChecker(converter)
    ).run()
    cv = docx_text(result.built[0].package.cv_path)
    assert "Arabic (native), English (fluent)" in cv  # relevant to this ad: kept
    cut = [c for c in result.built[0].package.change_log if "fit one page" in c]
    assert len(cut) == 1 and cut[0].startswith("Removed to fit one page (Highlights)")


def test_rebuild_keeps_lines_by_position(profile, candidate, registry, store, tmp_path) -> None:
    """Two sections with one heading, and one line written twice: only the flagged copy goes."""
    shortlist(store)
    zendesk = CvLine(text="Used Zendesk and Jira for ticket tracking", fact_ids=["tool-1"])
    agent = CvDraft(
        headline=CvLine(text="Technical Support Specialist", fact_ids=["role-1"]),
        summary=CvLine(text="Support specialist.", fact_ids=["role-1"]),
        sections=[
            CvSection(heading="Highlights", lines=[zendesk]),
            CvSection(heading="Highlights", lines=[zendesk]),
        ],
        cover_letter=[CvLine(text="I handled 40 tickets a day.", fact_ids=["role-1"])],
    )
    # Lines sent to the Fact Checker: headline 0, summary 1, Highlights 2 and 3, letter 4.
    report = ClaimCheckReport(unsupported=[ClaimIssue(index=3, reason="repeats line 2")])
    svc = service(profile, candidate, registry, store, tmp_path, judge=AgentJudge(agent, report))
    [built] = svc.run().built
    cv = docx_text(built.package.cv_path)
    assert cv.count("Used Zendesk and Jira") == 1
    assert cv.count("Highlights") == 1
