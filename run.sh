#!/usr/bin/env bash
# Start Between The Lines on http://localhost:8000
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] && set -a && . ./.env && set +a
exec uvicorn server.app:app --host 0.0.0.0 --port "${PORT:-8000}"
