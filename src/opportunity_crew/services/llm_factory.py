"""Build CrewAI LLM objects from config/llm.yaml, and keep the per-run token cap."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from opportunity_crew.models.config import LlmConfig, LlmRole

Role = Literal["extraction", "writing", "checking"]

# Which llm.yaml role each agent uses.
AGENT_ROLES: dict[str, Role] = {
    "scout": "extraction",
    "verifier": "extraction",
    "fit_analyst": "extraction",
    "recruiter_scout": "extraction",
    "outreach_writer": "writing",
    "cv_tailor": "writing",
    "fact_checker": "checking",
}


@dataclass(frozen=True)
class Provider:
    """The API key variable a provider needs, and its endpoint when it is OpenAI-compatible."""

    key_env: str
    base_url: str | None = None


# The first part of an llm.yaml model string ("provider/model-id") picks the provider.
# AI/ML API is a gateway with an OpenAI-compatible endpoint; its model ids carry their own
# vendor prefix, as in "aimlapi/anthropic/claude-haiku-5.5".
PROVIDERS: dict[str, Provider] = {
    "aimlapi": Provider("AIML_API_KEY", "https://api.aimlapi.com/v1"),
    "anthropic": Provider("ANTHROPIC_API_KEY"),
    "openai": Provider("OPENAI_API_KEY"),
}


def split_model(model: str) -> tuple[str, str]:
    provider, _, model_id = model.partition("/")
    return provider, model_id


def missing_llm_keys(model: str, env: Mapping[str, str]) -> list[str]:
    """API key variables that the model's provider needs and that are not set."""
    provider = PROVIDERS.get(split_model(model)[0])
    return [provider.key_env] if provider and not env.get(provider.key_env) else []


def build_llm(role: LlmRole, env: Mapping[str, str] | None = None) -> Any:
    """A CrewAI LLM for one role. Imported lazily so tools and tests do not load CrewAI."""
    from crewai import LLM

    env = os.environ if env is None else env
    common: dict[str, Any] = {"temperature": role.temperature, "max_tokens": role.max_tokens}
    if role.context_window:
        common["context_window_size"] = role.context_window
    if role.reasoning_effort:
        common["reasoning_effort"] = role.reasoning_effort
    name, model_id = split_model(role.model)
    provider = PROVIDERS.get(name)
    if provider and provider.base_url:
        # An OpenAI-compatible gateway: CrewAI's OpenAI client with the gateway's endpoint.
        return LLM(
            model=model_id,
            custom_openai=True,
            base_url=provider.base_url,
            api_key=env.get(provider.key_env),
            **common,
        )
    return LLM(model=role.model, **common)


@dataclass
class TokenMeter:
    """Counts tokens used by agents in one run and says when the cap is reached."""

    cap: int
    used: int = 0
    calls: list[tuple[str, int]] = field(default_factory=list)

    @classmethod
    def from_config(cls, config: LlmConfig) -> TokenMeter:
        return cls(cap=config.max_tokens_per_run)

    @property
    def exhausted(self) -> bool:
        return self.used >= self.cap

    def add(self, agent: str, tokens: int) -> None:
        self.used += max(0, tokens)
        self.calls.append((agent, tokens))
