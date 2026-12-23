@echo off
REM Start AS-FAQ-RAG (Windows batch)

setlocal ENABLEDELAYEDEXPANSION

REM Default: auto update disabled
set ENABLE_AUTO_UPDATE=0
REM Port defaults to the PORT environment variable (--port args still override),
REM matching start.sh and scripts/healthcheck.py which share the same source.
if not defined PORT set PORT=8000
set NEXT_IS_PORT=0

REM Check arguments
REM Note: cmd's for-loop splits arguments on "=", so "--port=3000" arrives
REM here as two tokens (--port, then 3000) and is handled by NEXT_IS_PORT.
for %%A in (%*) do (
    if "%%A"=="--auto-update" set ENABLE_AUTO_UPDATE=1

    REM Check for --port followed by value
    if "!NEXT_IS_PORT!"=="1" (
        set PORT=%%A
        set NEXT_IS_PORT=0
    ) else (
        if "%%A"=="--port" set NEXT_IS_PORT=1
    )
)

REM If no argument, check environment variable
if "%ENABLE_AUTO_UPDATE%"=="0" if "%ENABLE_AUTO_UPDATE_ENV%"=="1" set ENABLE_AUTO_UPDATE=1

if "%ENABLE_AUTO_UPDATE%"=="1" (
    echo Auto update enabled
    start /b python auto_update.py
) else (
    echo Auto update disabled
)

REM Watch initialization in background: a live uvicorn does not mean the system
REM works (init runs in a background thread). Source deploys have no CI smoke
REM test and no Docker HEALTHCHECK, so this prints a loud console warning when
REM init fails (e.g. gated model without HF_TOKEN).
start /b python scripts\healthcheck.py --watch --port=%PORT%

REM Start API service in foreground
uvicorn api:app --host 0.0.0.0 --port %PORT%