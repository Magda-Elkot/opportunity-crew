"""Config contracts: search profile, candidate file and LLM settings."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Channel = Literal["written", "light_phone", "mixed", "phone_first"]
Eligibility = Literal["eligible", "to_verify", "excluded"]
PayPeriod = Literal["hour", "month", "year"]


class Strict(BaseModel):
    """Base for config models: unknown keys are an error, so typos fail loudly."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class RoleFamily(Strict):
    name: str = Field(min_length=1)
    priority_titles: list[str] = Field(min_length=1)
    excluded_titles: list[str] = []
    # Tool names this family's job ads ask for, added to the bundled vocabulary, so documents
    # never claim one the fact registry lacks. A new field of work needs only this list.
    tools: list[str] = []


class Experience(Strict):
    accept_years: tuple[int, int]
    stretch_at: int
    reject_at_or_above: int

    @model_validator(mode="after")
    def _check_order(self) -> Experience:
        low, high = self.accept_years
        if not 0 <= low <= high < self.reject_at_or_above:
            raise ValueError("need 0 <= accept_years[0] <= accept_years[1] < reject_at_or_above")
        if not low <= self.stretch_at < self.reject_at_or_above:
            raise ValueError("stretch_at must be within accept_years[0] and reject_at_or_above")
        return self


class EligibilityRules(Strict):
    candidate_country: str = Field(min_length=1)
    proof_terms: list[str] = Field(min_length=1)
    default_when_unclear: Literal["to_verify", "excluded"] = "to_verify"
    exclude_when_restricted_elsewhere: bool = True
    # Words for paid web searches, joined with OR. Empty: the country and the first proof terms.
    search_terms: list[str] = []


class PayMinimum(Strict):
    amount: float = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    period: PayPeriod


class Pay(Strict):
    minimum: PayMinimum | None = None
    currency_tiers: list[list[str]] = Field(min_length=1)
    excluded_currencies: list[str] = []

    @model_validator(mode="after")
    def _no_overlap(self) -> Pay:
        tiered = [c for tier in self.currency_tiers for c in tier]
        if len(tiered) != len(set(tiered)):
            raise ValueError("a currency appears in more than one tier")
        if set(tiered) & set(self.excluded_currencies):
            raise ValueError("a currency is both tiered and excluded")
        return self


class Shifts(Strict):
    tolerance: Literal["any"] = "any"
    record_only: bool = True


class WatchedBoard(Strict):
    """A company job board on a supported ATS, read for free on every run."""

    ats: str = Field(min_length=1)
    board: str = Field(min_length=1, description="Board token, e.g. 'examplecorp'")


class Sources(Strict):
    ats: list[str] = []
    boards: list[str] = []
    forbidden_for_roles: list[str] = []
    watchlist: list[WatchedBoard] = []
    web_search: bool = True

    @model_validator(mode="after")
    def _watchlist_uses_listed_ats(self) -> Sources:
        unknown = {w.ats for w in self.watchlist} - set(self.ats)
        if unknown:
            raise ValueError(f"watchlist uses ATS vendors not in sources.ats: {sorted(unknown)}")
        return self


class Budget(Strict):
    credits_per_run: int = Field(ge=0)
    per_provider: dict[str, int] = {}
    on_empty: Literal["skip_provider", "stop_run"] = "skip_provider"
    max_postings_per_run: int = Field(gt=0)
    max_verifications_per_run: int = Field(default=30, gt=0)

    @model_validator(mode="after")
    def _non_negative(self) -> Budget:
        if any(v < 0 for v in self.per_provider.values()):
            raise ValueError("per_provider caps must be >= 0")
        return self


RecruiterSource = Literal["web", "linkedin_public_posts", "instagram_public_posts"]

# Actions the system never takes. The config may add to this list, never remove from it.
REQUIRED_NEVER = frozenset(
    {"login", "message", "connect", "follow", "paid_email_lookup", "guess_email"}
)


class Recruiters(Strict):
    per_run: tuple[int, int]
    allowed_public_sources: list[RecruiterSource] = Field(min_length=1)
    never: list[str] = sorted(REQUIRED_NEVER)
    credits_per_run: int = Field(
        default=6, ge=0, description="paid credits held back from the run cap for this step"
    )

    @model_validator(mode="after")
    def _check(self) -> Recruiters:
        low, high = self.per_run
        if not 0 <= low <= high or high == 0:
            raise ValueError("per_run needs 0 <= min <= max and max > 0")
        missing = REQUIRED_NEVER - set(self.never)
        if missing:
            raise ValueError(f"recruiters.never cannot drop {sorted(missing)}")
        return self


class Style(Strict):
    em_dashes: bool = False
    profile_links_in_cv: bool = False


class Approvals(Strict):
    """Every outward step needs a person. No other value is accepted."""

    shortlist: Literal["human"] = "human"
    documents: Literal["human"] = "human"
    send_messages: Literal["human"] = "human"
    apply: Literal["human"] = "human"


class SearchProfile(Strict):
    goal: str = Field(min_length=1)
    role_families: list[RoleFamily] = Field(min_length=1)
    experience: Experience
    eligibility: EligibilityRules
    pay: Pay
    channel_ranking: list[Channel] = Field(min_length=1)
    exclude_flags: list[str] = []
    shifts: Shifts = Shifts()
    sources: Sources = Sources()
    budget: Budget
    recruiters: Recruiters
    style: Style = Style()
    approvals: Approvals = Approvals()

    @model_validator(mode="after")
    def _unique_channels(self) -> SearchProfile:
        if len(self.channel_ranking) != len(set(self.channel_ranking)):
            raise ValueError("channel_ranking has duplicates")
        if self.recruiters.credits_per_run > self.budget.credits_per_run:
            raise ValueError("recruiters.credits_per_run is more than budget.credits_per_run")
        return self


class Contact(Strict):
    location: str = Field(min_length=1)
    phone: str = Field(min_length=1)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CandidateConfig(Strict):
    name: str = Field(min_length=1)
    master_cv_path: Path
    fact_registry_path: Path
    contact: Contact


class LlmRole(Strict):
    model: str = Field(pattern=r"^[\w.-]+/.+$", description="provider/model-id")
    temperature: float = Field(ge=0, le=2)
    max_tokens: int = Field(gt=0)
    context_window: int | None = Field(
        default=None, gt=0, description="tokens; set it when the client cannot look it up"
    )
    reasoning_effort: Literal["none", "low", "medium", "high"] | None = None


class LlmConfig(Strict):
    max_tokens_per_run: int = Field(gt=0)
    roles: dict[Literal["extraction", "writing", "checking"], LlmRole]

    @model_validator(mode="after")
    def _all_roles(self) -> LlmConfig:
        missing = {"extraction", "writing", "checking"} - set(self.roles)
        if missing:
            raise ValueError(f"missing llm roles: {sorted(missing)}")
        return self
