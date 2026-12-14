# Web page in development mode with live reload: http://localhost:5173 (the API must be running too)
Set-Location (Join-Path (Split-Path -Parent $PSScriptRoot) "frontend")
npm run dev
