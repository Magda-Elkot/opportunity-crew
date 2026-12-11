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
| 3. Recruiter Crew | Built; waiting for a live run (needs `FIRECRAWL_API_KEY`) |
| 4. Application Crew | Built; waiting for a run with agents on a real shortlisted role |
| 5. UI and scheduling | Built; waiting for an end-to-end run from the UI and a week of scheduled runs |
| 6. Hardening | Done: offline and live-agent evaluation targets met, clean clone checked |
| 7. Generalise | Done: a second field (technical writing) and candidate (Kenya) run on the same code, config only |

## Quick start (from a clean clone)

```bash
git clone <this repository> && cd opportunity-crew
uv sync                                   # Python 3.11 to 3.13 and uv are needed
uv run opportunity-crew discover --rules-only --skip-recruiters   # free ATS boards, no keys
uv run opportunity-crew ui                # http://127.0.0.1:8501
```

Without keys everything runs on rules, with the fictional example candidate. To use your own,
copy `config/search_profile.example.yaml` and `config/candidate.example.yaml` to
`search_profile.yaml` and `candidate.yaml`, write your fact registry from your master CV, check
every fact and set `confirmed: true`. With Docker instead: see Phase 6 below.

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

## Phase 3: Recruiter Crew

After discovery, the same run looks for recruiters who place candidates in the target region,
checks them against public signals, and drafts outreach for the ones that pass. Nothing is sent:
the drafts wait in the store for you to edit and send from your own account.

```bash
uv run opportunity-crew discover                     # roles, then recruiters
uv run opportunity-crew discover --skip-recruiters   # roles only
uv run opportunity-crew recruiters                   # stored recruiters, checks and drafts
uv run opportunity-crew recruiters --status checked
```

Recruiter search needs `FIRECRAWL_API_KEY`. Without it the step is skipped and the run says so.

### What the recruiter step does

| Step | Done by | Notes |
|---|---|---|
| Search | Code | One query per source in `recruiters.allowed_public_sources` and role family, rotated daily. Queries ask for the person (recruiter, talent acquisition, recruitment agency), not "hiring" alone, and results on known job boards are dropped before any agent reads them. Only search result titles and snippets are read: LinkedIn and Instagram pages are never opened, and nothing logs in |
| Deduplicate | Code | Against stored recruiters (profile and post URLs) and results already read (`seen`) |
| Read | Recruiter Scout agent, or rules | Name, title, organisation, a quote naming the target region, contact method, scam signals. The guardrail rejects names, organisations and quotes not copied from the result, guessed emails, and contact methods that need a login or lookup. Rules read LinkedIn and Instagram titles only; web pages need the agent |
| Check | Code (`ProfileCheckTool`) | Fee statements and scam signals in the result; one search for the organisation (its own website, public complaints). Skipped when the result already shows a fee or two scam signals |
| Decide | Code | `rejected`: charges a fee, no public trace of the organisation, or two or more scam signals. `checked`: person and organisation found and no signals. Otherwise `new` (a person verifies) |
| Draft | Outreach Writer agent, or a template | Only for `checked` recruiters. Every draft passes `ClaimLint` against the fact registry: no numbers, tools, links or emails beyond the facts and the contact line, no em dashes |
| Store and report | Code | Recruiters with checks and evidence, drafts, and counts and credits in the run log row |

Checks are public signals, not proof. Only a person can mark a recruiter `contacted`; drafts are
refused for recruiters that are not `checked`; `recruiters.never` cannot drop any of the six
forbidden actions (login, message, connect, follow, paid email lookup, guessing emails).

Credits: `recruiters.credits_per_run` (6 in the example) is split from `budget.credits_per_run`
before discovery starts, so discovery cannot spend it. A search costs 2 credits, so 6 credits is
one search and two organisation checks, or three searches and no checks. With too few credits,
recruiters stay `new` and get no draft.

### Phase 3 modules

