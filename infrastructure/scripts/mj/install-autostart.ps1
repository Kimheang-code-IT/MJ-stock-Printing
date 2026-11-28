#Requires -Version 5.1
<#
.SYNOPSIS
  Add Stock & POS to the current user's Windows Startup folder (no admin needed).

.DESCRIPTION
  Creates wait-and-open-system.lnk in:
    %APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
  The shortcut runs the wait-and-open PowerShell script hidden at sign-in.
  It launches Docker Desktop, starts Compose, waits for readiness, then opens
  the app window. Standard-location Docker Desktop and a completed first build
  are prerequisites.
#>

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "mj-common.ps1")

$startup = [Environment]::GetFolderPath("Startup")
$linkPath = Join-Path $startup "MJ Stock POS (wait and open).lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($linkPath)
$shortcut.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSScriptRoot\wait-and-open-system.ps1`""
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.WindowStyle = 7
$shortcut.Description = "Stock & POS: start containers, wait for health, open the app"
$iconPath = Get-AppIconPath
if ($iconPath) {
  $shortcut.IconLocation = "$iconPath,0"
} else {
  # No logo available - fall back to a stock Windows icon.
  $shortcut.IconLocation = "%SystemRoot%\System32\SHELL32.dll,13"
}
$shortcut.Save()

Write-Host ""
Write-Host "Auto-start installed (current user only)." -ForegroundColor Green
Write-Host "Startup shortcut: $linkPath"
Write-Host ""
Write-Host "The launcher starts Docker Desktop automatically when installed in its standard location."
Write-Host "For a custom installation, enable Docker Desktop startup:"
Write-Host "  Docker Desktop > Settings > General > 'Start Docker Desktop when you sign in'"
Write-Host ""
Write-Host "To undo, run remove-autostart.bat (or delete the shortcut above)."
exit 0
