# RaaS TEST ingestion: operator-assisted execution procedure

Status 30 Nov 2026. **Procedure only; nothing in it has been executed against the shared database or TechnologyOne.**
**Do not run section 4 (the measured full-volume request) yet: full-volume memory qualification is OUTSTANDING.** On the local runtime copy the flow staged 60,000 synthetic rows but failed with `OutOfMemoryError` at 206,639 rows within the 1024 MB heap ([design 5A](raas-ingestion-design.md)). Sections 2-3 (migration, deployment, smoke checks) may be approved and run independently. It covers the isolated
pathway (V004 schema `raas`, flow `src/main/mule/raas.xml`) that stages one RaaS response and **stops there**. It never promotes data to the
existing reporting contract, never changes a published snapshot or the current pointer, and never touches the Power BI views. The standard
extraction (ListAccountsByLedgerName + PeriodBalancesByLedgerName, `ledger.xml`) is unchanged and remains the fallback.

Authority: RaaS is a **candidate** source. A VALIDATED RaaS run is a technical receipt, not Finance acceptance and not an approved replacement.
Existing application evidence is evidence only; the City knowledge records are not changed by this work.

## 0. Stop points (do not cross without a new, explicit approval)

| Stop | What would cross it |
| --- | --- |
| No promotion | There is no promotion function. Creating one (a later forward-only migration) needs Finance/Business Systems agreement on the gaps in the [design](raas-ingestion-design.md) section 3 (separate debit/credit, `period_sequence_number`, commitment total, description semantics). |
| No Power BI change | `raas` is not granted to any reporting role. Switching the report source is out of scope. |
| TEST only | The database rejects any other source environment (`CHECK (source_environment = 'TEST')`). |
| No schema removal | V004 is forward-only. Disabling the flow (`raas.enabled=false`) is the way back. |

## 1. Preconditions (operator checklist)

1. Written approval for: applying V004 to `finance_reporting`, and one supervised live TEST RaaS request. (Neither is implied by the repository.)
2. A fresh verified backup exists (use the existing [backup procedure](database-transition-runbook.md); the shared database is the same one that holds generation 3).
3. The TEST session cookie is available from a browser session (temporary; never pasted into chat, files or Git).
4. The `COGFinanceLedgerExtractionTest` service still returns the 31 fields (a one-request Postman check is enough; `TotalRecordCount` 206,639 at the last run).
5. `ledger.*` settings on the installed runtime are left as they are. The RaaS flow has its own flags and cannot publish whatever `ledger.publishEnabled` says.

## 2. Apply V004 (DBA / dedicated migration owner)

V004 is **not** part of the guarded P000/V002/V003 wrapper bundle (its hashes and approvals stay valid). Apply it as `finance_migration_owner`:

```powershell
# 1. BEFORE: fingerprint (read-only). Save the grid.
psql -h chasm -p 5433 -U postgres -d finance_reporting -X -A -F '|' -f db\validation\fingerprint.sql > before-v004.txt
# 2. Apply V004 (it contains its own BEGIN/COMMIT; do not add --single-transaction) and the writer grants.
psql -h chasm -p 5433 -U finance_migration_owner -d finance_reporting -X -v ON_ERROR_STOP=1 -f db\migrations\V004__raas_test_ingestion_isolated.sql
#    db\grants_raas.sql names the example writer role t1_mule_writer: substitute the DBA-confirmed role (finance_writer) into a temporary copy.
(Get-Content db\grants_raas.sql) -replace 't1_mule_writer', 'finance_writer' | Set-Content "$env:TEMP\grants_raas_applied.sql"
psql -h chasm -p 5433 -U finance_migration_owner -d finance_reporting -X -v ON_ERROR_STOP=1 -f "$env:TEMP\grants_raas_applied.sql"
Remove-Item "$env:TEMP\grants_raas_applied.sql"
# 3. AFTER: fingerprint again; every pre-existing key must be identical (raas adds objects outside the scanned schemas).
psql -h chasm -p 5433 -U postgres -d finance_reporting -X -A -F '|' -f db\validation\fingerprint.sql > after-v004.txt
fc.exe before-v004.txt after-v004.txt           # expect: no differences
# 4. Assertions (read-only): the LAST row must be SUMMARY|PASS
psql -h chasm -p 5433 -U postgres -d finance_reporting -X -A -F '|' -f db\validation\raas_post_migration_assertions.sql
```

