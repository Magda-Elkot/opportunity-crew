#!/usr/bin/env bash
# Daily scheduled run for cron: find roles and recruiters, then refresh the Excel export.
# It never builds documents or changes a status; those wait for you.
# Output is appended to data/logs/daily.log. A run already in progress is skipped, not doubled.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/logs
UV="${UV:-$(command -v uv || echo "$HOME/.local/bin/uv")}"
{
  echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  "$UV" run --frozen opportunity-crew daily "$@"
} >> data/logs/daily.log 2>&1
