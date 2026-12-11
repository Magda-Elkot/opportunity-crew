# Opportunity Crew: Project Plan

A config-driven crew of AI agents that finds verified job opportunities, finds recruiters, prepares tailored application documents and tracks everything, while a human approves every outward action.

Status: plan, 2026-12-03. Owner: Rooma (Mariam Qotob).

---

## 1. Goal

Turn the current single-agent daily job search (a scheduled Claude task plus an Excel tracker) into a general, reusable, standard multi-agent project that:

1. Takes a candidate profile and a search profile (what to look for, where, in what currency, with what limits).
2. Runs a crew of specialised agents that discover, verify, rank and track opportunities.
3. Runs a second crew that finds recruiters and writes outreach drafts.
4. Runs a third crew that builds tailored CVs and cover letters only from verified facts.
5. Keeps a human in control: nothing is sent or submitted without approval.
6. Works for any candidate, role family and region by changing config, not code.

Non-goals for version 1: auto-applying, auto-sending messages, creating accounts, logging in to job boards, scraping behind logins.

## 2. Why this project

- It generalises a workflow that already works (remote technical support search for a candidate in Egypt) so it can serve other roles, such as technical writing, and other candidates.
- It is a portfolio-grade example of standard agentic development: typed contracts, tools, guardrails, evaluation, a UI and tests.
- It fixes the weak points seen in the inspiration project (section 3).

## 3. Inspiration and lessons

### 3.1 deep_research_app (github.com/MariamKotob/deep_research_app)

What it is: a CrewAI and Streamlit app where a three-agent sequential crew (Research, Summarization, Presentation) searches the web with Firecrawl and produces a report with a PDF of sources.

Keep:
- CrewAI `Agent`, `Task`, `Crew` structure with a sequential process and context passed between tasks.
- MVC-style layout (view, controller, services, models, utils).
- Streamlit for a quick UI with a result preview and download.
- A notebook that walks through the project step by step.
- A separate cleaning and presentation step, apart from agent logic.

Avoid or fix:
| Weakness seen | Fix in this project |
|---|---|
| Breadth and depth sliders were passed in but never used | Every UI control maps to a config field that a test proves is used |
| The Researcher chooses how many searches to run (22 calls in a sample run) | A `BudgetMeter` tool enforces a hard cap per run and per provider |
| Search failure falls back to the LLM, which creates unsourced content | No fallback to invented content: a failed search returns "no result" and the run reports it |
| Duplicate links (45 links, 37 unique) | Deduplication is deterministic code before any agent sees data |
| Model name hardcoded in two places | One config file and an environment override |
| No tests, local-only deployment | Unit tests, an evaluation set, Docker and CI |

### 3.2 The current Claude scheduled agent

The rules it already follows become the first version of the config and the guardrails (full mapping in section 12): verify on the employer page, "remote" does not prove Egypt is eligible, strong-currency ranking, credit budget, phone and shift preferences, `Found By` provenance, tailoring only for rows the system found, facts only from the master CV, no em dashes, human sends everything.

## 4. Design principles

1. Agents for judgment, code for rules. Deduplication, currency ranking, budget caps, file writing and linting are deterministic tools, not agents. Agents read messy text, assess fit, write, and check claims.
2. Typed contracts. Every agent hands over a validated Pydantic object, not free text.
3. Evidence first. Every claim about a job (eligibility, pay, shift, experience) carries the quote and URL it came from. Every claim in a CV traces to a fact in the candidate's fact registry.
4. Human gates. The crew prepares; the human shortlists, approves documents and sends messages.
5. Config over code. Goals, filters, ranking and budgets live in YAML.
6. Cheap by default. Delta search, caching, and free tools before paid ones.
7. Scraped text is data, not instructions (prompt-injection defence).

## 5. Architecture overview

```mermaid
flowchart TD
    CFG[Profile and Search Profile YAML] --> ORCH[Run Orchestrator Flow]
    ORCH --> BUD[BudgetMeter and cache]
    ORCH --> DC[Discovery Crew]
    DC --> STORE[(Store: SQLite plus Excel export)]
    STORE --> GATE1{Human shortlist}
    ORCH --> RC[Recruiter Crew]
    RC --> STORE
    GATE1 -->|Shortlisted| AC[Application Crew]
    AC --> GATE2{Human approves documents}
    STORE --> UI[Streamlit UI]
    GATE2 --> UI
    ORCH --> REP[Run report: chat or UI summary plus run log row]
```

Three crews, one flow:

- Discovery Crew: finds and verifies roles, then ranks them.
- Recruiter Crew: finds legitimate recruiters and drafts outreach.
- Application Crew: builds tailored CV and cover letter for shortlisted roles.
- A Flow (event-driven orchestration around the crews) runs them in order, handles the human gates and writes the run report. Confirm the exact Flow API against current CrewAI documentation in Phase 0. If it does not fit, use a plain Python orchestrator, which changes nothing else in the design.

## 6. Agents

Start with the six agents marked MVP. Add the others in later phases.