**Failure handling (partial application).** V004 is one transaction and the grants are a separate step, so there are three states; identify which by running the assertion script (read-only) before doing anything:
1. *V004 failed:* the transaction rolled back; nothing exists (`raas` absent). Report the error text, fix the cause, and a re-run of the same file is then correct.
2. *V004 applied, grants failed or were not run:* the schema exists and is isolated; the writer has no access, so the flow can only fail safely (permission denied). Do **not** re-run V004 (it would stop at `CREATE SCHEMA raas`). Fix the role name or privilege and re-run only the grants step (GRANT is idempotent).
3. *V004 applied, the grants step applied only some statements:* the grants file is a single transaction-free script of two statements; re-run it in full (idempotent), then the assertions. Any assertion `FAIL` on a PUBLIC or reporting-role privilege means stop and report; revoke only what the DBA identifies.
Backing out V004 itself needs DBA approval: while `raas.run` is empty a DBA may `DROP SCHEMA raas CASCADE` (nothing else depends on it; the before/after fingerprint proves it); once runs exist, restore from the verified backup instead.
Do not re-run V004 by hand after a failure without that diagnosis: if the transaction rolled back, nothing was created; report the error text. The disposable-cluster tests
(`tests/test_raas_ingestion_postgres.py`, 15 tests) show V004 leaves every V001-V003 object, grant and constraint unchanged (catalogue fingerprint equality).

## 3. Deploy and configure Mule (installed 4.12.4 runtime)

Package: `mvn clean package` (adds `raas.xml`; `mule-artifact.json` lists it). Add these as runtime properties **in addition** to the existing ones
(do not put the cookie or any credential in a file; the password for the writer is already supplied the existing way):

| Property | Value | Note |
| --- | --- | --- |
| `raas.enabled` | `true` | default `false`; with it false the endpoint answers 503 and does nothing |
| `raas.sourceEnvironment` | `TEST` | any other value is refused by the flow and by the database |
| `raas.chunkRows` | `2000` (start) | rows per database call; tune only with measurements |
| `raas.inMemoryKb` | `1024` | in-memory part of the repeatable file-store stream; the remainder spills to Mule's temp directory (about the decoded payload size, see below) |

Memory: the installed runtime runs with `wrapper.java.initmemory`/`maxmemory` = 1024 MB. The measurements in the [design](raas-ingestion-design.md) section 5A
say how much of that the streaming flow needs; do not raise the heap before measuring.

Disk: with identity encoding the response is about 208 MB; ensure the runtime's temp volume has at least 1 GB free (the file-store stream spills there and is deleted after the request).

Smoke checks (no source request, no database write):

```powershell
Invoke-RestMethod http://127.0.0.1:8081/internal/health                       # UP / REACHABLE
curl.exe -s -X POST http://127.0.0.1:8081/internal/sync/raas/stage              # expect 400 T1:SESSION_REQUIRED (no cookie sent)
```

## 4. The measured run

Open two windows in the repository.

```powershell
# Window A: sample the Mule JVM once per second (read-only observation; CSV in the ignored tmp\raas-measurements)
powershell -ExecutionPolicy Bypass -File .\tools\Measure-MuleProcess.ps1 -IntervalSeconds 1
# Window B: one supervised request (masked cookie prompt; loopback only; saves the response; never publishes)
powershell -ExecutionPolicy Bypass -File .\tools\Invoke-RaasStage.ps1
# When B returns, stop A:  New-Item tmp\raas-measurements\STOP
```

