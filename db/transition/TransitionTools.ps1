# Shared helpers for the Finance database transition scripts. Dot-source it; do not run it.
# Windows PowerShell 5.1 compatible. Never prompts for, stores or prints any password:
# the DBA's own PGPASSWORD / pgpass.conf is inherited by the child processes, and the throwaway scratch
# cluster uses a random password that exists only in this process.
Set-StrictMode -Version 2

function Quote-NativeArgument([string]$Value) {
    if ($Value -eq '') { return '""' }
    if ($Value -notmatch '[\s"]') { return $Value }
    return '"' + ($Value -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments, [hashtable]$Environment = @{}, [switch]$AllowFailure)
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $Exe
    $info.Arguments = (($Arguments | ForEach-Object { Quote-NativeArgument $_ }) -join ' ')
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.CreateNoWindow = $true
    $info.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $info.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    foreach ($name in $Environment.Keys) {
        if ($null -eq $Environment[$name]) { [void]$info.EnvironmentVariables.Remove($name) }
        else { $info.EnvironmentVariables[$name] = [string]$Environment[$name] }
    }
    $process = [System.Diagnostics.Process]::Start($info)
    $stderrTask = $process.StandardError.ReadToEndAsync()
    $stdout = $process.StandardOutput.ReadToEnd()
    $process.WaitForExit()
    $result = [pscustomobject]@{ ExitCode = $process.ExitCode; Out = $stdout; Err = $stderrTask.Result }
    if ($process.ExitCode -ne 0 -and -not $AllowFailure) {
        throw ("{0} failed (exit {1}): {2}" -f ([System.IO.Path]::GetFileName($Exe)), $process.ExitCode, $result.Err.Trim())
    }
    return $result
}

# A connection target. Password $null means "use the caller's PGPASSWORD / pgpass".
# $Password is deliberately UNTYPED: a [string] parameter turns $null into '' and an empty password would then override the
# caller's inherited PGPASSWORD (defect found on the real server, 26 Nov 2026).
function New-Target([string]$PgBin, [string]$HostName, [int]$Port, [string]$User, [string]$Database, $Password = $null) {
    return [pscustomobject]@{ PgBin = $PgBin; Host = $HostName; Port = $Port; User = $User; Database = $Database; Password = $Password }
}

# pg_ctl start leaves the server running with inherited handles; reading its redirected pipes would block until the
# server stops. Redirect to files instead and wait only for pg_ctl itself.
function Start-PostgresServer($Target, [string]$DataDir, [string]$LogFile, [int]$Port) {
    $out = Join-Path (Split-Path $LogFile -Parent) 'pg_ctl-start.out'
    $err = Join-Path (Split-Path $LogFile -Parent) 'pg_ctl-start.err'
    $arguments = @('-D', $DataDir, '-l', $LogFile, '-o', "-p $Port -c listen_addresses=127.0.0.1", '-w', 'start') | ForEach-Object { Quote-NativeArgument $_ }
    $process = Start-Process -FilePath (Get-Tool $Target 'pg_ctl') -ArgumentList ($arguments -join ' ') -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    # Start-Process -Wait would also wait for the server it starts (a descendant); wait for pg_ctl alone, bounded.
    $null = $process.Handle
    if (-not $process.WaitForExit(120000)) { throw 'pg_ctl start did not return within 120 seconds' }
    if ($process.ExitCode -ne 0) { throw ('pg_ctl start failed: ' + (Get-Content -LiteralPath $err -Raw)) }
}

function Get-Tool($Target, [string]$Name) {
    $path = Join-Path $Target.PgBin ($Name + '.exe')
    if (-not (Test-Path -LiteralPath $path)) { throw "PostgreSQL tool not found: $path" }
    return $path
}

function Get-ConnectionEnvironment($Target, [string]$AsRole = '', [switch]$ReadOnly, [int]$LockTimeoutMs = 0) {
    $env_ = @{ PGCONNECT_TIMEOUT = '15'; PGCLIENTENCODING = 'UTF8' }
    # Only an explicitly supplied, non-empty password overrides the inherited PGPASSWORD / pgpass.conf.
    if (-not [string]::IsNullOrEmpty($Target.Password)) { $env_['PGPASSWORD'] = $Target.Password }
    $options = @()
    if ($ReadOnly) { $options += '-c default_transaction_read_only=on' }
    if ($AsRole) { $options += "-c role=$AsRole" }
    if ($LockTimeoutMs -gt 0) { $options += "-c lock_timeout=$LockTimeoutMs" }
    if ($options.Count -gt 0) { $env_['PGOPTIONS'] = ($options -join ' ') } else { $env_['PGOPTIONS'] = $null }
    return $env_
}

