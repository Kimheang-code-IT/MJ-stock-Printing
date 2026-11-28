#Requires -Version 5.1
<#
.SYNOPSIS
  Create a desktop shortcut named "MJ Printing" that opens the app.

.DESCRIPTION
  Starts Docker and the stack, waits for health, then opens an app window.
  Reuses mj.ico in this folder when present; never invents binary assets.
#>

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "mj-common.ps1")

$desktop = [Environment]::GetFolderPath("Desktop")
$linkPath = Join-Path $desktop "MJ Printing.lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($linkPath)
$shortcut.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSScriptRoot\wait-and-open-system.ps1`""
$shortcut.WindowStyle = 7
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.Description = "Open the MJ Printing stock & POS system"
$iconPath = Get-AppIconPath
if ($iconPath) {
  $shortcut.IconLocation = "$iconPath,0"
} else {
  $shortcut.IconLocation = "%SystemRoot%\System32\SHELL32.dll,13"
}
$shortcut.Save()

Write-Host ""
Write-Host "Desktop shortcut created: $linkPath" -ForegroundColor Green
Write-Host "Double-click it to start Docker and open MJ Printing as an app window."
exit 0
