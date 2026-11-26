<#
.SYNOPSIS
  Guarded application of the ledger migration (P000, P001, V002, V003, grants, optional reader, P003) to the Finance database.
  DEFAULT IS A DRY RUN: every guard is evaluated read-only and nothing is changed. Changes happen only with -Execute.
.DESCRIPTION
  Run on chasm in the same console as the backup, only after the restored-copy rehearsal PASSED and the migration was
  explicitly approved. The DBA's password comes from PGPASSWORD for this console (never typed into a script); the script
  clears PGPASSWORD when it ends.
  Guards (all must pass; any failure aborts before a single change):
    server identity (host, port, database, data directory, exact version, superuser) | typed target confirmation |
    backup manifest + hashes + age | operator-typed backup hash equals the manifest | rehearsal report PASS (and its
    recorded backup/bundle hashes, when present) | approved script-bundle hash equals the scripts about to run |
    current database fingerprint IDENTICAL to the backup fingerprint (nothing changed since) | no Phase 2/3 objects and
    a safe pre-existing owner role | integration idle (no finance_writer session, no active session, no RUNNING sync run) |
    approval reference (and a separate one for the optional reader).
  Afterwards: fingerprint comparison, post-migration assertions, retirement of the temporary login, a written report.
  On any failure it stops; it never retries, rolls back or re-runs V002. See docs/database-transition-runbook.md (recovery).
#>
[CmdletBinding()]
param(
    [string]$PgBin = 'D:\PostgreSQL\17\bin',
    [string]$HostName = '127.0.0.1',
    [int]$Port = 5433,
    [string]$Database = 'finance_reporting',
    [string]$AdminUser = 'postgres',
    [string]$SourceDataDirectory = 'D:\PostgreSQL\finance\data',
    [Parameter(Mandatory = $true)][string]$BackupDir,
    [Parameter(Mandatory = $true)][string]$RehearsalReport,
    [string]$AcceptedBackupSha256 = '',
    [string]$ApprovedBundleSha256 = '',
    [string]$ApprovalReference = '',
    [string]$ConfirmTarget = '',
    [switch]$IncludeReader,
    [string]$ReaderApprovalReference = '',
    [switch]$KeepMigrationLogin,
    [int]$RequiredMajor = 17,
    [int]$MaxBackupAgeHours = 24,
    [int]$LockTimeoutMs = 15000,
    [switch]$Execute
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'TransitionTools.ps1')
$repoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$guards = New-Object System.Collections.Generic.List[object]
function Add-Guard([string]$Name, [bool]$Ok, [string]$Detail, [switch]$ExecuteOnly) {
    $pending = $ExecuteOnly -and -not $Execute -and -not $Ok
    $guards.Add([pscustomobject]@{ Name = $Name; Ok = $Ok; Pending = $pending; Detail = $Detail })
}
function Test-Idle($Target) {
    $row = (Invoke-Psql -Target $Target -ReadOnly -Grid -Command "SELECT (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND backend_type = 'client backend' AND usename = 'finance_writer'), (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND backend_type = 'client backend' AND pid <> pg_backend_pid() AND state <> 'idle'), (SELECT count(*) FROM ops.sync_run WHERE status = 'RUNNING')").Out.Trim() -split "`t"
    return [pscustomobject]@{ WriterSessions = [int]$row[0]; ActiveSessions = [int]$row[1]; RunningSyncs = [int]$row[2] }
}

