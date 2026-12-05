<#
.SYNOPSIS
    VeriFiscale production backup on a Windows host: database dump + filestore
    archive, dated. Same result as scripts/backup.sh.
.DESCRIPTION
    Writes <folder>\<yyyyMMdd-HHmmss>\ with db.dump (pg_dump, custom format),
    filestore.tar.gz and SHA256SUMS. The folder is BACKUP_DIR (.env), else
    ..\verifiscale-backups. Old backups are deleted only when BACKUP_KEEP_DAYS
    (or -KeepDays) is set. Restore: docs/DEPLOYMENT.md.
.EXAMPLE
    ./scripts/backup.ps1
    ./scripts/backup.ps1 -BackupDir D:\backups\verifiscale -KeepDays 30
#>
param(
    [string]$BackupDir = '',
    [int]$KeepDays = -1
)

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

# Value of a key of .env (the environment wins), or the default.
function Get-EnvValue([string]$Key, [string]$Default) {
    $value = [Environment]::GetEnvironmentVariable($Key)
    if (-not $value -and (Test-Path .env)) {
        $match = Select-String -Path .env -Pattern "^$Key=(.*)$" | Select-Object -Last 1
        if ($match) { $value = $match.Matches[0].Groups[1].Value.Trim() }
    }
    if ($value) { return $value }
    return $Default
}

# COMPOSE_FILE set in the environment: Compose reads it by itself.
$ComposeArgs = @()
if (-not $env:COMPOSE_FILE) { $ComposeArgs = @('-f', 'docker-compose.prod.yml') }

function Invoke-Compose {
    & docker compose @ComposeArgs @args
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($args[0]) failed with code $LASTEXITCODE" }
}

function Get-ContainerId([string]$Service) {
    $id = & docker compose @ComposeArgs ps -q $Service
    if (-not $id) { throw "The $Service service is not running: start the stack first." }
    return ($id | Select-Object -First 1).Trim()
}

$db = Get-EnvValue 'ODOO_DB' 'verifiscale'
if ($db -notmatch '^[A-Za-z0-9_-]+$') { throw 'Invalid database name in ODOO_DB.' }
if (-not $BackupDir) { $BackupDir = Get-EnvValue 'BACKUP_DIR' '..\verifiscale-backups' }
if ($KeepDays -lt 0) { $KeepDays = [int](Get-EnvValue 'BACKUP_KEEP_DAYS' '0') }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$dest = Join-Path $BackupDir $stamp
New-Item -ItemType Directory -Force $dest | Out-Null
$dest = (Resolve-Path $dest).Path

# PowerShell changes the bytes a program writes to a pipe or to a redirected
# file. Each archive is written inside its container, then copied out.
$dbContainer = Get-ContainerId 'db'
$odooContainer = Get-ContainerId 'odoo'

Write-Host "Database $db -> $dest\db.dump"
Invoke-Compose exec -T db sh -c "pg_dump -U `$POSTGRES_USER -Fc -f /tmp/vf-backup.dump $db"
Invoke-Compose exec -T db pg_restore --list -f /dev/null /tmp/vf-backup.dump
& docker cp "${dbContainer}:/tmp/vf-backup.dump" (Join-Path $dest 'db.dump')
if ($LASTEXITCODE -ne 0) { throw 'Copy of the database dump failed.' }
Invoke-Compose exec -T db rm -f /tmp/vf-backup.dump

# The filestore is read after the dump: Odoo only adds files, so the archive
# holds every file the dump refers to.
Write-Host "Filestore -> $dest\filestore.tar.gz"
Invoke-Compose exec -T odoo mkdir -p "/var/lib/odoo/filestore/$db"
Invoke-Compose exec -T odoo tar -C /var/lib/odoo -czf /tmp/vf-filestore.tar.gz "filestore/$db"
& docker cp "${odooContainer}:/tmp/vf-filestore.tar.gz" (Join-Path $dest 'filestore.tar.gz')
if ($LASTEXITCODE -ne 0) { throw 'Copy of the filestore archive failed.' }
Invoke-Compose exec -T odoo rm -f /tmp/vf-filestore.tar.gz

# Same format as sha256sum, so that "sha256sum -c SHA256SUMS" works on Linux.
$sums = foreach ($name in 'db.dump', 'filestore.tar.gz') {
    $hash = (Get-FileHash -Algorithm SHA256 (Join-Path $dest $name)).Hash.ToLower()
    "$hash  $name"
}
[IO.File]::WriteAllText((Join-Path $dest 'SHA256SUMS'), (($sums -join "`n") + "`n"))

if ($KeepDays -gt 0) {
    Write-Host "Deleting backups older than $KeepDays days in $BackupDir"
    $limit = (Get-Date).AddDays(-$KeepDays)
    Get-ChildItem -Path $BackupDir -Directory |
        Where-Object { $_.Name -match '^20\d{6}-\d{6}$' -and $_.LastWriteTime -lt $limit } |
        ForEach-Object {
            Write-Host "  $($_.FullName)"
            Remove-Item -LiteralPath $_.FullName -Recurse -Force -Confirm:$false
        }
}

$size = (Get-ChildItem $dest | Measure-Object -Property Length -Sum).Sum
Write-Host ("Backup done: {0} ({1:N1} MB)" -f $dest, ($size / 1MB))