function Invoke-Psql {
    param($Target, [string[]]$Files = @(), [string]$Command = '', [string]$AsRole = '', [switch]$ReadOnly,
          [string]$Database = '', [switch]$AllowFailure, [switch]$Grid, [int]$LockTimeoutMs = 0)
    $db = if ($Database) { $Database } else { $Target.Database }
    $arguments = @('-X', '-q', '-w', '-v', 'ON_ERROR_STOP=1', '-h', $Target.Host, '-p', [string]$Target.Port, '-U', $Target.User, '-d', $db)
    if ($Grid) { $arguments += @('-A', '-t', '-F', "`t") }
    foreach ($file in $Files) { $arguments += @('-f', $file) }
    if ($Command) { $arguments += @('-c', $Command) }
    return Invoke-Native -Exe (Get-Tool $Target 'psql') -Arguments $arguments -Environment (Get-ConnectionEnvironment $Target $AsRole -ReadOnly:$ReadOnly -LockTimeoutMs $LockTimeoutMs) -AllowFailure:$AllowFailure
}

function Get-ServerFacts($Target) {
    $facts = (Invoke-Psql -Target $Target -ReadOnly -Grid -Command "SELECT current_setting('server_version_num')::int / 10000, current_setting('server_version'), current_setting('port'), current_user, (SELECT rolsuper::text FROM pg_roles WHERE rolname = current_user)").Out.Trim() -split "`t"
    return [pscustomobject]@{ Major = [int]$facts[0]; Version = $facts[1]; Port = [int]$facts[2]; User = $facts[3]; Superuser = ($facts[4] -eq 'true') }
}

function Get-DataDirectory($Target) {
    return (Invoke-Psql -Target $Target -ReadOnly -Grid -Command 'SHOW data_directory').Out.Trim()
}

function Save-Fingerprint($Target, [string]$RepoRoot, [string]$Path, [string]$Database = '') {
    $result = Invoke-Psql -Target $Target -ReadOnly -Grid -Database $Database -Files @((Join-Path $RepoRoot 'db\validation\fingerprint.sql'))
    # psql echoes the SET statements' command tags only without -q; with -q the grid is all that remains.
    [System.IO.File]::WriteAllText($Path, $result.Out, (New-Object System.Text.UTF8Encoding($false)))
    return $Path
}

function Read-Fingerprint([string]$Path) {
    $map = [ordered]@{}
    foreach ($line in [System.IO.File]::ReadAllLines($Path, [System.Text.Encoding]::UTF8)) {
        if ($line -eq '') { continue }
        $index = $line.IndexOf("`t")
        if ($index -lt 1) { throw "Unparseable fingerprint line in ${Path}: $line" }
        $map[$line.Substring(0, $index)] = $line.Substring($index + 1)
    }
    return $map
}

# Pattern identifying objects introduced by V002/V003 (new relations, functions, indexes, sequences).
$script:NewLedgerObject = '\|(ops|stage|finance)\.(v_)?ledger_'

