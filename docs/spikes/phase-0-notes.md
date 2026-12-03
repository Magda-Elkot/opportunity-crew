# Phase 0 spike notes (2026-12-03)

## Environment

- Python 3.12.7, uv 0.10.7, CrewAI 1.15.48 (requires Python >=3.10,<3.14).
- LibreOffice is not installed on the dev machine. `PageCountChecker` needs it for the real
  DOCX to PDF check (see Phase 1 plan).
- No LLM API key was set, so the spike's LLM step was skipped (it reports the reason).

## ATS and board endpoints (free, no key)

| Source | Endpoint | Result |
|---|---|---|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/{board}/jobs` and `/jobs/{id}` | 200. Full HTML content, `first_published`, `updated_at`, location. Unknown id returns 404, a clean "closed" signal |
| Lever | `api.lever.co/v0/postings/{company}?mode=json` | 200 for valid companies, 404 `Document not found` for unknown ones |
| Ashby | `api.ashbyhq.com/posting-api/job-board/{org}?includeCompensation=true` | 200, includes compensation and secondary locations. Large responses (3 MB for one company) |
| Workable | `apply.workable.com/api/v1/widget/accounts/{subdomain}` | 200, JSON with a `jobs` list |
| Remotive | `remotive.com/api/remote-jobs?category=...` | 200. Has `candidate_required_location` and `salary`. Terms: credit Remotive and link back, at most about 4 calls a day, jobs are delayed 24 hours |

Teamtailor was not tested; it has no documented public JSON endpoint and will go through
`PageFetchTool` if needed.

## Paid search (Firecrawl)

- One search, 3 results: 2 credits. One page scrape: 1 credit. Total: 3 credits.
- Search returned two Greenhouse URLs, which can then be verified through the free Greenhouse
  API. Design consequence: the `SearchTool` finds URLs, and the Verifier uses a free ATS API
  whenever the URL matches a known ATS, paying for a scrape only otherwise.
- The scrape came from Firecrawl's cache (`cacheState: hit`). A cached page cannot prove a
  posting is live, so `PageFetchTool` must pass `maxAge: 0` when it is used to verify status.
- The scraped Greenhouse page includes the full application form (country list, EEO text).
  The ATS API returns only the posting content, which is cleaner input for the LLM.

## One-posting pipeline

`spikes/one_posting_pipeline.py sigmacomputing 7767923003`:

- Status `live`, dates captured.
- Title says "EMEA", but the body says "We have an in-office work environment in all our offices
  in SF, NYC, London and Sydney." The deterministic rule (restriction quote wins, title words
  are not proof) gave `excluded`. This posting is a good evaluation case: the title alone would
  have misled an "EMEA means eligible" rule.
- With job id `1`: status `closed`, flow routed to the stop branch, nothing listed.

## Findings that change the build

1. Verify through free ATS APIs first; Firecrawl is for discovery and for non-ATS pages.
2. `PageFetchTool` uses `maxAge: 0` for status checks.
3. Set `CREWAI_TRACING_ENABLED=false`, or runs pause on a "View trace?" prompt.
4. Human gates are store statuses, not paused flows (decision 0001).
