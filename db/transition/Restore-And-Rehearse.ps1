<#
.SYNOPSIS
  Restores a verified backup into a THROWAWAY PostgreSQL cluster and rehearses the full ledger migration and the rollback there.
  It never connects to the Finance server (port 5433) or the original instance.
.DESCRIPTION
  Creates a new cluster (initdb) in -ScratchDir on loopback only, on -ScratchPort, with a random one-time password that
  exists only in this process. Then: verifies the manifest hashes; restores globals + database; proves the restored copy is
  identical to the original fingerprint; runs the read-only inspection; applies P000, P001, V002, V003 and the grants via the
  SAME function used for the real migration; compares before/after fingerprints and runs the post-migration assertions;
  finally restores the dump into a second database to prove rollback. Writes rehearsal-report.txt in -ScratchDir.
  Stops the scratch server at the end. With -Cleanup it also deletes the scratch folder (only if this script created it).
  No admin password is requested: the scratch cluster is separate from the Finance cluster.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BackupDir,
    [string]$PgBin = 'D:\PostgreSQL\17\bin',
    [string]$ScratchDir = 'D:\finance-restore-rehearsal',
    [int]$ScratchPort = 5443,
    [int]$RequiredMajor = 17,
    [switch]$SkipReader,
    [switch]$KeepMigrationLogin,
    [switch]$Cleanup
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'TransitionTools.ps1')
$repoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent

if ($ScratchPort -in 5432, 5433) { throw "ScratchPort $ScratchPort belongs to an existing PostgreSQL instance. Choose another (default 5443)." }
if (Test-Path -LiteralPath $ScratchDir) { throw "ScratchDir already exists: $ScratchDir (choose a new folder; never reuse one)." }
if ($ScratchDir -match 'PostgreSQL\\finance\\data|PostgreSQL\\\d+\\data') { throw 'ScratchDir looks like a PostgreSQL data directory.' }
$listener = Get-NetTCPConnection -LocalPort $ScratchPort -State Listen -ErrorAction SilentlyContinue
if ($listener) { throw "Something already listens on port $ScratchPort." }

# 0. Manifest and hashes
$manifest = Get-Content -LiteralPath (Join-Path $BackupDir 'manifest.json') -Raw | ConvertFrom-Json
$dump = Test-ManifestFile $manifest $BackupDir 'dump'
$globals = Test-ManifestFile $manifest $BackupDir 'globals'
$sourceFingerprint = Test-ManifestFile $manifest $BackupDir 'fingerprint'
Write-Step "Backup verified (dump sha256 $($manifest.dump.sha256.Substring(0, 12))...)"

New-Item -ItemType Directory -Path $ScratchDir | Out-Null
Set-Content -LiteralPath (Join-Path $ScratchDir '.finance-rehearsal-scratch') -Value 'created by Restore-And-Rehearse.ps1'
$work = Join-Path $ScratchDir 'work'
New-Item -ItemType Directory -Path $work | Out-Null
$report = New-Object System.Collections.Generic.List[string]
$passed = $true
function Add-Report([string]$Line) { $report.Add($Line); Write-Host $Line }