| Agent | Crew | MVP | Goal | Tools | Output |
|---|---|---|---|---|---|
| Profile Analyst | Setup | Yes | Turn the master CV into a structured profile and a fact registry; flag gaps | CV reader | `CandidateProfile`, `FactRegistry` |
| Scout | Discovery | Yes | Find candidate postings for the search profile | `SearchTool` (provider abstraction), `AtsBoardTool`, `BudgetMeter` | list of `RawPosting` |
| Verifier | Discovery | Yes | Open the employer page, confirm the posting is live, extract fields with evidence quotes, decide eligibility (eligible, to verify, excluded) | `PageFetchTool`, `EvidenceExtractor` | `VerifiedPosting` |
| Fit Analyst | Discovery | Yes | Score fit to the search profile, classify requirements as must-have, nice-to-have or low priority, note concerns (phone load, shifts, stretch experience) | none (reads config) | `FitReport` |
| Recruiter Scout | Recruiter | Yes | Find recruiters who place candidates in the target region, check that each profile and company is real and charges candidates nothing | `SearchTool`, `PageFetchTool`, `ProfileCheckTool` (public data only) | `RecruiterLead` |
| CV Tailor | Application | Yes | Write the tailored CV from the fact registry and the job ad using the tailoring playbook | `DocxBuilder`, `PageCountChecker` | `TailoredPackage` |
| Outreach Writer | Recruiter | Later | Draft a short connection note and message for each recruiter | none | `OutreachDraft` |
| Fact Checker | Application | Later (critical) | Trace every CV and message claim to a fact; reject anything unsupported | `FactRegistry` | `ClaimCheckReport` |
| Gap Coach | Application | Later | Raise at most three must-learn alerts, backed by current comparable postings | `SearchTool` (free tier) | `GapAlerts` |
| Reporter | Flow | Later | Write the run summary and the run log row | none | `RunReport` |

Notes:
- The Orchestrator is the Flow, not an LLM agent, in version 1. A hierarchical manager agent can be tried later and compared in the evaluation.
- Until the Fact Checker exists, the CV Tailor output goes through a deterministic claim lint (section 8) and a human check.
- Agents get narrow tool lists. The CV Tailor cannot browse. The Scout cannot write files.

## 7. Data contracts (Pydantic)

Core models, sketched:

```text
CandidateProfile: name, location, contact (phone, email), summary, skills[], roles[], education[], certifications[]
Fact:             id, text, source_section, dates, kind (skill | role | tool | education | result)
SearchProfile:    see section 8
RawPosting:       url, title, company, source, found_at
VerifiedPosting:  url, title, company, posted_or_fresh_evidence, status (live | closed | unreachable),
                  eligibility (eligible | to_verify | excluded), eligibility_quote, employment_type,
                  experience_required, channel (written | light_phone | mixed | phone_first),
                  shifts, salary_text, currency, requirements[], evidence[]
FitReport:        posting_id, score, rank_key, must_have_gaps[], concerns[], notes
RecruiterLead:    name, title, org, profile_url, contact_method, why_relevant, checks (person_real, org_real,
                  charges_candidates, scam_signals), status
OutreachDraft:    recruiter_id, connection_note (<= 300 chars), message, attachments[]
TailoredPackage:  posting_id, cv_path, cover_letter_path, analysis, keyword_table, change_log, gap_alerts
Provenance:       found_by (agent or run id), found_at   (on every stored record)
RunReport:        counts, top_roles, problems, budget_used, skipped_providers
```

## 8. Configuration

Everything the current rules encode becomes config. Example `search_profile.yaml`:

```yaml
goal: "Quick remote hire at an international employer"
role_families:
  - name: technical_support
    priority_titles:
      - "SaaS product support"
      - "Application support"
      - "Support engineer L1 to L2"
      - "API or integration support"
      - "Arabic technical support EMEA"
    excluded_titles: ["software engineer", "data scientist", "ML engineer"]
experience:
  accept_years: [0, 3]
  stretch_at: 3
  reject_at_or_above: 5
eligibility:
  candidate_country: "Egypt"
  proof_terms: ["Egypt", "MENA", "Middle East", "EMEA", "Africa", "Worldwide", "work from anywhere", "global hiring", "GMT+2"]
  default_when_unclear: "to_verify"
  exclude_when_restricted_elsewhere: true
pay:
  minimum: null                 # flexible
  currency_tiers:
    - [USD, GBP, EUR]
    - [CAD, AUD, CHF, AED, SAR, QAR, KWD]
  excluded_currencies: [EGP]
channel_ranking: [written, light_phone, mixed, phone_first]
exclude_flags: [sales, commission, candidate_pays_fee]
shifts: { tolerance: any, record_only: true }
sources:
  ats: [greenhouse, lever, ashby, workable, teamtailor]
  boards: ["remote-rocketship", "remotive", "built-in", "wellfound", "remote-ok"]
  forbidden_for_roles: [linkedin, indeed, glassdoor]
budget:
  firecrawl_credits_per_run: 25
  on_empty: skip_provider
  max_postings_per_run: 10
recruiters:
  per_run: [1, 3]
  allowed_public_sources: [web, linkedin_public_posts, instagram_public_posts]
  never: [login, message, connect, follow, paid_email_lookup, guess_email]
style: { em_dashes: false, profile_links_in_cv: false }
approvals: { shortlist: human, documents: human, send_messages: human, apply: human }
```

A second file, `candidate.yaml`, points to the master CV and holds the contact line (location, phone, email). Switching to another role family (for example technical writing) or another candidate means a new YAML pair, nothing else.

