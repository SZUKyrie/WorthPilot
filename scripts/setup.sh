#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export UV_CACHE_DIR="$PWD/.tools/cache"
export UV_PYTHON_INSTALL_DIR="$PWD/.tools/python"
export UV_PYTHON_BIN_DIR="$PWD/.tools/bin"
if command -v uv >/dev/null 2>&1; then
  uv_command=$(command -v uv)
else
  if [ ! -x .tools/uv/bin/uv ]; then
    python3 -m venv .tools/uv
    .tools/uv/bin/pip install --cache-dir "$PWD/.tools/pip" uv==0.14.0
  fi
  uv_command="$PWD/.tools/uv/bin/uv"
fi
"$uv_command" python install 3.12
"$uv_command" sync --project backend --locked
npm ci --prefix frontend --cache "$PWD/.tools/npm"
backend/.venv/bin/python -m worthpilot.worker --migrate
printf '\nReady. Use three terminals: bash scripts/dev.sh api | worker | frontend\n'
