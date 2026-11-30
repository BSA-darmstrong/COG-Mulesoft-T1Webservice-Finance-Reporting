<#
.SYNOPSIS
  Operator script: loads the two DP monitoring TEST exports and validates the five Power BI views. Run in YOUR interactive console.
  Passwords are requested with masked prompts, held only in this process's environment, and cleared on exit. Nothing is written to disk.
.DESCRIPTION
  1. Prompts for dp_monitoring_writer's password; loads FINISHED then OUTSTANDING (idempotent; a repeat prints ALREADY IMPORTED).
  2. Prompts for powerbi_finance's password (use -SkipViewChecks to omit); runs the validation queries as the Power BI login,
     which also proves its read-only access. Transport: existing non-TLS SCRAM host rules (SEC-002, accepted for development TEST only).
#>
[CmdletBinding()]
param(
    [string]$Downloads = (Join-Path $env:USERPROFILE 'Downloads'),
    [string]$PgBin = 'C:\Program Files\PostgreSQL\18\bin',
    [string]$HostName = 'chasm',
    [int]$Port = 5433,
    [string]$Database = 'finance_reporting',
    [switch]$SkipViewChecks
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$psql = Join-Path $PgBin 'psql.exe'
function ConvertFrom-Secure([System.Security.SecureString]$s) { [System.Net.NetworkCredential]::new('', $s).Password }
function Invoke-Q([string]$User, [string]$Sql) {
    & $psql -X -w -h $HostName -p $Port -U $User -d $Database -v ON_ERROR_STOP=1 -P pager=off -c $Sql
    if ($LASTEXITCODE -ne 0) { throw "psql failed for $User" }
}
try {
    $env:PGPASSWORD = ConvertFrom-Secure (Read-Host 'Password for dp_monitoring_writer' -AsSecureString)
    $loads = @(
        @{ Kind = 'FINISHED';    File = 'COG DP Monitoring - Ci Jobs - TEST (1).xlsx'; Expect = 3198 },
        @{ Kind = 'OUTSTANDING'; File = 'COG DP Monitoring - Ci Jobs - TEST (3).xlsx'; Expect = 108 })
    foreach ($l in $loads) {
        Write-Host ("== {0} ==" -f $l.Kind)
        python -I (Join-Path $PSScriptRoot 'ingest_dp_jobs.py') --kind $l.Kind --file (Join-Path $Downloads $l.File) --host $HostName --port $Port --database $Database --psql $psql
        if ($LASTEXITCODE -ne 0) { throw "ingestion failed for $($l.Kind)" }
    }
    Invoke-Q 'dp_monitoring_writer' "SELECT b.snapshot_kind, b.source_row_count, count(j.*) AS loaded_rows FROM dp_monitoring.import_batch b LEFT JOIN dp_monitoring.job_snapshot j USING (batch_id) GROUP BY 1,2 ORDER BY 1"
    if (-not $SkipViewChecks) {
        $env:PGPASSWORD = ConvertFrom-Secure (Read-Host 'Password for powerbi_finance (view validation)' -AsSecureString)
        Invoke-Q 'powerbi_finance' "SELECT snapshot_kind, data_label, job_count, completed_count, failed_count, cancelled_ca_count, unmapped_status_count, outstanding_i_count, outstanding_s_count, future_scheduled_count, overdue_submitted_count, failure_rate_pct, snapshot_reference_time, snapshot_reference_basis, snapshot_age_minutes FROM dp_monitoring.v_summary ORDER BY 1"
        Invoke-Q 'powerbi_finance' "SELECT failure_category, count(*) FROM dp_monitoring.v_job_failures GROUP BY 1 ORDER BY 1"
        Invoke-Q 'powerbi_finance' "SELECT schedule_state, status_label, count(*) FROM dp_monitoring.v_active_jobs GROUP BY 1,2 ORDER BY 1,2"
        Invoke-Q 'powerbi_finance' "SELECT 'v_hourly_throughput' AS view, count(*) AS rows, sum(job_count) AS jobs FROM dp_monitoring.v_hourly_throughput UNION ALL SELECT 'v_queue_performance', count(*), sum(job_count) FROM dp_monitoring.v_queue_performance"
        Invoke-Q 'powerbi_finance' "SELECT table_name, string_agg(column_name, ', ' ORDER BY ordinal_position) AS columns FROM information_schema.columns WHERE table_schema = 'dp_monitoring' GROUP BY 1 ORDER BY 1"
        Invoke-Q 'powerbi_finance' "SELECT count(*) AS dp_tables_visible_beyond_views FROM information_schema.tables WHERE table_schema = 'dp_monitoring' AND table_name NOT LIKE 'v\_%'"
    }
    Write-Host 'DONE. Expected: FINISHED 3198, OUTSTANDING 108, failures FAILED 1100 + CANCELLED_CA 1.'
} finally {
    Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
}
