# Finance database transition: backup, rehearsal, guarded migration, recovery

26 November 2026. Candidate evidence, not approval. **The real Finance database has not been migrated.** Backup and the
restored-copy rehearsal on PostgreSQL 17.12 were completed and accepted by the operator; the migration itself needs explicit
approval naming the target, the backup hash and the script-bundle hash below.

## Evidence accepted

- Verified DBA inspection: PostgreSQL 17.12; `finance_reporting`; `postgres` owns database and schemas; the three legacy
  ledger tables exist and are empty with no write counters; `finance_writer` is the integration role; Phase 1 data 9,681 jobs / 180
  classifications / 11 sync runs; no Phase 2/3 objects; SSL off (SEC-002).
- Backup `D:\IT\finance-backups\pre-ledger-20261126-v2`: dump 806,054 bytes, SHA-256
  `c11a5acdbd55d1a9d4dfedd6a243e365c6e96d44751efccaec2104dd30470845`; read-only session; fingerprints before/after equal.
- Rehearsal on a restored copy (`D:\IT\finance-restore-rehearsal`, 17.12, port 5443): 140 original fingerprint keys matched; legacy
  tables empty; P000/P001/V002/V003/grants/P002/reader grants succeeded; 16 documented changes; 105 new ledger keys; 52/52 assertions;
  restoring the backup reproduced the original exactly. The real database was untouched.
- Defect found and fixed (`ab1bd08` scripts): an empty password string overrode the inherited `PGPASSWORD`. `New-Target`'s password
  parameter is now untyped and only a non-empty password overrides (`tests/test_migration_wrapper.py::CredentialInheritance`).

## Safeguards in `Apply-LedgerMigration.ps1` (dry run by default; changes only with `-Execute`)

Every guard is evaluated before any change and any failure aborts with nothing changed:

| Guard | How |
| --- | --- |
| Correct instance | loopback only; port 5433 equals the backup's; database; **data directory** equals `D:\PostgreSQL\finance\data` and the backup's; exact server version equals the backed-up version; client tools match the major; connected as the superuser DBA |
| Typed target | `-ConfirmTarget chasm:5433/finance_reporting` (computer:port/database) |
| Backup | manifest + SHA-256 of dump, roles, fingerprint verified; younger than 24 h; operator re-types the dump hash (`-AcceptedBackupSha256`) |
| Rehearsal | report must show every stage PASS and no FAIL/ERROR; reports produced by the current tooling also record the backup hash and script-bundle hash, which must match |
| Approved scripts | `-ApprovedBundleSha256` must equal the hash of the exact scripts about to run (line-ending independent) |
| Nothing changed since backup | the live database fingerprint must be **identical** to the backup fingerprint; any Phase 1 write since the backup stops the run (re-back-up and re-rehearse) |
| Clean starting state | none of the 12 Phase 2/3 relations exist; `finance_migration_owner` absent or already NOSUPERUSER NOLOGIN |
| Integration idle | zero `finance_writer` sessions (the Mule application must be stopped), no active session, no RUNNING sync run; re-checked immediately before the first change; every DDL step runs with `lock_timeout` 15 s so it fails fast instead of waiting behind a session |
| Approval | `-ApprovalReference` (and a separate `-ReaderApprovalReference` if `-IncludeReader`) |

During and after: the owner is verified NOSUPERUSER NOLOGIN right after P000 (before any DDL); fingerprint comparison
(only the documented changes may differ); the 52 post-migration assertions (including SECURITY DEFINER functions with a fixed
`search_path`, no PUBLIC execute, writer limited to seven functions, no new-table access, no superuser-owned ledger function).
**P003** then drops the temporary `finance_migration_login` that P000 creates (the wrapper never uses it; it owns nothing and the
script refuses if that is untrue). `finance_migration_owner` (NOLOGIN) remains because it owns the ledger objects. `PGPASSWORD`
is cleared when the script ends. The rehearsal-only role `rehearsal_admin` exists only in the scratch cluster.

Script bundle hashes (current repository; verify with the dry run): **without reader**
`f5881400577cee5248f4ea3b5b2e7ebbcca28a481fc8c7c817d044f21a8f539d`; **with reader**
`77f8d51b56d838d01dff3ba68c99631f9b655a78630ba70caa28b33ead0efdaa`. P003 is the one step not yet rehearsed on 17.12; the
accepted rehearsal used P000, P001, V002, V003, grants, P002 and reader grants (SQL unchanged). Re-running
`Restore-And-Rehearse.ps1` (about a minute; step 3 below) now includes P003 and records the hashes; recommended before approval.

## `finance_reader` (separately controlled option)

Not applied unless `-IncludeReader` and its own approval reference are given. `P002` creates a **NOLOGIN** group role with
`USAGE` on schema `finance`; `grants_ledger_reader.sql` grants `SELECT` on the two ledger views only. No login, password or
remote access is created; the DBA provisions any Power BI login separately later.

## Operator procedure (copy-ready; one PowerShell console on chasm, repository copy at the approved commit)

1. **Prepare**: stop the Finance Mule application (and any Phase 1 sync). Then:
   ```powershell
   cd D:\IT\t1-finance-integration            # the approved repository copy
   $s = Read-Host 'postgres password' -AsSecureString
   $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
   ```
2. **Fresh backup** (needed if the accepted backup is older than 24 h or the database changed since; read-only):
   ```powershell
   .\db\transition\Backup-FinanceDatabase.ps1 -OutDir D:\IT\finance-backups\pre-ledger-<yyyymmdd>
   ```
