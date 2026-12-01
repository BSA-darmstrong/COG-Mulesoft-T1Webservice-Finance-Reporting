# Finance integration development state
Updated: 27 November 2026 (Australia/Perth). Scope: first successful live TEST extraction and Power BI prototype; documentation handover.


## Current status (27 Nov 2026): first end-to-end TEST extraction PUBLISHED; Power BI prototype reading PostgreSQL

**Start here in a fresh conversation.** Working baseline: commit `6437c8b` (local only, not pushed). Treat the extraction mechanism as a
**preserved baseline**: do not replace it; benchmark alternatives beside it. Scope is still a temporary development database behind a Finance
Power BI prototype, not production.

### Milestone evidence (operator-reported; TEST only; not independently reconciled)

- Run `9cbf3882-7e90-41df-a0e9-f1ec6d8bfac4`, source TechnologyOne **TEST**, published **generation 3**; batch size 10; about 59 min 29 s from
  extraction start to publication; staging validation and publication succeeded.
- Actual ledger 17,001 accounts / 45,516 period records; amended budget ledger 15,713 accounts / 161,123 period records;
  total 32,714 accounts / 206,639 period records. The reporting view returned exactly 206,639 records.
- Database `finance_reporting` on chasm (PostgreSQL 17.12, port 5433). Restricted login `powerbi_finance` inherits `finance_reader`;
  a workstation-specific `pg_hba.conf` entry was added and reloaded. Power BI sees only the two ledger reporting views
  (`finance.v_ledger_current`, `finance.v_ledger_history`), which show published snapshots only.
- A copy of the existing Finance Power BI report was migrated to PostgreSQL, keeping the existing inclusion/exclusion rules, cumulative Q1
  calculations and Statutory Capital Works classification mappings. It refreshes without direct TechnologyOne authentication.
- Observed TEST dashboard: Q1 YTD budget $1,146,927.00; actual $1,110,948.53; variance $35,978.47. **Not reconciled to Finance figures.**

### RaaS reconciliation milestone (30 Nov 2026): live TEST run COMPLETE; commitment exceptions and ingestion design next

- Operator discovery (TEST): custom RaaS `COGFinanceLedgerExtractionTest` returns 206,639 rows in about 3.1 s, same count as generation 3
  (outstanding item 3 candidate; not an approved replacement). Details: [docs/raas-reconciliation.md](docs/raas-reconciliation.md).
- Delivered: `tools/raas_reconcile.py` (stdlib only, read-only, Decimal-safe) and `tests/test_raas_reconcile.py` (14 offline tests, pass).
  Synthetic 196k-row end-to-end run about 6 s. The MuleSoft app, schema, snapshots and Power BI are untouched.
- Increment 2 (baseline `fad5f62` retained): strict envelope contract (DataSet/TotalRecordCount/Key/Messages, CPM0014 handled), 12 exact field names,
  commitment consistency/mapping checks (no cross-period sums, no assumed totals), payload/encoding capture, per-hypothesis residuals with
  a non-verifying equivalence status, authentication isolated in `SessionCookieAuth` (temporary cookie; supported identity to be investigated
  separately), and operator script `tools/Run-RaasReconciliation.ps1` (masked prompts, process-scoped secrets, ignored output folder).
- **Live result (operator, TEST, one run; technical only, not Finance sign-off):** 206,639 records both sides, all identities matched, AMOUNT = debit - credit,
  running sum = balance, UNITS = units1, six commitment categories constant per account; sum of six = CommitmentTotal for 32,688 of 32,714 accounts
  (**26 exceptions open**); 5,772 ms; gzip 1,513,877 B to 74 MB decoded. Detail: [docs/raas-reconciliation.md](docs/raas-reconciliation.md).
- Increment 3: [docs/raas-ingestion-design.md](docs/raas-ingestion-design.md) (gap analysis vs the snapshot/Power BI contract, proposed staging mapping, memory
  options A-D; proposals only), `--investigate-commitments` and `--save-raas` in the utility (`-InvestigateCommitments -SaveRaas` in the operator script),
  and KC-24..KC-29 in the knowledge register. 30 offline tests pass.
- Increment 4 (31-field contract, utility and runner ready; **final live comparison not yet run**): the utility compares ACCOUNT, CHARTNAME,
  LEDGERACCOUNTSTATUS, ACCOUNTDESCRIPTION, JOB/classification fields, component positions and AMOUNT2/UNITS2 with the generation 3 snapshot and its
  retained job context (exact strings), reports whether separate enumeration, external-account parsing and classification lookups could be removed,
  and keeps `-ExpectedAmount debit_minus_credit` as the stated mapping. Design and register updated (ingestion design 3A, KC-30, KC-31). 49 offline
  tests pass. Evidence files are never overwritten (exclusive creation; the runner verifies existing files by SHA-256).
- **26 commitment exceptions (operator-reported, unresolved):** all active 27JLACT accounts; net -$3,558.27; sum of absolute differences $6,858.27;
  maximum $1,650.00. Recorded as FIN-09 in [Finance acceptance requirements](docs/finance-acceptance-requirements.md); Finance materiality assessment
  and acceptance outstanding; technical development continues with them open.
- **Next:** operator runs the investigation once (one RaaS GET, no standard extraction), then record aggregates in KC-27; confirm Power BI column usage;
  benchmark paging (option A) vs streaming (B); supported TEST integration identity is a separate workstream.