$password = New-RandomPassword
$passwordFile = Join-Path $env:TEMP ('finance-scratch-' + [guid]::NewGuid().ToString('N') + '.pw')
$data = Join-Path $ScratchDir 'data'
$scratch = New-Target $PgBin '127.0.0.1' $ScratchPort 'rehearsal_admin' 'postgres' $password
$started = $false
try {
    Set-Content -LiteralPath $passwordFile -Value $password -NoNewline -Encoding ASCII
    Write-Step 'Creating the throwaway cluster'
    Invoke-Native (Get-Tool $scratch 'initdb') @('-D', $data, '-U', 'rehearsal_admin', '-A', 'scram-sha-256', '--pwfile', $passwordFile, '-E', 'UTF8') | Out-Null
    Remove-Item -LiteralPath $passwordFile -Force
    Start-PostgresServer $scratch $data (Join-Path $ScratchDir 'scratch.log') $ScratchPort
    $started = $true
    $facts = Get-ServerFacts $scratch
    if ($facts.Major -ne $RequiredMajor) { throw "Scratch server is major $($facts.Major), expected $RequiredMajor." }
    if ($facts.Port -ne $ScratchPort) { throw "Connected to port $($facts.Port), expected $ScratchPort. Aborting." }
    Add-Report "BACKUP dump sha256 $($manifest.dump.sha256)"
    Add-Report "SCRIPT BUNDLE sha256 $((Get-MigrationBundle $repoRoot -IncludeReader:(-not $SkipReader)).Sha256) (reader $(if ($SkipReader) { 'excluded' } else { 'included' }))"
    Add-Report "Scratch cluster: PostgreSQL $($facts.Version) on 127.0.0.1:$ScratchPort (data $data)"

    Write-Step 'Restoring roles and the database'
    Invoke-Psql -Target $scratch -Files @($globals) | Out-Null
    Invoke-Native (Get-Tool $scratch 'pg_restore') @('-w', '-h', '127.0.0.1', '-p', [string]$ScratchPort, '-U', 'rehearsal_admin', '-d', 'postgres', '--create', '--exit-on-error', $dump) @{ PGPASSWORD = $password } | Out-Null
    $restored = New-Target $PgBin '127.0.0.1' $ScratchPort 'rehearsal_admin' $manifest.database $password

    Write-Step 'Check 1: restored copy is identical to the original (fingerprint)'
    $restoredFile = Save-Fingerprint $restored $repoRoot (Join-Path $work 'fingerprint-restored.tsv')
    $original = Read-Fingerprint $sourceFingerprint
    $cmp = Compare-Fingerprint -Before $original -After (Read-Fingerprint $restoredFile) -Mode Restore -AllowedExtraKeys @('role|rehearsal_admin')
    if ($cmp.Problems.Count -gt 0) { $passed = $false; Add-Report 'FAIL restore fidelity:'; $cmp.Problems | ForEach-Object { Add-Report "  $_" } }
    else { Add-Report "PASS restore fidelity: $($cmp.BeforeKeys) fingerprint keys identical (rows, digests, owners, grants, constraints, indexes, functions, roles)" }

    Write-Step 'Check 2: read-only inspection script runs on the restored copy'
    $inspection = Invoke-Psql -Target $restored -Grid -Files @((Join-Path $repoRoot 'db\inspection\legacy-ledger-readonly-inspection.sql'))
    [System.IO.File]::WriteAllText((Join-Path $work 'inspection-restored.tsv'), $inspection.Out, (New-Object System.Text.UTF8Encoding($false)))
    $legacyCounts = @($inspection.Out -split "`r?`n" | Where-Object { $_ -match "^05 legacy content`tfinance\.\w+ rows`t" })
    if ($legacyCounts.Count -eq 3 -and -not ($legacyCounts | Where-Object { $_ -notmatch "`t0$" })) { Add-Report 'PASS legacy tables: three, zero rows each' }
    else { $passed = $false; Add-Report "FAIL legacy tables are not three empty tables: $($legacyCounts -join ' | ')" }

    Write-Step 'Check 3: migration (the same function the real migration uses)'
    Invoke-LedgerMigration -Admin $restored -RepoRoot $repoRoot -WorkDir $work -IncludeReader:(-not $SkipReader) -RetireMigrationLogin:(-not $KeepMigrationLogin)
    Add-Report ('PASS migration steps P000, P001, V002, V003, grants' + $(if ($SkipReader) { ' (reader skipped)' } else { ', P002, reader grants' }))

    Write-Step 'Check 4: before/after fingerprint'
    $afterFile = Save-Fingerprint $restored $repoRoot (Join-Path $work 'fingerprint-migrated.tsv')
    $cmp = Compare-Fingerprint -Before $original -After (Read-Fingerprint $afterFile) -Mode Migration -ReaderRehearsed:(-not $SkipReader) -AllowedExtraKeys @('role|rehearsal_admin')
    if ($cmp.Problems.Count -gt 0) { $passed = $false; Add-Report 'FAIL existing objects changed unexpectedly:'; $cmp.Problems | ForEach-Object { Add-Report "  $_" } }
    else {
        Add-Report "PASS existing data, legacy tables, constraints and grants unchanged; $($cmp.Expected.Count) documented changes, $($cmp.NewObjectKeys) new ledger fingerprint keys"
        $cmp.Expected | ForEach-Object { Add-Report "    $_" }
    }

    Write-Step 'Check 5: post-migration assertions'
    $assertions = Get-AssertionResult $restored $repoRoot (Join-Path $work 'assertions-migrated.tsv')
    if ($assertions.Failed.Count -gt 0) { $passed = $false; Add-Report "FAIL assertions: $($assertions.Summary)"; $assertions.Failed | ForEach-Object { Add-Report "  $_" } }
    else { Add-Report "PASS assertions: $($assertions.Summary -replace "`t", ' ')" }

    Write-Step 'Check 6: rollback rehearsal (restore the pre-migration dump into a second database)'
    Invoke-Psql -Target $scratch -Command 'CREATE DATABASE finance_rollback_check OWNER postgres' | Out-Null
    Invoke-Native (Get-Tool $scratch 'pg_restore') @('-w', '-h', '127.0.0.1', '-p', [string]$ScratchPort, '-U', 'rehearsal_admin', '-d', 'finance_rollback_check', '--exit-on-error', $dump) @{ PGPASSWORD = $password } | Out-Null
    $rollbackFile = Save-Fingerprint $restored $repoRoot (Join-Path $work 'fingerprint-rollback.tsv') 'finance_rollback_check'
    $rb = Read-Fingerprint $rollbackFile
    # Roles are cluster-wide, so role/member keys describe the (now migrated) scratch cluster and are excluded here.
    $originalDb = [ordered]@{}; foreach ($k in $original.Keys) { if ($k -notmatch '^(role|member)\|') { $originalDb[$k] = $original[$k] } }
    $rollbackDb = [ordered]@{}; foreach ($k in $rb.Keys) { if ($k -notmatch '^(role|member)\|') { $rollbackDb[$k] = $rb[$k] } }
    $cmp = Compare-Fingerprint -Before $originalDb -After $rollbackDb -Mode Restore
    if ($cmp.Problems.Count -gt 0) { $passed = $false; Add-Report 'FAIL rollback (restore) does not reproduce the original:'; $cmp.Problems | ForEach-Object { Add-Report "  $_" } }
    else { Add-Report 'PASS rollback: restoring the pre-migration backup reproduces the original database exactly (including sync_run ownership and grants)' }
}
catch {
    $passed = $false
    Add-Report "ERROR: $($_.Exception.Message)"
}
finally {
    if (Test-Path -LiteralPath $passwordFile) { Remove-Item -LiteralPath $passwordFile -Force }
    if ($started) { try { Invoke-Native (Get-Tool $scratch 'pg_ctl') @('-D', $data, '-m', 'fast', '-w', 'stop') | Out-Null } catch { Write-Warning "Could not stop the scratch server: $($_.Exception.Message)" } }
    Add-Report ('RESULT: ' + $(if ($passed) { 'PASS - rehearsal succeeded on a restored copy; the real database was never touched' } else { 'FAIL - do NOT proceed to the real migration' }))
    [System.IO.File]::WriteAllText((Join-Path $ScratchDir 'rehearsal-report.txt'), ($report -join "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
    if ($Cleanup -and (Test-Path -LiteralPath (Join-Path $ScratchDir '.finance-rehearsal-scratch'))) {
        $keep = Join-Path (Split-Path $ScratchDir -Parent) ((Split-Path $ScratchDir -Leaf) + '-report.txt')
        Copy-Item -LiteralPath (Join-Path $ScratchDir 'rehearsal-report.txt') -Destination $keep
        Remove-Item -LiteralPath $ScratchDir -Recurse -Force
        Write-Host "Scratch folder deleted; report kept at $keep"
    }
}
if (-not $passed) { exit 1 }