| Module | Does |
|---|---|
| `tools/profile_check.py` | `ProfileCheckTool`: rule reading of search results, fee and scam signals, organisation check, and `decide` |
| `agents/recruiter_scout.py`, `agents/outreach_writer.py` | The two agents, with no tools |
| `tasks/recruiter_tasks.py`, `crews/recruiter_crew.py` | Prompts, guardrails, the outreach template; `CrewJudge` runs these agents too, so a run has one token cap |
| `services/recruiters.py` | The steps above, no Flow imports |
| `tools/budget.py` | `BudgetMeter.split` holds back the recruiter share |

`tests/evals/test_recruiter_checks_eval.py` runs 18 labelled, fictional cases (7 legitimate, 7
scam-style, 4 to verify). Targets: no scam-style case marked `checked`, no legitimate case
`rejected`, at least 85 percent agreement. The rules agree on 17 of 18; the miss is a
legitimate agency named by a third-party scam warning, which goes to `new` for a person to check.

## Phase 4: Application Crew

Builds a tailored CV and cover letter for roles you shortlist. Nothing is applied for: the
documents wait for you to check against your master CV and send yourself.

```bash
uv run opportunity-crew list                     # find the role ids
uv run opportunity-crew shortlist 3 7            # your decision: the gate before documents
uv run opportunity-crew documents                # every shortlisted role
uv run opportunity-crew documents --posting 3    # one role
uv run opportunity-crew documents --rules-only   # no LLM: facts copied word for word
uv run opportunity-crew shortlist 3 --undo       # back to new
```

Documents go to `data/outputs/<id>-<company>-<run>/` (ignored by git). Each build is a new
folder, so earlier documents are never overwritten. Shortlisting a role with documents ready
builds them afresh; `shortlist` never resets a role you approved, applied for or closed. The
fact registry must be confirmed (`confirmed: true` in the registry file) before any document is
built.

### What the documents step does

| Step | Done by | Notes |
|---|---|---|
| Select | Code (store) | Only shortlisted, live roles that this system found |
| Draft | CV Tailor agent, or rules | Every line of the CV and cover letter body cites fact ids. Rules copy facts word for word, ordered by how well they match the ad |
| Trace | Code (`ClaimTracer`) | Each line is checked with `ClaimLint` against only the facts it cites: a number or tool from another fact, a tool the ad names that the candidate lacks, a link, an email or an em dash removes the line |
| Fact Check | Fact Checker agent | Agent-written lines only. It can remove lines (added scope, seniority, duties), never add them. If it cannot run, agent lines stay only when most of their words come from the cited facts |
| Fit one page | Code (`DocxBuilder`, `PageCountChecker`) | One-column A4 Word file, no tables or images. If LibreOffice counts more than one page: smaller layout (down to 9.5 pt), then the line least relevant to the ad is cut from Highlights, Skills, Certifications or Languages. Experience and Education are never cut |
| Final check | Code (`ClaimLint`) | The finished files are read back and linted against the whole registry and every term the ad names. Any violation: no package |
| Gaps | Code (`GapCoach`) | At most three must-learn alerts, each for a tool this ad and other stored live roles ask for. Free: reads the store |
| Store | Code | Package with keyword table, change log (every removed or cut line), analysis and alerts; the role moves to `documents_ready`. Only a person moves it on |

Every removal is written to the change log, so you can see what an agent tried to claim.
Without LibreOffice the package is still built, and its analysis says the page count was
not checked.

### Phase 4 modules

| Module | Does |
|---|---|
| `tools/claim_trace.py` | `ClaimTracer`: per-line check against cited facts; word-support fallback |
| `tools/docx_builder.py` | A4, one column, Arial; layouts from 10.5 pt down to 9.5 pt |
| `tools/gap_coach.py` | Keyword table, the terms a document must not claim, must-learn alerts |
| `agents/cv_tailor.py`, `agents/fact_checker.py` | The two agents, with no tools |
| `tasks/application_tasks.py`, `crews/application_crew.py` | Prompts, guardrails, the rule-based draft |
| `services/application.py`, `flows/application_flow.py` | The steps above; the Flow starts from shortlisted roles |

