<#
.SYNOPSIS
  Starts the test stack: the verifigst_test PostgreSQL database and a throwaway test Neo4j.

.DESCRIPTION
  1. Creates the database verifigst_test inside the existing Postgres container, if it is missing.
  2. Migrates ONLY that database to the latest revision (alembic upgrade head).
  3. Starts the test Neo4j (docker-compose.test.yml, port 7690) and waits until it is healthy.
  Never touches the development database, the development Neo4j or any volume.

  Run:  powershell -NoProfile -ExecutionPolicy Bypass -File C:\VerifiGST\scripts\test-up.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'verifigst-common.ps1')

$TestDatabase = 'verifigst_test'
$TestGraphContainer = 'verifigst-neo4j-test'
$compose = Join-Path $PSScriptRoot '..\docker-compose.test.yml'
$backend = Join-Path $PSScriptRoot '..\backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'

function Assert-TestDatabaseName {
    param([string]$Name)
    if ($Name -ne 'verifigst_test') { throw "Refusing to use the database name '$Name'." }
}

try {
    Write-Host 'VerifiGST test stack'
    Assert-TestDatabaseName -Name $TestDatabase
    if (-not (Test-Path -LiteralPath $python)) {
        throw 'The backend virtual environment is missing (backend\.venv). Create it first.'
    }
    Assert-ContainerRunning

    # 1. The test database, inside the existing Postgres container.
    $exists = Invoke-Psql -Database 'postgres' -Sql "SELECT 1 FROM pg_database WHERE datname = '$TestDatabase';"
    if ($exists.ExitCode -ne 0) { throw "Could not look for the test database:`n$($exists.Text)" }
    if ($exists.Text.Trim() -eq '1') {
        Write-Host "Test database $TestDatabase already exists."
    }
    else {
        $create = Invoke-InContainer -Command ('createdb -U $POSTGRES_USER {0}' -f $TestDatabase)
        if ($create.ExitCode -ne 0) { throw "createdb failed:`n$($create.Text)" }
        Write-Host "Created the test database $TestDatabase."
    }

    # 2. Migrate that database only.
    $previous = $env:POSTGRES_DB
    $env:POSTGRES_DB = $TestDatabase
    try {
        Push-Location $backend
        $migrate = Invoke-Native -Exe $python -Arguments @('-m', 'alembic', 'upgrade', 'head')
    }
    finally {
        Pop-Location
        $env:POSTGRES_DB = $previous
    }
    if ($migrate.ExitCode -ne 0) { throw "alembic failed:`n$($migrate.Text)" }
    $revision = Invoke-Psql -Database $TestDatabase -Sql 'SELECT version_num FROM alembic_version;'
    if ($revision.ExitCode -ne 0) { throw "The test database has no migration version:`n$($revision.Text)" }
    Write-Host "Test database migrated to revision $($revision.Text.Trim())."

    # 3. The throwaway test Neo4j.
    $up = Invoke-Native -Exe 'docker' -Arguments @('compose', '-f', $compose, 'up', '-d')
    if ($up.ExitCode -ne 0) { throw "Starting the test Neo4j failed:`n$($up.Text)" }

    $healthy = $false
    for ($i = 0; $i -lt 60; $i++) {
        $state = Invoke-Native -Exe 'docker' -Arguments @('inspect', '--format', '{{.State.Health.Status}}', $TestGraphContainer)
        if ($state.ExitCode -eq 0 -and $state.Text -eq 'healthy') { $healthy = $true; break }
        Start-Sleep -Seconds 3
    }
    if (-not $healthy) { throw 'The test Neo4j did not become healthy within three minutes.' }

    Write-Host ''
    Write-Host 'Test stack is ready: PostgreSQL database verifigst_test and Neo4j on 127.0.0.1:7690.'
    Write-Host 'Run the tests with:  cd C:\VerifiGST\backend ; .\.venv\Scripts\python.exe -m pytest -q -rs'
}
catch {
    Write-Host ''
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
