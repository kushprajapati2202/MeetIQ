#!/usr/bin/env bash
# Start SmartMOM with one command.
#
#   ./start.sh         build the page if it changed, then serve everything from
#                      the backend: open http://localhost:3200
#   ./start.sh --dev   backend with auto-reload + Vite dev server with hot reload:
#                      open http://localhost:5173 (also reachable over the LAN)
#
# Ctrl+C stops everything.
set -euo pipefail
cd "$(dirname "$0")"

[ -x venv/bin/python ] || { echo "No venv found. Run ./install.sh first."; exit 1; }
[ -d node_modules ] || npm install --no-audit --no-fund

export PYTHONPATH=.
BACKEND=(venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 3200)

if [ "${1:-}" = "--dev" ]; then
  "${BACKEND[@]}" --reload --reload-dir backend &
  BACKEND_PID=$!
  trap 'kill $BACKEND_PID 2>/dev/null' EXIT INT TERM
  npm run dev
else
  # Rebuild only when a source file is newer than the last build.
  if [ ! -f dist/index.html ] || [ -n "$(find src index.html vite.config.js package.json -newer dist/index.html -print -quit)" ]; then
    echo "Building the page..."
    npm run build --silent
  fi
  echo "SmartMOM: http://localhost:3200"
  exec "${BACKEND[@]}"
fi