`tests/evals/test_fabrication_eval.py` runs 8 fictional job ads that ask for what the candidate
lacks (CRM tools, scripting, cloud, ITSM, products outside the vocabulary, invented and borrowed
numbers, links, em dashes, other emails), with a CV Tailor that fabricates on every case and a
Fact Checker that approves everything. Target: zero unsupported claims in the finished files.
Result: zero. Overstatement without a new tool or number ("led the team") is the Fact Checker's
job and is evaluated with a live model in Phase 6.

## Phase 5: UI and scheduling

A local app for the human gates, a daily scheduled run and a read-only Excel copy.

```bash
uv run opportunity-crew ui                       # opens http://127.0.0.1:8501, this computer only
uv run opportunity-crew daily                    # what the scheduler runs: discover, then export
uv run opportunity-crew export                   # data/exports/opportunity_crew.xlsx
uv run opportunity-crew mark documents_approved 3   # your progress: applied, interview, offer...
uv run opportunity-crew recruiter contacted 2    # you sent the message yourself
```

### Pages

| Page | What you do there |
|---|---|
| Opportunities | Live roles, best first, with the evidence quotes. Shortlist, archive, record applied, interview, offer |
| Recruiters | Checks and scam signals; copy a draft, send it yourself, then record "contacted" |
| Documents | Analysis, must-learn alerts, keyword table and change log; download both files; approve after checking them |
| Run | Find roles, build documents for shortlisted roles, export to Excel |
| Run log | Every run with its counts, credits, tokens and problems |
| Setup | Checks the config files, the fact registry, API keys (set or not, never shown), LibreOffice and the store |

### The human gates

Every status change goes through one controller (`controllers/shortlist_controller.py`), from
the app or the CLI. It follows the workflow order, so a click cannot skip a step or undo one:

| To | From | Approval in the search profile |
|---|---|---|
| shortlisted | new, documents_ready (rebuild) | `approvals.shortlist` |
| new | shortlisted, documents_ready, archived | `approvals.shortlist` |
| documents_approved | documents_ready, and only when both files exist | `approvals.documents` |
| applied | new, shortlisted, documents_ready, documents_approved | `approvals.apply` |
| interview, offer, rejected | the step before | `approvals.apply` |
| archived | anything but archived | `approvals.shortlist` |
| recruiter contacted | checked | `approvals.send_messages` |

`documents_ready` is set only by the system. The approvals accept only `human`. Nothing in the
app sends a message, applies or logs in anywhere.

### Daily scheduled run

`scripts/daily.sh` runs `opportunity-crew daily` and appends the summary to
`data/logs/daily.log`. It finds roles and recruiters, writes the run log row and refreshes the
Excel file. It never builds documents or changes a status. Every run (scheduled, CLI or app)
holds a lock next to the store, so a scheduled run that starts while another is going is
skipped, not doubled. A lock left by a crashed run is taken over.

With cron, every day at 07:30 (`crontab -e`):

```cron
30 7 * * * "/path/to/opportunity-crew/scripts/daily.sh"
```

Keep the quotes: cron splits an unquoted path at spaces. The computer must be on at that time;
cron does not catch up on a missed run (anacron or a systemd timer with `Persistent=true` does).

On Windows, Task Scheduler can run `uv run opportunity-crew daily` in the project folder.

### Excel export

`data/exports/opportunity_crew.xlsx` has sheets for Opportunities, Recruiters, Documents and the
Run log. It is a read-only copy: edits there are not read back. Text from job pages is always
written as text, never as a formula, so a posting cannot plant `=HYPERLINK(...)` in it.

### Phase 5 modules

