<#
.SYNOPSIS
    Create or update the WaterBid scheduled tasks in Windows Task Scheduler.

.DESCRIPTION
    Registers three daily tasks that run from this project folder:
      WaterBid Daily Collection    09:00  NYC City Record and Grants.gov notices
      WaterBid Watchlist Monitor   09:45  Deadline monitor and alerts
      WaterBid Federal Collection  21:15  SAM.gov notices (last 2 days)
    Output is appended to data\logs\. Missed runs start as soon as the PC is available,
    and tasks run on battery power.
    The retired "WaterBid Deadline Reminders" task is disabled if it exists.

    Run from an elevated PowerShell if the tasks were originally created as administrator:
        powershell -ExecutionPolicy Bypass -File scripts\schedule_windows.ps1
#>
[CmdletBinding()]
param(
    [string]$Python = (Get-Command python -ErrorAction Stop).Source
)

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
New-Item -ItemType Directory -Force (Join-Path $project "data\logs") | Out-Null

$jobs = @(
    @{ Name = "WaterBid Daily Collection";   At = "09:00"; Args = "-m scripts.collect nyc grants"; Log = "collect.log" }
    @{ Name = "WaterBid Watchlist Monitor";  At = "09:45"; Args = "-m scripts.monitor"; Log = "monitor.log" }
    @{ Name = "WaterBid Federal Collection"; At = "21:15"; Args = "-m scripts.collect sam --sam-days 2 --sam-count 500"; Log = "collect.log" }
)

# Laptops: run on battery too. Windows otherwise queues the task until the PC is plugged in.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

foreach ($job in $jobs) {
    $command = "/c `"`"$Python`" $($job.Args) >> `"data\logs\$($job.Log)`" 2>&1`""
    $action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $command -WorkingDirectory $project
    $trigger = New-ScheduledTaskTrigger -Daily -At $job.At
    Register-ScheduledTask -TaskName $job.Name -Action $action -Trigger $trigger -Settings $settings `
        -Description "WaterBid: $($job.Args)" -Force | Out-Null
    Write-Host "Scheduled $($job.Name) daily at $($job.At)"
}

if (Get-ScheduledTask -TaskName "WaterBid Deadline Reminders" -ErrorAction SilentlyContinue) {
    Disable-ScheduledTask -TaskName "WaterBid Deadline Reminders" | Out-Null
    Write-Host "Disabled WaterBid Deadline Reminders (replaced by the Watchlist page and monitor)"
}
