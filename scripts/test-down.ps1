<#
.SYNOPSIS
  Stops and removes the throwaway test Neo4j container. Nothing else.

.DESCRIPTION
  The test database verifigst_test stays inside the Postgres container; it holds only test data.
  Runs "docker compose down" for the test project only. It never uses -v and never touches the
  development containers or any volume.

  Run:  powershell -NoProfile -ExecutionPolicy Bypass -File C:\VerifiGST\scripts\test-down.ps1
#>
[CmdletBinding()]
param()

$compose = Join-Path $PSScriptRoot '..\docker-compose.test.yml'
docker compose -f $compose down
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Stopping the test Neo4j failed. Is Docker running?'
    exit 1
}
Write-Host 'The test Neo4j is stopped and removed. The development databases were not touched.'
