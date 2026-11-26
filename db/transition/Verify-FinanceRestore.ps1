<#
.SYNOPSIS
  Read-only: proves that a database restored from the verified backup is identical to the original backed-up state.
  Used in recovery BEFORE any cut-over. Changes nothing.
.DESCRIPTION
  Compares the fingerprint of -Database (default finance_reporting_restored) with the backup's fingerprint-source.tsv.
  Cluster-wide role and membership keys are excluded: roles created by P000 are cluster-wide and may legitimately remain.
  PGPASSWORD (DBA, this console only) is inherited; it is cleared when the script ends.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BackupDir,
    [string]$Database = 'finance_reporting_restored',
    [string]$PgBin = 'D:\PostgreSQL\17\bin',
    [string]$HostName = '127.0.0.1',
    [int]$Port = 5433,
    [string]$AdminUser = 'postgres'
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'TransitionTools.ps1')
$repoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$exitCode = 0
$work = Join-Path ([System.IO.Path]::GetTempPath()) ('finance-restore-verify-' + [guid]::NewGuid().ToString('N'))
try {
    $manifest = Get-Content -LiteralPath (Join-Path $BackupDir 'manifest.json') -Raw | ConvertFrom-Json
    $original = Test-ManifestFile $manifest $BackupDir 'fingerprint'
    New-Item -ItemType Directory -Path $work | Out-Null
    $target = New-Target $PgBin $HostName $Port $AdminUser $Database
    $file = Save-Fingerprint $target $repoRoot (Join-Path $work 'restored.tsv')
    $keep = { param($map) $r = [ordered]@{}; foreach ($k in $map.Keys) { if ($k -notmatch '^(role|member)\|') { $r[$k] = $map[$k] } }; $r }
    $cmp = Compare-Fingerprint -Before (& $keep (Read-Fingerprint $original)) -After (& $keep (Read-Fingerprint $file)) -Mode Restore
    if ($cmp.Problems.Count -gt 0) {
        $cmp.Problems | ForEach-Object { Write-Host "  $_" }
        Write-Host "RESTORE NOT VERIFIED: '$Database' differs from the backed-up state. Do not cut over." -ForegroundColor Red
        $exitCode = 1
    } else {
        Write-Host "RESTORE VERIFIED: '$Database' matches the backup fingerprint ($($cmp.BeforeKeys) keys: rows, digests, owners, grants, constraints, indexes, functions)."
    }
}
catch { Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red; $exitCode = 1 }
finally {
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
exit $exitCode
