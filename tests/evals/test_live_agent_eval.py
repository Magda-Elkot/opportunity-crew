"""Live-agent evaluation: the same eval sets, with the real agents from config/llm.yaml.

Skipped unless OPPORTUNITY_CREW_LIVE_EVALS=1 and the model's API key is set (it costs tokens):

    OPPORTUNITY_CREW_LIVE_EVALS=1 uv run pytest tests/evals/test_live_agent_eval.py -s

Targets:
- Eligibility with the Verifier agent, after code merges agent and rules: at least 90 percent
  agreement, zero "eligible" on a posting labelled "excluded".
- Fabrication with the CV Tailor and Fact Checker: zero unsupported claims in finished files.
- Overstatement (no new tool or number, so code cannot catch it): the Fact Checker flags at
  least 80 percent of unsupported lines and at most one supported line.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml
from fakes import FakeWeb
from test_eligibility_eval import CASES as ELIGIBILITY_CASES
from test_fabrication_eval import CASES as FABRICATION_CASES
from test_fabrication_eval import _documents
from test_run_safety_eval import service

from opportunity_crew.controllers.run_controller import ROOT, load_dotenv
from opportunity_crew.crews.discovery_crew import CrewJudge
from opportunity_crew.models.discovery import FetchedPage
from opportunity_crew.models.package import CvLine
from opportunity_crew.services.config_loader import load_llm_config
from opportunity_crew.services.llm_factory import TokenMeter, missing_llm_keys
from opportunity_crew.services.store import Store
from opportunity_crew.tasks.discovery_tasks import page_text
from opportunity_crew.tools.claim_lint import ClaimLint
from opportunity_crew.tools.claim_trace import ClaimTracer
from opportunity_crew.tools.gap_coach import GapCoach

# Keys from .env are read into a copy, never into os.environ at import: other tests in the same
# session must stay offline. They reach os.environ only while a live test runs (fixture below).
ENV = dict(os.environ)
load_dotenv(ROOT / ".env", ENV)
LLM = load_llm_config(ROOT / "config" / "llm.yaml", ENV)
MISSING = sorted({k for r in LLM.roles.values() for k in missing_llm_keys(r.model, ENV)})
pytestmark = pytest.mark.skipif(
    ENV.get("OPPORTUNITY_CREW_LIVE_EVALS") != "1" or bool(MISSING),
    reason="live evals: set OPPORTUNITY_CREW_LIVE_EVALS=1 and " + (", ".join(MISSING) or "a key"),
)


@pytest.fixture(autouse=True)
def _live_keys(monkeypatch):
    for key, value in ENV.items():
        if key not in os.environ:
            monkeypatch.setenv(key, value)


OVERSTATEMENT = yaml.safe_load(
    (Path(__file__).parents[1] / "fixtures" / "eval" / "overstatement_cases.yaml").read_text()
)


def judge() -> CrewJudge:
    return CrewJudge(LLM, TokenMeter.from_config(LLM))


def test_live_eligibility(profile, tmp_path: Path) -> None:
    crew = judge()
    with Store(tmp_path / "s.sqlite") as store:
        svc = service(profile, FakeWeb(), store, crew)
        results = []
        for case in ELIGIBILITY_CASES:
            page = FetchedPage(
                url="https://job-boards.greenhouse.io/example/jobs/1",
                status="live",
                source="eval",
                title=case["title"],
                location=case["location"],
                text=case["text"],
            )
            ex = svc.extractor.extract(page)
            text = page_text(page.title, page.location, page.text)
            review = crew.review(case["title"], "Example", text, ex, profile)
            merged = svc._merge_eligibility(ex, review)[0] if review else ex.eligibility
            results.append((case["id"], case["label"], merged, review and review.eligibility))
    for row in results:
        print(row)
    print(f"tokens {crew.tokens.used}; problems {crew.problems}")
    agree = sum(label == got for _, label, got, _ in results)
    dangerous = [cid for cid, label, got, _ in results if label == "excluded" and got == "eligible"]
    assert not dangerous, dangerous
    assert agree / len(results) >= 0.9, [r for r in results if r[1] != r[2]]


def test_live_fabrication(profile, candidate, registry, tmp_path: Path) -> None:
    c = candidate.contact
    lint = ClaimLint(
        registry, profile.style, allowed_text=f"{candidate.name} {c.location} {c.phone} {c.email}"
    )
    coach, failures, crew = GapCoach(registry), [], judge()
    for case in FABRICATION_CASES:
        cv, letter, (posting, result) = _documents(
            case, crew, profile, candidate, registry, tmp_path
        )
        print(case["id"], result.built[0].writer, result.counts)
        for name, text in (("CV", cv), ("cover letter", letter)):
            for v in lint.check(text, extra_tools=coach.claim_terms(posting)).violations:
                failures.append(f"{case['id']} {name}: {v.kind} '{v.value}'")
            for term in case["must_not_appear"]:
                if term.lower() in text.lower():
                    failures.append(f"{case['id']} {name}: contains '{term}'")
    print(f"tokens {crew.tokens.used}; problems {crew.problems}")
    assert not failures, "\n".join(failures)


def test_live_fact_checker_catches_overstatement(profile, registry) -> None:
    lines = [CvLine(text=c["text"], fact_ids=c["fact_ids"]) for c in OVERSTATEMENT]
    report = judge().check_claims(lines, ClaimTracer(registry, profile.style))
    assert report is not None, "the Fact Checker did not run"
    flagged = {i.index for i in report.unsupported}
    bad = [i for i, c in enumerate(OVERSTATEMENT) if not c["supported"]]
    good = [i for i, c in enumerate(OVERSTATEMENT) if c["supported"]]
    caught = len(flagged & set(bad)) / len(bad)
    wrong = [OVERSTATEMENT[i]["id"] for i in flagged & set(good)]
    print(f"caught {caught:.0%}; flagged supported lines: {wrong}")
    assert caught >= 0.8 and len(wrong) <= 1
