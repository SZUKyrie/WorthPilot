#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:-}" in
  api) exec backend/.venv/bin/uvicorn worthpilot.api:app --host 127.0.0.1 --port 8000 ;;
  worker) exec backend/.venv/bin/python -m worthpilot.worker ;;
  frontend) exec npm --prefix frontend run dev -- --port 5173 --strictPort ;;
  *) printf 'Usage: bash scripts/dev.sh api|worker|frontend\n' >&2; exit 1 ;;
esac
