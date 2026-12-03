# Opportunity Crew

A config-driven crew of AI agents that finds verified job opportunities, finds recruiters,
prepares tailored application documents and tracks everything. A person approves every
outward action: the project has no tool that sends, applies or logs in.

The full plan is in [docs/plan.md](docs/plan.md).

## Status

| Phase | State |
|---|---|
| 0. Spike | Done, awaiting review |
| 1. Foundations | Not started |

## Setup

Requires Python 3.11 to 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env   # then fill in the keys you use
```

## Phase 0: spike

The spike checks the CrewAI Flow API and the free Greenhouse job board API on one posting.

```bash
CREWAI_TRACING_ENABLED=false uv run python spikes/one_posting_pipeline.py <board_token> <job_id>
```

It prints the posting status (live, closed or unreachable), eligibility evidence quotes and the
eligibility decision, and saves the result to `spikes/output/` (not committed). The LLM step runs
only when `OPPORTUNITY_CREW_MODEL` and the matching API key are set.

Findings: [docs/spikes/phase-0-notes.md](docs/spikes/phase-0-notes.md).
Orchestration decision: [docs/decisions/0001-orchestration.md](docs/decisions/0001-orchestration.md).
