# 0001: Orchestration with a CrewAI Flow, human gates as store state

Status: proposed (awaiting approval), 2026-12-03

## Context

The plan (section 5) asks for a Flow that runs the three crews in order, handles two human gates
(shortlist, document approval) and writes a run report. The fallback is a plain Python
orchestrator. Docs checked on 2026-12-03 against CrewAI 1.15.48 (PyPI latest, Python >=3.10,<3.14):

- Flows: `@start`, `@listen`, `@router`, `or_`, `and_`; typed state with `Flow[MyState]`
  (Pydantic); `kickoff(inputs=...)` fills state fields; `flow.usage_metrics` totals tokens.
- `@persist` saves state to SQLite and resumes with `kickoff(inputs={"id": ...})`.
- `@human_feedback` (CrewAI 1.8+) pauses a flow for a person. Blocking mode reads the console.
  Non-blocking mode raises `HumanFeedbackPending` and resumes with `Flow.from_pending(id).resume(...)`.
- Task guardrails: a function `(TaskOutput) -> (bool, Any)`, retried up to
  `guardrail_max_retries` (default 3); `guardrails=[...]` chains several.
- Structured output: `output_pydantic=Model` on a Task, read as `task.output.pydantic`;
  `Agent.kickoff(prompt, response_format=Model)` for a single agent.
- LLM: `LLM(model="provider/model-id", temperature=..., max_tokens=...)`. OpenAI, Anthropic,
  Gemini, Azure and Bedrock use native SDKs; other providers need the `litellm` extra.

The spike (`spikes/one_posting_pipeline.py`) ran a Flow with typed state, a router and listeners
on one live and one closed Greenhouse posting. It behaved as documented.

## Decision

1. Use a CrewAI Flow per run (`flows/run_flow.py`): discovery, recruiters, report. Deterministic
   steps (dedupe, rank, budget, store writes) are plain methods in the flow, not agents.
2. Do not use `@human_feedback` for the two gates. Shortlisting and document approval happen in
   the UI hours or days after a run, so the gates are a status field in the SQLite store
   (`shortlisted`, `documents_approved`). The Application flow starts only for postings whose
   status is `shortlisted` and whose `found_by` is this system.
3. Keep the flow thin: each step calls a service or crew function that has no Flow imports.
   A run controller is the only caller. Swapping to a plain Python orchestrator means
   rewriting one file.
4. Set `CREWAI_TRACING_ENABLED=false` in the run entry point. Without it, CrewAI asks an
   interactive "View trace?" question with a 20 second timeout on first runs.
5. Agents return Pydantic objects through `output_pydantic`, with function guardrails for the
   deterministic checks (evidence quote present, claim lint).

## Consequences

- Gate state is visible in the store, the UI and the Excel export, and survives restarts
  without relying on flow persistence.
- We depend on CrewAI 1.x Flow decorators. The version is pinned to `>=1.15,<2`.
- A paused, resumable flow is not needed in v1. If it is later, `@human_feedback` with a
  custom provider is the documented path.
