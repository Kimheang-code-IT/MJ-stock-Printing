# MJ Stock Management — local database backups (pg_dump, keep 3 verified)
#
# Runs on the host and execs pg_dump INSIDE the postgres container, so the
# client/server major versions always match (backend-container pg_dump 16
# also exists via /api/v1/backups/run — this script is the operator path).
#
# Usage (from infrastructure/):
#   .\local-backups.ps1                          # one backup + rotation
#   .\local-backups.ps1 -Verify                  # verify the newest dump only
#
# Restore (manual, never automatic):
#   1) Start only the db service:    docker compose up -d db
#   2) Restore:                      type mj-backup-manual-....dump | docker exec -i mj-stock-management-db pg_restore -U mj -d mj --clean --if-exists
#   3) Start the stack:              docker compose up -d

[CmdletBinding()]
param(
    [switch]$Verify,
    [int]$Keep = 3,
    [string]$BackupDir = (Join-Path $PSScriptRoot 'backups')
)

$ErrorActionPreference = 'Stop'
$DbContainer = 'mj-stock-management-db'
$DbUser = 'mj'
$DbName = 'mj'

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

if ($Verify) {
    $latest = Get-ChildItem -Path $BackupDir -Filter 'mj-backup-*.dump' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $latest) { Write-Error 'No local backup found.' }
    $tmp = Join-Path $env:TEMP $latest.Name
    Copy-Item $latest.FullName $tmp -Force
    docker cp $tmp "${DbContainer}:/tmp/verify.dump" | Out-Null
    docker exec $DbContainer pg_restore --list /tmp/verify.dump *> $null
    $ok = $LASTEXITCODE -eq 0
    docker exec $DbContainer rm -f /tmp/verify.dump | Out-Null
    Remove-Item $tmp -Force
    if (-not $ok) { Write-Error "Backup $($latest.Name) FAILED verification." }
    Write-Output "Verified: $($latest.Name)"
    return
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$name = "mj-backup-manual-$stamp.dump"
$target = Join-Path $BackupDir $name

# pg_dump runs inside the container (server/client versions always match) and
# the result is docker-cp'ed out — binary-exact, no PowerShell re-encoding.
docker exec $DbContainer sh -c "pg_dump -U $DbUser -d $DbName --format=custom --no-owner --no-privileges -f /tmp/mj-backup.dump" *> $null
if ($LASTEXITCODE -ne 0) { Write-Error 'pg_dump failed.' }
docker cp "${DbContainer}:/tmp/mj-backup.dump" $target | Out-Null
docker exec $DbContainer rm -f /tmp/mj-backup.dump | Out-Null

if ((Get-Item $target).Length -lt 1024) {
    Remove-Item $target -Force
    Write-Error 'dump is suspiciously small; deleted. Check the database container.'
}

# Rotation: keep only the newest $Keep dumps.
$old = Get-ChildItem -Path $BackupDir -Filter 'mj-backup-*.dump' |
    Sort-Object LastWriteTime -Descending | Select-Object -Skip $Keep
foreach ($file in $old) { Remove-Item $file.FullName -Force }

Write-Output "Backup created: $name (kept $($Keep) newest versions in $BackupDir)"
