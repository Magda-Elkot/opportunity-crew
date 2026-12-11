#!/usr/bin/env bash
# Phase 6 "done when": the project runs from a clean clone.
# Clones a repository and ref into a temporary folder, then installs, lints, tests and runs
# the CLI offline there. Nothing from this checkout (.env, data/, .venv) is used.
#   scripts/check_clean_clone.sh                       # this repository, current branch
#   scripts/check_clean_clone.sh <git url> <branch>
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
repo="${1:-$here}"
ref="${2:-$(git -C "$here" rev-parse --abbrev-ref HEAD)}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
echo "Cloning $repo ($ref) into $tmp"
git clone --quiet --depth 1 --branch "$ref" "$repo" "$tmp/repo" 2>/dev/null \
  || git clone --quiet --branch "$ref" "$repo" "$tmp/repo"
cd "$tmp/repo"
export UV_PROJECT_ENVIRONMENT="$tmp/venv" CREWAI_TRACING_ENABLED=false
env -u AIML_API_KEY -u ANTHROPIC_API_KEY -u OPENAI_API_KEY -u FIRECRAWL_API_KEY bash -euo pipefail -c '
  uv sync --frozen --quiet
  uv run ruff check src tests app
  uv run ruff format --check src tests app
  uv run pytest -q
  uv run opportunity-crew --help > /dev/null
  db="$(mktemp -d)/crew.sqlite"
  uv run python -c "import sys; from opportunity_crew.services.store import Store; Store(sys.argv[1]).close()" "$db"
  uv run opportunity-crew export --db "$db"
'
echo "Clean clone OK: install, lint, tests and CLI all pass."
