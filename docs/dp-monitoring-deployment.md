# DP monitoring (TEST) - deployment

Schema `dp_monitoring` in `finance_reporting` (chasm:5433). Isolated: V005 touches no existing Finance object.
Roles: `dp_monitoring_owner` (NOLOGIN, owns objects), `dp_monitoring_writer` (LOGIN, INSERT/SELECT on two tables), `powerbi_finance` (existing; SELECT on the five views only).

## 1. Administrator (PowerShell on chasm; password prompted by psql, never stored)
```powershell
$psql = 'C:\Program Files\PostgreSQL\18\bin\psql.exe'
& $psql -h chasm -p 5433 -U postgres -d finance_reporting -v ON_ERROR_STOP=1 --single-transaction -f C:\Dev\t1-finance-integration\db\migrations\V005__dp_monitoring.sql
& $psql -h chasm -p 5433 -U postgres -d finance_reporting     # then at the prompt:  \password dp_monitoring_writer
```
`pg_hba.conf`: add a workstation-specific `scram-sha-256` line for `dp_monitoring_writer` on `finance_reporting` (same pattern as `powerbi_finance`), then reload.

## 2. Load (operator workstation; `$env:PGPASSWORD` set for this console only, then cleared)
```powershell
cd C:\Dev\t1-finance-integration
$d = "$env:USERPROFILE\Downloads"
python -I tools\dp_monitoring\ingest_dp_jobs.py --kind FINISHED    --file "$d\COG DP Monitoring - Ci Jobs - TEST (1).xlsx"   # expect 3198
python -I tools\dp_monitoring\ingest_dp_jobs.py --kind OUTSTANDING --file "$d\COG DP Monitoring - Ci Jobs - TEST (3).xlsx"   # expect 108
```
Re-running either command prints `ALREADY IMPORTED (no change)`. Add `--dry-run` for an offline parse/validation summary.

## 3. Verify (as administrator)
```sql
SELECT snapshot_kind, job_count, snapshot_reference_time, snapshot_reference_basis, data_label FROM dp_monitoring.v_summary;
SELECT count(*) FROM dp_monitoring.v_hourly_throughput; SELECT count(*) FROM dp_monitoring.v_queue_performance;
SELECT count(*) FROM dp_monitoring.v_job_failures;      SELECT schedule_state, count(*) FROM dp_monitoring.v_active_jobs GROUP BY 1;
```
Expected: FINISHED 3,198 (C 2,097, F 1,100, CA 1); OUTSTANDING 108 (S 98 future scheduled, I 10); failures view 1,101.

## 4. Power BI
Host `chasm`, port `5433`, database `finance_reporting`, user `powerbi_finance`. Views: `dp_monitoring.v_summary`, `v_hourly_throughput`,
`v_queue_performance`, `v_job_failures`, `v_active_jobs`. Every view carries `data_label` = TEST DATA, `source_environment`, `imported_at`,
`snapshot_reference_time` and `snapshot_reference_basis`. TLS still unverified (SEC-002).

## Semantics
- Reference time is the capture time when supplied (`--reference-time`); otherwise the latest activity timestamp in the file, labelled `INFERRED_MAX_OBSERVED_ACTIVITY_TIME`. Times are Australia/Perth local (assumed), not UTC.
- Views show the latest batch per snapshot kind only (no double counting); identical files cannot be re-imported; rows are immutable.
- Time 0 with no date is "not set"; midnight with a date is real; out-of-range HHMMSS yields NULL plus a `time_quality_flags` entry.
- Unknown status codes load unchanged and show as `UNMAPPED`. `DPJOBRID` is not a key; `JOBNBR` is (unique per batch).
- `OVERDUE_SUBMITTED` = outstanding, not started, scheduled time at or before the reference time. Submitted is not asserted to mean queued.
