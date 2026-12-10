"""The run Flow (decision 0001): discovery, then recruiters, then the report.

Thin by design: each step calls one service method. Human gates are store statuses,
so the flow never pauses.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from crewai.flow.flow import Flow, listen, start
from pydantic import BaseModel, ConfigDict

from opportunity_crew.models.run import RunReport
from opportunity_crew.services.discovery import DiscoveryService
from opportunity_crew.services.recruiters import RecruiterService


class RunState(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    started_at: datetime | None = None
    leads: list[Any] = []
    postings: list[Any] = []
    report: RunReport | None = None


class RunFlow(Flow[RunState]):
    def __init__(
        self,
        service: DiscoveryService,
        recruiters: RecruiterService | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.service = service
        self.recruiters = recruiters

    @start()
    def collect(self) -> None:
        self.state.started_at = datetime.now(UTC)
        self.state.leads = self.service.collect()

    @listen(collect)
    def screen_and_triage(self) -> None:
        self.state.leads = self.service.triage(self.service.screen(self.state.leads))

    @listen(screen_and_triage)
    def verify(self) -> None:
        self.state.postings = self.service.verify(self.state.leads)

    @listen(verify)
    def rank_and_store(self) -> None:
        self.service.rank_and_store(self.state.postings)

    @listen(rank_and_store)
    def find_recruiters(self) -> None:
        if self.recruiters is not None:
            self.recruiters.run()

    @listen(find_recruiters)
    def report(self) -> RunReport:
        report = self.service.report(self.state.started_at or datetime.now(UTC))
        if self.recruiters is not None:
            report = self.recruiters.extend_report(report)
        self.service.tools.store.add_run(report)
        self.state.report = report
        return report