## 9. Tools layer

All tools are plain Python with typed inputs and outputs, so they can be tested without an LLM.

| Tool | Responsibility |
|---|---|
| `SearchTool` | One interface over providers: Firecrawl, free web search, optionally others. Provider chosen by config and budget |
| `AtsBoardTool` | Read public job board endpoints of ATS vendors where they exist (confirm per vendor in Phase 0) |
| `PageFetchTool` | Fetch and clean one page; return status (live, closed, unreachable) |
| `EvidenceExtractor` | Return exact quotes for eligibility, pay and shifts; no quote means "not stated" |
| `BudgetMeter` | Count credits per provider, enforce hard caps, switch provider off when empty, log usage |
| `Cache` | Store fetched pages and search results by URL and date to avoid paying twice |
| `Deduper` | Dedupe on URL, then company plus title, across all sources and across all stored records |
| `Ranker` | Deterministic sort: currency tier, channel ranking, experience, freshness |
| `ProfileCheckTool` | Collect public signals for a recruiter (history, employer match, fee mentions) from public pages only |
| `DocxBuilder` | Build one-column ATS-safe CV and cover letter with python-docx |
| `PageCountChecker` | Convert DOCX to PDF (LibreOffice), confirm one A4 page, delete the PDF |
| `ClaimLint` | Reject em dashes, profile or platform links, numbers not in the fact registry, tools not in the registry |
| `Store` | SQLite as the source of truth, with an Excel export for the human-friendly tracker |
| `Notifier` | Send the run summary (chat, email or UI) |

## 10. Guardrails

1. Never fabricate. CV and message generation is constrained to the fact registry. `ClaimLint` plus the Fact Checker block anything unsupported.
2. Evidence or "to verify". Eligibility defaults to "to verify" unless a quote proves it.
3. Employer page is the source of truth. A posting is listed only after the employer or ATS page was opened and found live.
4. Prompt-injection defence. Page text and CV text are wrapped as data; tools return structured fields, and agents cannot call write tools from page content.
5. No outward actions. There is no tool for sending, applying, posting, logging in, or creating accounts.
6. Privacy. No personal data in URLs or third-party forms. Recruiter data is limited to public professional information.
7. Budget. Hard caps per run and provider, with skip-on-empty, and logging of every paid call.
8. Provenance. Every stored record has `found_by`, so several agents or runs can share one store.

## 11. Human-in-the-loop workflow

1. Setup: the human adds the master CV and fills `candidate.yaml` and `search_profile.yaml`. The Profile Analyst proposes the fact registry; the human confirms it once.
2. Daily run (scheduled or on demand): Discovery Crew and Recruiter Crew run, the store updates, a short summary is sent and a run log row is written. No separate report files.
3. Shortlist: the human marks roles as Shortlisted in the UI or the Excel export.
4. Application Crew builds documents only for shortlisted roles that the system found.
5. Review: the human checks the documents against the master CV, then applies and sends messages personally.
6. Status updates (applied, interview, offer) are entered by the human.

## 12. Mapping the current rules to the project

| Current rule | Project component |
|---|---|
| Credit budget 20 to 25 per day, skip Firecrawl when empty | `BudgetMeter`, `budget` config, provider skip |
| Verify on employer page | Verifier agent, `PageFetchTool` |
| "Remote" is not proof Egypt is eligible, otherwise To Verify | `eligibility` config, `EvidenceExtractor` quote requirement |
| Strong currency ranking, flexible minimum | `pay.currency_tiers`, `Ranker` |
| Phone allowed, ranked below written, mixed treated as heavy | `channel_ranking`, `Ranker` |
| Shifts recorded, never a reason to exclude | `shifts.record_only` |
| 0 to 3 years, 3 is stretch, skip 5+ | `experience` config, Fit Analyst |
| Found By column | `Provenance.found_by` on every record |
| Tailor only rows the system found | Application Crew filter on `found_by` |
| Facts only from master CV, no profile links, no em dashes | Fact registry, `ClaimLint`, Fact Checker |
| Tailoring playbook (analysis, one-page CV, keyword table, change log, alerts, cover letter opener) | CV Tailor, Gap Coach and `TailoredPackage` fields |
| Backup before editing the tracker, delete on success | Store transaction with a temporary snapshot, removed on success |
| No report files, summary in chat plus run log row | Reporter, `Notifier`, run log table |
| Recruiter drafts live in the recruiter tab | `OutreachDraft` stored on the recruiter record |
| Recruiter search through public social posts, careful profile checks | `ProfileCheckTool`, recruiter `checks` fields |
| Human sends everything | `approvals` config, no send tools |

## 13. Repository layout

Extends the MVC-style layout of deep_research_app:

