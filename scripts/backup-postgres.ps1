<#
.SYNOPSIS
  Backs up the VerifiGST PostgreSQL database to a folder outside the repository.

.DESCRIPTION
  Runs pg_dump inside the verifigst-postgres container, copies the archive out, and writes a
  SHA-256 checksum file and a manifest (row counts, triggers, migration version) beside it.
  Read-only for the database. Never removes volumes or old backups.

  Run:  powershell -NoProfile -ExecutionPolicy Bypass -File C:\VerifiGST\scripts\backup-postgres.ps1
#>
[CmdletBinding()]
param(
    [string]$OutputDir = 'C:\VerifiGST-backups'
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'verifigst-common.ps1')

try {
    $repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path.TrimEnd('\') + '\'
    $outputFull = [System.IO.Path]::GetFullPath($OutputDir)
    if (($outputFull.TrimEnd('\') + '\').StartsWith($repoRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The backup folder must be outside the repository. Choose a path other than $outputFull."
    }

    Write-Host 'VerifiGST PostgreSQL backup'
    Assert-ContainerRunning
    New-Item -ItemType Directory -Force -Path $outputFull | Out-Null

    $before = Get-DatabaseFacts -Database $LiveDatabaseVariable
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $name = "verifigst-$stamp.dump"
    $inside = "/tmp/$name"
    $destination = Join-Path $outputFull $name
    if (Test-Path -LiteralPath $destination) { throw "The file $destination already exists." }

    try {
        $dump = Invoke-InContainer -Command ('pg_dump -U $POSTGRES_USER -d $POSTGRES_DB -Fc -Z 6 -f {0}' -f $inside)
        if ($dump.ExitCode -ne 0) { throw "pg_dump failed:`n$($dump.Text)" }

        $list = Invoke-InContainer -Command ('pg_restore -l {0}' -f $inside)
        if ($list.ExitCode -ne 0) { throw "The archive could not be read back:`n$($list.Text)" }
        $dataEntries = @($list.Lines | Where-Object { $_ -match 'TABLE DATA' }).Count

        $copy = Invoke-Native -Exe 'docker' -Arguments @('cp', ($Container + ':' + $inside), $destination)
        if ($copy.ExitCode -ne 0) { throw "docker cp failed:`n$($copy.Text)" }
    }
    finally {
        [void](Invoke-InContainer -Command ('rm -f {0}' -f $inside))
    }

    $size = (Get-Item -LiteralPath $destination).Length
    if ($size -le 0) { throw 'The backup file is empty.' }

    $after = Get-DatabaseFacts -Database $LiveDatabaseVariable
    if (-not (Test-FactsEqual -A $before -B $after)) {
        Remove-Item -LiteralPath $destination
        throw 'The database changed while the backup was running, so its record counts cannot be trusted. Run the backup again.'
    }

    $hash = Get-Sha256 -Path $destination
    Set-Content -LiteralPath ($destination + '.sha256') -Value ("$hash  $name") -Encoding ascii

    $manifest = @(
        '# VerifiGST backup manifest',
        ('created|' + (Get-Date -Format 'o')),
        ('file|' + $name),
        ('server|' + $before.Server),
        ('alembic|' + $before.Alembic)
    )
    foreach ($key in ($before.Counts.Keys | Sort-Object)) {
        $manifest += ('count|' + $key + '|' + $before.Counts[$key])
    }
    foreach ($trigger in $before.Triggers) {
        $manifest += ('trigger|' + $trigger)
    }
    Set-Content -LiteralPath ($destination + '.manifest.txt') -Value $manifest -Encoding ascii

    $totalRows = ($before.Counts.Values | Measure-Object -Sum).Sum
    Write-Host ''
    Write-Host "Backup file  : $destination"
    Write-Host ('Size         : {0:N0} bytes' -f $size)
    Write-Host "SHA-256      : $hash"
    Write-Host ('Tables       : {0} ({1:N0} rows)' -f $before.Counts.Count, $totalRows)
    Write-Host "Data entries : $dataEntries in the archive"
    Write-Host "Migration    : $($before.Alembic)"
    Write-Host ''
    Write-Host 'Backup finished. Next: run scripts\restore-check.ps1 to prove this file restores.'
}
catch {
    Write-Host ''
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
