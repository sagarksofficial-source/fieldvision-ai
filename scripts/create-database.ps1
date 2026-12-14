# Creates the PostgreSQL user and databases. Usage:
#   .\scripts\create-database.ps1 -Password "ChooseASimplePassword123"
# Use letters and numbers only in the password, so it can go into DATABASE_URL without special encoding.
param(
  [Parameter(Mandatory = $true)][string]$Password,
  [string]$PsqlPath = "C:\Program Files\PostgreSQL\18\bin\psql.exe"
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path $PsqlPath)) { throw "psql.exe not found at $PsqlPath. Pass -PsqlPath with the right location." }
& $PsqlPath -U postgres -c "CREATE ROLE fieldvision LOGIN PASSWORD '$Password'" -c "CREATE DATABASE fieldvision OWNER fieldvision" -c "CREATE DATABASE fieldvision_test OWNER fieldvision"
Write-Host "Now put this line in .env:"
Write-Host "DATABASE_URL=postgresql+psycopg://fieldvision:$Password@localhost:5432/fieldvision"