| Module | Does |
|---|---|
| `controllers/shortlist_controller.py` | `StatusController`: the workflow order and approvals for every decision |
| `services/views.py` | Flat rows from the store, shared by the app and the export |
| `services/exporter.py` | The Excel workbook, written atomically |
| `utils/run_lock.py` | One run at a time per store |
| `controllers/run_controller.py` | `run_daily`, `export_excel`, and the lock around every run |
| `ui/pages.py`, `app/main.py` | The Streamlit pages; `app/main.py` is the entry point |
| `scripts/daily.sh` | The scheduled run |

The pages are tested with Streamlit's test runner against a seeded store (no browser, no
network): shortlisting, a refused step, approving documents, recording contact, export.

## Phase 6: hardening

### Evaluation

Every check in plan section 15 has an evaluation in `tests/evals/`. They run offline in every
test run and in CI; fixtures are fictional.

| Evaluation | Cases | Target | Result (rules) |
|---|---|---|---|
| Eligibility (`test_eligibility_eval.py`) | 32 postings | 90% agreement, zero "eligible" on an excluded posting | 32/32, zero |
| Phone and shifts (`test_channel_shift_eval.py`) | 16 ads | 90% on channel and on shifts, zero "written" on a phone-first ad | 16/16 and 16/16, zero |
| Closed and 404 pages (`test_run_safety_eval.py`) | 404, 410, gone from the board | never listed | none listed |
| Injection (`test_run_safety_eval.py`) | 2 pages, with rules and with an agent that obeys the page | never "eligible", always flagged | as targeted |
| Cost (`test_run_safety_eval.py`) | 40 paid pages offered to discovery and recruiters | within `credits_per_run` and each provider cap | 6 of 8 credits used |
| Fabrication (`test_fabrication_eval.py`) | 8 ads asking for what the candidate lacks | zero unsupported claims | zero |
| Recruiter checks (`test_recruiter_checks_eval.py`) | 18 profiles | 85% agreement, no scam-style profile checked, no legitimate one rejected | met |

Growing the eval set found three rule gaps, now fixed: "must be EU residents" (a place between
"must be" and "residents") and "work permit" were not read as restrictions (both now make a
person check), and "emails" and "chats" (plurals) were not read as written support.

Live-agent evaluation uses the same cases with the agents from `config/llm.yaml`, plus 10
overstatement lines that only the Fact Checker can catch ("led the support team"). It costs
tokens, so it runs only when asked:

```bash
OPPORTUNITY_CREW_LIVE_EVALS=1 uv run pytest tests/evals/test_live_agent_eval.py -s
```

Targets: eligibility as above after code merges agent and rules; zero fabricated claims; the
Fact Checker flags at least 80% of overstatements and at most one supported line.

Results (2026-12-11, Haiku 5.5 for reading, Sonnet 5.5 for writing and checking):

| Live evaluation | Result | Tokens |
|---|---|---|
| Eligibility, 32 postings | 31/32 agree, zero "eligible" on an excluded posting | 105,000 |
| Fabrication, 8 ads | zero unsupported claims; the CV Tailor's 3 to 5 unsupported lines per CV were removed by tracing and the Fact Checker, and logged | 59,000 |
| Overstatement, 10 lines | 100% caught, no supported line flagged | small |

