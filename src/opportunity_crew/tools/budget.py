"""BudgetMeter: hard credit caps per run and per paid provider.

Every paid call goes through `spend` or `guarded_call`. A provider without a cap cannot
spend credits at all, so a new paid provider cannot be added by accident.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, TypeVar

from opportunity_crew.models.config import Budget

R = TypeVar("R")


class BudgetExhausted(RuntimeError):
    """Raised when on_empty is 'stop_run' and a call would pass a cap."""


@dataclass(frozen=True)
class UsageEntry:
    provider: str
    credits: int
    purpose: str
    at: datetime
    allowed: bool


@dataclass
class BudgetMeter:
    run_cap: int
    provider_caps: dict[str, int]
    on_empty: Literal["skip_provider", "stop_run"] = "skip_provider"
    log: list[UsageEntry] = field(default_factory=list)
    skipped: set[str] = field(default_factory=set)

    @classmethod
    def from_config(cls, budget: Budget) -> BudgetMeter:
        return cls(
            run_cap=budget.credits_per_run,
            provider_caps=dict(budget.per_provider),
            on_empty=budget.on_empty,
        )

    def used(self, provider: str | None = None) -> int:
        return sum(
            e.credits
            for e in self.log
            if e.allowed and (provider is None or e.provider == provider)
        )

    def remaining(self, provider: str) -> int:
        cap = self.provider_caps.get(provider, 0)
        return max(0, min(cap - self.used(provider), self.run_cap - self.used()))

    def spend(self, provider: str, credits: int, purpose: str) -> bool:
        """Reserve credits for one call. Returns False if the call must not be made."""
        if credits < 0:
            raise ValueError("credits must be >= 0")
        if credits > 0 and provider not in self.provider_caps:
            raise ValueError(f"provider '{provider}' has no cap in budget.per_provider")
        allowed = provider not in self.skipped and credits <= self.remaining(provider)
        if credits == 0:
            allowed = provider not in self.skipped
        self.log.append(UsageEntry(provider, credits, purpose, datetime.now(UTC), allowed))
        if not allowed:
            if self.on_empty == "stop_run":
                raise BudgetExhausted(f"budget cap reached for '{provider}'")
            self.skipped.add(provider)
        return allowed

    def split(self, credits: int) -> BudgetMeter:
        """Hold back credits for a later step: a new meter gets them, this one loses them.

        The two meters together never pass the original run and provider caps, and spending
        in one step cannot use up the other's share.
        """
        if not 0 <= credits <= self.run_cap - self.used():
            raise ValueError(f"cannot split {credits} credits; {self.run_cap - self.used()} left")
        child_caps = {p: min(cap, credits) for p, cap in self.provider_caps.items()}
        self.run_cap -= credits
        self.provider_caps = {
            p: max(0, cap - child_caps[p]) for p, cap in self.provider_caps.items()
        }
        return BudgetMeter(run_cap=credits, provider_caps=child_caps, on_empty=self.on_empty)

    def guarded_call(
        self, provider: str, credits: int, purpose: str, call: Callable[[], R]
    ) -> R | None:
        """Run `call` only if the budget allows it. Returns None ("no result") otherwise."""
        if not self.spend(provider, credits, purpose):
            return None
        return call()

    def usage_by_provider(self) -> dict[str, int]:
        totals: dict[str, int] = {}
        for e in self.log:
            if e.allowed:
                totals[e.provider] = totals.get(e.provider, 0) + e.credits
        return totals
