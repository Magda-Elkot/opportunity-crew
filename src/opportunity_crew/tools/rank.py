"""Deterministic filter and sort for verified postings.

Sort order: currency tier, then channel, then experience, then freshness (newest first).
Shifts are never used here: they are recorded only.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.posting import VerifiedPosting


@dataclass
class RankResult:
    ranked: list[VerifiedPosting] = field(default_factory=list)
    over_limit: list[VerifiedPosting] = field(default_factory=list)
    rejected: list[tuple[VerifiedPosting, str]] = field(default_factory=list)


def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(term.lower())}(?!\w)")


class Ranker:
    def __init__(self, profile: SearchProfile) -> None:
        self.profile = profile
        pay = profile.pay
        self._tiers = {c.upper(): i for i, tier in enumerate(pay.currency_tiers) for c in tier}
        self._excluded_currencies = {c.upper() for c in pay.excluded_currencies}
        self._channels = {c: i for i, c in enumerate(profile.channel_ranking)}
        self._excluded_titles = [
            _term_pattern(t) for family in profile.role_families for t in family.excluded_titles
        ]
        self._exclude_flags = {f.lower() for f in profile.exclude_flags}

    # Filtering ----------------------------------------------------------------

    def rejection_reason(self, p: VerifiedPosting) -> str | None:
        exp = self.profile.experience
        title = p.title.lower()
        if p.status != "live":
            return f"status is {p.status}"
        if p.eligibility == "excluded":
            return "candidate country not eligible"
        if p.currency and p.currency.upper() in self._excluded_currencies:
            return f"excluded currency {p.currency.upper()}"
        if p.experience_years_min is not None and p.experience_years_min >= exp.reject_at_or_above:
            return f"requires {p.experience_years_min:g}+ years"
        flags = {f.lower() for f in p.flags} & self._exclude_flags
        if flags:
            return "excluded flag: " + ", ".join(sorted(flags))
        if any(pattern.search(title) for pattern in self._excluded_titles):
            return "excluded title"
        if self._below_minimum(p):
            return "pay below minimum"
        return None

    def _below_minimum(self, p: VerifiedPosting) -> bool:
        minimum = self.profile.pay.minimum
        if minimum is None or p.currency is None or p.salary_period is None:
            return False
        if p.currency.upper() != minimum.currency.upper() or p.salary_period != minimum.period:
            return False
        top = p.salary_max if p.salary_max is not None else p.salary_min
        return top is not None and top < minimum.amount

    # Sorting ------------------------------------------------------------------

    def currency_rank(self, p: VerifiedPosting) -> int:
        """Tier index; unstated pay comes after all tiers, untiered currencies last."""
        if p.currency is None:
            return len(self.profile.pay.currency_tiers)
        return self._tiers.get(p.currency.upper(), len(self.profile.pay.currency_tiers) + 1)

    def channel_rank(self, p: VerifiedPosting) -> int:
        if p.channel is None:
            return len(self._channels)
        return self._channels.get(p.channel, len(self._channels))

    def experience_rank(self, p: VerifiedPosting) -> int:
        """0: in range, below stretch. 1: not stated. 2: stretch. 3: above range."""
        years = p.experience_years_min
        exp = self.profile.experience
        if years is None:
            return 1
        if years > exp.accept_years[1]:
            return 3
        if years >= exp.stretch_at:
            return 2
        return 0

    def sort_key(self, p: VerifiedPosting) -> tuple[int, int, int, int, float, str]:
        fresh = p.posted_at.timestamp() if p.posted_at else 0.0
        return (
            self.currency_rank(p),
            self.channel_rank(p),
            self.experience_rank(p),
            0 if p.posted_at else 1,
            -fresh,
            p.title.lower(),
        )

    def rank(self, postings: Iterable[VerifiedPosting]) -> RankResult:
        """Filter, sort and cut to budget.max_postings_per_run."""
        result = RankResult()
        kept: list[VerifiedPosting] = []
        for p in postings:
            reason = self.rejection_reason(p)
            if reason:
                result.rejected.append((p, reason))
            else:
                kept.append(p)
        kept.sort(key=self.sort_key)
        limit = self.profile.budget.max_postings_per_run
        result.ranked, result.over_limit = kept[:limit], kept[limit:]
        return result