- Unverified assumptions: RaaS envelope shape; PERIOD and ledger-name mapping (measured by the tool); AMOUNT semantics (tested by the tool).

### RaaS isolated ingestion checkpoint (30 Nov 2026): implemented; full-volume local memory qualification PASSED (single-pass design)

- **Finished 31-field reconciliation (03:39:35Z):** identities, AMOUNT/AMOUNT2, running sums, UNITS/UNITS2, account, chart, status, job and classification code all exact. **Exit 3, not clean:** 26 commitment totals (FIN-09), 29 job descriptions (FIN-10), 22,932 classification descriptions (FIN-11). Separate classification-lookup replacement not established. Original evidence untouched. Utility corrected (scope-named classification, exit 3).
- **Implemented (isolated, disabled by default, NOT applied to chasm):** V004 schema `raas` + `db/grants_raas.sql` + `db/validation/raas_post_migration_assertions.sql`; `src/main/mule/raas.xml` (`/internal/sync/raas/stage`, `raas.enabled=false`, **single-pass streaming**); `tools/Invoke-RaasStage.ps1`, `tools/Measure-MuleProcess.ps1`; [execution procedure](docs/raas-test-execution-procedure.md) incl. partial migration/grant failure handling. No promotion path; standard extraction, snapshots, Power BI untouched.
- **Memory result (local private copy of Mule 4.12.4, synthetic, effective heap 1024 MB confirmed by jcmd):** **206,639 rows (about 208 MB decoded) STAGED and VALIDATED**, 104 chunks, 126 s, live heap 223 MB after full GC, peak in use 953 MB, no OOM. Cause of the earlier OOM: any DataWeave read of a *repeatable* (file-store) cursor materialises the document; the fix reads a *non-repeatable* stream once, iterating top-level envelope fields so the trailer (declared total, Key, Messages) is captured in the same pass. Earlier 1024/512/256 comparison was invalid (override ineffective). Gzip is not decoded by the requester (identity requested). Details: [design 5A](docs/raas-ingestion-design.md), KC-32..KC-38.
- **Focused tests:** `tests.test_raas_reconcile` (54), `tests.test_raas_ingestion_postgres` (15), `tests.test_scaffold` (10), `local_runtime_raas` (7 behaviour tests incl. tampered trailer, plus the full-volume qualification).
- **Remaining:** repeat/variation runs (not measured); live TEST: apply V004 (approval), confirm the service honours identity encoding, supervised run with `Measure-MuleProcess`; Finance FIN-09/10/11; supported integration identity; description semantics before any promotion.

### DP monitoring (TEST) checkpoint (30 Nov 2026): migration and loader READY; NOT yet applied to chasm
- `db/migrations/V005__dp_monitoring.sql` (admin-run, isolated schema `dp_monitoring`, roles `dp_monitoring_owner`/`dp_monitoring_writer`, SELECT on five `v_*` views to `powerbi_finance`), `tools/dp_monitoring/ingest_dp_jobs.py` (stdlib + psql 18), `tests/test_dp_monitoring_ingest.py`. Steps: [docs/dp-monitoring-deployment.md](docs/dp-monitoring-deployment.md).
- Offline validation: FINISHED 3,198 rows (C 2,097 / F 1,100 / CA 1), OUTSTANDING 108 (S 98 all future-scheduled, I 10); JOBNBR unique, DPJOBRID non-unique, no time-quality flags. Inferred references 17:37:44 / 17:46:45 (Perth, assumed).
- Open: administrator applies V005 + password + pg_hba; live load, row-count reconciliation and view queries not yet run; Power BI grant verification pending. No Finance object touched.

