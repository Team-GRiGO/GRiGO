#!/usr/bin/env bash
# Disposable demo only. Run from the unpacked archive directory.
set -eu
if [ -z "${OPENAI_API_KEY:-}" ]; then
  echo 'OPENAI_API_KEY is required in the current shell.' >&2
  exit 1
fi
export GRIGO_ROLE=all
export GRIGO_AI_MODE=openai
export GRIGO_AI_MODEL=gpt-6.1-terra
export GRIGO_FOUNDER_AUTH_MODE=mock
export GRIGO_DAILY_JOB_LIMIT=5
export GRIGO_DATA="${GRIGO_DATA:-$PWD/.local-data}"
echo 'Local-only test API at 127.0.0.1:8000. Stop with Ctrl+C.'
exec .venv/bin/python -m uvicorn main:app --app-dir apps/control-api --host 127.0.0.1 --port 8000 --no-access-log
