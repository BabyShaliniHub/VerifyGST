<#
.SYNOPSIS
  Runs the backend test suite against the TEST stack, bringing the stack up first if needed.

.DESCRIPTION
  1. scripts\test-up.ps1 (idempotent): test database, migrations, throwaway test Neo4j.
  2. pytest with VERIFIGST_REQUIRE_DATABASES=1, so an unreachable test database fails the run
     instead of silently skipping tests.
  Extra pytest arguments can be passed with -PytestArgs, for example:  -PytestArgs tests\test_health.py

  Run:  powershell -NoProfile -ExecutionPolicy Bypass -File C:\VerifiGST\scripts\run-tests.ps1
#>
[CmdletBinding()]
param(
    [string[]]$PytestArgs = @('-rs')
)

$global:LASTEXITCODE = 0
& (Join-Path $PSScriptRoot 'test-up.ps1')
if ($LASTEXITCODE -ne 0) {
    Write-Host 'The test stack could not be started, so the tests were not run.' -ForegroundColor Red
    exit 1
}

$python = Join-Path $PSScriptRoot '..\backend\.venv\Scripts\python.exe'
$env:VERIFIGST_REQUIRE_DATABASES = '1'
Push-Location (Join-Path $PSScriptRoot '..\backend')
try {
    & $python -m pytest @PytestArgs
    $code = $LASTEXITCODE
}
finally {
    Pop-Location
    Remove-Item Env:VERIFIGST_REQUIRE_DATABASES -ErrorAction SilentlyContinue
}
exit $code
