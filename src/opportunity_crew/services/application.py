"""Application service: tailored CV and cover letter for shortlisted postings.

Plain Python with no Flow imports. Steps for each posting:
draft (CV Tailor agent, or rules) -> trace every line to its cited facts -> Fact Checker
(agent lines only) -> fit one A4 page -> final ClaimLint on the finished files -> store.

A line that fails a check is removed, never rewritten, and the removal is logged. A package is
stored only when the finished documents pass ClaimLint against the job ad's tools.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from opportunity_crew.crews.application_crew import ApplicationJudge
from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.common import Provenance
from opportunity_crew.models.config import CandidateConfig, SearchProfile
from opportunity_crew.models.package import (
    CvDraft,
    CvSection,
    TailoredPackage,
    Writer,
)
from opportunity_crew.models.posting import FitReport, VerifiedPosting
from opportunity_crew.models.run import RunReport
from opportunity_crew.services.discovery import run_found_by
from opportunity_crew.services.store import Store, StoredPosting
from opportunity_crew.tasks.application_tasks import all_lines, relevance, rules_draft
from opportunity_crew.tools.claim_lint import ClaimLint, profile_vocabulary
from opportunity_crew.tools.claim_trace import MIN_WORD_SUPPORT, ClaimTracer
from opportunity_crew.tools.docx_builder import (
    CvDocument,
    DocxBuilder,
    Layout,
    LetterDocument,
    docx_text,
)
from opportunity_crew.tools.gap_coach import GapCoach
from opportunity_crew.tools.page_count import PageCheckError, PageCountChecker

MAX_FIT_ATTEMPTS = 14
# Sections whose lines may be cut to fit one page. Relevance to the ad decides which line goes;
# this order only breaks ties.
DROPPABLE = ("Languages", "Skills", "Highlights", "Certifications")
PageFit = Literal["one_page", "not_checked", "too_long"]


@dataclass
class ApplicationTools:
    store: Store
    judge: ApplicationJudge
    out_dir: Path
    builder: DocxBuilder = field(default_factory=DocxBuilder)
    pages: PageCountChecker = field(default_factory=PageCountChecker)


@dataclass
class BuiltPackage:
    posting_id: int
    package_id: int
    package: TailoredPackage
    title: str
    company: str
    writer: Writer
    page_fit: PageFit


@dataclass
class ApplicationResult:
    built: list[BuiltPackage] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def safe_name(text: str, limit: int = 40) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:limit] or "untitled"


class ApplicationService:
    def __init__(
        self,
        profile: SearchProfile,
        candidate: CandidateConfig,
        registry: FactRegistry,
        tools: ApplicationTools,
        run_id: str,
        now: datetime | None = None,
    ) -> None:
        self.profile = profile
        self.candidate = candidate
        self.registry = registry
        self.tools = tools
        self.run_id = run_id
        self.provenance = Provenance(
            found_by=run_found_by(run_id), found_at=now or datetime.now(UTC)
        )
        self.vocabulary = profile_vocabulary(profile)
        self.tracer = ClaimTracer(registry, profile.style, self.vocabulary)
        self.coach = GapCoach(registry, self.vocabulary)
        self.result = ApplicationResult()
        c = candidate.contact
        self.contact_line = f"{c.location} | {c.phone} | {c.email}"

    def _count(self, name: str, n: int = 1) -> None:
        self.result.counts[name] = self.result.counts.get(name, 0) + n

    def _problem(self, text: str) -> None:
        if text not in self.result.problems:
            self.result.problems.append(text)

    def _skip(self, posting_id: int, reason: str) -> None:
        self.result.skipped.append((posting_id, reason))
        self._problem(f"posting {posting_id}: {reason}")

    # Selection ------------------------------------------------------------------------------

    def ready(self, posting_ids: list[int] | None = None) -> list[StoredPosting]:
        """Shortlisted, live postings this system found; optionally only the ids given."""
        ready = self.tools.store.postings_ready_for_documents()
        if posting_ids is None:
            return ready
        by_id = {p.id: p for p in ready}
        for pid in posting_ids:
            if pid not in by_id:
                self._skip(pid, "not shortlisted, not live, or not found by this system")
        return [by_id[pid] for pid in posting_ids if pid in by_id]

    def run(self, posting_ids: list[int] | None = None) -> ApplicationResult:
        if not self.registry.confirmed:
            self._problem(
                "documents skipped: the fact registry is not confirmed; check every fact, "
                "then set confirmed: true"
            )
            return self.result
        targets = self.ready(posting_ids)
        self._count("shortlisted", len(targets))
        for stored in targets:
            try:
                self.build(stored)
            except PageCheckError as exc:
                self._skip(stored.id, f"page check failed: {exc}")
        return self.result

    # One posting ----------------------------------------------------------------------------

    def build(self, stored: StoredPosting) -> BuiltPackage | None:
        posting = stored.posting
        fit = self.tools.store.get_fit_report(stored.id)
        job_tools = self.coach.claim_terms(posting)
        gaps = self.coach.gaps(posting, fit.must_have_gaps if fit else [])
        change_log: list[str] = []

        draft = self.tools.judge.tailor_cv(posting, self.registry, self.tracer, job_tools, gaps)
        writer: Writer = "agent" if draft is not None else "rules"
        fallback = rules_draft(posting, self.registry, job_tools)
        draft = self.clean(draft or fallback, writer, fallback, job_tools, change_log)
        self._count(f"drafts_{writer}")

        folder = self.tools.out_dir / f"{stored.id}-{safe_name(posting.company)}-{self.run_id}"
        cv_path = (
            folder / f"CV - {safe_name(self.candidate.name)} - {safe_name(posting.company)}.docx"
        )
        letter_path = folder / (
            f"Cover letter - {safe_name(self.candidate.name)} - {safe_name(posting.company)}.docx"
        )
        cv_doc = self.cv_document(draft)
        try:
            page_fit = self.fit_one_page(cv_doc, cv_path, posting, job_tools, change_log)
        except PageCheckError:
            self._remove(folder)
            raise
        if page_fit == "too_long":
            self._remove(folder)
            self._skip(stored.id, "the CV does not fit one A4 page even at the smallest layout")
            return None
        letter = self.letter_document(draft, posting)
        self.tools.builder.build_letter(letter, letter_path)

        problems = self.final_check(cv_path, letter_path, letter, job_tools)
        if problems:
            self._remove(folder)
            self._skip(stored.id, "final ClaimLint failed: " + "; ".join(problems[:3]))
            return None

        cv_text = docx_text(cv_path)
        table = self.coach.keyword_table(posting, cv_text)
        comparable = [p.posting for p in self.tools.store.list_postings()]
        alerts = self.coach.alerts(posting, comparable, fit.must_have_gaps if fit else [])
        package = TailoredPackage(
            posting_id=stored.id,
            cv_path=cv_path,
            cover_letter_path=letter_path,
            analysis=self.analysis(posting, fit, table, gaps, writer, page_fit),
            keyword_table=table,
            change_log=[*draft.change_log, *change_log][:30],
            gap_alerts=alerts,
            found_by=self.provenance.found_by,
            found_at=self.provenance.found_at,
        )
        package_id = self.tools.store.add_package(package)
        built = BuiltPackage(
            stored.id, package_id, package, posting.title, posting.company, writer, page_fit
        )
        self.result.built.append(built)
        self._count("packages")
        if page_fit == "not_checked":
            self._count("pages_not_checked")
        return built

    # Claim checks ---------------------------------------------------------------------------

    def clean(
        self,
        draft: CvDraft,
        writer: Writer,
        fallback: CvDraft,
        job_tools: list[str],
        change_log: list[str],
    ) -> CvDraft:
        """Remove every line its cited facts do not support. Never rewrite one."""
        drop: set[int] = set()
        lines = all_lines(draft)
        for i, (where, line) in enumerate(lines):
            result = self.tracer.trace(line, job_tools)
            if not result.ok:
                drop.add(i)
                change_log.append(f"Removed ({where}): '{line.text}', {result.problems[0]}")
        if writer == "agent":
            kept = [(i, line) for i, (_, line) in enumerate(lines) if i not in drop]
            report = self.tools.judge.check_claims([line for _, line in kept], self.tracer)
            if report is None:
                self._problem(
                    "Fact Checker did not run: agent lines were kept only when most of their "
                    "words come from the cited facts"
                )
                for i, line in kept:
                    if self.tracer.word_support(line) < MIN_WORD_SUPPORT:
                        drop.add(i)
                        change_log.append(f"Removed (not checked): '{line.text}'")
            else:
                for issue in report.unsupported:
                    i, line = kept[issue.index]
                    drop.add(i)
                    change_log.append(f"Removed (Fact Checker): '{line.text}', {issue.reason}")
        self._count("lines_removed", len(drop))
        return self._rebuild(draft, drop, fallback, change_log)

    def _rebuild(
        self, draft: CvDraft, drop: set[int], fallback: CvDraft, change_log: list[str]
    ) -> CvDraft:
        """Keep the lines not in `drop`, by position, so repeated text or headings stay right."""
        headline, summary = draft.headline, draft.summary
        pos = 2
        if 0 in drop:
            headline = fallback.headline
            change_log.append("Headline replaced with the rule-based one.")
        if 1 in drop:
            summary = fallback.summary
            change_log.append("Summary replaced with the rule-based one.")
        merged: dict[str, list] = {}
        for section in draft.sections:
            for line in section.lines:
                if pos not in drop:
                    merged.setdefault(section.heading, []).append(line)
                pos += 1
        sections = [
            CvSection(heading=heading, lines=lines[:10]) for heading, lines in merged.items()
        ]
        if not sections:
            sections = fallback.sections
            change_log.append("Sections replaced with the rule-based ones.")
        letter = [ln for i, ln in enumerate(draft.cover_letter, start=pos) if i not in drop]
        if not letter:
            letter = fallback.cover_letter
            change_log.append("Cover letter body replaced with the rule-based one.")
        return draft.model_copy(
            update={
                "headline": headline,
                "summary": summary,
                "sections": sections,
                "cover_letter": letter,
            }
        )

    # Documents ------------------------------------------------------------------------------

    def cv_document(self, draft: CvDraft) -> CvDocument:
        return CvDocument(
            name=self.candidate.name,
            contact_line=self.contact_line,
            headline=draft.headline.text,
            summary=draft.summary.text,
            sections=[(s.heading, [ln.text for ln in s.lines]) for s in draft.sections],
        )

    def fit_one_page(
        self,
        doc: CvDocument,
        path: Path,
        posting: VerifiedPosting,
        job_tools: list[str],
        change_log: list[str],
    ) -> PageFit:
        """Build, check, then tighten the layout and drop the least relevant lines."""
        layout = Layout()
        for _ in range(MAX_FIT_ATTEMPTS):
            self.tools.builder.build_cv(doc, path, layout)
            try:
                check = self.tools.pages.check(path)
            except PageCheckError as exc:
                self._problem(f"page count not checked ({exc}); check the CV length yourself")
                return "not_checked"
            if check.ok:
                return "one_page"
            if not check.a4:
                raise PageCheckError("the document is not A4")
            smaller = layout.smaller()
            if smaller is not None:
                layout = smaller
                continue
            if not self._drop_least_relevant(doc, posting, job_tools, change_log):
                return "too_long"
        return "too_long"

    def _drop_least_relevant(
        self, doc: CvDocument, posting: VerifiedPosting, job_tools: list[str], log: list[str]
    ) -> bool:
        """Cut the line least relevant to the ad from a cuttable section.

        Relevance decides first, so "Arabic (native)" stays for an Arabic support role; on a
        tie, sections earlier in DROPPABLE go first. Experience and Education are never cut.
        """
        candidates = [
            (relevance(text, posting, job_tools), DROPPABLE.index(name), s, text)
            for s, (name, lines) in enumerate(doc.sections)
            if name in DROPPABLE
            for text in lines
        ]
        if not candidates:
            return False
        _, _, s, worst = min(candidates, key=lambda c: (c[0], c[1]))
        name, lines = doc.sections[s]
        doc.sections[s] = (name, [t for t in lines if t != worst])
        log.append(f"Removed to fit one page ({name}): '{worst}'")
        self._count("lines_cut_for_length")
        return True

    def letter_document(self, draft: CvDraft, posting: VerifiedPosting) -> LetterDocument:
        return LetterDocument(
            name=self.candidate.name,
            contact_line=self.contact_line,
            salutation=f"Dear {posting.company} hiring team,",
            opener=f"I am writing to apply for the {posting.title} role at {posting.company}.",
            paragraphs=[ln.text for ln in draft.cover_letter],
            closing=(
                "Thank you for considering my application. I would welcome the chance to "
                f"discuss the role.\nBest regards,\n{self.candidate.name}"
            ),
        )

    def final_check(
        self, cv_path: Path, letter_path: Path, letter: LetterDocument, job_tools: list[str]
    ) -> list[str]:
        """ClaimLint on the finished files, as a person would read them.

        The letter's greeting and opening sentence name the role and company, so they are
        left out of the tool check; everything the candidate claims is checked.
        """
        lint = ClaimLint(
            self.registry,
            self.profile.style,
            allowed_text=f"{self.candidate.name} {self.contact_line}",
            vocabulary=self.vocabulary,
        )
        fixed = {letter.salutation, letter.opener}
        letter_claims = "\n".join(
            line for line in docx_text(letter_path).splitlines() if line not in fixed
        )
        problems = []
        for name, text in (("CV", docx_text(cv_path)), ("cover letter", letter_claims)):
            for v in lint.check(text, extra_tools=job_tools).violations:
                problems.append(f"{name}: {v.kind} '{v.value}'")
        return problems

    @staticmethod
    def _remove(folder: Path) -> None:
        for path in folder.glob("*.docx"):
            path.unlink(missing_ok=True)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()

    def analysis(
        self,
        posting: VerifiedPosting,
        fit: FitReport | None,
        table: list,
        gaps: list[str],
        writer: Writer,
        page_fit: PageFit,
    ) -> str:
        matched = [r.keyword for r in table if r.in_cv]
        parts = [
            f"{posting.title} at {posting.company}.",
            f"Fit score {fit.score:g}." if fit else "No fit report.",
            f"Job ad tools in the CV: {', '.join(matched) or 'none'}.",
            f"Gaps (not claimed): {', '.join(gaps) or 'none'}.",
            f"Written by {'the CV Tailor agent' if writer == 'agent' else 'rules'}.",
            {
                "one_page": "Checked: one A4 page.",
                "not_checked": "Page count NOT checked: LibreOffice was not available.",
                "too_long": "Too long.",
            }[page_fit],
        ]
        if fit and fit.concerns:
            parts.append("Concerns: " + "; ".join(fit.concerns) + ".")
        return " ".join(parts)

    # Report ---------------------------------------------------------------------------------

    def report(self, started_at: datetime) -> RunReport:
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
            top_roles=[
                f"Documents: {b.title} at {b.company} ({b.writer}) {b.package.cv_path.parent}"
                for b in self.result.built
            ],
            problems=list(dict.fromkeys([*self.result.problems, *self.tools.judge.problems]))[:50],
        )