$reportDir = $null
$workDir = $null
$script:exitCode = 0
$reportLines = New-Object System.Collections.Generic.List[string]
try {
    $target = New-Target $PgBin $HostName $Port $AdminUser $Database
    # 1. Server identity
    if ($HostName -notin '127.0.0.1', 'localhost', '::1') { throw "Host '$HostName' is not loopback. Administrator access is local only." }
    $manifest = Get-Content -LiteralPath (Join-Path $BackupDir 'manifest.json') -Raw | ConvertFrom-Json
    $facts = Get-ServerFacts $target
    $dataDirectory = (Get-DataDirectory $target) -replace '/', '\'
    $expectedData = ($SourceDataDirectory -replace '/', '\').TrimEnd('\')
    Add-Guard 'server major version' ($facts.Major -eq $RequiredMajor) "server $($facts.Version), required major $RequiredMajor"
    Add-Guard 'exact server version equals the backed-up version' ($facts.Version -eq $manifest.server_version) "server $($facts.Version), backup $($manifest.server_version)"
    Add-Guard 'port' ($facts.Port -eq $Port -and $Port -eq [int]$manifest.port) "connected $($facts.Port), requested $Port, backup $($manifest.port)"
    Add-Guard 'database' ($Database -eq $manifest.database) "$Database vs backup $($manifest.database)"
    Add-Guard 'data directory' ($dataDirectory.TrimEnd('\') -ieq $expectedData -and $dataDirectory.TrimEnd('\') -ieq (($manifest.data_directory -replace '/', '\').TrimEnd('\'))) "$dataDirectory (expected $expectedData)"
    Add-Guard 'administrator is a superuser (the DBA), not the migration owner' ($facts.Superuser -and $facts.User -eq $AdminUser) "connected as $($facts.User)"
    $pgDumpMajor = [int](((Invoke-Native (Get-Tool $target 'pg_dump') @('--version')).Out -replace '^\D*(\d+).*', '$1').Trim())
    Add-Guard 'client tools match the server major' ($pgDumpMajor -eq $facts.Major) "pg_dump major $pgDumpMajor"

    # 2. Typed confirmation of the actual target
    $expectedTarget = ('{0}:{1}/{2}' -f $env:COMPUTERNAME, $Port, $Database).ToLowerInvariant()
    Add-Guard 'operator typed the actual target' ($ConfirmTarget.ToLowerInvariant() -eq $expectedTarget) "type -ConfirmTarget '$expectedTarget'" -ExecuteOnly
    Add-Guard 'approval reference supplied' ($ApprovalReference.Trim().Length -ge 6) 'the approval record / ticket reference naming this target and the bundle hash' -ExecuteOnly
    if ($IncludeReader) { Add-Guard 'separate approval reference for the optional finance_reader' ($ReaderApprovalReference.Trim().Length -ge 6) 'the reader is approved separately' -ExecuteOnly }

    # 3. Backup and rehearsal evidence
    $backupOk = $true; $backupDetail = ''
    try {
        $null = Test-ManifestFile $manifest $BackupDir 'dump'; $null = Test-ManifestFile $manifest $BackupDir 'globals'
        $fingerprintFile = Test-ManifestFile $manifest $BackupDir 'fingerprint'
        $age = (Get-Date).ToUniversalTime() - ([datetime]::Parse($manifest.created_utc, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AdjustToUniversal))
        if ($age.TotalHours -gt $MaxBackupAgeHours) { $backupOk = $false; $backupDetail = ('backup is {0:N1} h old (max {1} h)' -f $age.TotalHours, $MaxBackupAgeHours) }
        else { $backupDetail = ('hashes verified; {0:N1} h old' -f $age.TotalHours) }
    } catch { $backupOk = $false; $backupDetail = $_.Exception.Message }
    Add-Guard 'backup files verified and fresh' $backupOk $backupDetail
    Add-Guard 'operator-typed backup hash equals the accepted backup' ($AcceptedBackupSha256.Trim().ToLowerInvariant() -eq $manifest.dump.sha256) "backup dump sha256 $($manifest.dump.sha256)" -ExecuteOnly
    $reportText = if (Test-Path -LiteralPath $RehearsalReport) { Get-Content -LiteralPath $RehearsalReport -Raw } else { '' }
    $required = @('PASS restore fidelity', 'PASS legacy tables', 'PASS migration steps', 'PASS existing data', 'PASS assertions', 'PASS rollback', 'RESULT: PASS')
    $missing = @($required | Where-Object { $reportText -notmatch [regex]::Escape($_) })
    Add-Guard 'rehearsal report: all stages PASS, no FAIL/ERROR' ($reportText -ne '' -and $missing.Count -eq 0 -and $reportText -notmatch '(?m)^(FAIL|ERROR)') $(if ($missing.Count) { 'missing: ' + ($missing -join '; ') } else { $RehearsalReport })
    $recorded = [regex]::Match($reportText, 'BACKUP dump sha256 ([0-9a-f]{64})')
    if ($recorded.Success) { Add-Guard 'rehearsal was run on this backup' ($recorded.Groups[1].Value -eq $manifest.dump.sha256) "report $($recorded.Groups[1].Value.Substring(0, 12))..." }

    # 4. Script bundle
    $bundle = Get-MigrationBundle $repoRoot -IncludeReader:$IncludeReader
    Add-Guard 'approved script bundle hash equals the scripts about to run' ($ApprovedBundleSha256.Trim().ToLowerInvariant() -eq $bundle.Sha256) "bundle sha256 $($bundle.Sha256)" -ExecuteOnly
    $recordedBundle = [regex]::Match($reportText, 'SCRIPT BUNDLE sha256 ([0-9a-f]{64}) \(reader (\w+)\)')
    if ($recordedBundle.Success) { Add-Guard 'rehearsal used the same scripts' ($recordedBundle.Groups[1].Value -eq $bundle.Sha256) "report bundle $($recordedBundle.Groups[1].Value.Substring(0, 12))..." }

    # 5. Current database state
    $workDir = Join-Path ([System.IO.Path]::GetTempPath()) ('finance-migration-guard-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $workDir | Out-Null
    $currentFile = Save-Fingerprint $target $repoRoot (Join-Path $workDir 'fingerprint-current.tsv')
    $driftProblems = (Compare-Fingerprint -Before (Read-Fingerprint $fingerprintFile) -After (Read-Fingerprint $currentFile) -Mode Restore).Problems
    Add-Guard 'database is IDENTICAL to the backed-up state (nothing changed since the backup)' ($driftProblems.Count -eq 0) $(if ($driftProblems.Count) { "$($driftProblems.Count) difference(s), e.g. $($driftProblems[0])" } else { 'fingerprints equal' })
    $ownerFlags = (Invoke-Psql -Target $target -ReadOnly -Grid -Command "SELECT coalesce((SELECT rolsuper::text || '/' || rolcanlogin::text FROM pg_roles WHERE rolname = 'finance_migration_owner'), 'absent')").Out.Trim()
    Add-Guard 'migration owner role absent, or already NOSUPERUSER NOLOGIN' ($ownerFlags -in 'absent', 'false/false') "finance_migration_owner: $ownerFlags"
    $present = (Invoke-Psql -Target $target -ReadOnly -Grid -Command "SELECT count(*) FROM unnest(ARRAY['ops.ledger_run','ops.ledger_event','stage.ledger_enumeration','stage.ledger_account','stage.ledger_balance_receipt','stage.ledger_period_balance','finance.ledger_generation','finance.ledger_snapshot_account','finance.ledger_snapshot_balance','finance.ledger_current','finance.v_ledger_history','finance.v_ledger_current']) n WHERE to_regclass(n) IS NOT NULL").Out.Trim()
    Add-Guard 'no Phase 2/3 objects exist yet' ($present -eq '0') "$present of the 12 Phase 2/3 relations already exist"
    $idle = Test-Idle $target
    Add-Guard 'integration idle: no finance_writer session (stop the Mule application first)' ($idle.WriterSessions -eq 0) "$($idle.WriterSessions) finance_writer session(s)"
    Add-Guard 'no active session and no RUNNING sync run' ($idle.ActiveSessions -eq 0 -and $idle.RunningSyncs -eq 0) "$($idle.ActiveSessions) active session(s), $($idle.RunningSyncs) RUNNING run(s)"

    # Guard report
    Write-Host ''
    Write-Host ("Target: {0}:{1}/{2}  PostgreSQL {3}  data {4}" -f $env:COMPUTERNAME, $Port, $Database, $facts.Version, $dataDirectory)
    foreach ($g in $guards) { Write-Host ("  [{0}] {1} - {2}" -f $(if ($g.Ok) { 'PASS' } elseif ($g.Pending) { 'PENDING' } else { 'FAIL' }), $g.Name, $g.Detail) }
    Write-Host "Script bundle sha256 (name this in the approval): $($bundle.Sha256)"
    $bundle.Files | ForEach-Object { Write-Host "    $_" }
    $failed = @($guards | Where-Object { -not $_.Ok -and -not $_.Pending })
    $pendingGuards = @($guards | Where-Object { $_.Pending })
    if ($failed.Count -gt 0) { throw "$($failed.Count) guard(s) FAILED. Nothing was changed." }
    if (-not $Execute) {
        Write-Host ''
        Write-Host "DRY RUN COMPLETE: no guard failed; $($pendingGuards.Count) confirmation(s) still needed for -Execute. Nothing was changed."
        return
    }

    # 6. Execute
    $reportDir = Join-Path $BackupDir ('migration-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $reportDir | Out-Null
    $reportLines.Add("Migration approved by reference: $ApprovalReference" + $(if ($IncludeReader) { "; reader: $ReaderApprovalReference" } else { '' }))
    $reportLines.Add("Backup dump sha256 $($manifest.dump.sha256); bundle sha256 $($bundle.Sha256)")
    $idle = Test-Idle $target
    if ($idle.WriterSessions -ne 0 -or $idle.ActiveSessions -ne 0 -or $idle.RunningSyncs -ne 0) { throw 'The integration became active after the guards; nothing was changed.' }
    Write-Step 'Executing the migration (lock_timeout applies to every step)'
    Invoke-LedgerMigration -Admin $target -RepoRoot $repoRoot -WorkDir $reportDir -IncludeReader:$IncludeReader -DbaRole $AdminUser -LockTimeoutMs $LockTimeoutMs -RetireMigrationLogin:(-not $KeepMigrationLogin)
    $reportLines.Add('PASS migration steps applied')

    Write-Step 'Validating: before/after fingerprint'
    $afterFile = Save-Fingerprint $target $repoRoot (Join-Path $reportDir 'fingerprint-after.tsv')
    $comparison = Compare-Fingerprint -Before (Read-Fingerprint $fingerprintFile) -After (Read-Fingerprint $afterFile) -Mode Migration -ReaderRehearsed:$IncludeReader
    if ($comparison.Problems.Count -gt 0) { $comparison.Problems | ForEach-Object { $reportLines.Add("FAIL $_") }; throw "Existing objects changed unexpectedly: $($comparison.Problems -join '; ')" }
    $reportLines.Add("PASS existing data, legacy tables, constraints and grants unchanged; $($comparison.Expected.Count) documented changes; $($comparison.NewObjectKeys) new ledger keys")
    $comparison.Expected | ForEach-Object { $reportLines.Add("    $_") }

    Write-Step 'Validating: post-migration assertions'
    $assertions = Get-AssertionResult $target $repoRoot (Join-Path $reportDir 'assertions-after.tsv')
    if ($assertions.Failed.Count -gt 0) { $assertions.Failed | ForEach-Object { $reportLines.Add("FAIL $_") }; throw "Assertions failed: $($assertions.Failed -join '; ')" }
    $reportLines.Add("PASS assertions: $($assertions.Summary -replace "`t", ' ')")
    $roles = (Invoke-Psql -Target $target -ReadOnly -Grid -Command "SELECT string_agg(rolname || ':' || rolcanlogin::text || ':' || rolsuper::text, ', ' ORDER BY rolname) FROM pg_roles WHERE rolname IN ('finance_migration_owner','finance_migration_login','finance_reader','rehearsal_admin')").Out.Trim()
    $reportLines.Add("Roles retained (name:login:superuser): $roles")
    if (-not $KeepMigrationLogin -and $roles -match 'finance_migration_login') { throw 'finance_migration_login was not retired.' }
    if ($roles -notmatch 'finance_migration_owner:false:false') { throw 'finance_migration_owner is not NOLOGIN NOSUPERUSER.' }
    $reportLines.Add('RESULT: PASS - migration applied and verified. Ledger endpoints remain disabled by configuration; nothing was extracted or published.')
    Write-Host ''
    $reportLines | ForEach-Object { Write-Host $_ }
}
catch {
    $reportLines.Add('RESULT: STOPPED - ' + $_.Exception.Message)
    Write-Host ''
    Write-Host ('STOPPED: ' + $_.Exception.Message) -ForegroundColor Red
    if ($reportDir) {
        Write-Host 'Do NOT re-run the migration or V002 by hand. Follow "Recovery" in docs/database-transition-runbook.md (restore the verified backup into an isolated database, verify, then cut over with approval).' -ForegroundColor Red
        Write-Host "Evidence: $reportDir" -ForegroundColor Red
    }
    $script:exitCode = 1
}
finally {
    if ($reportDir) { [System.IO.File]::WriteAllText((Join-Path $reportDir 'migration-report.txt'), ($reportLines -join "`r`n"), (New-Object System.Text.UTF8Encoding($false))) }
    if ($workDir -and (Test-Path -LiteralPath $workDir)) { Remove-Item -LiteralPath $workDir -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue      # no credential outlives the run
}
if ($script:exitCode) { exit $script:exitCode }
