<#
.SYNOPSIS
  Proves that a VerifiGST backup restores, without touching the live database.

.DESCRIPTION
  Verifies the backup's SHA-256, restores it into a NEW scratch database (verifigst_scratch_<time>),
  compares row counts, triggers and migration version with the backup's manifest, tries to UPDATE
  and DELETE protected rows in the copy (the database must refuse), then drops the scratch database.
  Exits with a non-zero code if any check fails.

  Run:  powershell -NoProfile -ExecutionPolicy Bypass -File C:\VerifiGST\scripts\restore-check.ps1
        (optional: -BackupFile <path>, -KeepDatabase)
#>
[CmdletBinding()]
param(
    [string]$BackupFile,
    [switch]$KeepDatabase
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'verifigst-common.ps1')

$failures = 0

function Write-Check {
    param([string]$Status, [string]$Message)
    if ($Status -eq 'FAIL') { $script:failures++ }
    $color = 'Gray'
    if ($Status -eq 'PASS') { $color = 'Green' }
    elseif ($Status -eq 'FAIL') { $color = 'Red' }
    elseif ($Status -eq 'SKIP') { $color = 'Yellow' }
    Write-Host ('[{0}] {1}' -f $Status, $Message) -ForegroundColor $color
}

function Get-ErrorLine {
    param($Result)
    $line = $Result.Lines | Where-Object { $_ -match 'ERROR' } | Select-Object -First 1
    if ($null -eq $line) { return 'refused' }
    return $line
}

$scratch = $null
$created = $false
$insideDump = $null

