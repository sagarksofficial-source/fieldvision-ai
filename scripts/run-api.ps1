# Applies database migrations, then starts the API on http://127.0.0.1:8000
Set-Location (Join-Path (Split-Path -Parent $PSScriptRoot) "backend")
& ..\.venv\Scripts\python.exe -m app.db.migrate
& ..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
