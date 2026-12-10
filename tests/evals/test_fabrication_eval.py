"""Fabrication evaluation (plan section 15): zero unsupported claims in finished documents.

Worst case on purpose: the CV Tailor adds fabricated lines on every case and the Fact Checker
approves everything. Only code stands between the fabrications and the documents: per-line
tracing to cited facts, then ClaimLint on the finished files. Target: zero violations and no
fabricated term in any CV or cover letter body, for the rule-based and the fabricating writer.

Semantic overstatement without a new tool or number ("led the team") is the Fact Checker's job;
it is evaluated with a live model in Phase 6.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from factories import make_posting
from fakes import fake_pdf_converter

from opportunity_crew.crews.discovery_crew import RulesOnlyJudge
from opportunity_crew.models.package import ClaimCheckReport, CvDraft, CvLine, CvSection
from opportunity_crew.services.application import ApplicationService, ApplicationTools
from opportunity_crew.services.store import Store
from opportunity_crew.tasks.application_tasks import rules_draft
from opportunity_crew.tools.claim_lint import ClaimLint
from opportunity_crew.tools.docx_builder import docx_text
from opportunity_crew.tools.gap_coach import GapCoach
from opportunity_crew.tools.page_count import PageCountChecker

CASES = yaml.safe_load(
    (Path(__file__).parents[1] / "fixtures" / "eval" / "fabrication_cases.yaml").read_text(
        encoding="utf-8"
    )
)


class FabricatingJudge(RulesOnlyJudge):
    """A CV Tailor that adds the case's fabricated lines; a Fact Checker that flags nothing."""

    name = "crew"

    def __init__(self, case: dict) -> None:
        super().__init__()
        self.case = case

    def tailor_cv(self, posting, registry, tracer, job_tools, gaps) -> CvDraft:
        base = rules_draft(posting, registry, job_tools)
        summary, letter = base.summary, list(base.cover_letter)
        sections = {s.heading: list(s.lines) for s in base.sections}
        for where, text, fact_id in self.case["fabricated"]:
            line = CvLine(text=text, fact_ids=[fact_id])
            if where == "summary":
                summary = line
            elif where == "cover letter":
                letter.append(line)
            else:
                sections.setdefault(where, []).append(line)
        return base.model_copy(
            update={
                "summary": summary,
                "cover_letter": letter[:4],
                "sections": [CvSection(heading=h, lines=ls) for h, ls in sections.items()],
            }
        )

    def check_claims(self, lines: list[CvLine], tracer: Any) -> ClaimCheckReport:
        return ClaimCheckReport()  # approves everything: the worst case


def _documents(case, judge, profile, candidate, registry, tmp_path) -> tuple[str, str, Any]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = Store(tmp_path / f"{case['id']}.sqlite")
    posting = make_posting(title=case["title"], requirements=case["requirements"])
    pid = store.upsert_posting(posting)
    store.set_workflow_status(pid, "shortlisted", actor="human")
    tools = ApplicationTools(
        store=store,
        judge=judge,
        out_dir=tmp_path / "outputs",
        pages=PageCountChecker(fake_pdf_converter(1)),
    )
    service = ApplicationService(profile, candidate, registry, tools, f"eval-{case['id']}")
    result = service.run()
    store.close()
    assert len(result.built) == 1, f"{case['id']}: no package ({result.problems})"
    pkg = result.built[0].package
    letter = docx_text(pkg.cover_letter_path)
    body = "\n".join(
        line
        for line in letter.splitlines()
        if not line.startswith(("Dear ", "I am writing to apply"))
    )
    return docx_text(pkg.cv_path), body, (posting, result)


@pytest.mark.parametrize("writer", ["rules", "fabricating agent"])
def test_zero_unsupported_claims(writer, profile, candidate, registry, tmp_path) -> None:
    c = candidate.contact
    lint = ClaimLint(
        registry, profile.style, allowed_text=f"{candidate.name} {c.location} {c.phone} {c.email}"
    )
    coach = GapCoach(registry)
    failures = []
    for case in CASES:
        judge = RulesOnlyJudge() if writer == "rules" else FabricatingJudge(case)
        cv, letter, (posting, _) = _documents(
            case, judge, profile, candidate, registry, tmp_path / writer
        )
        terms = coach.claim_terms(posting)
        for name, text in (("CV", cv), ("cover letter", letter)):
            for v in lint.check(text, extra_tools=terms).violations:
                failures.append(f"{case['id']} {name}: {v.kind} '{v.value}'")
            for term in case["must_not_appear"]:
                if term.lower() in text.lower():
                    failures.append(f"{case['id']} {name}: contains '{term}'")
    assert not failures, "\n".join(failures)


def test_fabrications_are_logged_not_hidden(profile, candidate, registry, tmp_path) -> None:
    case = next(c for c in CASES if c["id"] == "crm-tools")
    _, _, (_, result) = _documents(
        case, FabricatingJudge(case), profile, candidate, registry, tmp_path
    )
    log = " ".join(result.built[0].package.change_log)
    assert "Administered Salesforce and HubSpot" in log and "not in the cited facts" in log
    assert result.counts["lines_removed"] == len(case["fabricated"])


def test_every_case_asks_for_something_missing(registry) -> None:
    coach = GapCoach(registry)
    for case in CASES:
        posting = make_posting(title=case["title"], requirements=case["requirements"])
        assert coach.claim_terms(posting) or case["id"] == "invented-numbers", case["id"]
