<#
.SYNOPSIS
  Reads the development databases (read-only) and optionally saves or compares a snapshot.

.DESCRIPTION
  Prints a row count for every PostgreSQL table, the value of each sequence (including the case-number
  sequence) and the Neo4j node and relationship counts.
    -Save <file>     write the snapshot to a file
    -Compare <file>  compare the current state with a saved snapshot (exit code 1 if different)
  Use it before and after anything that could touch development data.

  Run:  powershell -NoProfile -ExecutionPolicy Bypass -File C:\VerifiGST\scripts\dev-snapshot.ps1
#>
[CmdletBinding()]
param(
    [string]$Save,
    [string]$Compare
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'verifigst-common.ps1')

try {
    Assert-ContainerRunning
    $facts = Get-DatabaseFacts -Database $LiveDatabaseVariable
    $lines = @()
    foreach ($key in ($facts.Counts.Keys | Sort-Object)) {
        $lines += ('rows ' + $key + ' ' + $facts.Counts[$key])
    }

    $sequences = Invoke-Psql -Database $LiveDatabaseVariable -Sql "SELECT 'sequence ' || sequencename || ' ' || coalesce(last_value::text, 'unused') FROM pg_sequences WHERE schemaname = 'public' ORDER BY sequencename;"
    if ($sequences.ExitCode -ne 0) { throw "Reading the sequences failed:`n$($sequences.Text)" }
    $lines += $sequences.Lines

    $backend = Join-Path $PSScriptRoot '..\backend'
    $python = Join-Path $backend '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'The backend virtual environment is missing (backend\.venv).' }
    $code = @(
        'from app.core.settings import get_settings',
        'from app.graph.client import create_driver',
        'driver = create_driver(get_settings())',
        'with driver.session() as session:',
        '    nodes = session.run("MATCH (n) RETURN count(n) AS c").single()["c"]',
        '    edges = session.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]',
        'print("graph nodes", nodes, "relationships", edges)',
        'driver.close()'
    ) -join "`n"
    Push-Location $backend
    try {
        $graph = Invoke-Native -Exe $python -Arguments @('-') -StdIn $code -HasStdIn
    }
    finally {
        Pop-Location
    }
    if ($graph.ExitCode -ne 0) { throw "Reading the graph failed:`n$($graph.Text)" }
    $lines += $graph.Lines

    $lines | ForEach-Object { Write-Host $_ }

    if ($Save) {
        Set-Content -LiteralPath $Save -Value $lines -Encoding ascii
        Write-Host ''
        Write-Host "Snapshot saved to $Save"
    }
    if ($Compare) {
        $expected = @(Get-Content -LiteralPath $Compare)
        $difference = Compare-Object -ReferenceObject $expected -DifferenceObject $lines
        Write-Host ''
        if (-not $difference) {
            Write-Host 'IDENTICAL: the development data matches the saved snapshot.' -ForegroundColor Green
        }
        else {
            Write-Host 'DIFFERENT from the saved snapshot (<= saved, => now):' -ForegroundColor Red
            $difference | ForEach-Object { Write-Host ('  ' + $_.SideIndicator + ' ' + $_.InputObject) }
            exit 1
        }
    }
}
catch {
    Write-Host ''
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
