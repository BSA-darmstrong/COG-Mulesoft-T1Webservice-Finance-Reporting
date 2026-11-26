# Phase 3 controlled acceptance — 26 November 2026

> **Update (remediation):** P3-01 is resolved locally, ledger staging is separated from publication (V003), and the migration transition is rehearsed: see [DEVELOPMENT-STATE.md](../DEVELOPMENT-STATE.md) and [legacy-ledger-reconciliation.md](legacy-ledger-reconciliation.md). Text below is the original acceptance record; step 4 of the live sequence now uses `/internal/sync/ledgers/stage`, and publication uses `/internal/sync/ledgers/publish` with its own approval.

Outcome: current Phase 2 package deploys on local Mule 4.12.4; safe HTTP status
checks pass. Response format acceptance remains open. Existing-database migration
is **NO-GO** until the legacy schema and migration ownership are reconciled.
No migration, T1 request, enabled ledger execution, sync, publication or schedule
was performed. No remote push or City knowledge change occurred.

## Executed evidence

Source: clean `e55f0d6` (implementation `b4192a4`, DB `9eca926`). Windows local
development, Java 17.0.15, Mule EE 4.12.4 build `d1b2f220`; HTTP 1.12.0, DB 1.16.6,
PostgreSQL JDBC 42.7.14. Existing package, not rebuilt:

`target/technologyone-finance-sync-0.1.0-SNAPSHOT-mule-application.jar`

SHA-256 `295e494d56ff92bc1807c2fce5c8e58f5cc12c1a51d2ec1a80e756b8b16f38a2`.
Installed runtime: `C:/Users/darmstrong/AnypointCodeBuilder/runtime/user-installed/mule-enterprise-standalone-4.12.4`.
Only the Finance application was deployed. Existing wrapper configuration was used;
all three wrapper configuration hashes were unchanged after startup.

Raw local evidence: `%TEMP%/finance-phase3-20261126-142222/`:
`console-retry.out.log`, `console-retry.err.log`, `http-checks.json`, response JSON
files, `database-preflight.txt`, `legacy-ledger-catalogue.txt`, and SQL inputs.
These temporary files are not durable publication artifacts; the findings below
preserve the non-sensitive result. Do not publish raw configuration backups.

| Check | Expected | Observed |
| --- | --- | --- |
| Deployment | Exact runtime starts all five manual listeners | DEPLOYED at 14:24:08 AWST; ledger listener started; loopback 127.0.0.1:8081 |
| GET `/internal/health` | 200, UP/database REACHABLE | 200 at 14:25:12; values present inside an encoded JSON string |
| Headerless POST `/internal/test/t1-session` | 400 before upstream call | 400; authenticated=false inside an encoded JSON string |
| Headerless POST `/internal/sync/ledgers` | 503 before database/T1 work | 503; DISABLED / LEDGER:DISABLED inside an encoded JSON string |
| Logging | INFO output; no Log4j/appender errors | 44 INFO lines at inspection, zero matching ERROR/appender failures; stderr empty; known local DB password absent from captured stdout |
| Default configuration | Ledger disabled, no schedules | Packaged/source default false; no override supplied; runtime rejection confirms it; source has no Scheduler |
| Database writes | No sync/publication activity | Before/after sync counts unchanged: CLASSIFICATION 5 FAILED/3 SUCCEEDED; JOB 2 FAILED/1 SUCCEEDED; no LEDGER_PAIR |

This deployment establishes startup compatibility for this exact package despite
its reported 4.13.0 packaging framework. It does not establish enabled ledger
DataWeave/JDBC transport, source permission, numeric round trips or future package
compatibility. The broad offline campaign was not repeated.

## Defects and corrections

- **P3-01 — open, JSON response contract.** Each safe endpoint returns a JSON string
  containing serialized JSON, rather than a JSON object. One JSON parse produces a
  string; a second produces the intended object. Status/guard acceptance passes;
  object-response acceptance does not. Existing `set-payload` expressions return
  `write(...)` strings with JSON MIME metadata. This affects existing and new safe
  responses; enabled success/failure branches have not been exercised. Retain this
  exact-package result; a focused corrective change must use a single serialization
  and verify raw HTTP bodies, preserve compact UTF-8 upstream requests, rebuild and
  redeploy. No flow change or claimed fix is included in this milestone.
