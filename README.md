# Opportunity Crew

A config-driven crew of AI agents that finds verified job opportunities, finds recruiters,
prepares tailored application documents and tracks everything. A person approves every
outward action: the project has no tool that sends, applies or logs in.

The full plan is in [docs/plan.md](docs/plan.md).

## Status

| Phase | State |
|---|---|
| 0. Spike | Done |
| 1. Foundations | Done, awaiting review |
| 2. Discovery Crew | Not started |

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

## Phase 1: foundations

Config, contracts, storage and the deterministic tools. Nothing here calls an LLM or the network.

```bash
uv run pytest     # unit tests, no network, no LLM
uv run ruff check .
```

### Config (`config/`)

| File | Holds |
|---|---|
| `search_profile.example.yaml` | What to look for: titles, experience range, eligibility terms, currency tiers, channel ranking, sources, budget caps, recruiter rules, style, approvals |
| `candidate.example.yaml` | A fictional candidate: contact line and paths to the master CV and fact registry |
| `llm.yaml` | The only place model names and temperatures live, per role (extraction, writing, checking) |

Unknown keys are rejected, so a typo fails on load. `approvals` accepts only `human`.
Model overrides: `OPPORTUNITY_CREW_MODEL`, `OPPORTUNITY_CREW_MODEL_<ROLE>`, `OPPORTUNITY_CREW_TEMPERATURE`.

### Code (`src/opportunity_crew/`)

| Module | Does |
|---|---|
| `models/` | Pydantic contracts. Every stored record carries `found_by` and `found_at`. A posting cannot be `eligible` without an eligibility quote |
| `services/config_loader.py` | Loads and validates the YAML files |
| `services/store.py` | SQLite store. Closed postings are never listed. Only a person can shortlist or approve. Documents are refused for postings that are not shortlisted or that the system did not find. Each write takes a snapshot first and deletes it on success |
| `tools/budget.py` | `BudgetMeter`: hard caps per run and per provider, skip-on-empty or stop, a log of every attempt. A paid provider without a cap cannot spend |
| `tools/cache.py` | Same-day cache for pages and search results |
| `tools/dedupe.py` | Dedupe on normalised URL, then company plus title, including stored records |
| `tools/rank.py` | Filters (closed, excluded, currency, experience, flags, titles, pay minimum) and sorts by currency tier, channel, experience, freshness |
| `tools/claim_lint.py` | Blocks em dashes, links, unknown emails, numbers and tool names that are not in the fact registry |
| `tools/page_count.py` | Converts DOCX to PDF with LibreOffice, checks one A4 page, deletes the PDF |

`tests/unit/test_config_coverage.py` fails if a config field is not read by code, unless it is
listed as pending for a later phase. The pending list must be empty by Phase 7.

The real LibreOffice test is skipped when LibreOffice is not installed. Set
`OPPORTUNITY_CREW_SOFFICE` if `soffice` is not on the PATH.