### DP monitoring milestone CLOSED (1 Dec 2026): TEST loads accepted; Power BI report deployed by the operator
- **Accepted immutable batches (operator console, TEST):** FINISHED `e69e558f-a759-4f13-bfbd-be658c5cb620`, 3,198 rows, file `COG DP Monitoring - Ci Jobs - TEST (1).xlsx`, SHA-256 `bd40c45c24a5e138e9295c3f6946bb0f3af05937b7fc97cc5b1e43e1cd8e7781`; OUTSTANDING `6bfb5b71-8c29-4c16-bd9e-e8c72e525c5b`, 108 rows, `... (3).xlsx`, SHA-256 `b3494f7a4ec140cb34e613770820ae594a9a38af09f065fa74ded491ae81999f` (hashes computed independently by the agent dry run). Confirmed failures (F) 1,100; CA 1, reported separately. All five `dp_monitoring.v_*` views validated successfully. Snapshot reference times are INFERRED (17:37:44 / 17:46:45 Perth, assumed zone), not capture times; age is age at query/refresh.
- **Implementation references:** `db/migrations/V005__dp_monitoring.sql` (applied by the DBA); `tools/dp_monitoring/ingest_dp_jobs.py`, `xlsx_reader.py`, `Run-DpIngest.ps1`; `tests/test_dp_monitoring_ingest.py` (4 tests); `docs/dp-monitoring-deployment.md`; `reports/dp-monitoring/DPMonitoring.pbip` (PBIR + TMDL, Import mode, `powerbi_finance`, no stored credentials). Sanitised findings and lessons are in the City knowledge repository (COG-Business-Systems/city-integration-knowledge, branch `evidence/dp-monitoring-20261130`, commit `ecb917b6`, PR #46); not duplicated here.
- **Generated PBIP vs deployed report:** the generated project opened and refreshed in Power BI Desktop (operator-confirmed). Desktop's re-save changed format only, captured in the committed definition: schema versions raised (report 3.4.0, visualContainer 2.15.0, pagesMetadata 1.1.0, pbism 4.2, TMDL compatibilityLevel 1606), lineage tags and `.platform` files added, `PBI_QueryOrder`/`PBI_ProTooling` annotations, `filterConfig` on the hourly chart, active page set to Outstanding Jobs. No measure, column, query or visual-binding changes. Local `.pbi/` files (settings, `cache.abf` data cache) are git-ignored and not committed. Edits made in the Power BI Service after deployment, if any, are not in this repository.
- **Python in the working VS Code terminal:** the operator's terminal interpreter was not reported to the agent. On this workstation `python` resolves first to `C:\Users\darmstrong\AppData\Local\Programs\Python\Python311\python.exe` (3.11.9) and second to the Microsoft Store alias in `...\AppData\Local\Microsoft\WindowsApps\`. Operator to confirm which one the terminal used: `python -c "import sys; print(sys.executable, sys.version)"`. The loader is standard library only and runs with `python -I`. Ingestion ran from the VS Code PowerShell terminal under process-scope `RemoteSigned`.
- **Remaining limitations:** SEC-002 (non-TLS, development TEST only); reference times inferred and zone assumed; outstanding snapshot covers today's creation cohort only; "candidate stale" is unverified, not a failure; `I`/`S`/`CA` meanings unconfirmed; `batch_id` and `time_quality_flags` not imported into Power BI; dashboard styling basic; no scheduled refresh or automation (RaaS/MuleSoft out of scope).
- **Repository BLOCKER:** the only git remote is `origin` = `https://github.com/BSA-darmstrong/COG-Mulesoft-T1Webservice-Finance-Reporting.git`, a personal-account namespace, not City-owned. Nothing has been pushed; local `main` is ahead of origin/main. Push only after an approved City-owned repository is named.

### Cursor-retention fix history (ledger flow)

| Commit | Change | Live TEST outcome |
| --- | --- | --- |
| `0ad0846` | Baseline | Failed after 920 accounts, SQLState 53300 (connections exhausted); run `c585c00c-0023-419f-bb76-c2aed357b2b6` |
| `343f29c` | 5-connection pool + `targetValue="#[output application/java --- payload]"` | Failed after 10 accounts at the 5-connection cap; run `34944634-dff7-41ed-907e-6ce0db1084af` |
| `6437c8b` | All eight ledger `db:select` use `targetValue="#[output application/java --- read(write(payload,'application/json'),'application/json')]"`; pool kept at 5 | **Succeeded** (run `9cbf3882-...`) |

### Outstanding development items (priority order)

1. **Apply the proven materialisation to `jobs.xml` and `classifications.xml`** where `db:select` results are targeted/held (jobs: prerequisite,
   candidates, publication; classifications: publication). Same pattern, keep variable shapes. Not yet done; ledger flow only so far.
2. **Larger API batch sizes:** investigate with operator-led Postman benchmarks **before** changing any MuleSoft or PostgreSQL limits.
   Batch size 10 is a safety setting, not a measured TechnologyOne limit; 59 min is the current cost.
3. **TechnologyOne Data Model web services:** investigate whether they provide equivalent financial data more efficiently. Candidate only.
4. **Preserve the working mechanism** (ListAccountsByLedgerName + PeriodBalancesByLedgerName, staged then published) as the comparison baseline.
5. **Finance configuration and assurance:** establish financial-year configuration (not inferred), reference-data environment provenance (jobs and
   classifications were loaded earlier; their source environment must be recorded) and financial reconciliation with Finance.
6. **Production-readiness security** (SEC-001, SEC-002, OPS-001 below) stays recorded and open; **not a development blocker**.

### Reusable technical lessons (draft knowledge findings: `docs/knowledge-contributions.md` KC-18..KC-23)

- **Mule DB connector 1.16.6 `db:select` always streams and holds a sticky connection.** No switch disables streaming for selects (the
  non-streaming `ListResultSetHandler` serves insert/update/bulk only). The connection is released when the cursor is read to the end, or when the
  whole flow event completes. Long loops (`foreach` over thousands of batches) therefore accumulate connections unless every result is consumed.
- **`output application/java --- payload` did not release cursors**: inferred to keep a lazy iterator that nothing read. The pool cap only turned
  a slow leak into an early failure; it is a bound, not a cure.
- **JSON materialisation worked** (`read(write(payload,'application/json'),'application/json')`): writing forces a full read, closing the cursor;
  the result is a plain list, so `vars.x[0].column` still works. Memory cost is the full result (17,001 small rows here).
- **Cumulative balances vs movements:** period balance rows are cumulative balances, not period movements. Operator-stated; Finance to confirm
  exact semantics per ledger.
- **Never sum account-level values across repeated period rows** (they repeat per period); aggregate only after choosing the period grain.
  Existing Power BI cumulative Q1 logic was retained, not re-derived.
- **Separate ingestion and reporting permissions:** Mule uses the writer role; Power BI uses a restricted login inheriting `finance_reader`
  with a host-specific `pg_hba.conf` line, exposed views only.

Earlier status (migration executed 27 Nov 2026 10:28 AWST with `Apply-LedgerMigration.ps1`; guards passed, 52/52 assertions, legacy tables
preserved) is kept in the preparation record below.

## Preparation record: guarded migration (rehearsal accepted before execution)

Updated 26 November 2026, on top of `ab1bd08`. Procedure: [docs/database-transition-runbook.md](docs/database-transition-runbook.md).

- **Verified by the DBA (read-only inspection):** PostgreSQL 17.12, `finance_reporting`, `postgres` owns database/schemas; the three legacy
  tables are **empty** with no write counters; `finance_writer` is the integration role; Phase 1 data 9,681 jobs / 180 classifications /
  11 sync runs; no Phase 2/3 objects; domain constraint CLASSIFICATION/JOB; SSL off. Candidate evidence, not approval.
- **Actual backup (operator, 26 Nov):** `D:\ITinance-backups\pre-ledger-20261126-v2`, dump 806,054 bytes, SHA-256
  `c11a5acdbd55d1a9d4dfedd6a243e365c6e96d44751efccaec2104dd30470845`, read-only session, fingerprints before/after equal.
- **Actual restored-copy rehearsal (operator, 17.12, port 5443, `D:\ITinance-restore-rehearsal`) ACCEPTED:** 140 fingerprint keys identical after
  restore; legacy tables empty; P000, P001, V002, V003, grants, P002 and reader grants succeeded; 16 documented changes; 105 new ledger keys;
  52/52 assertions; restoring the backup reproduced the original exactly. The real database was untouched.
- **Defect fixed:** an empty password string overrode the inherited `PGPASSWORD` (typed `[string]` parameter turns `$null` into `''`). Corrected on the
  server by the operator; now in the repository (`New-Target` password untyped; only a non-empty password overrides). Regression:
  `tests/test_migration_wrapper.py::CredentialInheritance` (inherited, wrong inherited, explicit scratch, empty explicit; fails if the defect returns).
- **Added:** `db/transition/Apply-LedgerMigration.ps1` (guarded, dry-run by default), `Verify-FinanceRestore.ps1`, `P003_retire_migration_login.sql`;
  rehearsal reports now record the backup and script-bundle hashes; migration steps run with `lock_timeout`.
- **Safeguards verified on a disposable source (PostgreSQL 18.6, one focused test, 96 s):** dry run changes nothing; refused (database unchanged each
  time): wrong typed target, wrong bundle hash, wrong backup hash, stale backup, missing approvals, failed rehearsal report, wrong data directory,
  non-loopback host, database changed since backup, live `finance_writer` session, RUNNING sync run; then a genuine guarded execution (owner NOLOGIN
  non-superuser, temporary login retired, reader NOLOGIN, writer cannot call `ledger_publish`), and recovery (backup restores to a new database that
  verifies identical; the migrated one does not).
- **Not done / next:** explicit operator approval naming target, backup hash and bundle hash (with reader `77f8d51b...efdaa`, without
  `f5881400...f539d`), then execution on chasm. P003 has not run on 17.12 (re-run the rehearsal first; recommended). No live T1 call, no ledger
  extraction or publication, nothing pushed.
- **Process safety:** never terminate postgres/pg_ctl/Java by image name; stop a scratch cluster only with `pg_ctl -D <exact dir>` after confirming its pid.
  Leftover scratch resource (this development machine): `%TEMP%inance-source-t33ejf5k\source-data` (pid 24332, port 55546).

## Previous milestone: Phase 3 remediation (accepted local baseline)

Updated 26 November 2026. Supersedes the open P3-01/stage-only statements in the next section.

- **P3-01 resolved locally.** `set-payload(write(...))` was serialised twice by the HTTP layer; all
  flows now use one `ee:transform` (`output application/json indent=false`). Verified on a private copy
  of Mule EE 4.12.4 (health, session, all ledger paths return JSON objects, `application/json`).
- **New defect fixed (DATA transport).** The shared adapter's `output application/java` parse turned a
  source decimal into a double. Ledger staging now uses the raw response text (`preserveRawResponse`);
  Phase 1 flows are unchanged. Exact value verified through Mule -> JDBC -> jsonb -> numeric (synthetic stub).
- **Stage-only vs publication.** V003 adds `ops.ledger_stage_validate` (completeness report + validation
  receipt, never publishes) and `finance.ledger_publish_staged` (needs a receipt, then `ledger_publish`
  rechecks stale/complete under its locks). Endpoints: `/internal/sync/ledgers/stage` (`ledger.enabled`),
  `/internal/sync/ledgers/publish` (body `{"runId":...}`, needs `ledger.enabled` AND `ledger.publishEnabled`,
  no session, no source request), and the combined `/internal/sync/ledgers` (needs both flags). All default
  false. The writer no longer holds EXECUTE on `finance.ledger_publish` itself.
- **Legacy reconciliation.** [docs/legacy-ledger-reconciliation.md](docs/legacy-ledger-reconciliation.md):
  coexist, preserve, never edit legacy. `db/transition/P000` (DBA prep), `P001` (preflight guard),
  `db/inspection/` (single-grid read-only script), `db/grants_ledger.sql` (Phase 2/3-only grants).
  Rehearsed on a disposable legacy-shaped database incl. backup/restore and failure injection.
  The real database is unchanged; **migration remains NO-GO** pending the operator inspection, DBA
  decision, approved owner/roles, real backup/restore and explicit approval.
- **Validation:** `mvn clean package` BUILD SUCCESS; 35 offline/disposable-PostgreSQL tests pass;
  11 local Mule runtime tests pass (opt-in `tests/local_runtime_acceptance.py`, needs
  FINANCE_OFFLINE_PG_BIN and FINANCE_MULE_HOME; uses a loopback HTTPS stub, no T1 request).
  Artifact SHA-256 recorded in the milestone report; not deployed to the installed runtime.
- **Next milestone:** operator runs the inspection; DBA decision; approved migration of a restored copy,
  then of the shared database; then separately authorised supervised live source verification
  (TEST), staging, and publication. Knowledge register KC-11..KC-13 added (unpublished).

Still open (unchanged): OPS-001 licence 26 Dec 2026, SEC-001 credential in JVM args, SEC-002 non-TLS,
Maven settings, 4.13 packaging vs 4.12.4 runtime, KNOWLEDGE-001, live completeness/identity/batching and
live decimal transport. An abandoned staged run stays RUNNING (no retention policy yet).

## Previous milestone: Phase 3 controlled acceptance (historical)

See [the milestone evidence and exact gated procedure](docs/phase3-controlled-acceptance.md).
Clean starting revision `e55f0d6`; unchanged Phase 2 artifact SHA-256
`295e494d56ff92bc1807c2fce5c8e58f5cc12c1a51d2ec1a80e756b8b16f38a2`
deployed successfully on local Mule EE **4.12.4**, Java 17.0.15, at 14:24:08 AWST.
Health HTTP 200, headerless session HTTP 400 and disabled ledger HTTP 503 observed
at 14:25:12. No source request, sync or publication. INFO logging operational;
no captured ERROR/appender failures, stderr empty. Wrapper settings unchanged.
Controlled STOP 0 shut down normally at 14:27:11; wrapper exited and 8081 closed.
Package remains installed, runtime stopped, ledger default false. Broad offline
tests/build were not repeated for this unchanged package.

**Open P3-01:** safe endpoint bodies are JSON strings containing escaped JSON,
not JSON objects. HTTP status/guard checks pass; response-contract acceptance
remains open pending a focused correction/build/deployed raw-body check. No
application source change is included in this exact-package acceptance milestone.
4.13 packaging-framework/4.12.4 uncertainty is reduced for startup of this artifact
only; enabled ledger transport and numeric fidelity are still untested.

**Migration NO-GO / P3-02:** read-only Finance preflight found legacy
finance.ledger_account, finance.ledger_period_balance and
finance.commitment_snapshot. Their catalogue shape matches the old design-only
V002 at `b61f0de`; installation history and contents are not verified. This
supersedes the earlier operator report that ledger tables were absent. Writer
cannot SELECT those tables, so no empty-table claim is justified. V001 constraint
remains CLASSIFICATION/JOB only; new Phase 2 objects were not found.
CHASM:5433 finance_reporting is PostgreSQL **17.12**, owner postgres; login
finance_writer has no schema CREATE. Example writer/reader roles are not provisioned
under those names. Counts independently observed: 9,681 jobs, 180 classifications;
sync counts unchanged across checks. The psql preflight session had **ssl=false**.

Before migration: DBA reconciles legacy data/history/dependencies and approves
transition/coexistence, dedicated non-login owner with ops.sync_run ownership,
actual roles/Phase 2-only grants, backup and isolated restore/rehearsal. No V002
was applied here. Explicit operator execution approval remains required. The
manual ledger endpoint automatically publishes after extraction: future invocation
needs explicit snapshot-publication approval as well as live access/enablement.
It has no stage-only switch. FIN-01..FIN-08 remain open without blocking independent
technical work. New evidence KC-07..KC-10 is queued locally, not published.

Historical sections below retain their original scope; this section supersedes
their pending-deployment status and the earlier absent-ledger observation.

## Accepted Phase 1 baseline (historical)

- Starting baseline: `main`, `b61f0de2031d8901aa38f6ce97d714e7e0c8a900`.
- Runtime recovery commit: `9942beb432718a2dd9f57dcd1bcd16a10e7d51a4` (selects Mule Enterprise 4.12.4).
- Phase 1 acceptance commit: `f31f7c5c854f08ace6aa4bc7f5e7e68a9f1fa670`.
  Later documentation clarifications do not change the packaged baseline.
  Commits remain local pending review.
- Preserve compact JSON serialisation directly into the UTF-8 HTTP body and the
  working DataWeave `matches(...)` job-pattern implementation.
- Remove the leading DataWeave blank line and temporary classification request
  logger. Restore a complete INFO-level Log4j configuration with Console appender;
  HTTP wire logging is not enabled by this application configuration.
- Preserve the launch configurations' external settings reference. No secrets,
  ignored IDE settings or generated artifacts belong in these commits.
- Phase 1 had no ledger pipeline. Phase 2 now implements it as described below.
  The existing Finance database has not been migrated or written by this work;
  no live T1 requests/sync triggers or schedules were executed. The City knowledge
  repository remains unchanged. V002 has been applied only to disposable test clusters.

The user accepted the knowledge-driven financial source assessment and proposed
ledger architecture as the basis for subsequent Phase 2 work. Finance owns financial
accuracy, business interpretation and formal business acceptance. Finance input,
reporting-rule confirmation and financial reconciliation sign-off are not
prerequisites for technical development or testing. Business Systems owns source
retrieval completeness, source-to-target integrity, API-contract implementation,
staging/publication reliability, traceability, immutable snapshots and technical
correctness of transformations/calculations.

Unconfirmed semantics require preserved source values, explicit assumptions and
configurable business transformations where practical. Do not silently exclude,
reinterpret or modify financial values. Track Finance questions and eventual UAT
in [Finance acceptance requirements](docs/finance-acceptance-requirements.md).
Financial sign-off gates formal business acceptance and operational reliance.
Current Phase 2 authorisation covers technical implementation and offline testing,
not existing-system migration/live execution. It does not establish verified
API-to-database lineage, a supported Exchange asset or production approval.

## Operational evidence supplied by the operator

As at 26 November 2026; these checks were not repeated during acceptance:

- Java 17 and Maven 3.9.9 operational; application operational after runtime recovery.
- `/internal/health`: HTTP 200, status UP, database REACHABLE.
- `/internal/test/t1-session`: successful tests with and without a temporary session.
  The no-session contract is HTTP 400 with no upstream call; a supplied valid
  session exercises one read-only JBCLASS request.
- PostgreSQL CHASM:5433, database `finance_reporting`: 9,681 jobs and
  180 classifications. Ledger tables are absent.
- Counts demonstrate the observed local state, not independently reconciled source
  completeness. Do not compare 180 total classifications to the older 177-active
  observation without matching status and date scope.

The local recovery report `finance-runtime-recovery-20261126-110239/recovery-test-report.txt`
(in the operator's temporary directory) separately records isolated runtime startup,
restart and controlled shutdown, followed by approved installation of 4.12.4.
That report's recovery test did not deploy Finance; application/DB observations
above are later operator-supplied evidence. The replacement licence remains an
**evaluation licence expiring 26 December 2026**; recovery does not establish an
enduring commercial development entitlement.

## Phase 1 acceptance verification (historical)

- `python -B -m unittest discover -s tests -v`: **8/8 PASS** on 26 November 2026.
- `mvn clean package`: **BUILD SUCCESS**, exit 0; 17.311 seconds;
  completed 26 November 2026 at 13:05:20 AWST. Artifact:
  `target/technologyone-finance-sync-0.1.0-SNAPSHOT-mule-application.jar`.
  SHA-256: `5e05cfacf69462afed374d0bceb2d01696d0c3b40e1e6006dc284e42fb44f267`.
- Log4j root/appender-reference/no-DEBUG structural checks, launch-reference
  validation and `git diff --check`: PASS. V002 and ignored settings unchanged.
- Build warnings: user `.m2/settings.xml` has an unrecognised `server` element;
  duplicate framework modules; unconsumed stream validation skipped; loopback
  admin HTTP listener flagged as insecure. No build failure or deployment occurred.
- Build output selected a **4.13.0 packaging framework** while ACB `app.runtime`
  selects **4.12.4**. Packaging success does not certify exact 4.12.4 runtime
  compatibility; confirm deployment on that runtime before operational acceptance.
- Maven reported no Java test sources; the eight Python tests were run separately.
- Structural tests and packaging do not establish deployed DataWeave behaviour,
  live TechnologyOne permissions, source completeness or PostgreSQL rollback.
- No new live acceptance test or synchronisation was authorised in this milestone.

## Evidence revisions: reuse these before repeating discovery

Canonical local City knowledge: `C:/Dev/MuleWorkspace/city-integration-knowledge`.
Shared repository: `https://github.com/COG-Business-Systems/city-integration-knowledge`.
Local extraction: `C:/Dev/EdgeSnippets/T1DataExtraction`.

| Evidence | Exact revision/fingerprint | Scope and retrieval |
| --- | --- | --- |
| Shared City knowledge `main` inspected during assessment | `bb4b4364ac40738bd139b410d0e756e04ba38c71` | Read AI-START-HERE, ai/navigation, catalogues, relevant standards/ADRs; API harvest is under `harvested/technologyone/`. |
| Local City knowledge checkout inspected | `d47ebb2ec39ed98bc3c68b9963125c6872da82db` | Reconciled API package and capability-discovery routing under `vendors/technologyone/`; uncommitted import material is not assumed published. |
| Extraction repository code revision | `c876faced00f059bc6dc511bfb4be023023089ee` | Generated/ignored outputs need their own hashes; a code commit does not version those outputs. |
| PROD metadata inventory | SHA-256 `fb98865bea5d66eac01cdbf7d1507b1edc494bfe66af26032bbbdcf9f71aee10` | `derived/inventory/inventory.json`; dataSources/6 GL Period Balances, /7 General Ledger Chart Accounts, /9 SelectionCode. |
| Accepted TEST inventory | SHA-256 `e45b1b257850b707ad3d1c322228786275dde8d84d75533407c778e2a111948a` | `derived/t1test-security-audit-acceptance-2026-11-18/test-inventory/inventory.json`; /dataSources/12 GL Period Balances, /13 Ledger Account Balances. Acceptance receipt is `acceptance-validation.json` in its parent directory. |
| Accepted TEST relationships | SHA-256 `405c18637670da060c886be70f11d48220a4cf0aa05b2489d23aad069d69e8e2` | Same acceptance directory, `relationships/catalogue-relationships.json`; 19 declarative relationships, zero verified operational dependencies. |
| Accepted TEST reporting handover | SHA-256 `3ec9364b171c0edefc82363aa6327b11181e580f671928a803b8907d08189faf` | `derived/t1test-catalogue-scale-2026-11-18/reporting-handover.json`; 94 accepted definitions. Quarantined/pending records are excluded. |

These are assessment-time versions, not a claim that current remote main will
remain unchanged. Keep TEST and PROD provenance separate even when UUIDs match.
Accepted extraction metadata means accepted capture/derivation, not approval of
an architecture or verification of API execution. Analyser joins are query
configuration, not proven database foreign keys. API/column similarities remain
candidates until controlled comparison verifies them.

Targeted source contracts already inspected at the shared revision:
`harvested/technologyone/openapi/specs/ledger/{listaccountsbyledgername,
periodbalancesbyledgername,readaccountbyledgername,listledgers,
fundsavailablebyledgername}.openapi.json`, plus
`chartaccountgl/listglaccounts.openapi.json` and
`calendar/getcalendarperiodsbyeffectivedate.openapi.json` under the same specs root.
Also consult `harvested/technologyone/verified-finance-job-discovery.md`.

Relevant local metadata already inspected:

- PROD GL Period Balances: UUID `89d4511e-18b3-45a1-acaa-6d3c6fbfd6ef`,
  version `2411.12.0.286.0`; 1,383 fields, 97 joins, two parameters.
  PBAL joins ledger accounts by ledger plus the account criterion in join 14;
  period control maps period to `GLF_LDG_CTL_PSEQ.SEQNBR`.
- PROD General Ledger Chart Accounts: UUID `2d7c2a0d-f306-48af-b85f-64cce67588c7`,
  version `2411.12.0.96.0`; 217 fields, seven joins, one parameter.
- PROD SelectionCode: UUID `d2ef17db-9652-4ae6-9754-b88ff433b507`,
  version `2411.12.0.128.0`; dictionary key is selection type plus code.
- TEST Ledger Account Balances: UUID `9d48e08b-33cc-4476-843a-9f3ddf13e935`,
  version `2411.12.0.286.0`; Custom Read definition references
  `F1GLF_MAX_PBAL_VW` and calculated displayed amounts. It is not an evidenced
  bulk period-history API.
- GL chart `SELN_TYPE4_CODE`, ledger description `SELN_CODE4`, and transaction
  classification contexts must not be equated solely by field-name similarity.
- Known chart observation: JOBCHRT2 is GL, component 2 is Job, reporting index 4
  is JBCLASS. Do not repeat the known-invalid ListComponents(JOBCHRT2) test.

## Separate programme issue: KNOWLEDGE-001

**Open: shared/local catalogue coverage and routing discrepancy.** At the
assessment revisions, shared `harvested/technologyone/` contains 239 configured
services and 218 documented operations; local `vendors/technologyone/` contains
236 documented services and 249 operations across the same 239 configured
services. Shared navigation and Financials catalogue records also lag the harvest.
A newer repository commit does not guarantee a more complete evidence package.

Programme follow-up: knowledge maintainers should reconcile package provenance,
paths, indexes and navigation through a separately reviewed change. Do not copy
local generated extraction outputs into shared knowledge or assume publication.
No knowledge-repository edits, reharvesting or remote pushes are part of this task.

## Outstanding operational and correctness risks

- **OPS-001: evaluation licence expires 26 December 2026.** Operator must confirm
  a durable supported development licensing mechanism before expiry.
- **SEC-001: ignored local IDE settings contain a literal DB password in JVM
  arguments.** No value is reproduced here. Git exclusion does not prevent
  process/diagnostic exposure. An approved protected mechanism and independent
  rotation remain outstanding; personal T1 cookies are development-only.
- **SEC-002: PostgreSQL connection lacks explicit verified TLS configuration.**
  Production authentication, networking and least-privilege acceptance remain open.
  30 Nov 2026: operator confirmed PostgreSQL SSL is disabled on chasm:5433; finance_writer, powerbi_finance and dp_monitoring_writer connect over
  non-TLS SCRAM-SHA-256 host rules restricted to 10.20.20.201/32. Accepted for internal development TEST only; not accepted for production.
- **DATA-001: source completeness remains unproven**, especially zero-activity
  jobs; do not deactivate missing records or turn missing balance rows into zero.
- **DATA-002: Phase 1 thresholds are safety floors, not reconciliation.** Retry
  attempts are not individually DB-audited; retained staging needs a retention policy.
- **STATE-001: Phase 1 publication locks do not ensure extraction freshness ordering.**
  The new Phase 2 path addresses this with database-issued generation ordering,
  per-run/publication locks and immutable snapshots/context. Phase 1 is unchanged.
- **TEST-001: offline tests are structural/fixture checks, not Mule/MUnit or DB
  integration coverage.** Controlled deployment and failure checks remain necessary.

## Phase 2 implementation and remaining execution checks

Implemented: run-keyed A/I account manifests and balances, batch identity validation,
exact numeric values including both amount sets/units, paired transactional generation
publication, stale-run rejection, immutable facts and copied job/classification context,
per-environment current pointers and view-only reporting permissions. No financial
sign/exclusion/period aggregation rules are imposed. The year label is optional/NULL;
component meanings remain raw apart from an explicitly named candidate job mapping.
All documented account scalar values are preserved opaquely; returned commitment
current totals do not create a commitments model or separate ingestion scope.

`ledger.enabled=false` is the committed default; sourceEnvironment is UNCONFIGURED.
The new `/internal/sync/ledgers` trigger is manual and loopback-bound, using the
existing session adapter. V002 is a first-application revision, not an upgrade over
an already-applied historical V002. No existing schema, data or runtime was changed.

See [migration and controlled testing](docs/phase2-migration-and-live-tests.md) for
configuration, DB ownership/permissions, offline reproduction and the proposed
execution procedure. Subsequent authorised tests must establish exact 4.12.4 deployment,
complete source listings/no truncation, internal-account round trips, empty-period
semantics, safe batching, source cutoff consistency and deployed numeric precision.
These are execution/evidence gaps, not prerequisites for independent development.
No Finance sign-off is required for authorised technical tests or loads.

No alternative inspected has an evidenced bulk Finance balance contract that
justifies replacing the accepted approach. No broad discovery was repeated; the
recorded revisions above were reused. Commitments, general-ledger ingestion,
Power BI redesign and scheduling remain outside this increment.

## Technical blockers versus Finance acceptance

A missing usable source contract or authorised source access, an unresolved
identity that prevents deterministic mapping, or failed integrity/completeness
checks can block the affected live test or publication. They do not automatically
block independent development or mock testing. Never label an unsafe/incomplete
extract technically accepted merely because business acceptance is deferred.

Open sign conventions, expenditure exclusions, classification interpretation,
report comparisons and Finance tolerances are Finance acceptance requirements,
not development blockers. Preserve raw values and document provisional mappings.
Pending existing-system migration/live execution is an authorisation boundary, not a Finance gate.

## Operator acceptance checks

- Review the local implementation commits and confirm no push until reviewed.
- Confirm ACB selects 4.12.4 and the built artifact can deploy with the existing
  local configuration. Check startup for Log4j configuration/appender errors and
  confirm INFO output without HTTP wire/body logging or secrets.
- If performing a separately authorised post-deployment smoke test, repeat health
  and the missing-session rejection check. A valid-session test contacts T1 and
  must remain separately authorised; no synchronisation is required here.
- Confirm licence follow-up, secret/TLS ownership and the separate knowledge
  reconciliation issue before proceeding toward shared/production environments.

## Phase 2 validation and local implementation commits

- Focused suite: 25/25 PASS (16 real PostgreSQL migration/publication/permissions
  tests, the eight existing Phase 1 regressions, one disabled-trigger guard check).
  Database tests used only new disposable PostgreSQL 18.6 clusters on random
  127.0.0.1 ports; every existing connection target and PG environment setting was
  excluded. Clusters were stopped/removed after testing. No existing Finance DB used.
- Final Mule `mvn clean package`: BUILD SUCCESS, exit 0, 49.801 seconds,
  26 November 2026 at 14:00:07 AWST. No application deployment occurred.
- Artifact: `target/technologyone-finance-sync-0.1.0-SNAPSHOT-mule-application.jar`;
  SHA-256 `295e494d56ff92bc1807c2fce5c8e58f5cc12c1a51d2ec1a80e756b8b16f38a2`.
- Build warnings remain: malformed user Maven settings, duplicate framework modules,
  skipped stream validation and loopback HTTP listener. Packaging framework remains
  4.13.0 while ACB selects 4.12.4; exact-runtime deployment is still untested.
- Failure injection verifies rollback/no publication of missing, duplicate or
  malformed batches; failure of either ledger; stale-run rejection; exact replay;
  concurrent publish replay; immutable facts/frozen dimensions; reader/writer grants;
  high-precision negative values and optional unknown year labels.
- HTTP transport/session behaviour of the new orchestration is package/structurally
  checked, not live-tested. Existing adapter/connectors/versions were reused.
- Ignored IDE settings/credentials are unchanged and excluded from commits. No
  generated JAR, database cluster or synthetic-test output is committed.
- Evaluation licence expiry remains 26 December 2026; KNOWLEDGE-001 remains a
  separate programme issue. Neither Finance UAT nor production approval is implied.

Implementation commits (local, not pushed):

- `9eca9265d3c106f75508bf35adac41ce4b6ad631`: revised V002, grants and synthetic
  disposable-PostgreSQL tests.
- `b4192a421c94d1f390686fdf56193954dd87b927`: disabled manual Mule extraction,
  explicit configuration and trigger/regression guards.
- Final full suite: 25 tests passed in 47.041 seconds. `git diff --check` passed;
  known local credential absent from changed files and packaged text resources.
  No disposable clusters remain. Original Phase 1 flows/POM and ignored IDE settings
  are unchanged.
- Reviewed V002 SHA-256:
  `853c15051e2a039506a6957657019974a69fff9915a11a5b0f7cba53301e1c86`.

There are no outstanding blockers to the delivered offline technical foundation.
Existing-system migration/deployment/live verification require separate execution
authorisation. Source-specific assumptions above require targeted tests before
technical live acceptance; Finance business questions remain in their own register.

## Continuous knowledge contribution

Maintain [the contribution register](docs/knowledge-contributions.md) incrementally
throughout development, including retrospective Phase 1 provenance limits and
Phase 2 executed test findings. Observation/source-registration drafts follow the
City learning-plane format in `docs/knowledge-contribution-drafts/`. At every
accepted milestone report new/strengthened findings, evidence, publication readiness,
actual destination commits/PRs and blockers. No knowledge contribution has been
published; the separate publication step must target the shared City repository.
Do not change/push that repository under current authorisation. Publication and
Finance acceptance remain independent of technical development. No endpoint test
or offline test automatically upgrades database lineage or operational reliability.