# Compare two fingerprints.
#   Mode Restore:   the restored copy must equal the original (extras limited to $AllowedExtraKeys).
#   Mode Migration: nothing existing may change, except the documented effects of P000/V002/V003/grants.
function Compare-Fingerprint {
    param($Before, $After, [ValidateSet('Restore', 'Migration')][string]$Mode, [string[]]$AllowedExtraKeys = @(), [switch]$ReaderRehearsed)
    $problems = New-Object System.Collections.Generic.List[string]
    $expected = New-Object System.Collections.Generic.List[string]
    $newObjects = 0
    $expectedChanged = @{}
    $expectedExtra = @()
    if ($Mode -eq 'Migration') {
        $expectedChanged['owner|ops.sync_run'] = 'owner=finance_migration_owner'
        $expectedExtra = @('acl|finance.job_master|finance_migration_owner|SELECT', 'acl|finance.classification|finance_migration_owner|SELECT',
            'schemaacl|ops|finance_migration_owner|USAGE', 'schemaacl|ops|finance_migration_owner|CREATE',
            'schemaacl|stage|finance_migration_owner|USAGE', 'schemaacl|stage|finance_migration_owner|CREATE',
            'schemaacl|finance|finance_migration_owner|USAGE', 'schemaacl|finance|finance_migration_owner|CREATE',
            'role|finance_migration_owner', 'role|finance_migration_login', 'member|finance_migration_login|finance_migration_owner')
        if ($ReaderRehearsed) { $expectedExtra += @('role|finance_reader', 'schemaacl|finance|finance_reader|USAGE') }
    }
    $expectedExtra += $AllowedExtraKeys
    foreach ($key in $Before.Keys) {
        if (-not $After.Contains($key)) { $problems.Add("MISSING after: $key = $($Before[$key])"); continue }
        if ($Before[$key] -eq $After[$key]) { continue }
        if ($key -like 'info|*') { continue }
        if ($expectedChanged.ContainsKey($key) -and $After[$key] -like ('*' + $expectedChanged[$key] + '*')) { $expected.Add("changed (expected): $key : $($Before[$key]) -> $($After[$key])"); continue }
        if ($Mode -eq 'Migration' -and $key -eq 'constraint|ops.sync_run|sync_run_domain_check' -and $After[$key] -match 'LEDGER_PAIR' -and $After[$key] -match 'CLASSIFICATION' -and $After[$key] -match 'JOB') {
            $expected.Add("changed (expected): $key now allows LEDGER_PAIR (CLASSIFICATION and JOB retained)"); continue
        }
        $problems.Add("CHANGED: $key`n    before: $($Before[$key])`n    after:  $($After[$key])")
    }
    foreach ($key in $After.Keys) {
        if ($Before.Contains($key)) { continue }
        if ($key -like 'info|*') { continue }
        if ($expectedExtra -contains $key) { $expected.Add("added (expected): $key"); continue }
        if ($Mode -eq 'Migration' -and ($key -match $script:NewLedgerObject -or ($key -like 'index|*' -and $After[$key] -match 'ON (ops|stage|finance)\.(v_)?ledger_'))) { $newObjects++; continue }
        if ($Mode -eq 'Migration' -and $key -like 'acl|*' -and $key -match '\|finance_reader\|' -and $key -match $script:NewLedgerObject) { $newObjects++; continue }
        $problems.Add("UNEXPECTED new: $key = $($After[$key])")
    }
    return [pscustomobject]@{ Problems = $problems; Expected = $expected; NewObjectKeys = $newObjects; BeforeKeys = $Before.Count; AfterKeys = $After.Count }
}

function Test-ManifestFile($Manifest, [string]$Directory, [string]$Name) {
    $entry = $Manifest.$Name
    $path = Join-Path $Directory $entry.file
    if (-not (Test-Path -LiteralPath $path)) { throw "Backup file missing: $path" }
    $hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne $entry.sha256) { throw "SHA-256 mismatch for $path (manifest $($entry.sha256), actual $hash)" }
    return $path
}

function Write-Step([string]$Message) { Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Message) }

# The migration sequence, shared by the rehearsal (scratch copy) and, after approval, the real database.
# $Admin must be a superuser connection (the DBA). Nothing here drops, truncates or alters a legacy table.
function Invoke-LedgerMigration {
    param($Admin, [string]$RepoRoot, [string]$WorkDir, [switch]$IncludeReader, [string]$DbaRole = 'postgres', [int]$LockTimeoutMs = 0, [switch]$RetireMigrationLogin)
    $transition = Join-Path $RepoRoot 'db\transition'
    $migrations = Join-Path $RepoRoot 'db\migrations'
    $grants = (Get-Content -LiteralPath (Join-Path $RepoRoot 'db\grants_ledger.sql') -Raw) -replace 't1_mule_writer', 'finance_writer'
    $grantsFile = Join-Path $WorkDir 'grants_ledger.finance_writer.sql'
    [System.IO.File]::WriteAllText($grantsFile, $grants, (New-Object System.Text.UTF8Encoding($false)))
    $steps = @(
        @{ Name = 'P000 DBA preparation (role + ownership of ops.sync_run only)'; Role = $DbaRole; Files = @((Join-Path $transition 'P000_dba_prepare_migration_owner.sql')) },
        @{ Name = 'P001 preflight guard'; Role = 'finance_migration_owner'; Files = @((Join-Path $transition 'P001_preflight_assertions.sql')) },
        @{ Name = 'V002 ledger architecture'; Role = 'finance_migration_owner'; Files = @((Join-Path $migrations 'V002__future_ledger_grain.sql')) },
        @{ Name = 'V003 stage/validate/publish separation'; Role = 'finance_migration_owner'; Files = @((Join-Path $migrations 'V003__ledger_stage_validate_and_controlled_publish.sql')) },
        @{ Name = 'grants_ledger (writer: Phase 2/3 functions only)'; Role = 'finance_migration_owner'; Files = @($grantsFile) }
    )
    if ($IncludeReader) {
        $readerGrants = Join-Path $WorkDir 'grants_ledger_reader.sql'
        Copy-Item -LiteralPath (Join-Path $RepoRoot 'db\grants_ledger_reader.sql') -Destination $readerGrants
        $steps += @{ Name = 'P002 reader role (DBA, separately approved)'; Role = $DbaRole; Files = @((Join-Path $transition 'P002_dba_create_reader_role.sql')) }
        $steps += @{ Name = 'grants_ledger_reader (ledger views only)'; Role = 'finance_migration_owner'; Files = @($readerGrants) }
    }
    if ($RetireMigrationLogin) {
        $steps += @{ Name = 'P003 retire the temporary migration login (never needed by the wrapper)'; Role = $DbaRole; Files = @((Join-Path $transition 'P003_retire_migration_login.sql')) }
    }
    $log = New-Object System.Collections.Generic.List[string]
    foreach ($step in $steps) {
        Write-Step $step.Name
        $result = Invoke-Psql -Target $Admin -AsRole $step.Role -Files $step.Files -AllowFailure -LockTimeoutMs $LockTimeoutMs
        $log.Add("=== $($step.Name) (role $($step.Role)) exit $($result.ExitCode)`n$($result.Out)`n$($result.Err)")
        if ($result.ExitCode -ne 0) {
            [System.IO.File]::WriteAllText((Join-Path $WorkDir 'migration-log.txt'), ($log -join "`n"), (New-Object System.Text.UTF8Encoding($false)))
            throw "STOPPED at '$($step.Name)': $($result.Err.Trim())`nNothing further was run. Do NOT re-run V002 by hand: follow the restore procedure."
        }
        if ($step.Name -like 'P000*') {
            $flags = (Invoke-Psql -Target $Admin -ReadOnly -Grid -Command "SELECT rolsuper::text, rolcanlogin::text FROM pg_roles WHERE rolname = 'finance_migration_owner'").Out.Trim()
            if ($flags -ne "false`tfalse") { throw "STOPPED after P000: finance_migration_owner must be NOSUPERUSER NOLOGIN (found '$flags'). Nothing further was run." }
        }
    }
    [System.IO.File]::WriteAllText((Join-Path $WorkDir 'migration-log.txt'), ($log -join "`n"), (New-Object System.Text.UTF8Encoding($false)))
}

