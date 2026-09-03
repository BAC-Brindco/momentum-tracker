@echo off
REM ===========================================================================
REM  Momentum tracker -- single-process mode. Build the frontend, then serve
REM  everything (API + UI) from one uvicorn on http://localhost:8000
REM ===========================================================================
REM
REM  Why one process: the API and the UI are same-origin, so there is no CORS to
REM  configure, no second terminal to keep alive, and one URL to bookmark.
REM  Use dev.bat instead when you want hot reload while editing the frontend.

setlocal

set "REPO=%~dp0"
cd /d "%REPO%" || (echo [FATAL] cannot reach %REPO% & exit /b 3)

set "PY=%REPO%.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [FATAL] venv interpreter missing: %PY%
    echo         create it with:  uv venv --python 3.11  ^&^&  uv pip install -e ".[dev]"
    exit /b 3
)

REM --- frontend build ------------------------------------------------------
where npm >nul 2>&1 || (echo [FATAL] npm not on PATH & exit /b 3)

if not exist "%REPO%frontend\node_modules" (
    echo [setup] installing frontend dependencies ...
    call npm --prefix "%REPO%frontend" install || (echo [FATAL] npm install failed & exit /b 3)
)

echo [build] vite build ...
call npm --prefix "%REPO%frontend" run build || (echo [FATAL] frontend build failed & exit /b 3)

REM --- warn if the scan is stale, rather than serving yesterday silently ----
echo.
"%PY%" -m cli doctor
echo.

echo ============================================================
echo   Momentum tracker  ->  http://localhost:8000
echo   Ctrl-C to stop
echo ============================================================
echo.

REM HOST defaults to 127.0.0.1 (see app/config.py). Set HOST=0.0.0.0 in .env to
REM reach it from another device over Tailscale.
"%PY%" -m cli serve

endlocal
