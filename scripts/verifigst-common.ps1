# Shared helpers for the VerifiGST database scripts. Dot-sourced by backup-postgres.ps1 and
# restore-check.ps1. Windows PowerShell 5.1 compatible.
# These helpers only talk to the one container named below. They never remove volumes.

$Container = 'verifigst-postgres'
# Expanded inside the container, so this script never handles a database name or a password.
$LiveDatabaseVariable = '$POSTGRES_DB'

function Invoke-Native {
    param(
        [string]$Exe,
        [string[]]$Arguments,
        [string]$StdIn,
        [switch]$HasStdIn
    )
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($HasStdIn) {
            $raw = $StdIn | & $Exe @Arguments 2>&1
        }
        else {
            $raw = & $Exe @Arguments 2>&1
        }
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    $lines = @()
    foreach ($item in @($raw)) {
        if ($null -ne $item) { $lines += ([string]$item).TrimEnd() }
    }
    return [pscustomobject]@{ ExitCode = $code; Lines = $lines; Text = ($lines -join "`n") }
}

function Invoke-InContainer {
    param(
        [string]$Command,
        [string]$StdIn,
        [switch]$HasStdIn
    )
    if ($HasStdIn) {
        return Invoke-Native -Exe 'docker' -Arguments @('exec', '-i', $Container, 'sh', '-c', $Command) -StdIn $StdIn -HasStdIn
    }
    return Invoke-Native -Exe 'docker' -Arguments @('exec', $Container, 'sh', '-c', $Command)
}

function Invoke-Psql {
    param([string]$Database, [string]$Sql)
    $command = 'psql -U $POSTGRES_USER -d {0} -At -v ON_ERROR_STOP=1' -f $Database
    return Invoke-InContainer -Command $command -StdIn $Sql -HasStdIn
}

function Assert-ContainerRunning {
    $result = Invoke-Native -Exe 'docker' -Arguments @('inspect', '-f', '{{.State.Running}}', $Container)
    if ($result.ExitCode -ne 0 -or $result.Text -ne 'true') {
        throw "The container '$Container' is not running. Start it with scripts\dev-up.ps1 and try again."
    }
}

function Assert-ScratchName {
    param([string]$Name)
    if ($Name -notmatch '^verifigst_scratch_[0-9]{8}_[0-9]{6}$') {
        throw "Refusing to use the database name '$Name'. Only scratch names such as verifigst_scratch_20261206_101500 are allowed."
    }
}

function Get-Sha256 {
    param([string]$Path)
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLower()
}

# What a backup must preserve: a row count for every table, the triggers, and the migration version.
$FactsSql = @"
SELECT 'server|' || current_setting('server_version');
SELECT 'alembic|' || version_num FROM alembic_version;
SELECT 'count|' || table_schema || '.' || table_name || '|' || (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text FROM information_schema.tables WHERE table_type = 'BASE TABLE' AND table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY table_schema, table_name;
SELECT 'trigger|' || n.nspname || '.' || c.relname || '.' || t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE NOT t.tgisinternal AND n.nspname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1;
"@

function Convert-FactLines {
    param([string[]]$Lines)
    $facts = @{ Counts = @{}; Triggers = @(); Alembic = ''; Server = '' }
    foreach ($line in $Lines) {
        $parts = $line.Split('|')
        if ($parts.Length -lt 2) { continue }
        switch ($parts[0]) {
            'count'   { if ($parts.Length -ge 3) { $facts.Counts[$parts[1]] = [int64]$parts[2] } }
            'trigger' { $facts.Triggers += $parts[1] }
            'alembic' { $facts.Alembic = $parts[1] }
            'server'  { $facts.Server = $parts[1] }
        }
    }
    $facts.Triggers = @($facts.Triggers | Sort-Object)
    return $facts
}

function Get-DatabaseFacts {
    param([string]$Database)
    $result = Invoke-Psql -Database $Database -Sql $FactsSql
    if ($result.ExitCode -ne 0) { throw "Reading the database facts failed:`n$($result.Text)" }
    $facts = Convert-FactLines -Lines $result.Lines
    if ($facts.Counts.Count -eq 0 -or $facts.Alembic -eq '') {
        throw 'The database facts query returned no tables or no migration version.'
    }
    return $facts
}

function Test-FactsEqual {
    param($A, $B)
    if ($A.Alembic -ne $B.Alembic) { return $false }
    if (($A.Triggers -join ',') -ne ($B.Triggers -join ',')) { return $false }
    if ($A.Counts.Count -ne $B.Counts.Count) { return $false }
    foreach ($key in $A.Counts.Keys) {
        if (-not $B.Counts.ContainsKey($key)) { return $false }
        if ($A.Counts[$key] -ne $B.Counts[$key]) { return $false }
    }
    return $true
}
