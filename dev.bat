@echo off
REM ===========================================================================
REM  Momentum tracker -- two-process DEV mode.
REM    uvicorn  on 8000  (API, with --reload)
REM    vite dev on 5173  (UI, hot reload, proxies /api -> 8000)
REM
REM  Open http://localhost:5173  (NOT 8000) in this mode.
REM ===========================================================================
REM
REM  The proxy lives in frontend/vite.config.ts. It means the browser only ever
REM  talks to 5173, so there is no CORS in the normal path -- app/main.py still
REM  enables CORS for 5173 as a fallback for when dist/ is absent.

setlocal

set "REPO=%~dp0"
cd /d "%REPO%" || (echo [FATAL] cannot reach %REPO% & exit /b 3)

set "PY=%REPO%.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [FATAL] venv interpreter missing: %PY%
    exit /b 3
)
where npm >nul 2>&1 || (echo [FATAL] npm not on PATH & exit /b 3)

if not exist "%REPO%frontend\node_modules" (
    echo [setup] installing frontend dependencies ...
    call npm --prefix "%REPO%frontend" install || (echo [FATAL] npm install failed & exit /b 3)
)

echo ============================================================
echo   DEV MODE
echo     API : http://127.0.0.1:8000   (reload on .py change)
echo     UI  : http://localhost:5173   <-- open THIS one
echo   Closing either window stops that half.
echo ============================================================
echo.

REM Separate windows so each keeps its own log and can be restarted alone.
start "momentum api"  cmd /k ""%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"
start "momentum ui"   cmd /k "npm --prefix "%REPO%frontend" run dev"

echo Both processes launched in their own windows.
echo Open http://localhost:5173

endlocal
