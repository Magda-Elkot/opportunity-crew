"""ClaimTracer: check each document line against only the facts it cites.

ClaimLint checks a whole document against the whole registry. Tracing is stricter: a line that
cites the education fact cannot borrow a number from the results fact. A line passes when its
fact ids exist and ClaimLint finds nothing beyond its cited facts.

`word_support` is the fallback for agent-written lines when the Fact Checker cannot run:
most content words of the line must appear in its cited facts.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from opportunity_crew.models.candidate import Fact, FactRegistry
from opportunity_crew.models.config import Style
from opportunity_crew.models.package import CvLine
from opportunity_crew.tools.claim_lint import ClaimLint, default_vocabulary

MIN_WORD_SUPPORT = 0.6
_STOP = {
    "with", "from", "that", "this", "have", "were", "their", "they", "into", "over", "using",
    "used", "also", "while", "where", "which", "about", "across", "your", "role", "work",
    "worked", "working", "team", "teams", "experience", "including", "strong", "skills",
}  # fmt: skip


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9+#]+", text.lower()) if len(w) >= 4} - _STOP


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


@dataclass(frozen=True)
class TraceResult:
    line: CvLine
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


class ClaimTracer:
    def __init__(
        self, registry: FactRegistry, style: Style, vocabulary: Iterable[str] | None = None
    ) -> None:
        self.registry = registry
        self.style = style
        self._facts = {f.id: f for f in registry.facts}
        self._vocabulary = list(default_vocabulary() if vocabulary is None else vocabulary)

    def cited(self, line: CvLine) -> list[Fact]:
        return [self._facts[i] for i in line.fact_ids if i in self._facts]

    def trace(self, line: CvLine, extra_tools: Iterable[str] = ()) -> TraceResult:
        unknown = [i for i in line.fact_ids if i not in self._facts]
        if unknown:
            return TraceResult(line, (f"unknown fact ids {unknown}",))
        lint = ClaimLint(
            FactRegistry(confirmed=True, facts=self.cited(line)),
            self.style,
            vocabulary=self._vocabulary,
        )
        report = lint.check(line.text, extra_tools=extra_tools)
        problems = tuple(
            f"{v.kind} '{v.value}' is not in the cited facts" for v in report.violations
        )
        return TraceResult(line, problems)

    def word_support(self, line: CvLine) -> float:
        """Share of the line's content words found in its cited facts (0 to 1)."""
        words = {_stem(w) for w in _content_words(line.text)}
        if not words:
            return 1.0
        source = {_stem(w) for f in self.cited(line) for w in _content_words(f"{f.text} {f.dates}")}
        return len(words & source) / len(words)