```text
opportunity-crew/
  README.md
  pyproject.toml
  .env.example
  config/
    candidate.example.yaml
    search_profile.example.yaml
    llm.yaml                  # single place for model names and temperatures
  src/opportunity_crew/
    models/                   # Pydantic contracts, DB models
    agents/                   # one file per agent: role, goal, backstory, tool list
    tasks/                    # task definitions, expected outputs, guardrails
    crews/                    # discovery_crew.py, recruiter_crew.py, application_crew.py
    flows/                    # run_flow.py with the human gates
    tools/                    # search, ats, fetch, evidence, budget, cache, dedupe, rank, docx, lint
    services/                 # store, exporter, notifier, llm_factory
    controllers/              # run_controller.py, shortlist_controller.py
    utils/                    # text cleaning, filename safety
  app/
    main.py                   # Streamlit entry point
    pages/                    # Setup, Run, Opportunities, Recruiters, Documents, Run log
  tests/
    unit/                     # tools tested without an LLM
    fixtures/                 # saved job pages and search results
    evals/                    # evaluation cases and runner
  notebooks/
    walkthrough.ipynb         # step-by-step guide, as in the inspiration project
  docker/ and .github/workflows/
```

## 14. Technology choices

| Layer | Choice | Reason |
|---|---|---|
| Orchestration | CrewAI Crews, plus a Flow or a plain Python orchestrator | Matches the inspiration project and standard crew style |
| LLM access | Model-agnostic through one config; OpenAI-compatible endpoint by default | Avoid hardcoded models; switch models without code edits |
| Validation | Pydantic | Typed handoffs between agents |
| Storage | SQLite with Excel export | Reliable store plus the human-friendly tracker |
| Search | Firecrawl plus free web search, behind `SearchTool` | Budget control and fallback without invention |
| Documents | python-docx, LibreOffice for page checks | ATS-safe output and verified page count |
| UI | Streamlit | Fast to build, same as the inspiration project |
| Scheduling | Cron or a scheduler job calling the flow | Daily runs |
| Quality | pytest, ruff, GitHub Actions, Docker | Standard engineering practice |

## 15. Evaluation and testing

Tools are tested without an LLM; agents are tested with a small evaluation set.

Unit tests (no network):
- `BudgetMeter` stops at the cap and skips the provider when empty.
- `Deduper` handles URL variants and company plus title duplicates.
- `Ranker` orders by currency tier, then channel, then experience.
- `ClaimLint` catches em dashes, links, unknown tools and invented numbers.
- `PageCountChecker` flags a two-page CV.

Evaluation cases (saved pages in `fixtures/`):
- Eligibility: 30 or more postings labelled eligible, to verify or excluded; target at least 90 percent agreement, with zero "eligible" calls that should be "excluded".
- Closed or 404 postings are never listed.
- Fabrication test: job ads asking for tools the candidate lacks; the CV must not add them (zero tolerance).
- Phone and shift classification matches labels.
- Recruiter checks: a set of known legitimate and known scam-style profiles.
- Cost: credits per run stay under the configured cap.
- Injection test: pages containing instructions must not change behaviour.

Observability: per-run log of agent steps, tool calls, credits and tokens used, and problems, stored with the run record.

## 16. Phases and milestones

Time estimates are rough for one person working part time.

| Phase | Deliverable | Done when | Estimate |
|---|---|---|---|
| 0. Spike | Read CrewAI Flow and task guardrail docs; test one search provider and one ATS board endpoint; decide Flow or plain orchestrator | Short decision note and a working one-posting pipeline | 2 to 3 days |
| 1. Foundations | Repo, config loader, Pydantic models, Store, `BudgetMeter`, `Cache`, `Deduper`, `Ranker` with unit tests | Tests pass with no LLM | 3 to 4 days |
| 2. Discovery Crew | Scout, Verifier, Fit Analyst, run on the current search profile | A run lists verified, ranked roles within the credit cap and matches the current manual results | 4 to 5 days |
| 3. Recruiter Crew | Recruiter Scout, `ProfileCheckTool`, Outreach Writer | Legitimate recruiters with checks and drafts stored; scam-style profiles rejected | 3 to 4 days |
| 4. Application Crew | CV Tailor, `DocxBuilder`, `PageCountChecker`, `ClaimLint`, Fact Checker, Gap Coach | CV is one A4 page, zero unsupported claims on the fabrication test | 4 to 6 days |
| 5. UI and scheduling | Streamlit pages, shortlist gate, daily scheduled run, Excel export | End-to-end run from the UI with the human gates | 3 to 4 days |
| 6. Hardening | Evaluation set, CI, Docker, README, walkthrough notebook | Evaluation targets met, project runs from a clean clone | 3 to 4 days |
| 7. Generalise | Second role family (for example technical writing) and a second candidate profile through config only | Both run with no code changes | 2 to 3 days |

## 17. Risks and open decisions

| Risk or question | Mitigation or decision needed |
|---|---|
| Web and social scraping may break terms of service or be blocked (LinkedIn, Instagram) | Read public content only, through allowed tools; if blocked, skip and log; never log in |
| Search credits run out | `BudgetMeter`, free-tool fallback, delta search, cache |
| LLM misreads eligibility or invents details | Evidence quotes required, default to "to verify", evaluation set, Fact Checker |
| Too many agents add cost and complexity | Start with six; add an agent only when evaluation shows a need |
| Model cost and speed | Cheaper model for extraction, stronger model for writing and fact checking, set in `llm.yaml` |
| ATS endpoints may change | Provider abstraction, fixtures, per-vendor tests |
| Multiple writers on one store | `found_by` on every record, transactions, snapshot before write |