- **P3-02 — handover corrected, migration blocked.** Existing ledger objects were
  found; the earlier “ledger tables absent” observation is superseded below.
- Windows startup initially rejected an unquoted JAVA_HOME containing spaces before
  launching Mule. Quoting the wrapper property resolved it; no runtime/application
  configuration change was needed. This is launcher evidence, not an application
  deployment failure.
- Initial table-count inspection failed with permission denied; its read-only
  transaction ended without changes. Catalogue inspection succeeded. Empty
  information_schema results under this role did not establish object absence.

## Existing database and migration readiness

Agent-executed read-only preflight: CHASM.gosnells.wa.gov.au:5433,
`finance_reporting`, server 10.200.200.80, PostgreSQL **17.12**, login
`finance_writer`. Jobs 9,681; classifications 180. This session had `ssl=false`;
that does not prove the server cannot support TLS. The Mule health check confirms
reachability, not its transport security.

Schemas, existing tables and Phase 1 functions are owned by `postgres`.
`finance_writer` is a non-superuser login with no schema CREATE. Example roles
`t1_mule_writer` and `finance_powerbi_reader` were not found by the role query.
The V001 domain constraint still permits only CLASSIFICATION/JOB. No new Phase 2
ledger relations/functions were found in the inspected schemas.

Existing `finance.ledger_account`, `finance.ledger_period_balance` and
`finance.commitment_snapshot` have columns/constraints matching the design-only
V002 retained at `b61f0de` (initial file commit `f2eb53e`), including numeric(20,4)
balances and a required financial_year. This is structural correspondence, not
proof of when/by whom a migration ran. Writer SELECT/INSERT privileges on the
legacy ledger tables are false. Contents, external dependencies and installation
history remain unknown. No migration-history relation was found by the bounded
name search; a DBA must check the authoritative change record too.

Current V002 SHA-256 remains
`853c15051e2a039506a6957657019974a69fff9915a11a5b0f7cba53301e1c86`.
It is FIRST APPLICATION ONLY. Its object names largely differ from the legacy
tables, but successful SQL execution would not settle coexistence or ownership.
Do not run it merely because there is no name collision, and never rerun old V002.

### Exact proposed procedure — do not execute until approved

1. DBA confirms target identity, V001 installation/history, legacy table row counts,
   owners, dependencies, grants/default grants and consumers. Preserve legacy
   objects and values. Approve an explicit transition/coexistence decision and a
   separately versioned transition migration if needed; do not edit an applied
   V002 or drop legacy tables. The current first-application procedure stops here
   on this target until that review is complete.
2. Agree a maintenance window: no active sync, writer quiesced and ledger disabled.
   Capture baseline job/classification/run counts, schema-only definition, current
   roles/ACLs, active transactions and locks. Confirm storage capacity, encoding,
   extensions/PLpgSQL, required V001 columns and the exact domain constraint.
3. Create/approve a dedicated non-login function/migration owner, provision a login
   allowed to SET ROLE to it, and approve the Phase 1 ownership adjustment needed
   for `ALTER TABLE ops.sync_run`. A mere GRANT ALL does not confer table ownership.
   Do not create SECURITY DEFINER functions as the writer or superuser postgres.
   The owner needs USAGE/CREATE on ops/stage/finance, ownership of ops.sync_run,
   SELECT/INSERT/UPDATE on ops.sync_run, SELECT on finance.job_master and
   finance.classification, and REFERENCES on any separately owned referenced
   objects. New relations, sequences and functions must belong to this owner.
   Review inherited roles, PUBLIC and default privileges before creating objects.
4. DBA takes a full custom-format database backup with a client compatible with
   PostgreSQL 17.12, retains roles/ownership/ACL definitions separately in protected
   storage, hashes the backup, and restores it to an isolated database. Verify
   baseline counts/functions/permissions there and rehearse the reviewed transition
   plus V002 there. Archive listing alone is not a restore test. Confirm the recovery
   window and handling of concurrent Phase 1 writes before shared execution.
5. After a new explicit approval names target, reviewed transition, V002 hash,
   backup/restore evidence, owner and window, use explicit connection arguments and
   protected password prompting/passfile. Example commands below use the **proposed,
   not yet provisioned** `finance_migration_login` / `finance_migration_owner`.
   No passwords belong in command text or committed scripts.

