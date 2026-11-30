#!/usr/bin/env bash
# Veracite: one-command start on macOS/Linux. Creates a virtual environment on first run, then starts the server.
set -e
cd "$(dirname "$0")"
PY=$(command -v python3.12 || command -v python3)
if [ ! -d .venv ]; then
  echo "Creating virtual environment..."
  "$PY" -m venv .venv
  . .venv/bin/activate
  pip install --upgrade pip >/dev/null
  pip install -r requirements.lock
else
  . .venv/bin/activate
fi
[ -f .env ] || cp .env.example .env
echo "Veracite is starting at http://localhost:8000  (Ctrl+C to stop)"
( sleep 2; (command -v open >/dev/null && open http://localhost:8000) || (command -v xdg-open >/dev/null && xdg-open http://localhost:8000) || true ) &
exec uvicorn veracite.api:app --port 8000