One RaaS GET is made, **without retry** (a streamed body cannot be replayed). On any failure the run row is marked FAILED with a safe error code; no source
message, row or cookie is logged or returned. Start a new run to try again. Success returns HTTP 200 `status: STAGED`, `promotion: NOT_PROMOTED`.

## 5. Verification queries (read-only; run as the owner or DBA)

```sql
-- the run (substitute the runId from the response)
SELECT run_id, raas_sequence, status, promotion_status, declared_total_records, content_encoding, wire_bytes, metrics, error_code
  FROM raas.run WHERE run_id = '<runId>';
SELECT validation FROM raas.run WHERE run_id = '<runId>';          -- stagedRows, accounts, chunks, ledgers, observations
-- technical comparison with generation 3 (counts only; changes nothing). Snapshot run id = 9cbf3882-7e90-41df-a0e9-f1ec6d8bfac4
SELECT jsonb_pretty(raas.compare_with_snapshot('<runId>', '9cbf3882-7e90-41df-a0e9-f1ec6d8bfac4'));
```

Expected from the 30 Nov 03:39Z reconciliation if the source has not changed since generation 3 (the database function evaluates the same checks as the Python utility):
206,639 identities matched, none missing or unexpected; `amountEqualsDebitMinusCredit`, `amount2EqualsDebit2MinusCredit2`, `runningSumEqualsBalance`, `runningSum2EqualsBalance2`,
`unitsEqualUnits1`, `units2EqualUnits2` all 206,639; 32,714 accounts with external account, chart, status and job equal; `jobDescriptionDifferent` about 29 and
`classificationDescriptionDifferent` about 22,932 (FIN-10/FIN-11, unresolved, reported as counts). Any other figure is a finding to investigate, not a failure of the procedure:
the source may legitimately have moved since 27 Nov (the snapshot is three days older than the RaaS call). The 26 commitment differences are **not** re-evaluated here (FIN-09 stays unresolved;
the six categories are stored per account, the total is not available from RaaS).

Optional FIN-10/FIN-11 evidence (read-only owner query, no write): compare RaaS values with `finance.job_master.description`/`short_description` and `finance.classification.description`/`full_description`
for the affected jobs and classifications; record counts only.

## 6. Acceptance criteria for the staging step (technical)

| # | Criterion | Evidence |
| --- | --- | --- |
| 1 | HTTP 200, `STAGED`, `NOT_PROMOTED`; run row `VALIDATED` | response file, `raas.run` |
| 2 | `stagedRows` = `declaredTotal` = `TotalRecordCount` of the response | `validation` |
| 3 | No Mule `OutOfMemoryError`; peak heap below the configured maximum with margin | Mule log, `Measure-MuleProcess` CSV |
| 4 | `compare_with_snapshot` matches the expectations above (or each difference is explained as source change) | query output |
| 5 | `finance.ledger_current`, `ledger_generation` and the two Power BI views unchanged (the assertion script reports counts; `fingerprint.sql` identical) | assertions, fingerprint |
| 6 | Times recorded: Mule elapsed, source response time, wall clock | response `muleElapsedMs`, `raas.run.metrics`, CSV |

**Then stop.** Record the figures in the Finance assurance documentation and the knowledge register; promotion, a repeat run for repeatability, and the supported integration identity are separate decisions.

## 7. Recovery and disablement

- Failed or abandoned runs stay in `raas` as FAILED/STAGING history (append-only; no retention policy yet). A STAGING run left behind by a Mule crash is harmless: it is never read by anything and may be marked failed with `SELECT raas.run_fail('<runId>', 'RAAS:ABANDONED')`.
- To switch the pathway off: set `raas.enabled=false` (or remove the property) and restart. The standard extraction continues to work as before.
- Do not drop the schema. Removal, if ever wanted, is a separately approved migration (restore from the verified backup is the only rollback for V004 itself).
