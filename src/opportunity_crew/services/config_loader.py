"""Load and validate YAML config files."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from opportunity_crew.models.candidate import FactRegistry
from opportunity_crew.models.config import CandidateConfig, LlmConfig, SearchProfile

ENV_MODEL = "OPPORTUNITY_CREW_MODEL"
ENV_MODEL_ROLE = "OPPORTUNITY_CREW_MODEL_{role}"
ENV_TEMPERATURE = "OPPORTUNITY_CREW_TEMPERATURE"


class ConfigError(ValueError):
    """A config file is missing, unreadable or invalid."""


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    return data


M = TypeVar("M", bound=BaseModel)


def _validate(model: type[M], data: dict[str, Any], path: Path) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"invalid config in {path}:\n{exc}") from exc


def load_search_profile(path: Path) -> SearchProfile:
    return _validate(SearchProfile, _read_yaml(path), path)


def load_candidate(path: Path) -> CandidateConfig:
    """Load the candidate file. Relative paths inside it resolve from its folder."""
    data = _read_yaml(path)
    for key in ("master_cv_path", "fact_registry_path"):
        if key in data and not Path(data[key]).is_absolute():
            data[key] = (path.parent / data[key]).resolve()
    return _validate(CandidateConfig, data, path)


def load_fact_registry(candidate: CandidateConfig) -> FactRegistry:
    path = candidate.fact_registry_path
    return _validate(FactRegistry, _read_yaml(path), path)


def load_llm_config(path: Path, env: Mapping[str, str] | None = None) -> LlmConfig:
    """Load llm.yaml, then apply environment overrides.

    Order for each role's model: OPPORTUNITY_CREW_MODEL_<ROLE>, then OPPORTUNITY_CREW_MODEL,
    then the file. OPPORTUNITY_CREW_TEMPERATURE overrides every role's temperature.
    """
    env = os.environ if env is None else env
    data = _read_yaml(path)
    roles = data.get("roles")
    if isinstance(roles, dict):
        for role, settings in roles.items():
            if not isinstance(settings, dict):
                continue
            model = env.get(ENV_MODEL_ROLE.format(role=role.upper())) or env.get(ENV_MODEL)
            if model:
                settings["model"] = model
            temperature = env.get(ENV_TEMPERATURE)
            if temperature:
                try:
                    settings["temperature"] = float(temperature)
                except ValueError as exc:
                    raise ConfigError(f"{ENV_TEMPERATURE} must be a number") from exc
    return _validate(LlmConfig, data, path)
