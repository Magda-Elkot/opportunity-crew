"""The Application Flow (decision 0001): starts from postings a person shortlisted.

The human gate before it is the shortlist status in the store; the one after it is the
documents_ready status, which only a person moves on to documents_approved.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from crewai.flow.flow import Flow, listen, start
from pydantic import BaseModel, ConfigDict

from opportunity_crew.models.run import RunReport
from opportunity_crew.services.application import ApplicationService


class ApplicationState(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    started_at: datetime | None = None
    report: RunReport | None = None


class ApplicationFlow(Flow[ApplicationState]):
    def __init__(
        self, service: ApplicationService, posting_ids: list[int] | None = None, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.service = service
        self.posting_ids = posting_ids

    @start()
    def build_documents(self) -> None:
        self.state.started_at = datetime.now(UTC)
        self.service.run(self.posting_ids)

    @listen(build_documents)
    def report(self) -> RunReport:
        report = self.service.report(self.state.started_at or datetime.now(UTC))
        self.service.tools.store.add_run(report)
        self.state.report = report
        return report
