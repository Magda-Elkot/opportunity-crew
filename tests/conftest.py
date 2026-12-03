"""Shared fixtures. All data is fictional."""

from __future__ import annotations

from pathlib import Path

import pytest

from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.config import CandidateConfig, SearchProfile
from opportunity_crew.services.config_loader import (
    load_candidate,
    load_fact_registry,
    load_search_profile,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def profile() -> SearchProfile:
    return load_search_profile(CONFIG / "search_profile.example.yaml")


@pytest.fixture
def candidate() -> CandidateConfig:
    return load_candidate(CONFIG / "candidate.example.yaml")


@pytest.fixture
def registry(candidate: CandidateConfig) -> FactRegistry:
    return load_fact_registry(candidate)
