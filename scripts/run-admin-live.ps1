# Runs the owner's admin on this PC (API http://localhost:8011) against the LIVE database, through the tunnel from
# live-tunnel.ps1. Then, in another window:  cd admin; npm run dev   and open http://localhost:5181
#
# The admin's tables must already be on the live database, which only a deploy does. Everything you do here is real.
# -EnvFile lets a second checkout reuse the one .env.live (it is read, never printed or copied).
param([string]$EnvFile = ".env.live", [string]$Python = ".\.venv\Scripts\python.exe")

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not (Test-Path $EnvFile)) { Write-Error "$EnvFile is missing (docs/LIVE.md)." }
if (-not (Test-NetConnection -ComputerName localhost -Port 5433 -InformationLevel Quiet -WarningAction SilentlyContinue)) {
    Write-Error "Nothing is listening on localhost:5433. Start scripts\live-tunnel.ps1 in another window first."
}

Get-Content $EnvFile | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
        $key, $value = $line.Split("=", 2)
        [Environment]::SetEnvironmentVariable($key.Trim(), $value.Trim(), "Process")
    }
}
$env:DJANGO_SETTINGS_MODULE = "config.settings.admin_live"
$env:AUTOCA_LIVE_DB = "1"

Write-Host ""
Write-Host "  ADMIN CONNECTED TO THE LIVE DATABASE. What you do here is real." -ForegroundColor Red
Write-Host ""
& $Python -B manage.py runserver 8011