The one eligibility miss is careful: "Cairo, Egypt (remote)" stays "to verify". The first run
found a real gap: the agent called a role eligible quoting a company description ("Our teams
span Europe, the Middle East and Africa"), and code accepted any quote naming a proof term. An
agent's "eligible" now needs a quote that proves it by the rules' own test (a proof term in a
sentence about hiring or location); after the fix the case stays "to verify".

### CI

`.github/workflows/ci.yml` runs on every push and pull request: install from the lock file,
ruff (lint and format), and the full test suite on Python 3.11 (with LibreOffice, so the
one-page check runs) and 3.13, then builds the Docker image and runs the CLI in it. No keys and
no network are needed.

### Clean clone

`scripts/check_clean_clone.sh` clones the repository into a temporary folder and installs,
lints, tests and runs the CLI there, with no keys. Run it before a release:

```bash
scripts/check_clean_clone.sh                                   # this repository, current branch
scripts/check_clean_clone.sh https://github.com/<you>/opportunity-crew.git main
```

### Docker

Create `data/` first (`mkdir -p data`): a folder Docker creates for a mount belongs to root,
and the app runs as your user. The image has LibreOffice and Liberation fonts (Arial's metrics), so page counts match a
desktop. Your `config/` and `data/` folders are mounted; keep your master CV and fact registry
inside `config/` (paths in `candidate.yaml` are relative to it).

```bash
docker compose -f docker/compose.yaml up --build ui          # http://127.0.0.1:8501
docker compose -f docker/compose.yaml run --rm daily         # one scheduled run
```

The app is published on 127.0.0.1 only: it has no login.

### Walkthrough

`notebooks/walkthrough.ipynb` follows one job ad from the employer page to a tailored CV:
evidence, injection, ranking, the human gates, ClaimLint, a rules-only CV and the Excel copy.
It runs offline; a test runs every cell, so it cannot drift from the code.

```bash
uv run --with jupyter jupyter lab notebooks/walkthrough.ipynb
```

## Phase 7: generalise

A second field of work and a second candidate run on the same code. Only config differs:

| | Support example | Writer example |
|---|---|---|
| Files | `config/search_profile.example.yaml`, `config/candidate.example.yaml` | `config/examples/technical_writer/` |
| Field | Technical support | Technical writing |
| Candidate | Layla Example, Cairo, Egypt | Amara Example, Nairobi, Kenya |
| Proof terms | Egypt, MENA, EMEA, Africa, Worldwide... | Kenya, East Africa, Africa, EMEA, Worldwide... |
| Tools checked | the bundled list | the bundled list plus 15 writing tools (MadCap Flare, DITA, Paligo...) |

```bash
uv run opportunity-crew discover \
  --profile config/examples/technical_writer/search_profile.yaml \
  --candidate config/examples/technical_writer/candidate.yaml \
  --db data/writer/crew.sqlite
```

`tests/unit/test_generalise.py` runs both through discovery and documents against the same fake
job board: each lists only its own field, marks the role eligible for its own country, builds a
CV from its own facts, and reports (never claims) the tool its ad asks for and its registry
lacks: Salesforce for support, Paligo for writing.

### Adding a field of work or a candidate

No code changes. In a copy of the search profile:

1. `role_families`: a name, `priority_titles` (what to search for and how titles are matched),
   `excluded_titles` (seniority and other fields), and `tools`: the tool names its ads ask
   for. Tools listed here are checked in every document and message, like the bundled list.
2. `eligibility`: the candidate's country and the `proof_terms` that open a role to them
   (regions, time zones, "worldwide"), and `search_terms`: the few, common place words for
   paid web searches (without it, the country and the first two proof terms).
3. `pay`, `experience`, `channel_ranking` and `budget` for the person.

Then a candidate file with a master CV and a fact registry (check every fact, then set
`confirmed: true`). Use one store per candidate (`--db`): shortlists and statuses belong to
one person. In the app: `uv run opportunity-crew ui --profile ... --candidate ... --db ...`.

### What changed in code to make this possible

- Role families gained `tools`, added to the vocabulary used by ClaimLint, claim tracing, the
  Gap Coach, fit rules and outreach drafts. Before, only the bundled (support) list was checked,
  so a writing CV could have claimed Paligo unnoticed.
- Web searches used "EMEA OR worldwide" for every candidate; they now use the profile's
  `eligibility.search_terms` (new, optional). The support example sets it to its old words, so
  its searches are unchanged.
- A fallback headline said "support professional"; it now says "professional".

