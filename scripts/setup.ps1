# One-time setup on Windows PowerShell. Run from the project folder:  .\scripts\setup.ps1
# Needs Python 3.12 and Node.js already installed (see README, step 1).
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

Write-Host "1/5 Creating the Python virtual environment (.venv)..."
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip

Write-Host "2/5 Installing PyTorch (CPU version)..."
& .\.venv\Scripts\pip.exe install torch torchvision --index-url https://download.pytorch.org/whl/cpu

Write-Host "3/5 Installing the other Python packages..."
& .\.venv\Scripts\pip.exe install -r backend\requirements-dev.txt

Write-Host "4/5 Installing and building the web page..."
Push-Location frontend
npm install
npm run build
Pop-Location

Write-Host "5/5 Creating .env if it does not exist..."
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env. Open it and set DATABASE_URL." }

Write-Host "Done. Next: create the database (README step 3), then run .\scripts\run-api.ps1"
