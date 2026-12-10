"""GapCoach: at most three must-learn alerts, each backed by comparable stored postings.

A gap is a tool the job ad asks for (or a must-have gap from the fit report) that the fact
registry does not contain. It becomes an alert only when other live postings in the store ask
for it too, so one unusual ad does not send the candidate off to learn something rare.
Free: it reads the store, never the web.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.package import KeywordRow
from opportunity_crew.models.posting import VerifiedPosting
from opportunity_crew.tools.claim_lint import default_vocabulary
from opportunity_crew.utils.text import term_pattern

MAX_ALERTS = 3
# Names written in capitals mid-sentence in a requirement: "experience with Acme Insights".
_PROPER = re.compile(r"(?<=[a-z0-9,;:)] )[A-Z][\w.+#-]*(?:\s+[A-Z][\w.+#-]*){0,3}")


def ad_text(p: VerifiedPosting) -> str:
    return "\n".join([p.title, *p.requirements, p.experience_required or ""])


class GapCoach:
    def __init__(self, registry: FactRegistry, vocabulary: Iterable[str] | None = None) -> None:
        self.registry = registry
        self._vocab = list(default_vocabulary() if vocabulary is None else vocabulary)

    def job_tools(self, posting: VerifiedPosting) -> list[str]:
        text = ad_text(posting)
        return [t for t in self._vocab if term_pattern(t).search(text)]

    def claim_terms(self, posting: VerifiedPosting) -> list[str]:
        """Everything the ad names that a document must not claim without a fact.

        The tool vocabulary, plus names the ad writes in capitals mid-sentence (products and
        tools outside the vocabulary). The company and the role title are left out: the cover
        letter may name them.
        """
        allowed = f"{posting.company} {posting.title}".lower()
        names = [
            m.group(0).rstrip(".")
            for req in [*posting.requirements, posting.experience_required or ""]
            for m in _PROPER.finditer(req)
        ]
        names = [n for n in names if n.lower() not in allowed]
        return list(dict.fromkeys([*self.job_tools(posting), *names]))

    def fact_for(self, term: str) -> str | None:
        pattern = term_pattern(term)
        return next((f.id for f in self.registry.facts if pattern.search(f.text)), None)

    def keyword_table(self, posting: VerifiedPosting, cv_text: str) -> list[KeywordRow]:
        return [
            KeywordRow(
                keyword=term,
                in_job_ad=True,
                in_cv=bool(term_pattern(term).search(cv_text)),
                fact_id=self.fact_for(term),
            )
            for term in self.job_tools(posting)
        ]

    def gaps(self, posting: VerifiedPosting, fit_gaps: Iterable[str] = ()) -> list[str]:
        wanted = [*self.job_tools(posting), *(g.strip() for g in fit_gaps if g.strip())]
        out: list[str] = []
        for term in dict.fromkeys(wanted):
            if self.fact_for(term) is None and term.lower() not in {o.lower() for o in out}:
                out.append(term)
        return out

    def alerts(
        self,
        posting: VerifiedPosting,
        comparable: list[VerifiedPosting],
        fit_gaps: Iterable[str] = (),
    ) -> list[str]:
        others = [p for p in comparable if str(p.url) != str(posting.url)]
        scored: list[tuple[int, str, list[str]]] = []
        for term in self.gaps(posting, fit_gaps):
            pattern = term_pattern(term)
            asking = [p.company for p in others if pattern.search(ad_text(p))]
            if asking:
                scored.append((len(asking), term, asking))
        scored.sort(key=lambda s: -s[0])
        return [
            f"Must learn {term}: asked in this ad and in {n} of {len(others)} other stored "
            f"roles ({', '.join(dict.fromkeys(asking[:3]))})."
            for n, term, asking in scored[:MAX_ALERTS]
        ]