3. **Rehearsal on that backup** (scratch cluster, never port 5433; delete the previous scratch folder first, see Cleanup):
   ```powershell
   Remove-Item Env:PGPASSWORD
   .\db\transition\Restore-And-Rehearse.ps1 -BackupDir D:\IT\finance-backups\pre-ledger-<yyyymmdd> -ScratchDir D:\IT\finance-restore-rehearsal-2 -ScratchPort 5443
   ```
   Expect `RESULT: PASS` and PASS for restore fidelity, legacy tables, migration steps, existing data, assertions, rollback.
4. **Dry run** (read-only; prints every guard and the bundle hash). Re-enter the password as in step 1:
   ```powershell
   .\db\transition\Apply-LedgerMigration.ps1 -BackupDir D:\IT\finance-backups\pre-ledger-<yyyymmdd> `
     -RehearsalReport D:\IT\finance-restore-rehearsal-2\rehearsal-report.txt -IncludeReader
   ```
   Expect every guard `PASS` (or `PENDING` for the confirmations) and `DRY RUN COMPLETE ... Nothing was changed.`
5. **Execute** (only after explicit approval naming target, backup hash and bundle hash; omit `-IncludeReader` and the reader
   reference if the reader is not approved, and use the matching bundle hash):
   ```powershell
   .\db\transition\Apply-LedgerMigration.ps1 -BackupDir D:\IT\finance-backups\pre-ledger-<yyyymmdd> `
     -RehearsalReport D:\IT\finance-restore-rehearsal-2\rehearsal-report.txt -IncludeReader -Execute `
     -ConfirmTarget chasm:5433/finance_reporting -AcceptedBackupSha256 <dump sha256> -ApprovedBundleSha256 <bundle sha256> `
     -ApprovalReference <approval ref> -ReaderApprovalReference <reader approval ref>
   ```
   Expected: the guard table all `PASS`, then each step name, then `PASS migration steps applied`, `PASS existing data, legacy
   tables, constraints and grants unchanged; 16 documented changes ...`, `PASS assertions: SUMMARY ... 52 passed, 0 failed` (or 51
   without the reader), roles retained `finance_migration_owner:false:false` and `finance_reader:false:false`, and
   `RESULT: PASS`. Evidence is written to `<BackupDir>\migration-<timestamp>\` (`migration-report.txt`, fingerprints, assertions, log).
6. **Independent check (optional, pgAdmin)**: connect as `postgres` to `finance_reporting`, Query Tool, open
   `db\validation\post_migration_assertions.sql`, run: every row PASS and a final SUMMARY PASS.
7. **Leave the integration disabled**: ledger flags stay `false`; start the Mule application only as before. Nothing is extracted or
   published by the migration. Enabling anything is a separate approval.
8. **Cleanup**: confirm the scratch server is stopped (`Get-NetTCPConnection -LocalPort 5443 -State Listen` returns nothing), then delete the
   scratch folders (`D:\IT\finance-restore-rehearsal*`) **by exact path**; they hold a copy of the data. `Remove-Item Env:PGPASSWORD`
   (the scripts already do). Keep the backup folder per retention policy.

## Failure handling and recovery

The wrapper never retries, rolls back or re-runs V002. It prints `STOPPED: ...`, writes the evidence folder, and clears `PGPASSWORD`.

| Where it stopped | State | Action |
| --- | --- | --- |
| Guard failure (before any change) | unchanged | fix the cause and re-run; if "database is IDENTICAL" failed, repeat steps 2-4 |
| After P000, before V002 (P000/P001/owner check) | the role(s) exist and `ops.sync_run` may be owned by `finance_migration_owner`; nothing else | as `postgres`: `ALTER TABLE ops.sync_run OWNER TO postgres;` then, only if nothing depends on them, `DROP ROLE finance_migration_login; DROP ROLE finance_migration_owner;` (or leave them); re-run after the cause is fixed |
| V002 failed | V002 is one transaction: no new objects; the V001 constraint is intact | same as the previous row |
| After V002 commits (V003, grants, validation, assertions) | partial migration | **restore** (below); do not hand-edit or re-run V002 |

**Restore the verified backup (isolated, then cut over with approval).** Application stopped; DBA password in `PGPASSWORD`:
```powershell
$bin = 'D:\PostgreSQL\17\bin'; $b = 'D:\IT\finance-backups\pre-ledger-<yyyymmdd>'
& "$bin\createdb.exe" -h 127.0.0.1 -p 5433 -U postgres -O postgres finance_reporting_restored
& "$bin\pg_restore.exe" -h 127.0.0.1 -p 5433 -U postgres -d finance_reporting_restored --exit-on-error "$b\finance_reporting.dump"
.\db\transition\Verify-FinanceRestore.ps1 -BackupDir $b            # must print RESTORE VERIFIED; if not, stop
```
Cut-over only after explicit approval and `RESTORE VERIFIED` (no sessions may be connected to either database):
```powershell
& "$bin\psql.exe" -h 127.0.0.1 -p 5433 -U postgres -d postgres -v ON_ERROR_STOP=1 `
  -c "ALTER DATABASE finance_reporting RENAME TO finance_reporting_failed_<yyyymmdd>" `
  -c "ALTER DATABASE finance_reporting_restored RENAME TO finance_reporting"
```
Phase 1 data written after the backup is not in the restored copy and must be accounted for (re-run the Phase 1 sync).
The failed database is kept for diagnosis; dropping it, and the migration roles it owned, is a later, separately approved action.

## What this cannot prove

Live T1 behaviour, TLS, Power BI access, production timing under load, and Finance acceptance. SEC-001/SEC-002 are unchanged.