```powershell
# PLAN ONLY. Run from C:\Dev\t1-finance-integration after all gates above pass.
$pgBin = 'C:\Program Files\PostgreSQL\18\bin'
$dbArgs = @('-h','CHASM.gosnells.wa.gov.au','-p','5433',
            '-d','finance_reporting','-U','finance_migration_login')
# DBA supplies an approved protected backup destination and authentication.
& "$pgBin\pg_dump.exe" @dbArgs -Fc -f $approvedBackupFile
if ($LASTEXITCODE -ne 0) { throw 'Backup failed' }
# Restore rehearsal and legacy transition approval must precede migration.
# PGOPTIONS values apply to this migration session; restore prior value afterwards.
$previousPgOptions = $env:PGOPTIONS
try {
    $env:PGOPTIONS = '-c lock_timeout=5s -c statement_timeout=120s'
    & "$pgBin\psql.exe" @dbArgs -X -v ON_ERROR_STOP=1 `
        -c 'SET ROLE finance_migration_owner' `
        -f 'db/migrations/V002__future_ledger_grain.sql'
    if ($LASTEXITCODE -ne 0) { throw 'Migration failed; inspect transaction outcome' }
} finally { $env:PGOPTIONS = $previousPgOptions }
```

V002 already contains BEGIN/COMMIT: do not add `--single-transaction`. Capture exit
status, timestamp, source/hash and resulting schema. PostgreSQL client behaviour
is documented in [psql](https://www.postgresql.org/docs/18/app-psql.html) and
[pg_dump](https://www.postgresql.org/docs/18/app-pgdump.html); these are vendor
guidance, separate from the observed City target above.

6. Apply a reviewed **Phase 2-only** grant file, replacing the example writer with
   actual `finance_writer` and the reader with a DBA-confirmed role. Grant schema
   USAGE, EXECUTE only on ops.ledger_begin, ops.ledger_pending_accounts,
   ops.ledger_fail, stage.ledger_accounts, stage.ledger_balances and
   finance.ledger_publish with the exact signatures in db/grants_example.sql;
   grant reader SELECT only on v_ledger_current/v_ledger_history. Do not rerun the
   whole example: its Phase 1 ALL SEQUENCES grant would include newly created ops
   ledger sequences. Keep new-table/sequence direct access denied. Record grants
   transaction outcome separately from the already committed V002 migration.
7. Verify ownership, fixed SECURITY DEFINER search paths, PUBLIC EXECUTE revocation,
   effective writer/reader permissions and denied base-table/sequence access under
   the actual roles. Confirm new tables empty, Phase 1 counts unchanged and health
   still 200. Exercise mutation/failure tests only in the isolated restored target.
   Keep ledger disabled in the shared development database.

### Recovery

A failure before V002 COMMIT with ON_ERROR_STOP closes the session and rolls back
that migration transaction; inspect actual objects/constraint before retrying.
Loss of the COMMIT acknowledgement requires inspection, never blind reapplication.
If V002 committed but grants failed, leave the endpoint disabled and repair the
reviewed grants; do not assume V002 rolled back. After successful migration, prefer
an approved forward fix. Restore backup into an isolated replacement, verify it,
then obtain explicit approval for cutover/restore; account for Phase 1 writes since
backup. There is no automatic down migration. Never delete immutable snapshots,
drop legacy tables or move the current pointer backwards as a shortcut.

## Focused source verification request — prepared, not sent

Ask the T1/Business Systems owner to approve a named TEST environment/base route,
source release, account/role, ledger pair availability and a supervised read window.
Current local settings point to PROD; do not relabel them TEST or reuse PROD session
evidence as TEST. Request only:

- Operation permissions for Ledger/ListAccountsByLedgerName and
  Ledger/PeriodBalancesByLedgerName, for the intended account and exact ledgers.
- Authoritative A/I counts/identities for both ledgers at a matched window, including
  zero-current-balance accounts with earlier activity; any security filters/caps.
- Representative internal account IDs with leading zeros/case, inactive accounts,
  empty periods and signed/high-precision/second-amount/unit values; trusted raw
  account/period exports for exact technical comparison.
- Confirmation of response envelopes/messages, account identity round trips, batch
  limits/throttling, period/sequence uniqueness and source change/cutoff behaviour.

Reuse contracts at local knowledge revision `d47ebb2ec39ed98bc3c68b9963125c6872da82db`,
`vendors/technologyone/openapi/specs/ledger/{listaccountsbyledgername,periodbalancesbyledgername}.openapi.json`;
shared assessment revision `bb4b4364` remains separate. No broad rediscovery or
new assertion of API-to-SQL lineage is needed. Finance interpretation requests
remain FIN-01..FIN-08; they do not block independent technical work.

## Exact proposed live verification sequence and approvals

1. Resolve migration NO-GO and P3-01 separately; retain package/runtime evidence.
   Complete restored-database rehearsal and actual-role security checks. No live
   call is needed for the response-format correction.
2. Obtain **live read-only source approval** naming environment, identity, two
   operations, ledgers, representative accounts, window and evidence handling.
   Keep ledger endpoint disabled. Using an approved supervised request client,
   send the exact four listing requests (two ledgers x A/I):
   `{"Items":[{"LedgerName":"27JLACT","Status":"A","Search":"","AccountsWithABalance":false}]}`,
   substituting ledger/status only. Compare against owner-supplied scope counts;
   no invented pagination and no count-floor claim of completeness.
3. From verified returned internal identities, POST balances first for one account:
   `{"Items":[{"LedgerName":"27JLACT","AccountNumber":"<returned internal ID>"}]}`.
   Repeat for the budget ledger and representative edge cases; then 10-item and
   larger owner-approved batches if safe. Keep compact JSON, identity, period,
   numeric-token and message checks; stop on auth, rate-limit or truncation doubt.
   Record source version, exact scope, times and payload fingerprints securely.
4. Obtain **database staging approval** if raw responses are to enter an isolated
   migrated database. Use a reviewed supervised staging procedure and new run ID;
   compare both manifests/receipts, periods and every numeric value, including both
   amount sets/units and decimal precision. No publish call at this stage. The
   shipped HTTP endpoint has no stage-only mode; this procedure needs preparation
   and review before execution, not an invented property override.
5. Obtain **explicit enablement, full-pair live extraction AND financial snapshot
   publication approval** before using the shipped endpoint on the nominated
   target. It unconditionally calls finance.ledger_publish after extraction;
   enabling it does not create a review pause before publication. If publication
   remains prohibited, stop at source/staging verification. Set the actual source
   environment, reviewed floors/batch/empty policy; keep optional year NULL unless
   explicitly supplied. POST `/internal/sync/ledgers` once with a request-scoped
   session, retain run/generation, then immediately disable it again. No schedule.
6. Check source-to-stage-to-snapshot exact identities, account/period counts and all
   numeric values, paired generation and pointer, frozen context and audit. Compare
   against the matched source window; note that no transactional T1 cutoff exists.
   If the HTTP acknowledgement is lost, inspect audit before retry: another POST
   starts a new run. Fault/restart tests and unchanged-pointer checks belong on an
   isolated target under a separate controlled test scope, not by disrupting PROD.
7. Hand identified snapshot/configuration and technical exceptions to Finance for
   FIN-01..FIN-08 UAT. Technical publication does not confer business acceptance or
   permission for operational reporting reliance.

## Outstanding risks and ownership

Migration blockers: legacy schema/history/data/dependency reconciliation; approved
non-login owner/ownership transition and actual reader grants; backup restoration
and migration rehearsal; explicit existing-database execution approval.
Live-path blockers: source permission/completeness/transport tests and the explicit
publication boundary. P3-01 blocks JSON-object response acceptance.

Parallel remediation: OPS-001 evaluation expiry **26 December 2026**; SEC-001 DB
credential remains in ignored IDE/generated wrapper JVM arguments (no value copied
here, rotation/protected mechanism still needed); SEC-002 observed non-TLS preflight
connection; malformed Maven settings and 4.13 packaging-framework drift; KNOWLEDGE-001
shared/local coverage discrepancy. Exact-package startup reduces the compatibility
uncertainty but does not resolve toolchain configuration. Source retention, abandoned
runs, source drift and production authentication remain open before scheduling/shared
operational reliance. Finance financial interpretation stays Finance-owned.
