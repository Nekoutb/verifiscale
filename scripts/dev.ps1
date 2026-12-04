<#
.SYNOPSIS
    VeriFiscale developer helper (Docker Compose wrapper).
.EXAMPLE
    ./scripts/dev.ps1 up
    ./scripts/dev.ps1 install            # install verifiscale + web_responsive (full-screen app menu) in the dev DB
    ./scripts/dev.ps1 upgrade
    ./scripts/dev.ps1 test               # fresh test DB, install + run tagged tests
    ./scripts/dev.ps1 i18n               # re-export addons/verifiscale/i18n/fr.po template
    ./scripts/dev.ps1 shell | logs | down | reset
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('up', 'down', 'logs', 'install', 'upgrade', 'test', 'shell', 'i18n', 'reset')]
    [string]$Command = 'up',
    [string]$Module = 'verifiscale',
    [string]$Database = ''
)

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

if (-not (Test-Path .env)) {
    Write-Host 'No .env found: creating one from .env.example with a random DB password.'
    $pw = -join ((48..57) + (97..122) | Get-Random -Count 24 | ForEach-Object { [char]$_ })
    (Get-Content .env.example) -replace 'change-me', $pw | Set-Content .env -Encoding utf8
}
$envDb = (Select-String -Path .env -Pattern '^ODOO_DB=(.+)$').Matches.Groups[1].Value
if (-not $Database) { $Database = if ($envDb) { $envDb } else { 'verifiscale_dev' } }

function Invoke-Odoo([string[]]$OdooArgs) {
    docker compose run --rm odoo odoo @OdooArgs
    if ($LASTEXITCODE -ne 0) { throw "odoo exited with code $LASTEXITCODE" }
}

switch ($Command) {
    'up'      { docker compose up -d --build; Write-Host 'Odoo: http://localhost:8069' }
    'down'    { docker compose down }
    'logs'    { docker compose logs -f odoo }
    'install' { docker compose up -d db; Invoke-Odoo @('-d', $Database, '-i', "$Module,web_responsive", '--stop-after-init') }
    'upgrade' { docker compose up -d db; Invoke-Odoo @('-d', $Database, '-u', $Module, '--stop-after-init') }
    'test' {
        docker compose up -d db
        docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" --if-exists verifiscale_test'
        Invoke-Odoo @('-d', 'verifiscale_test', '-i', $Module, '--test-enable',
                      '--test-tags', "/$Module", '--stop-after-init')
    }
    'shell'   { docker compose run --rm odoo odoo shell -d $Database }
    'i18n' {
        $sh = 'printf "[options]\naddons_path=/mnt/extra-addons\ndb_host=db\ndb_user=$USER\ndb_password=$PASSWORD\n" > /tmp/c.conf; ' +
              "odoo i18n export -c /tmp/c.conf -d $Database -l pot -o - $Module"
        docker compose run --rm -T odoo sh -c $sh | Set-Content "addons/$Module/i18n/$Module.pot" -Encoding utf8
        Write-Host "Template written to addons/$Module/i18n/$Module.pot - merge new strings into fr.po."
    }
    'reset' {
        docker compose down
        docker volume rm verifiscale_pgdata verifiscale_odoo-data
        Write-Host 'Volumes removed. Run: ./scripts/dev.ps1 install'
    }
}