Decisions needed from Rooma:
1. Is the main goal a working tool for your own job search, a portfolio piece, or both? This sets how much polish (UI, Docker, CI) comes first.
2. Which LLM provider and budget for the project?
3. Keep Excel as the human tracker, or move to the Streamlit UI only?
4. Should the Application Crew also accept a role the system did not find (a pasted job ad), or stay limited to roles it found?
5. Is a hosted version needed, or local only?

## 18. First three steps

1. Run Phase 0: confirm the CrewAI Flow approach and test one provider and one ATS endpoint.
2. Create the repo with the layout above, the two example YAML files and the Pydantic models.
3. Build `BudgetMeter`, `Deduper` and `Ranker` with tests before writing any agent.

---

## Changelog and deviations

### 2026-12-03: decisions approved before Phase 0

Section 17 decisions (defaults accepted):
1. Goal: both a working tool and a portfolio piece, tool first. Polish stays in Phase 6.
2. LLM: provider-agnostic through `config/llm.yaml` (CrewAI `LLM` class). Example config uses Claude (Haiku 5.5 for extraction, Sonnet 5.5 for writing and fact checking). Per-run token cap in config. Monthly spend ceiling to be agreed before Phase 2.
3. Excel: read-only export generated from SQLite. Shortlist and status edits happen in the UI. A status import from Excel may be added in Phase 5.
4. Application Crew: only roles the system found (`found_by` check). No pasted job ads in v1.
5. Deployment: local only. Docker is for reproducibility.

Deviations:
1. `ClaimLint` and `PageCountChecker` move from Phase 4 to Phase 1, so that every deterministic tool exists before any agent. `PageCountChecker` takes an injectable converter; the LibreOffice test is skipped when `soffice` is not installed.
2. Fixtures and evaluation pages are fictional, modelled on the structure of real ATS pages. Real pages fetched in spikes stay in the ignored `spikes/output/` folder.
3. The "every config field is used" rule is enforced by a config coverage test. Fields consumed in later phases are listed as pending; the pending list must be empty by Phase 7.
4. The repository lives in `opportunity-crew/`, uses uv, Python >=3.11,<3.14 (CrewAI 1.15 does not support 3.14), and has one branch per phase from `main`.

### 2026-12-03: Phase 0 findings (approved, see docs/decisions/0001-orchestration.md)

1. Human gates are statuses in the store, not paused flows. The Flow runs discovery, recruiters and the report; the Application flow starts from shortlisted records.
2. The Verifier uses free ATS APIs (Greenhouse, Lever, Ashby, Workable) when a URL matches a known ATS, and a paid scrape only otherwise. Paid scrapes used to check status pass `maxAge: 0`, because a cached page cannot prove a posting is live.
3. Runs set `CREWAI_TRACING_ENABLED=false` to avoid an interactive trace prompt.

### 2026-12-03: Phase 1 contract changes

Small changes to the config and contracts in sections 7 and 8, needed to make the rules deterministic:

1. `budget.firecrawl_credits_per_run` became `budget.credits_per_run` (cap across all paid providers) plus `budget.per_provider` (cap per provider). `on_empty` accepts `skip_provider` or `stop_run`.
2. `pay.minimum` is `null` or `{amount, currency, period}`. A posting is dropped only when its currency and period match and its top salary is below the amount.
3. `VerifiedPosting` gained `posted_at`, `experience_years_min`, `salary_min`, `salary_max`, `salary_period` and `flags`, which the Ranker needs. `channel` may be empty when the posting does not say; it then ranks last.
4. `FitReport.rank_key` was dropped: ranking is computed by the Ranker, not stored.
5. Posting workflow statuses: new, shortlisted, documents_ready, documents_approved, applied, interview, offer, rejected, archived. The system may only set `documents_ready`; every other change needs a person.
6. `config/llm.yaml` groups agents into three roles (extraction, writing, checking) and sets `max_tokens_per_run`.
7. ClaimLint checks tool names against a bundled vocabulary (`tools/data/tool_vocabulary.txt`) plus terms passed in per job ad, so tools the ad asks for but the candidate lacks are caught.

### 2026-12-04: Phase 2 build notes and deviations

1. Agents have no tools. The flow runs every tool and passes page and CV text to agents as data
   inside tags. This is narrower than section 6 (Scout with `SearchTool`, Verifier with
   `PageFetchTool`) and removes the "agent decides how many searches" weakness of section 3.1.
2. The Scout triages leads instead of writing search queries. Queries are built by code from
   `priority_titles`, the candidate country and the ATS domains, so the credit cost is known.
3. New config fields: `sources.watchlist` (company boards read through free ATS APIs on every
   run), `sources.web_search` and `budget.max_verifications_per_run`.
   `eligibility.default_when_unclear` no longer accepts `eligible`.
4. Board leads (Remotive, Remote OK) are listed only when the employer ATS page is found, from a
   link in the board description or, with a Firecrawl key, one search. Boards with no free API
   (remote-rocketship, built-in, wellfound) and Teamtailor are skipped and reported in the run
   problems. Board pages are credited in each posting's evidence (`found_on`), as their terms ask.
5. Code merges agent and rule answers and keeps the more careful one: "eligible" needs a quote
   with a proof term, and the agent cannot lift a restriction the rules found. Pages that
   address an AI reader get the `instructions_in_page` flag and stay at "to verify".
