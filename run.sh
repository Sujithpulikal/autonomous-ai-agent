#!/usr/bin/env bash
# Starts the app using the existing virtual environment. Does not install anything.
set -euo pipefail
cd "$(dirname "$0")"

if [ -f ".venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
else
  echo "No .venv found. Create it and install dependencies first (see README.md)." >&2
  exit 1
fi
[ -f ".env" ] || echo "Warning: .env not found. Copy .env.example to .env and add your API keys." >&2

exec uvicorn app.main:app --reload
