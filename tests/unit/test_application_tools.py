"""ClaimTracer, DocxBuilder and GapCoach. Fictional candidate and postings, no LLM."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from factories import make_posting

from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.config import Style
from opportunity_crew.models.package import CvLine
from opportunity_crew.tools.claim_trace import ClaimTracer
from opportunity_crew.tools.docx_builder import (
    MIN_FONT_PT,
    CvDocument,
    DocxBuilder,
    Layout,
    LetterDocument,
    docx_text,
)
from opportunity_crew.tools.gap_coach import GapCoach


@pytest.fixture
def tracer(registry: FactRegistry) -> ClaimTracer:
    return ClaimTracer(registry, Style())


# ClaimTracer --------------------------------------------------------------------------------


def test_trace_accepts_reworded_facts(tracer: ClaimTracer) -> None:
    line = CvLine(text="Cut first response time by 30% within 6 months.", fact_ids=["result-1"])
    assert tracer.trace(line).ok


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        # The number exists in the registry, but not in the fact this line cites.
        (CvLine(text="BSc Computer Science with 30% faster replies", fact_ids=["edu-1"]), "30"),
        (CvLine(text="Used Zendesk and Salesforce daily", fact_ids=["tool-1"]), "Salesforce"),
        (CvLine(text="Handled 55 tickets a day", fact_ids=["role-1"]), "55"),
        (CvLine(text="Wrote SQL queries", fact_ids=["no-such-fact"]), "unknown fact ids"),
        (CvLine(text="Support — by email", fact_ids=["role-1"]), "em_dash"),
        (CvLine(text="See linkedin.com/in/layla", fact_ids=["role-1"]), "link"),
    ],
)
def test_trace_rejects_claims_beyond_cited_facts(
    tracer: ClaimTracer, line: CvLine, problem: str
) -> None:
    result = tracer.trace(line)
    assert not result.ok and problem in result.problems[0]


def test_trace_catches_job_ad_tools_outside_the_vocabulary(tracer: ClaimTracer) -> None:
    line = CvLine(text="Built reports in Acme Insights", fact_ids=["skill-1"])
    assert tracer.trace(line).ok
    assert not tracer.trace(line, extra_tools=["Acme Insights"]).ok


def test_word_support(tracer: ClaimTracer) -> None:
    close = CvLine(text="Wrote SQL queries to troubleshoot account data", fact_ids=["skill-1"])
    inflated = CvLine(
        text="Designed the company data warehouse strategy and mentored analysts",
        fact_ids=["skill-1"],
    )
    assert tracer.word_support(close) == 1.0
    assert tracer.word_support(inflated) < 0.6


# DocxBuilder --------------------------------------------------------------------------------


def test_cv_is_a4_one_column_in_reading_order(tmp_path: Path) -> None:
    cv = CvDocument(
        name="Layla Example",
        contact_line="Cairo, Egypt | +20 100 000 0000 | layla.example@example.com",
        headline="Technical Support Specialist",
        summary="Handled tickets by email and chat.",
        sections=[("Experience", ["Role one"]), ("Skills", []), ("Languages", ["Arabic"])],
    )
    path = DocxBuilder().build_cv(cv, tmp_path / "out" / "cv.docx")
    doc = Document(str(path))
    section = doc.sections[0]
    assert round(section.page_width.mm) == 210 and round(section.page_height.mm) == 297
    assert not doc.tables and not doc.inline_shapes
    assert docx_text(path).splitlines() == [
        "Layla Example",
        "Cairo, Egypt | +20 100 000 0000 | layla.example@example.com",
        "Technical Support Specialist",
        "Handled tickets by email and chat.",
        "Experience",
        "Role one",
        "Languages",  # the empty Skills section is left out
        "Arabic",
    ]


def test_letter_keeps_paragraph_order(tmp_path: Path) -> None:
    letter = LetterDocument(
        "Layla Example", "Cairo", "Dear team,", "I am applying.", ["Para one."], "Thanks.\nLayla"
    )
    path = DocxBuilder().build_letter(letter, tmp_path / "letter.docx")
    assert docx_text(path).splitlines() == [
        "Layla Example",
        "Cairo",
        "Dear team,",
        "I am applying.",
        "Para one.",
        "Thanks.",
        "Layla",
    ]


def test_layout_shrinks_to_a_readable_minimum() -> None:
    layouts, layout = [], Layout()
    while layout is not None:
        layouts.append(layout)
        layout = layout.smaller()
    assert layouts[-1].body_pt >= MIN_FONT_PT and len(layouts) == 3


# GapCoach -----------------------------------------------------------------------------------


def test_keyword_table_and_gaps(registry: FactRegistry) -> None:
    coach = GapCoach(registry)
    posting = make_posting(requirements=["Zendesk and Salesforce", "Strong SQL"])
    table = {r.keyword: r for r in coach.keyword_table(posting, "Used Zendesk daily")}
    assert set(table) == {"Salesforce", "SQL", "Zendesk"}
    assert table["Zendesk"].in_cv and table["Zendesk"].fact_id == "tool-1"
    assert not table["SQL"].in_cv and table["SQL"].fact_id == "skill-1"
    assert table["Salesforce"].fact_id is None
    assert coach.gaps(posting, ["Kubernetes", "SQL"]) == ["Salesforce", "Kubernetes"]


def test_alerts_need_comparable_postings(registry: FactRegistry) -> None:
    coach = GapCoach(registry)
    ad = make_posting(requirements=["Salesforce", "Python", "Okta", "Twilio", "Looker"])
    others = [
        make_posting(url=f"https://example.com/j/{i}", company=f"Co{i}", requirements=reqs)
        for i, reqs in enumerate(
            [["Salesforce", "Python"], ["Salesforce"], ["Okta"], ["Twilio"], ["Zendesk"]]
        )
    ]
    alerts = coach.alerts(ad, [ad, *others])
    assert len(alerts) == 3
    assert alerts[0].startswith("Must learn Salesforce: asked in this ad and in 2 of 5")
    assert not any("Looker" in a for a in alerts)  # only this ad asks for it
    assert coach.alerts(ad, [ad]) == []
