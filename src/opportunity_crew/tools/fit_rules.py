"""Rule-based fit baseline: tool overlap between the posting and the master CV, plus concerns.

The Fit Analyst agent replaces the score and gaps when it runs. Concerns that come from
rules (channel, experience, eligibility, shifts) are always kept.
"""

from __future__ import annotations

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.discovery import FitAssessment
from opportunity_crew.models.posting import VerifiedPosting
from opportunity_crew.tools.claim_lint import profile_vocabulary
from opportunity_crew.utils.text import term_pattern


class FitRules:
    def __init__(self, profile: SearchProfile, cv_text: str, vocabulary: list[str] | None = None):
        self.profile = profile
        self.cv_text = cv_text
        vocab = vocabulary or profile_vocabulary(profile)
        self._vocab = [(term, term_pattern(term)) for term in vocab]

    def tools_in(self, text: str) -> list[str]:
        return [term for term, pat in self._vocab if pat.search(text)]

    def concerns(self, p: VerifiedPosting) -> list[str]:
        out: list[str] = []
        exp = self.profile.experience
        ranking = self.profile.channel_ranking
        if p.channel and ranking.index(p.channel) >= max(1, len(ranking) // 2):
            out.append(f"contact channel is {p.channel.replace('_', ' ')}")
        if p.experience_years_min is not None and p.experience_years_min >= exp.stretch_at:
            out.append(f"stretch: asks for {p.experience_years_min:g}+ years")
        if p.eligibility == "to_verify":
            out.append(f"eligibility for {self.profile.eligibility.candidate_country} to verify")
        if p.shifts and not self.profile.shifts.record_only:
            out.append(f"shifts: {p.shifts[:120]}")
        return out

    def assess(self, p: VerifiedPosting) -> FitAssessment:
        text = "\n".join([*p.requirements, p.experience_required or ""]) or ""
        wanted = self.tools_in(text) or self.tools_in(p.title)
        have = set(self.tools_in(self.cv_text))
        missing = [w for w in wanted if w not in have]
        tool_share = 1.0 if not wanted else (len(wanted) - len(missing)) / len(wanted)
        score = 40 + 50 * tool_share
        years = p.experience_years_min
        if years is not None and years >= self.profile.experience.stretch_at:
            score -= 15
        if p.eligibility == "eligible":
            score += 10
        notes = "Rule-based score: tools named in the requirements that the CV also names."
        if self.profile.shifts.tolerance == "any" and p.shifts:
            notes += " Shifts are recorded, not scored."
        return FitAssessment(
            score=max(0.0, min(100.0, round(score, 1))),
            must_have_gaps=missing[:6],
            concerns=self.concerns(p)[:6],
            notes=notes,
        )
