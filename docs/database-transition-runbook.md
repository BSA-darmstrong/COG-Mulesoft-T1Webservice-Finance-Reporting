# Finance database transition: backup, isolated restoration, migration rehearsal

26 November 2026. Status: **procedure ready; rehearsal on the real database's restored copy not yet run.** The real
Finance database (chasm, `postgresql-finance-17`, port 5433, `D:\PostgreSQL\finance\data`) has never been migrated by
this project and nothing here changes it. Everything below is read-only against it. Candidate evidence, not approval.

## Verified starting point (DBA inspection, 26 Nov)

PostgreSQL 17.12; database `finance_reporting`; `postgres` owns the database, schemas and the three **empty** legacy tables
(`finance.ledger_account`, `ledger_period_balance`, `commitment_snapshot`; no insert/update/delete counters); writer role
`finance_writer`; Phase 1 data 9,681 jobs / 180 classifications / 11 sync runs; no Phase 2/3 objects; `sync_run_domain_check`
permits CLASSIFICATION and JOB; SSL off (SEC-002 unchanged).

## Plan confirmation and deviations from the earlier rehearsal

| Item | Verdict |
| --- | --- |
| P000, P001, V002, V003, `grants_ledger.sql` | Still appropriate. Empty legacy tables are the simplest case (earlier rehearsal used populated ones). They are retained: no drop, rename, truncate or grant. |
| Owner decision "keep `postgres` ownership" | Kept for the database, schemas, legacy tables, `job_master`, `classification`. **Not** for new objects: SECURITY DEFINER functions must not belong to a superuser, and P001 refuses a superuser. New objects belong to the non-login `finance_migration_owner`; only `ops.sync_run` changes owner (V002 must alter its constraint). |
| Role names | `finance_writer` replaces the placeholder `t1_mule_writer` (substituted by the script). |
| Reader | `finance_reader` (NOLOGIN group role) is **optional and separately approved**: `P002_dba_create_reader_role.sql` + `grants_ledger_reader.sql`. It was split out of `grants_ledger.sql`. Ledger views only; no base-table or function access. |
| Server version | Rehearsals so far ran on PostgreSQL 18.6. The real server is 17.12: scripts require the matching 17 client tools and refuse a mismatch. The 17.12 run is the first on the target version. |
| Scratch authentication | Throwaway cluster, loopback only, random one-time password held in memory; no administrator password is requested or stored by any script. |

## Operator procedure (about 10 minutes, one console)

Prerequisites: the Phase 1 sync is not running (the backup aborts if the database changes while it runs); a copy of this
repository commit on chasm (for example `D:\finance-migration\repo`); about 2x the database size free on `D:`.

1. Open PowerShell on chasm and change to the repository copy. Provide the DBA password **for this console only**:
   ```powershell
   $s = Read-Host 'postgres password' -AsSecureString
   $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
   ```
2. Backup (read-only; the session is forced read-only; folder must not exist):
   ```powershell
   .\db\transition\Backup-FinanceDatabase.ps1 -OutDir D:\finance-backups\pre-ledger-20261126
   ```
   It checks server major 17, the data directory, superuser, writes `finance_reporting.dump`, `globals.sql` (no passwords),
   a fingerprint, a table of contents and `manifest.json` (SHA-256 of each), and fails if the source changed while it ran.
3. Remove the password: `Remove-Item Env:PGPASSWORD`.
4. Isolated restoration and migration rehearsal (touches only a new cluster; refuses ports 5432/5433):
   ```powershell
   .\db\transition\Restore-And-Rehearse.ps1 -BackupDir D:\finance-backups\pre-ledger-20261126 -ScratchDir D:\finance-restore-rehearsal -ScratchPort 5443
   ```
   Each stage prints a timestamp. It verifies the hashes, restores, then reports PASS/FAIL for: restore fidelity,
   three empty legacy tables, migration steps, existing data/legacy/constraints/grants unchanged (with the list of
   documented changes), 20+ post-migration assertions, and rollback (the pre-migration dump restored again reproduces the original).
   Add `-SkipReader` to omit the reader role. It stops the scratch server when done. `-Cleanup` deletes the scratch folder
   afterwards (only if the script created it) and keeps `D:\finance-restore-rehearsal-report.txt`.
5. Return `rehearsal-report.txt` (in the scratch folder) and `manifest.json`. They contain no data, credentials or amounts.

pgAdmin is not needed for the rehearsal (the scratch password is deliberately never shown). The DBA may run the two
`db/validation` SQL files in pgAdmin Query Tool against any database for a manual check.

## What the rehearsal proves, and what it cannot

Proves (on the restored actual data): the backup restores completely; the migration scripts run on that data and version
without touching existing rows, legacy tables, constraints or grants beyond the documented changes (`sync_run` owner and
constraint, owner `SELECT` on `job_master`/`classification`, new roles, schema `USAGE/CREATE` for the owner); the assertions
pass; restoring the backup is a working rollback. Cannot prove: live T1 behaviour, TLS, Power BI access, production timing
under load, or Finance acceptance.

## Before/after validation

`db/validation/fingerprint.sql` (read-only, one grid, no amounts): row counts and md5 digests of every table, owners, grants,
columns, constraints, indexes, triggers, functions, views, schemas, default privileges, roles. The scripts compare it
automatically: nothing may disappear or change except the whitelisted effects; any other new object is reported
`UNEXPECTED`. `db/validation/post_migration_assertions.sql` returns `check | status | detail` (all PASS expected; last row SUMMARY).
The same two SQL files can be run by the DBA in pgAdmin Query Tool against any database for a manual check.

## Real migration (not part of this milestone)

Only after the rehearsal reports PASS **and** explicit approval naming the target, scripts and hashes, and a fresh backup:
the same `Invoke-LedgerMigration` function applies P000, P001, V002, V003 and `grants_ledger.sql` to port 5433, followed by
the fingerprint comparison and assertions. A guarded wrapper (fresh-backup check, typed target confirmation) is the next
deliverable; it is deliberately not provided yet so nothing can be run against the real database by accident.
Rollback after V002 commits is restore from backup to an isolated database, verify, then cut over with approval; Phase 1
writes made since the backup must be accounted for.

## If something stops

- A script that stops leaves a report; never re-run V002 by hand. A stalled scratch server is stopped with
  `pg_ctl -D <the exact scratch data folder> -m fast stop`; never by process name. Do not touch the original instance.
- Remove a finished rehearsal: stop its server as above, then delete the scratch folder by its exact path.
