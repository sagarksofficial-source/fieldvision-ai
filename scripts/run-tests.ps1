# Runs every check: lint, types, backend tests, frontend tests, frontend build.
# For the integration tests set these first (see README, Test):
#   $env:TEST_DATABASE_URL = "postgresql+psycopg://fieldvision:PASSWORD@localhost:5432/fieldvision_test"
#   $env:TEST_REDIS_URL    = "redis://localhost:6379/15"
$root = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $root "backend")
& ..\.venv\Scripts\python.exe -m ruff check .
& ..\.venv\Scripts\python.exe -m mypy app
& ..\.venv\Scripts\python.exe -m pytest -q
Set-Location (Join-Path $root "frontend")
npm test
npm run build
