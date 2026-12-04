# Opportunity Crew

A config-driven crew of AI agents that finds verified job opportunities, finds recruiters,
prepares tailored application documents and tracks everything. A person approves every
outward action: the project has no tool that sends, applies or logs in.

The full plan is in [docs/plan.md](docs/plan.md).

## Status

| Phase | State |
|---|---|
| 0. Spike | Done |
| 1. Foundations | Done |
| 2. Discovery Crew | Done |
| 3. Recruiter Crew | Not started |

## Setup

Requires Python 3.11 to 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-groups   # the app plus the dev and test tools (pytest, ruff)
cp .env.example .env   # then fill in the keys you use
```

Keys in `.env` (never committed):

| Key | Needed for |
|---|---|
| `AIML_API_KEY` | The agents. `config/llm.yaml` uses Claude models through the AI/ML API gateway (`aimlapi/...` model strings). Set `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` instead if `llm.yaml` names those providers. Without a key, runs use rules only. |
| `FIRECRAWL_API_KEY` | Optional. Paid web search and scrapes, capped by `budget` in the search profile. Called through its REST API with `httpx`, so no Firecrawl package is installed. |

Local data lives in `data/` (ignored by git): the SQLite store, the cache, and a copy of the
manual `Opportunity_Tracker.xlsx` used to check results.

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

## Phase 2: Discovery Crew

Finds roles, opens the employer page for each, extracts fields with quotes, ranks them and
stores them with a fit report. Nothing is sent or applied for.

```bash
cp config/search_profile.example.yaml config/search_profile.yaml   # then edit
cp config/candidate.example.yaml config/candidate.yaml             # then edit
uv run opportunity-crew discover               # agents if an API key is set, else rules only
uv run opportunity-crew discover --rules-only  # no LLM calls at all
uv run opportunity-crew list                   # live roles in the store, with fit scores
```

Without `config/search_profile.yaml` and `config/candidate.yaml` the example files are used.
The store is `data/opportunity_crew.sqlite` (ignored by git); `--db` picks another file.

### What a run does

| Step | Done by | Notes |
|---|---|---|
| Collect leads | Code | Company boards in `sources.watchlist` (free ATS APIs), Remotive and Remote OK feeds (free, read once a day), and Firecrawl search for ATS postings when `FIRECRAWL_API_KEY` is set and `sources.web_search` is true |
| Screen titles | Code | `TitleMatcher` against `role_families`; excluded titles never pass |
| Deduplicate | Code | Against this run, stored postings and leads already checked (`seen` table) |
| Triage | Scout agent | Picks which leads to open, at most `budget.max_verifications_per_run`. Rules only: best title match first |
| Open employer page | Code | Free ATS API (Greenhouse, Lever, Ashby, Workable) first, a fresh paid scrape otherwise. A board page is never the employer page: a board lead is listed only if its employer ATS page is found |
| Extract fields | Code, then Verifier agent | `EvidenceExtractor` finds eligibility, channel, experience, pay, shifts, flags and requirements with exact quotes. The Verifier can correct them, but its quotes must appear in the page, and code keeps the more careful eligibility answer |
| Rank | Code | `Ranker` from Phase 1, cut to `budget.max_postings_per_run` |
| Fit | Code, then Fit Analyst agent | Rule baseline from tools named in the requirements and the master CV; the agent replaces score and gaps, rule concerns are kept |
| Store and report | Code | Postings, fit reports and a run log row. The summary is printed |

Eligibility rules, in order: the job title is never evidence; a location field that names only
other places restricts the role; a proof term counts only in a sentence about hiring or
location; proof and restriction together give "to verify"; text addressed to an AI reader is
ignored and caps the answer at "to verify".

Agents have no tools. The flow calls the tools and passes page text to agents as data.
When no API key is set for the model in `config/llm.yaml`, the run uses rules only and says so.
`llm.yaml` `max_tokens_per_run` stops agent calls for the rest of the run once reached.

### Phase 2 modules

| Module | Does |
|---|---|
| `tools/ats.py` | Reads Greenhouse, Lever, Ashby and Workable public APIs. Closed only when the board answers and the job is missing; unreachable otherwise |
| `tools/boards.py` | Remotive and Remote OK feeds, cached for the day (board terms limit calls) |
| `tools/firecrawl.py` | Search and fresh scrapes (`maxAge: 0`), every call through `BudgetMeter`, cached for the day |
| `tools/fetch.py` | `PageFetchTool`: free ATS API first, paid scrape otherwise, never a board page |
| `tools/evidence.py` | `EvidenceExtractor`: rule-based fields with quotes |
| `tools/title_match.py`, `tools/fit_rules.py` | Title screen and fit baseline |
| `agents/`, `tasks/discovery_tasks.py`, `crews/discovery_crew.py` | Scout, Verifier, Fit Analyst; prompts, guardrails (quotes must be in the page), one-task crews |
| `services/discovery.py` | The steps above, no Flow imports |
| `flows/run_flow.py`, `controllers/run_controller.py`, `cli.py` | Flow, wiring from config, command line |

`tests/evals/test_eligibility_eval.py` checks the rule-based eligibility step on 20 labelled,
fictional cases: at least 90 percent agreement and no "eligible" on a posting labelled
"excluded". All tests run without network or LLM.
