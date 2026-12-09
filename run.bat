@echo off
REM Start Between The Lines on http://localhost:8000
REM To use an AI provider, set it first, for example:  set BTL_LLM_PROVIDER=ollama
cd /d %~dp0
if not exist .venv python -m venv .venv
call .venv\Scripts\activate
pip install -q -r requirements.txt
uvicorn server.app:app --host 0.0.0.0 --port 8000
