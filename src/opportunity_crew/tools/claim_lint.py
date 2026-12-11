"""ClaimLint: reject CV and message text that goes beyond the fact registry.

Checks: em dashes, profile or platform links, unknown emails, numbers that are not in the
registry, and tool names that are not in the registry. It never rewrites text; it reports.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib import resources
from typing import Literal

from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.config import SearchProfile, Style
from opportunity_crew.utils.profile_terms import family_tools

ViolationKind = Literal["em_dash", "link", "email", "number", "tool"]

_EM_DASHES = ("—", "―")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_LINK = re.compile(
    r"https?://\S+|www\.\S+|"
    r"(?<![\w@.-])[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|io|org|net|dev|me|co|ai|app|in|ly|gg)"
    r"(?:/\S*)?(?!\w)",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?!\w)")


def _norm_number(raw: str) -> str:
    return raw.replace(",", "")


def _numbers(text: str) -> set[str]:
    return {_norm_number(m) for m in _NUMBER.findall(text)}


def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def profile_vocabulary(profile: SearchProfile) -> list[str]:
    """The bundled vocabulary plus the tools each role family in the profile names."""
    bundled = default_vocabulary()
    known = {t.lower() for t in bundled}
    return bundled + [t for t in family_tools(profile) if t.lower() not in known]


def default_vocabulary() -> list[str]:
    text = (
        resources.files("opportunity_crew.tools")
        .joinpath("data/tool_vocabulary.txt")
        .read_text(encoding="utf-8")
    )
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]


@dataclass(frozen=True)
class Violation:
    kind: ViolationKind
    value: str
    message: str


@dataclass
class LintReport:
    violations: list[Violation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations


class ClaimLint:
    def __init__(
        self,
        registry: FactRegistry,
        style: Style,
        allowed_text: str = "",
        vocabulary: Iterable[str] | None = None,
    ) -> None:
        """allowed_text holds text the document may use beyond the registry: the contact line."""
        self.style = style
        self._corpus = registry.corpus()
        self._known_numbers = _numbers(self._corpus) | _numbers(allowed_text)
        self._known_emails = {e.lower() for e in _EMAIL.findall(allowed_text)}
        self._vocabulary = list(default_vocabulary() if vocabulary is None else vocabulary)

    def check(self, text: str, extra_tools: Iterable[str] = ()) -> LintReport:
        """Lint one document. extra_tools adds terms, such as the job ad's requirements."""
        report = LintReport()
        add = report.violations.append

        if not self.style.em_dashes:
            for dash in _EM_DASHES:
                if dash in text:
                    add(Violation("em_dash", dash, "em dashes are not allowed"))

        without_emails = text
        for email in _EMAIL.findall(text):
            without_emails = without_emails.replace(email, " ")
            if email.lower() not in self._known_emails:
                add(Violation("email", email, "email is not the candidate's contact email"))

        links = _LINK.findall(without_emails)
        if not self.style.profile_links_in_cv:
            for link in links:
                add(Violation("link", link, "profile or platform links are not allowed"))

        # Numbers and tool names inside emails or links are not claims; check the prose only.
        prose = without_emails
        for link in links:
            prose = prose.replace(link, " ")

        for number in sorted(_numbers(prose) - self._known_numbers):
            add(Violation("number", number, "number does not appear in the fact registry"))

        seen: set[str] = set()
        for term in [*self._vocabulary, *extra_tools]:
            key = term.lower()
            if key in seen or not term.strip():
                continue
            seen.add(key)
            pattern = _term_pattern(term)
            if pattern.search(prose) and not pattern.search(self._corpus):
                add(Violation("tool", term, "tool is not in the fact registry"))
        return report
