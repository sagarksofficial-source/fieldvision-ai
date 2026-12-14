@echo off
setlocal
cd /d "%~dp0"

if not exist ".env" (
    echo FieldVision .env file was not found in this folder.
    echo Run .\scripts\setup.ps1 first, then configure .env.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo FieldVision Python environment was not found.
    echo Run .\scripts\setup.ps1 first.
    pause
    exit /b 1
)

where docker >nul 2>&1
if errorlevel 1 (
    echo Docker command was not found. Install or repair Docker Desktop, then try again.
    pause
    exit /b 1
)

docker info >nul 2>&1
if errorlevel 1 (
    echo Docker Desktop is not running yet. Open Docker Desktop, wait for it to start, then run this file again.
    pause
    exit /b 1
)

docker inspect fieldvision-postgres >nul 2>&1
if errorlevel 1 (
    echo The fieldvision-postgres container was not found.
    echo Create the PostgreSQL and Redis containers using the setup instructions, then run this file again.
    pause
    exit /b 1
)

set "REDIS_CONTAINER="
docker inspect fv-redis >nul 2>&1
if not errorlevel 1 set "REDIS_CONTAINER=fv-redis"

if not defined REDIS_CONTAINER (
    docker inspect fieldvision-redis >nul 2>&1
    if not errorlevel 1 set "REDIS_CONTAINER=fieldvision-redis"
)

if not defined REDIS_CONTAINER (
    echo No existing Redis container found. Creating fieldvision-redis...
    docker run -d --name fieldvision-redis -p 6379:6379 redis:7
    if errorlevel 1 (
        echo Could not create the Redis container. Check Docker Desktop and try again.
        pause
        exit /b 1
    )
    set "REDIS_CONTAINER=fieldvision-redis"
)

docker start fieldvision-postgres >nul
if errorlevel 1 (
    echo Could not start fieldvision-postgres. Check Docker Desktop for the error.
    pause
    exit /b 1
)

docker start %REDIS_CONTAINER% >nul
if errorlevel 1 (
    echo Could not start %REDIS_CONTAINER%. Check Docker Desktop for the error.
    pause
    exit /b 1
)

echo Starting FieldVision API and AI worker in separate PowerShell windows...
start "FieldVision API" powershell -NoExit -ExecutionPolicy Bypass -File "%~dp0scripts\run-api.ps1"
timeout /t 3 /nobreak >nul
start "FieldVision AI Worker" powershell -NoExit -ExecutionPolicy Bypass -File "%~dp0scripts\run-workers.ps1"

echo.
echo Leave both PowerShell windows open. When the API and worker are ready, open:
echo http://127.0.0.1:8000
echo.
endlocal
