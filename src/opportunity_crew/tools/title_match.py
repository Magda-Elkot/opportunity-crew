"""TitleMatcher: a cheap, deterministic first pass over lead titles, before any agent.

A title is a candidate for a role family when it contains one of the family's core words
(a word in at least half of its priority titles, such as "support"), or shares at least two
words and half of the words of one priority title. Excluded titles never match.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from opportunity_crew.models.config import RoleFamily, SearchProfile
from opportunity_crew.utils.text import term_pattern

_STOP = {"a", "an", "and", "or", "to", "the", "of", "in", "for", "with", "at", "on", "i", "ii"}


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9+#]+", text.lower()) if w not in _STOP]


@dataclass(frozen=True)
class TitleMatch:
    family: str
    score: float


class _Family:
    def __init__(self, family: RoleFamily) -> None:
        self.name = family.name
        self.titles = [set(words(t)) for t in family.priority_titles]
        df = Counter(w for t in self.titles for w in t)
        need = max(1, math.ceil(len(self.titles) / 2))
        self.core = {w for w, n in df.items() if n >= need}
        self.excluded = [term_pattern(t) for t in family.excluded_titles]

    def score(self, title: str) -> float:
        tw = set(words(title))
        # One shared word is enough only for one-word priority titles.
        best = max(
            (len(tw & t) / len(t) for t in self.titles if t and len(tw & t) >= min(2, len(t))),
            default=0.0,
        )
        if self.core & tw:
            best = max(best, 0.5)
        return round(best, 3)


class TitleMatcher:
    def __init__(self, profile: SearchProfile) -> None:
        self.families = [_Family(f) for f in profile.role_families]

    def match(self, title: str) -> TitleMatch | None:
        best: TitleMatch | None = None
        for fam in self.families:
            if any(p.search(title) for p in fam.excluded):
                continue
            s = fam.score(title)
            if s >= 0.5 and (best is None or s > best.score):
                best = TitleMatch(fam.name, s)
        return best
