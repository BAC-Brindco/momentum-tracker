@echo off
REM ===========================================================================
REM  Momentum tracker - nightly refresh. Runs AFTER the nse-eod pipeline.
REM ===========================================================================
REM
REM  WHY THIS IS A SEPARATE STEP FROM THE PIPELINE
REM  ---------------------------------------------
REM  The pipeline rebuilds the adjusted price panel; this rebuilds the SCAN over
REM  it. They are different jobs and the second is useless if the first has not
REM  finished, so this script REFUSES TO RUN on a stale panel rather than
REM  producing a shortlist from yesterday's prices and calling it today's.
REM
REM  SCHEDULING
REM  ----------
REM  Registered separately at 19:45 IST, 45 minutes after the pipeline's 19:00.
REM  The gap is deliberate: the pipeline's own retry is 15 min x 3, so 45 minutes
REM  is one full retry cycle. If the pipeline is still failing by then, the
REM  freshness gate below stops this from writing a scan nobody should trade.
REM
REM  EXIT CODES
REM     0  scan rebuilt (or already current and up to date)
REM     1  ran, but with warnings worth reading in the log
REM     2  did NOT rebuild - panel stale or scan failed. Task Scheduler retries.
REM     3  environment broken (missing venv, unreachable repo)

setlocal EnableDelayedExpansion

set "REPO=%~dp0"
pushd "%REPO%" || (echo [FATAL] cannot reach %REPO% & exit /b 3)

set "PY=%REPO%.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [FATAL] venv interpreter missing: %PY%
    popd & exit /b 3
)

if not exist "%REPO%logs" mkdir "%REPO%logs"
for /f "tokens=1-3 delims=/-. " %%a in ("%DATE%") do set "DSTAMP=%%c%%b%%a"
set "LOG=%REPO%logs\momentum_daily_%DSTAMP%.log"

echo. >> "%LOG%"
echo ============================================================ >> "%LOG%"
echo [START] %DATE% %TIME%  host=%COMPUTERNAME% user=%USERNAME% >> "%LOG%"
echo ============================================================ >> "%LOG%"

REM --- 1. FRESHNESS GATE ----------------------------------------------------
REM  Compares the pipeline's newest session against the scan's. Exits 2 if the
REM  panel has not advanced, so a failed pipeline run cannot silently produce a
REM  "new" shortlist that is really yesterday's.
"%PY%" -m cli check-fresh >> "%LOG%" 2>&1
set "FRESH=%ERRORLEVEL%"

REM  2 = the panel is empty or the scan is somehow AHEAD of it. Something is wrong;
REM      propagate so the task retries.
if !FRESH! GEQ 2 (
    echo [ABORT] freshness gate failed ^(exit !FRESH!^) - scan NOT rebuilt >> "%LOG%"
    popd
    endlocal & exit /b 2
)

REM  1 = the panel has not advanced, so the stored scan already covers it. Nothing
REM      to do: exit CLEAN rather than rebuilding an identical scan every night. A
REM      config change still needs a manual `recompute-scan`, which is the right
REM      place for that decision -- the nightly job is about new data, not new
REM      thresholds.
if !FRESH! EQU 1 (
    echo [SKIP] panel unchanged; stored scan already current - nothing rebuilt >> "%LOG%"
    "%PY%" -m cli whats-new >> "%LOG%" 2>&1
    popd
    endlocal & exit /b 0
)

REM --- 2. the scan ----------------------------------------------------------
"%PY%" -m cli recompute-scan >> "%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
echo [EXIT] recompute-scan = !RC! >> "%LOG%"
if !RC! GEQ 2 (
    echo [FAIL] scan failed - propagating so the task retries >> "%LOG%"
    popd
    endlocal & exit /b 2
)

REM --- 3. sectoral liquidity ------------------------------------------------
REM  NSDL publishes FPI sector flows FORTNIGHTLY, so this is a no-op on most
REM  days: load-flows skips periods already stored. Cheap enough to run nightly
REM  rather than maintain a second schedule that would drift from NSDL's own.
"%PY%" -m cli load-flows >> "%LOG%" 2>&1
set "FRC=%ERRORLEVEL%"
echo [EXIT] load-flows = !FRC! >> "%LOG%"

REM --- 4. what changed today ------------------------------------------------
"%PY%" -m cli whats-new >> "%LOG%" 2>&1

echo [RESULT] done rc=!RC! flows=!FRC! >> "%LOG%"

popd
REM %TRC% not !TRC! - endlocal discards the variable before a delayed expansion
REM resolves, which silently returns 0. Same trap as run_daily.bat.
set "TRC=0"
if !RC! GEQ 1 set "TRC=1"
endlocal & exit /b %TRC%
