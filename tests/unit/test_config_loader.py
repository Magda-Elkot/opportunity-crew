from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from conftest import CONFIG

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.services.config_loader import (
    ConfigError,
    load_llm_config,
    load_search_profile,
)


def _write(tmp_path: Path, data: object, name: str = "c.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _example() -> dict:
    return yaml.safe_load((CONFIG / "search_profile.example.yaml").read_text(encoding="utf-8"))


def test_example_profile_loads(profile: SearchProfile) -> None:
    assert profile.budget.per_provider == {"firecrawl": 25}
    assert profile.pay.minimum is None
    assert profile.experience.accept_years == (0, 3)


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    data = _example()
    data["budget"]["firecrawl_credit"] = 5
    with pytest.raises(ConfigError, match="firecrawl_credit"):
        load_search_profile(_write(tmp_path, data))


def test_approvals_cannot_be_automatic(tmp_path: Path) -> None:
    data = _example()
    data["approvals"]["send_messages"] = "auto"
    with pytest.raises(ConfigError):
        load_search_profile(_write(tmp_path, data))


def test_experience_order_is_checked(tmp_path: Path) -> None:
    data = _example()
    data["experience"]["reject_at_or_above"] = 2
    with pytest.raises(ConfigError):
        load_search_profile(_write(tmp_path, data))


def test_currency_in_tier_and_excluded_is_rejected(tmp_path: Path) -> None:
    data = _example()
    data["pay"]["excluded_currencies"] = ["USD"]
    with pytest.raises(ConfigError, match="both tiered and excluded"):
        load_search_profile(_write(tmp_path, data))


def test_missing_file_and_bad_yaml(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_search_profile(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("goal: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_search_profile(bad)


def test_candidate_paths_resolve_from_its_folder(candidate) -> None:
    assert candidate.fact_registry_path.is_file()
    assert candidate.master_cv_path.is_file()


def test_fact_registry_loads(registry) -> None:
    assert registry.confirmed
    assert "Zendesk" in registry.corpus()


def test_llm_config_from_file() -> None:
    cfg = load_llm_config(CONFIG / "llm.yaml", env={})
    assert set(cfg.roles) == {"extraction", "writing", "checking"}
    assert all("/" in role.model for role in cfg.roles.values())


def test_llm_env_overrides() -> None:
    env = {
        "OPPORTUNITY_CREW_MODEL": "test/everyone",
        "OPPORTUNITY_CREW_MODEL_WRITING": "test/writer",
        "OPPORTUNITY_CREW_TEMPERATURE": "0.5",
    }
    cfg = load_llm_config(CONFIG / "llm.yaml", env=env)
    assert cfg.roles["writing"].model == "test/writer"
    assert cfg.roles["extraction"].model == "test/everyone"
    assert {r.temperature for r in cfg.roles.values()} == {0.5}


def test_llm_bad_temperature_env() -> None:
    with pytest.raises(ConfigError, match="TEMPERATURE"):
        load_llm_config(CONFIG / "llm.yaml", env={"OPPORTUNITY_CREW_TEMPERATURE": "warm"})


def test_llm_missing_role(tmp_path: Path) -> None:
    data = {
        "max_tokens_per_run": 10,
        "roles": {"writing": {"model": "test/x", "temperature": 0, "max_tokens": 10}},
    }
    with pytest.raises(ConfigError, match="missing llm roles"):
        load_llm_config(_write(tmp_path, data), env={})


def test_recruiter_rules_are_checked(tmp_path: Path) -> None:
    for change, match in (
        ({"never": ["login"]}, "cannot drop"),
        ({"allowed_public_sources": ["linkedin_profiles_scrape"]}, "allowed_public_sources"),
        ({"allowed_public_sources": []}, "allowed_public_sources"),
        ({"per_run": [3, 1]}, "per_run"),
        ({"credits_per_run": 99}, "more than budget"),
    ):
        data = _example()
        data["recruiters"].update(change)
        with pytest.raises(ConfigError, match=match):
            load_search_profile(_write(tmp_path, data))


def test_example_recruiter_settings(profile: SearchProfile) -> None:
    r = profile.recruiters
    assert r.per_run == (1, 3) and r.credits_per_run == 6
    assert "guess_email" in r.never
