# Harden the two nightly tasks.
#
# WHY THIS EXISTS
# `schtasks /Create` (the non-elevated path that actually worked) applies weak
# defaults that matter:
#
#   ExecutionTimeLimit = PT72H   a hung run blocks for THREE DAYS and every
#                                subsequent night is skipped by IgnoreNew
#   RestartOnFailure   = none    schtasks.exe cannot set retry at all
#   StartWhenAvailable = False   a run missed because the PC was off is simply
#                                dropped, never caught up
#
# PowerShell's Set-ScheduledTask can fix all three on a task you own, WITHOUT
# elevation -- which is the whole reason this file exists rather than a
# schtasks /XML import (that needs admin).
#
# Re-runnable: it overwrites the settings block each time.

$ErrorActionPreference = 'Stop'

$plan = @(
    @{ Name = 'NSE EOD Daily';  Hours = 2 },   # ingest + rebuild the adjusted panel
    @{ Name = 'Momentum Daily'; Hours = 1 }    # rebuild the scan over it
)

foreach ($p in $plan) {
    $name = $p.Name
    try {
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours $p.Hours) -StartWhenAvailable -RestartInterval (New-TimeSpan -Minutes 15) -RestartCount 3 -MultipleInstances IgnoreNew -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries

        Set-ScheduledTask -TaskName $name -Settings $settings | Out-Null

        $t = Get-ScheduledTask -TaskName $name
        $s = $t.Settings
        $retry = if ($s.RestartInterval) { "$($s.RestartInterval) x $($s.RestartCount)" } else { 'NONE' }
        Write-Output "  $name"
        Write-Output "    exec limit  : $($s.ExecutionTimeLimit)"
        Write-Output "    retry       : $retry"
        Write-Output "    catch up    : $($s.StartWhenAvailable)"
        Write-Output "    on battery  : runs=$($s.DisallowStartIfOnBatteries -eq $false) keeps-running=$($s.StopIfGoingOnBatteries -eq $false)"
    }
    catch {
        Write-Output "  $name FAILED: $($_.Exception.Message)"
    }
}
