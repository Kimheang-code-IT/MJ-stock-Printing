#Requires -Version 5.1
<#
.SYNOPSIS
  Start Docker, wait for the app health endpoint, then open an app window.

.DESCRIPTION
  Used by the Windows Startup shortcut (see install-autostart.bat):
    1. launch Docker Desktop if needed, then poll the engine (10 minutes)
    2. start the stack if it is not running (no rebuild)
    3. poll GET http://localhost:<port>/health/ready every 3 seconds
       until it reports ok (default 10 minutes)
    4. open an Edge/Chrome app window, or the default browser as fallback
  Health-based, not a fixed sleep. A mutex suppresses overlapping startup runs;
  it does not track browser windows after this script exits.
#>

param(
  [int]$DockerTimeoutMinutes = 10,
  [int]$AppTimeoutMinutes = 10
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "mj-common.ps1")
Start-Transcript -Path (Join-Path $env:TEMP "mj-autostart.log") -Append -ErrorAction SilentlyContinue | Out-Null

$root = Get-DeployRoot
$url = "http://localhost:$(Get-FrontendPort $root)"

# Single-instance guard: a second run (e.g. autostart + manual) exits quietly.
$opened = $false
$mutex = [System.Threading.Mutex]::new($false, "Global\MjWaitAndOpen")
try {
  $ownsMutex = $false
  try { $ownsMutex = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $ownsMutex = $true }
  if (-not $ownsMutex) { exit 0 }
} catch {
  # Mutex creation failed (e.g. restricted session) - proceed without the guard.
}

try {
  # 1. Wait for Docker.
  if (-not (Assert-Docker -Quiet)) { Start-DockerDesktop }
  $deadline = (Get-Date).AddMinutes($DockerTimeoutMinutes)
  while ((Get-Date) -lt $deadline) {
    if (Assert-Docker -Quiet) { break }
    Start-Sleep -Seconds 5
  }
  if (-not (Assert-Docker -Quiet)) {
    Write-Host "Docker did not become ready within $DockerTimeoutMinutes minutes; not opening the app."
    exit 1
  }

  # 2. Make sure the stack is running (no rebuild; keeps volumes).
  if (-not (Test-ComposeStack $root)) {
    Write-Host "Deployment folder $root is not complete; cannot auto-start the app."
    exit 1
  }
  Set-Location $root
  # Host data folders must exist (compose bind mounts are create_host_path:false).
  New-Item -ItemType Directory -Force -Path (Join-Path $root "data\uploads") | Out-Null
  New-Item -ItemType Directory -Force -Path (Join-Path $root "data\backups") | Out-Null
  docker compose (Get-ComposeArgs) up -d | Out-Null
  if ($LASTEXITCODE -ne 0) {
    Write-Host "Docker could not start the stack. See the startup log for details."
    exit 1
  }

  # 3. Wait for the health endpoint (postgres + redis + api all checked).
  $deadline = (Get-Date).AddMinutes($AppTimeoutMinutes)
  $healthy = $false
  while ((Get-Date) -lt $deadline) {
    if (Test-AppHealthy $root) { $healthy = $true; break }
    Start-Sleep -Seconds 3
  }

  # 4. Open the browser once, when healthy.
  if ($healthy) {
    Open-AppWindow $url
    $opened = $true
    Write-Host "Stock & POS is ready: $url"
    exit 0
  }

  Write-Host "Stock & POS did not become healthy within $AppTimeoutMinutes minutes."
  exit 1
}
finally {
  if ($ownsMutex) {
    # Only the owner releases; ReleaseMutex throws when we never owned it.
    try { $mutex.ReleaseMutex() | Out-Null } catch { }
  }
  $mutex.Dispose()
  Stop-Transcript -ErrorAction SilentlyContinue | Out-Null
}