function Get-AssertionResult($Target, [string]$RepoRoot, [string]$Path) {
    $result = Invoke-Psql -Target $Target -ReadOnly -Grid -Files @((Join-Path $RepoRoot 'db\validation\post_migration_assertions.sql'))
    [System.IO.File]::WriteAllText($Path, $result.Out, (New-Object System.Text.UTF8Encoding($false)))
    $failed = @($result.Out -split "`r?`n" | Where-Object { $_ -match "`tFAIL`t|^SUMMARY`tFAIL" })
    $summary = @($result.Out -split "`r?`n" | Where-Object { $_ -like "SUMMARY`t*" })
    return [pscustomobject]@{ Failed = $failed; Summary = $(if ($summary.Count) { $summary[0] } else { 'SUMMARY missing' }) }
}

function New-RandomPassword {
    $bytes = New-Object byte[] 24
    $rng = New-Object System.Security.Cryptography.RNGCryptoServiceProvider
    $rng.GetBytes($bytes)
    $rng.Dispose()
    return ([Convert]::ToBase64String($bytes) -replace '[^A-Za-z0-9]', 'x')
}

# Line-ending independent SHA-256 (the server copy may be CRLF while the repository is LF).
function Get-NormalizedHash([string]$Path) {
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    $kept = New-Object System.Collections.Generic.List[byte]
    foreach ($b in $bytes) { if ($b -ne 13) { $kept.Add($b) } }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $hash = ([BitConverter]::ToString($sha.ComputeHash($kept.ToArray())) -replace '-', '').ToLowerInvariant()
    $sha.Dispose()
    return $hash
}

# The exact script set a migration applies, in order, with one bundle hash an approval can name.
function Get-MigrationBundle([string]$RepoRoot, [switch]$IncludeReader) {
    $names = @('db\transition\P000_dba_prepare_migration_owner.sql', 'db\transition\P001_preflight_assertions.sql',
        'db\migrations\V002__future_ledger_grain.sql', 'db\migrations\V003__ledger_stage_validate_and_controlled_publish.sql',
        'db\grants_ledger.sql', 'db\transition\P003_retire_migration_login.sql')
    if ($IncludeReader) { $names += @('db\transition\P002_dba_create_reader_role.sql', 'db\grants_ledger_reader.sql') }
    $lines = foreach ($name in $names) { '{0} {1}' -f $name, (Get-NormalizedHash (Join-Path $RepoRoot $name)) }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $bundle = ([BitConverter]::ToString($sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes(($lines -join "`n")))) -replace '-', '').ToLowerInvariant()
    $sha.Dispose()
    return [pscustomobject]@{ Files = @($lines); Sha256 = $bundle }
}