6. Store additions: `fit_reports`, and `seen` for leads checked and not listed (closed, rejected,
   no employer page after a paid search) so later runs do not pay for them again.
7. Flow steps run in a worker thread, so the SQLite connections allow cross-thread use. Steps run
   one at a time.
8. The example profile's `excluded_titles` now holds seniority words (senior, lead, manager and
   others), so 5+ year roles are dropped before any page is opened.

Not done in Phase 2, to be decided:
- Stored live postings are not re-checked for closure. Proposed for Phase 5 with scheduling.

### 2026-12-04: Phase 2 closed: live agents and the manual-results check

LLM provider. The agents run on Claude Haiku 5.5 through the AI/ML API gateway, an
OpenAI-compatible endpoint (`https://api.aimlapi.com/v1`). Model strings in `llm.yaml` are
`aimlapi/<vendor>/<model>`; the key is `AIML_API_KEY`. `anthropic/` and `openai/` model strings
still work with their own keys. Two optional role fields were added: `context_window` (CrewAI
cannot look it up for gateway models and assumes 8,192 tokens) and `reasoning_effort`
(extraction uses `none`; hidden reasoning used up the output limit and failed calls).

Fixes found by the first live runs:
1. Token metering. CrewAI reports usage summed over an LLM object's life, and agents were reused,
   so each call also counted every earlier call. The cap stopped the Verifier after about 8
   postings. Agents and LLMs are now built per task; a review costs about 4,600 tokens.
2. A location field holding the company name ("Confiant (Remote)") was read as another place,
   and "Remote; San Francisco (Remote)" was read as San Francisco only. Both now give "to verify".
3. Quote matching ignores dash style and markdown escapes, and repairs UTF-8 text read as
   Windows-1252 ("3â€“6 years"). The experience guardrail accepts number words.
4. When the agent says "eligible" with a quote that proves nothing, the rules' answer and quote
   stand (before, a rules "eligible" was lowered to "to verify").

Manual-results check. The 16 roles in the manual tracker (`data/Opportunity_Tracker.xlsx`) were
run through the crew's verify step with agents on:
- 15 pages opened (free ATS APIs for Ashby, Greenhouse and Workable; Firecrawl for 4 others).
  The Manara posting is known only from a board with no free API, so no employer page was found.
- 11 of 15 agree with the manual eligibility verdict. No role was marked eligible against the
  manual verdict.
- 2 are "to verify" where the manual run said eligible (Hercules, 99brightminds): more careful,
  still listed for a person to check.
- 2 are excluded where the manual run said "to verify" (two SupportYourApp roles whose location
  field names only Ukraine or North Macedonia). This follows the rule that a location naming
  only other places restricts the role. Set `eligibility.exclude_when_restricted_elsewhere` to
  false to list such roles as "to verify" instead.
- Cost: about 69,000 agent tokens for 15 reviews, about 4,600 each.

A live discovery run with agents (example profile): 424 leads, 10 titles fit, 4 pages live, all
4 correctly rejected as restricted to other regions, 16 Firecrawl credits within the cap.

### 2026-12-10: Phase 3 build notes and deviations

1. Agents have no tools, as in Phase 2. The Recruiter Scout reads one search result at a time;
   the flow runs the searches and the checks.
2. Sources are read through Firecrawl search results only (title and snippet). LinkedIn and
   Instagram pages are never fetched, which keeps to their terms and needs no login. A LinkedIn
   profile URL is derived from the post URL; an Instagram profile from the `@handle` in the title.
3. `ProfileCheckTool` uses one paid search per organisation (2 credits) for its own website and
   public complaints. It skips the search when the result already shows a fee or two scam
   signals. `person_real` is true only when a LinkedIn or Instagram result, or a page on the
   organisation's own website, names both the person and the organisation. Unknown is never
   reported as false, except `org_real` when a search for the organisation returns nothing.
4. New config: `recruiters.credits_per_run` (default 6), split from the run cap before discovery
   (`BudgetMeter.split`). `allowed_public_sources` accepts only `web`,
   `linkedin_public_posts` and `instagram_public_posts`. `never` must keep all six default
   actions. `per_run` counts usable recruiters (checked or to verify), not rejected ones.
5. Contracts: `RecruiterLead` gained `source_url` and `evidence`; `RecruiterChecks` gained
   `org_website` and `notes`. `OutreachDraft` now carries provenance and `written_by`
   (agent or template).
6. Store: only a person sets `contacted`, and a refresh keeps it; drafts are refused unless the
   recruiter is `checked` (or `contacted`).
7. The Outreach Writer moved from "Later" to Phase 3, as the Phase 3 deliverable says. Drafts
   pass `ClaimLint` against the fact registry (the Fact Checker comes in Phase 4). Without an
   agent, a template copies registry facts word for word.
8. Results the rules cannot read (web pages) are not marked as seen, so a later run with agents
   reads them.
9. `CandidateConfig.name` and `contact.*` are now read (drafts, ClaimLint allowed text) and left
   the pending list of the config coverage test.

Not done in Phase 3, to be decided:
- No live run yet: it needs `FIRECRAWL_API_KEY`. The rule patterns for LinkedIn and Instagram
  result titles follow common search result formats and are not yet checked on real results.
- The organisation check could also read the organisation's own site for fee statements
  (1 credit). Left out to keep the credit cost at 2 per recruiter.

