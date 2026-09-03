@echo off
REM ===========================================================================
REM  Register BOTH nightly jobs. Run ONCE from an ELEVATED prompt.
REM ===========================================================================
REM
REM  Two tasks, because they are two jobs:
REM    19:00  NSE EOD Daily   - ingest + rebuild the adjusted price panel
REM    19:45  Momentum Daily  - rebuild the scan over it
REM
REM  The 45-minute gap is one full pipeline retry cycle (15 min x 3). The momentum
REM  job checks panel freshness first and aborts rather than scanning stale data,
REM  so a late pipeline yields NO new shortlist rather than a wrong one.
REM
REM  /RU and /RP are supplied interactively. No password is stored in this file.

setlocal

echo Current server time zone -- /ST and StartBoundary are SERVER LOCAL TIME:
powershell -NoProfile -Command "Get-TimeZone | Select-Object Id,BaseUtcOffset | Format-List"
echo If BaseUtcOffset is 00:00:00 (UTC), press Ctrl-C and use 13:30 / 14:15 instead.
echo.
pause

echo.
echo [1/2] NSE EOD Daily (19:00) -- the data pipeline
schtasks /Create /TN "NSE EOD Daily" ^
  /XML "Z:\nse_eod_pipeline\scheduler\nse_eod_daily.xml" ^
  /RU "%USERDOMAIN%\%USERNAME%" /RP /F
if errorlevel 1 echo   [WARN] pipeline task registration failed

echo.
echo [2/2] Momentum Daily (19:45) -- the scan
schtasks /Create /TN "Momentum Daily" ^
  /XML "Z:\momentum_tracker\scheduler\momentum_daily.xml" ^
  /RU "%USERDOMAIN%\%USERNAME%" /RP /F
if errorlevel 1 echo   [WARN] momentum task registration failed

echo.
echo Verify:
echo   schtasks /Query /TN "NSE EOD Daily"  /V /FO LIST
echo   schtasks /Query /TN "Momentum Daily" /V /FO LIST
echo Test now (safe -- the freshness gate will simply say "nothing to do"):
echo   schtasks /Run /TN "Momentum Daily"

endlocal
