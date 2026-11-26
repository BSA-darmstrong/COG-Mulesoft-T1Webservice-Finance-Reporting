<#
.SYNOPSIS
  Read-only backup of the Finance database with an integrity manifest. Changes nothing in the source database.
.DESCRIPTION
  Run on the server (chasm) as a Windows user that may run the PostgreSQL 17 client tools, with the DBA's own
  password supplied through PGPASSWORD for THIS console only (never typed into this script, never stored):
      $s = Read-Host 'postgres password' -AsSecureString
      $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
  and, when finished:  Remove-Item Env:PGPASSWORD
  Produces in -OutDir: finance_reporting.dump (pg_dump -Fc --create), globals.sql (roles, NO passwords),
  fingerprint-source.tsv, dump-contents.txt and manifest.json (sha256 of each). Source connections are forced
  read-only (default_transaction_read_only) so this script physically cannot write to the source.
  Confirms the source did not change while it ran (fingerprint before == after); if it did, repeat.
#>
[CmdletBinding()]
param(
    [string]$PgBin = 'D:\PostgreSQL\17\bin',
    [string]$HostName = '127.0.0.1',
    [int]$Port = 5433,
    [string]$Database = 'finance_reporting',
    [string]$AdminUser = 'postgres',
    [Parameter(Mandatory = $true)][string]$OutDir,
    [int]$RequiredMajor = 17,
    [string]$SourceDataDirectory = 'D:\PostgreSQL\finance\data'
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'TransitionTools.ps1')
$repoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent

$source = New-Target $PgBin $HostName $Port $AdminUser $Database
$facts = Get-ServerFacts $source
if ($facts.Major -ne $RequiredMajor) { throw "Server is PostgreSQL $($facts.Version); expected major $RequiredMajor. Use the matching client tools (D:\PostgreSQL\17\bin)." }
if (-not $facts.Superuser) { throw "Connected as $($facts.User), who is not a superuser; run as the DBA." }
$clientMajor = [int](((Invoke-Native (Get-Tool $source 'pg_dump') @('--version')).Out -replace '^\D*(\d+).*', '$1').Trim())
if ($clientMajor -ne $RequiredMajor) { throw "pg_dump is major $clientMajor but the server is $RequiredMajor." }
$dataDirectory = Get-DataDirectory $source
if ($SourceDataDirectory -and (($dataDirectory -replace '/', '\').TrimEnd('\') -ine ($SourceDataDirectory -replace '/', '\').TrimEnd('\'))) {
    throw "Connected server's data directory is '$dataDirectory', expected '$SourceDataDirectory'. Wrong instance (the original PostgreSQL instance must stay untouched)."
}
if (Test-Path -LiteralPath $OutDir) { throw "OutDir already exists: $OutDir (use a new folder)." }
$full = [System.IO.Path]::GetFullPath($OutDir)
if ($full.StartsWith([System.IO.Path]::GetFullPath($dataDirectory), [System.StringComparison]::OrdinalIgnoreCase)) { throw 'OutDir must not be inside the PostgreSQL data directory.' }
New-Item -ItemType Directory -Path $OutDir | Out-Null
try { & icacls.exe $OutDir '/inheritance:r' '/grant:r' "$($env:USERNAME):(OI)(CI)F" 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' | Out-Null } catch { Write-Warning 'Could not restrict folder permissions; restrict them manually.' }

Write-Step "Source: PostgreSQL $($facts.Version) port $($facts.Port) database $Database (read-only session)"
Write-Step 'Fingerprint (before dump)'
$before = Save-Fingerprint $source $repoRoot (Join-Path $OutDir 'fingerprint-source.tsv')

Write-Step 'pg_dump (custom format, includes CREATE DATABASE)'
$readOnly = Get-ConnectionEnvironment $source -ReadOnly
Invoke-Native (Get-Tool $source 'pg_dump') @('-w', '-h', $HostName, '-p', [string]$Port, '-U', $AdminUser, '-d', $Database, '-Fc', '--create', '-f', (Join-Path $OutDir 'finance_reporting.dump')) $readOnly | Out-Null
Write-Step 'pg_dumpall --globals-only (roles and memberships, no passwords)'
Invoke-Native (Get-Tool $source 'pg_dumpall') @('-w', '-h', $HostName, '-p', [string]$Port, '-U', $AdminUser, '--globals-only', '--no-role-passwords', '-f', (Join-Path $OutDir 'globals.sql')) $readOnly | Out-Null

Write-Step 'Fingerprint (after dump) - must equal the first'
$afterFile = Save-Fingerprint $source $repoRoot (Join-Path $OutDir 'fingerprint-source-after.tsv')
$drift = Compare-Fingerprint -Before (Read-Fingerprint $before) -After (Read-Fingerprint $afterFile) -Mode Restore
if ($drift.Problems.Count -gt 0) { throw "The source database CHANGED while the backup ran (e.g. a Phase 1 sync). Repeat the backup when it is idle.`n$($drift.Problems -join "`n")" }

Write-Step 'Verifying the dump is readable'
$toc = (Invoke-Native (Get-Tool $source 'pg_restore') @('--list', (Join-Path $OutDir 'finance_reporting.dump'))).Out
[System.IO.File]::WriteAllText((Join-Path $OutDir 'dump-contents.txt'), $toc, (New-Object System.Text.UTF8Encoding($false)))
foreach ($needle in @('TABLE DATA finance job_master', 'TABLE DATA finance classification', 'TABLE DATA ops sync_run', 'TABLE finance ledger_account')) {
    if ($toc -notmatch [regex]::Escape($needle)) { throw "Dump table of contents lacks '$needle'." }
}

function Get-Entry([string]$Name) {
    $path = Join-Path $OutDir $Name
    return [ordered]@{ file = $Name; bytes = (Get-Item -LiteralPath $path).Length; sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() }
}
$manifest = [ordered]@{
    created_utc = (Get-Date).ToUniversalTime().ToString('o')
    server_version = $facts.Version
    database = $Database
    port = $Port
    data_directory = $dataDirectory
    dump = Get-Entry 'finance_reporting.dump'
    globals = Get-Entry 'globals.sql'
    fingerprint = Get-Entry 'fingerprint-source.tsv'
    toc = Get-Entry 'dump-contents.txt'
    fingerprint_keys = (Read-Fingerprint $before).Count
}
[System.IO.File]::WriteAllText((Join-Path $OutDir 'manifest.json'), ($manifest | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
Write-Step "BACKUP COMPLETE: $OutDir"
Write-Host ("  dump sha256 {0} ({1:N0} bytes)" -f $manifest.dump.sha256, $manifest.dump.bytes)
Write-Host '  Next: copy nothing off the server; run Restore-And-Rehearse.ps1 against this folder.'
