"""Build CrewAI LLM objects from config/llm.yaml, and keep the per-run token cap."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from opportunity_crew.models.config import LlmConfig, LlmRole

Role = Literal["extraction", "writing", "checking"]

# Which llm.yaml role each agent uses.
AGENT_ROLES: dict[str, Role] = {
    "scout": "extraction",
    "verifier": "extraction",
    "fit_analyst": "extraction",
}


def build_llm(role: LlmRole) -> Any:
    """A CrewAI LLM for one role. Imported lazily so tools and tests do not load CrewAI."""
    from crewai import LLM

    return LLM(model=role.model, temperature=role.temperature, max_tokens=role.max_tokens)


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