try {
    Write-Host 'VerifiGST backup restore check'
    Assert-ContainerRunning

    if (-not $BackupFile) {
        $newest = Get-ChildItem -LiteralPath 'C:\VerifiGST-backups' -Filter 'verifigst-*.dump' -File |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($null -eq $newest) { throw 'No backup found in C:\VerifiGST-backups. Run scripts\backup-postgres.ps1 first.' }
        $BackupFile = $newest.FullName
    }
    $BackupFile = (Resolve-Path -LiteralPath $BackupFile).Path
    $name = Split-Path -Leaf $BackupFile
    Write-Host "Backup file: $BackupFile"

    # 1. The file must match the checksum recorded when it was made.
    $shaFile = $BackupFile + '.sha256'
    if (-not (Test-Path -LiteralPath $shaFile)) { throw "The checksum file $shaFile is missing." }
    $expectedHash = ((Get-Content -LiteralPath $shaFile -TotalCount 1) -split '\s+')[0].ToLower()
    if ($expectedHash -ne (Get-Sha256 -Path $BackupFile)) {
        throw 'The backup file does not match its recorded SHA-256. It may be damaged or altered. Do not use it.'
    }
    Write-Check 'PASS' 'The file matches its recorded SHA-256.'

    $manifestFile = $BackupFile + '.manifest.txt'
    if (-not (Test-Path -LiteralPath $manifestFile)) { throw "The manifest file $manifestFile is missing." }
    $expected = Convert-FactLines -Lines @(Get-Content -LiteralPath $manifestFile)

    # 2. Restore into a new scratch database. The live database is never touched.
    $scratch = 'verifigst_scratch_' + (Get-Date -Format 'yyyyMMdd_HHmmss')
    Assert-ScratchName -Name $scratch
    $insideDump = "/tmp/$name"

    $copyIn = Invoke-Native -Exe 'docker' -Arguments @('cp', $BackupFile, ($Container + ':' + $insideDump))
    if ($copyIn.ExitCode -ne 0) { throw "docker cp failed:`n$($copyIn.Text)" }

    $create = Invoke-InContainer -Command ('createdb -U $POSTGRES_USER {0}' -f $scratch)
    if ($create.ExitCode -ne 0) { throw "createdb failed:`n$($create.Text)" }
    $created = $true
    Write-Check 'PASS' "Created the scratch database $scratch. The live database is not touched."

    $restore = Invoke-InContainer -Command ('pg_restore -U $POSTGRES_USER -d {0} --no-owner --no-privileges --exit-on-error {1}' -f $scratch, $insideDump)
    if ($restore.ExitCode -ne 0) { throw "pg_restore failed:`n$($restore.Text)" }
    Write-Check 'PASS' 'pg_restore finished without errors.'

    # 3. Row counts, triggers and migration version must match the manifest.
    $restored = Get-DatabaseFacts -Database $scratch
    foreach ($key in ($expected.Counts.Keys | Sort-Object)) {
        if (-not $restored.Counts.ContainsKey($key)) {
            Write-Check 'FAIL' "$key is missing after the restore."
            continue
        }
        if ($restored.Counts[$key] -eq $expected.Counts[$key]) {
            Write-Check 'PASS' ('{0,-34} {1,8} rows' -f $key, $restored.Counts[$key])
        }
        else {
            Write-Check 'FAIL' ('{0,-34} backup {1}, restored {2}' -f $key, $expected.Counts[$key], $restored.Counts[$key])
        }
    }
    foreach ($key in $restored.Counts.Keys) {
        if (-not $expected.Counts.ContainsKey($key)) { Write-Check 'FAIL' "$key exists after the restore but not in the manifest." }
    }

    $missing = @($expected.Triggers | Where-Object { $restored.Triggers -notcontains $_ })
    $extra = @($restored.Triggers | Where-Object { $expected.Triggers -notcontains $_ })
    if ($missing.Count -eq 0 -and $extra.Count -eq 0) {
        Write-Check 'PASS' ('All {0} triggers are present after the restore.' -f $expected.Triggers.Count)
    }
    else {
        Write-Check 'FAIL' ('Triggers differ. Missing: {0}. Unexpected: {1}.' -f ($missing -join ', '), ($extra -join ', '))
    }

    if ($restored.Alembic -eq $expected.Alembic) {
        Write-Check 'PASS' "The migration version is $($restored.Alembic), as in the backup."
    }
    else {
        Write-Check 'FAIL' "The migration version is $($restored.Alembic) but the backup has $($expected.Alembic)."
    }

    # 4. Append-only protection must survive the restore. These attempts run on the COPY only.
    $protected = @(
        @{ Table = 'audit_events'; Column = 'actor' },
        @{ Table = 'case_notes'; Column = 'body' },
        @{ Table = 'case_evidence_items'; Column = 'description' }
    )
    foreach ($item in $protected) {
        $table = $item.Table
        $column = $item.Column
        $key = "public.$table"
        if (-not $restored.Counts.ContainsKey($key)) { Write-Check 'SKIP' "$table is not in this database."; continue }
        if ($restored.Counts[$key] -eq 0) { Write-Check 'SKIP' "$table has no rows to test against."; continue }

        $probe = Invoke-Psql -Database $scratch -Sql "SELECT $column FROM $table LIMIT 1;"
        if ($probe.ExitCode -ne 0) { Write-Check 'FAIL' "Could not read $table.$column to prepare the test."; continue }

        $update = Invoke-Psql -Database $scratch -Sql "UPDATE $table SET $column = 'tamper';"
        if ($update.ExitCode -eq 0) { Write-Check 'FAIL' "$table ACCEPTED an UPDATE in the restored copy. Append-only protection is missing." }
        else { Write-Check 'PASS' ("$table refused an UPDATE: " + (Get-ErrorLine -Result $update)) }

        $delete = Invoke-Psql -Database $scratch -Sql "DELETE FROM $table;"
        if ($delete.ExitCode -eq 0) { Write-Check 'FAIL' "$table ACCEPTED a DELETE in the restored copy. Append-only protection is missing." }
        else { Write-Check 'PASS' ("$table refused a DELETE: " + (Get-ErrorLine -Result $delete)) }
    }
    $afterTests = Get-DatabaseFacts -Database $scratch
    $changed = @($protected | Where-Object {
        $k = 'public.' + $_.Table
        $restored.Counts.ContainsKey($k) -and $afterTests.Counts[$k] -ne $restored.Counts[$k]
    })
    if ($changed.Count -eq 0) { Write-Check 'PASS' 'No protected rows changed or disappeared during the tamper attempts.' }
    else { Write-Check 'FAIL' 'Protected rows changed during the tamper attempts.' }
}
catch {
    Write-Host ''
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    $script:failures++
}
finally {
    if ($created) {
        if ($KeepDatabase) {
            Write-Host ''
            Write-Host "The restored copy $scratch was kept. Remove it later with:"
            Write-Host ('  docker exec {0} sh -c ''dropdb -U $POSTGRES_USER {1}''' -f $Container, $scratch)
        }
        else {
            Assert-ScratchName -Name $scratch
            $drop = Invoke-InContainer -Command ('dropdb -U $POSTGRES_USER --if-exists {0}' -f $scratch)
            if ($drop.ExitCode -eq 0) { Write-Host "Dropped the scratch database $scratch." }
            else { Write-Host "Could not drop $scratch. It is only a scratch copy, so remove it by hand." -ForegroundColor Yellow }
        }
    }
    if ($insideDump) { [void](Invoke-InContainer -Command ('rm -f {0}' -f $insideDump)) }
}

Write-Host ''
if ($failures -gt 0) {
    Write-Host "RESULT: $failures check(s) failed." -ForegroundColor Red
    exit 1
}
Write-Host 'RESULT: every check passed. This backup restores and keeps its protections.' -ForegroundColor Green
exit 0
