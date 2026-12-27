#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export WP_DATA_DIR=.data/e2e
export WP_DATA_MODE=demo WP_MODEL_MODE=scripted WP_DEMO_SCENARIO=normal
export WP_AGENT_ENGINE=dag WP_MEMORY_DATABASE_URL= WP_ALLOW_LIVE_CACHE=false
export WP_ALLOW_MODEL_CALLS=false WP_ALLOW_EBAY_CALLS=false
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
backend/.venv/bin/python -m worthpilot.worker --migrate
backend/.venv/bin/python -m worthpilot.worker &
worker_pid=$!
backend/.venv/bin/uvicorn worthpilot.api:app --host 127.0.0.1 --port 8765 &
api_pid=$!
trap 'kill "$worker_pid" "$api_pid" 2>/dev/null || true; wait || true' EXIT INT TERM
wait "$api_pid"
