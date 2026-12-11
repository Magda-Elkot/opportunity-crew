"""Words a search profile contributes to searches and claim checks.

Kept outside the models, so the config coverage test sees these fields being read.
"""

from __future__ import annotations

from opportunity_crew.models.config import SearchProfile


def family_tools(profile: SearchProfile) -> list[str]:
    """Every role family's tools, in order, without duplicates (case ignored)."""
    seen: dict[str, str] = {}
    for family in profile.role_families:
        for tool in family.tools:
            if tool.strip():
                seen.setdefault(tool.strip().lower(), tool.strip())
    return list(seen.values())


def region_terms(profile: SearchProfile) -> list[str]:
    """The candidate's country, then the proof terms: the words that open a role to them."""
    rules = profile.eligibility
    terms = [rules.candidate_country, *rules.proof_terms]
    return list(dict.fromkeys(t for t in terms if t.strip()))


def search_region(profile: SearchProfile, limit: int = 3) -> list[str]:
    """The place words for paid web searches: `search_terms`, or the first region terms."""
    terms = [t for t in profile.eligibility.search_terms if t.strip()]
    return terms or region_terms(profile)[:limit]