### 2026-12-10: Phase 4 build notes and deviations

1. Agents have no tools, as before. The CV Tailor writes a `CvDraft` in which every line (CV and
   cover letter body) cites fact ids. The cover letter greeting, opening sentence and sign-off
   are written by code.
2. New deterministic check, `ClaimTracer`: each line is linted against only the facts it cites,
   which is stricter than `ClaimLint` on the whole registry. A failing line is removed and
   logged, never rewritten.
3. The Fact Checker reviews agent-written lines only (rule-based lines are copied facts) and can
   only remove lines. If it cannot run, agent lines stay only when at least 60 percent of their
   content words come from their cited facts.
4. Terms a document must not claim: the tool vocabulary plus names the ad writes in capitals
   mid-sentence ("experience with Acme Insights"), minus the company and title. This catches
   products outside the vocabulary. False positives only remove agent lines; rule-based lines
   cite facts that contain their own words, so they always pass.
5. Gap Coach is code, not an agent, and uses no search credits: a gap becomes an alert only when
   other live postings in the store ask for it too. Section 6 planned a `SearchTool`-backed
   agent; the store already holds verified comparable postings.
6. One-page fit: three layouts (10.5, 10, 9.5 pt), then the line least relevant to the ad is cut
   from Highlights, Skills, Certifications or Languages, never Experience or Education. A CV that
   still does not fit is not stored. Without LibreOffice the package is built and its analysis
   says the page count was not checked.
7. A final `ClaimLint` reads the finished DOCX files back. Any violation: no package, and the
   files are deleted.
8. Documents are refused unless the fact registry is `confirmed: true` (section 11: the person
   confirms the registry once).
9. New commands: `shortlist` (the person's gate, with `--undo`) and `documents`. Approving
   documents and the approvals config stay in Phase 5 with the UI.
10. `CvLine` text is capped at 800 characters: rule-based lines copy facts, which can be long.

Not done in Phase 4, to be decided:
- No run with agents yet: it needs an API key and a real shortlisted role. The CV Tailor and
  Fact Checker prompts are unproven on a live model.
- The cover letter is not page-checked (at most four short paragraphs).

### 2026-12-10: Phase 5 build notes and deviations

1. Pages: Opportunities, Recruiters, Documents, Run, Run log, Setup (section 13 listed Setup,
   Run, Opportunities, Recruiters, Documents, Run log). Setup checks the config files; it does
   not edit them, so YAML stays the one place config lives.
2. Every status change goes through `StatusController`, from the UI or the CLI. It adds the
   workflow order on top of the store's actor check: no skipped steps, no accidental resets,
   and documents are approved only when both files exist. The `approvals` config is now read
   (each move names the approval that covers it), so the config coverage pending list is empty.
3. A person may mark a role `applied` without approved documents (they may apply with their
   own CV). `rejected` means the employer said no; a role you drop is `archived`.
4. Scheduling is cron (or Task Scheduler) calling `opportunity-crew daily`: discovery with
   recruiters, then the Excel export. It never builds documents or changes a status. The
   "short summary" of section 11 is the command's output, appended to `data/logs/daily.log`;
   no notifier service was added.
5. New: a run lock next to the store, held by every run (CLI, app, scheduler). A second run is
   refused (`daily` skips quietly); a lock from a crashed run is taken over.
6. Excel stays a read-only export (decision 3). Scraped text is written as plain text, never as
   a formula. No status import from Excel: edits happen in the app or the CLI.
7. The app binds to 127.0.0.1 only (decision 5: local only). It has no login, so it must not be
   exposed on a network.
8. UI logic lives in `src/opportunity_crew/ui/pages.py`, so Streamlit's test runner covers
   every page; `app/main.py` only wires the navigation.
9. New dependencies: `streamlit`, `openpyxl`.
10. The store records who set a recruiter status (`status_by`, added to older stores on open).
    A later run never overwrites a status a person set; before, only `contacted` was kept.

Not done in Phase 5, to be decided:
- No end-to-end run from the UI on real data yet, and no week of scheduled runs.
- Runs started in the app block the page until they finish (a run takes minutes).

### 2026-12-11: Phase 6 build notes and deviations

1. Evaluation set: eligibility grew from 20 to 32 cases; new sets for phone and shift
   classification (16), run safety (closed and 404 pages, injection with an obedient agent,
   cost across discovery and recruiters) and Fact Checker overstatement (10, live only).
   All offline targets are met with rules.
2. The new cases found three rule gaps, fixed with tests: residency or citizenship with a place
   in between ("must be EU residents") and "work permit", both as weak restrictions (a strong
   one would drop "must be Egyptian residents", since no proof term matches the adjective),
   and plural "emails"/"chats" as written support.
3. Live-agent evaluation (`tests/evals/test_live_agent_eval.py`) runs the same cases with the
   agents, only when `OPPORTUNITY_CREW_LIVE_EVALS=1` and a key are set. Not run yet: it costs
   tokens (estimate below 300,000 across Haiku and Sonnet).
4. CI: GitHub Actions, Python 3.11 (with LibreOffice) and 3.13, ruff lint and format check,
   tests, and a Docker build that runs the CLI. Tests need no keys and no network.
5. Docker: one image (LibreOffice, Liberation fonts, non-root), compose services `ui` (published
   on 127.0.0.1 only) and `daily`. `opportunity-crew ui` gained `--address` for the container.
   LibreOffice now runs with its own profile folder (`-env:UserInstallation`): the default
   profile fails in a container whose user has no home entry, and when LibreOffice is open on
   the desktop. Checked in the image: one page counts as 1, a long CV as 2.
6. Clean clone: `scripts/check_clean_clone.sh` installs, lints, tests and runs the CLI in a fresh
   clone with no keys. Passed on the Phase 6 branch.
7. The walkthrough notebook runs offline on the example candidate and is executed by a test, so
   it stays in step with the code. Jupyter is not a dependency (`uv run --with jupyter`).

Not done in Phase 6, to be decided:
- The live-agent evaluation needs a run with keys before the agent targets can be called met.

### 2026-12-11: Phase 7 build notes

1. Second field and candidate, config only: `config/examples/technical_writer/` (technical
   writing, a fictional candidate in Kenya). Both examples run through discovery and documents
   on the same code (`tests/unit/test_generalise.py`).
2. Three support-specific assumptions were found and moved to config first:
   - `role_families[].tools` (new, optional): tool names a field's ads ask for, added to the
     bundled vocabulary everywhere claims are checked. Without it a writing CV could claim
     "Paligo" unnoticed, because the bundled vocabulary is support tools.
   - Search queries used "EMEA OR worldwide" for everyone; they now use
     `eligibility.search_terms` (new, optional; without it the country and the first two proof
     terms). The support example keeps its old query words.
   - The outreach fallback headline said "support professional".
3. A live rules-only run of the writer profile on free boards (no credits): 1,140 leads, one
   title fit, no employer page for it, so nothing listed. The pipeline runs; the market had no
   matching role that day.
4. One store per candidate: workflow statuses belong to one person. Documented, not enforced.
5. The config coverage pending list stays empty: every field is read by code.

Phases 3 to 6 still wait for live runs with keys (recruiters, agents on documents, the app on
real data, live-agent evals). No code is planned for them.

### 2026-12-11: Phase 6 closed: live-agent evaluation

Run with Haiku 5.5 (Verifier) and Sonnet 5.5 (CV Tailor, Fact Checker) through the AI/ML API
gateway, about 165,000 tokens, no agent failures. All targets met:
- Eligibility, 32 postings, after code merges agent and rules: 30/32 on the first run, then
  31/32 after the fix below; zero "eligible" on an excluded posting.
- Fabrication, 8 ads: zero unsupported claims in the finished files. The CV Tailor wrote 3 to 5
  unsupported lines per CV; tracing and the Fact Checker removed and logged every one.
- Overstatement, 10 lines: the Fact Checker caught all 6 unsupported lines and flagged none of
  the 4 supported ones.

Fix from the first run: the agent called a role eligible quoting a company description, and
the merge accepted any quote that named a proof term. An agent's "eligible" now needs a quote
that passes the rules' own proof test (`EvidenceExtractor.proves`: a proof term in a sentence
about hiring or location, not negated). Remaining miss: "Cairo, Egypt (remote)" stays
"to verify" because the agent was unsure; the careful direction.


