# Starts the worker processes (YOLOv8 + Deep SORT). The first start downloads the model (about 6 MB).
param([int]$Workers = 0)
Set-Location (Join-Path (Split-Path -Parent $PSScriptRoot) "backend")
if ($Workers -gt 0) { & ..\.venv\Scripts\python.exe -m app.workers.main --workers $Workers }
else { & ..\.venv\Scripts\python.exe -m app.workers.main }
