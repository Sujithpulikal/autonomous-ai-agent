@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\activate.bat" (
  echo No .venv found. Create it and install dependencies first ^(see README.md^).
  exit /b 1
)
call ".venv\Scripts\activate.bat"
if not exist ".env" echo Warning: .env not found. Copy .env.example to .env and add your API keys.
uvicorn app.main:app --reload