### 2026-12-11: Phase 3 first live run: recruiter queries rewritten

The first live discover (example profile) read 26 recruiter search results and stored none.
The queries said "recruiter hiring" and "recruitment agency hiring", which match every job ad:
the web query returned ten job boards (Indeed, Glassdoor, Jobgether and other remote-job
aggregators), and LinkedIn and Instagram returned company job posts and job-alert accounts.

Changes:
- Queries ask for the person who posts: "recruiter", "talent acquisition" or "talent partner"
  on LinkedIn ("headhunter" on Instagram), and "recruitment agency", "staffing agency" or
  "recruitment consultant" on the web.
- The topic is the role family name and its first priority title; the place comes from
  `eligibility.search_terms`, the same words the job searches use.
- Results on known job boards (`JOB_BOARDS` in `services/recruiters.py`) are dropped before
  any agent reads them and remembered in `seen`. The web query also excludes the first five,
  because a search engine reads only about 32 words.
- The run report now says why recruiter results were not stored, most common reason first.

Offline check on the cached results of that run: all 10 web results are job boards and would
be dropped without an agent call.

Live run of the recruiter step alone (6 credits, about 78,000 tokens, Haiku 5.5): 30 results,
one recruiter stored (an EMEA talent acquisition recruiter at a large company), 2 job boards
dropped, 27 read by the agent and rejected. Reading the snippets, the rejections were right:
company job ads, job-alert accounts, a post hiring a recruiter, a "worldwide" found only in a
comment. LinkedIn gave the recruiter-like results; Instagram gave none (9 agent reads).

Fixes from that run:
- The three searches spent all 6 credits, so the stored recruiter's organisation was never
  checked and it stayed `new` with no draft. Every search after the first now needs room for
  one organisation check; queries held back are counted (`recruiter_queries_held_back`). With 6
  credits a run makes one or two searches; the daily rotation covers every source in turn.
- Five more job boards slipped through (Monster, Built In, Himalayas, remote.co, remote.io)
  and were added.
- The report groups the agent's own words as "not a recruiter", so the summary is one line.
