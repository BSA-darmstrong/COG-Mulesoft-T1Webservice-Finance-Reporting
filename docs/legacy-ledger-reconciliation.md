# Legacy ledger reconciliation and proposed non-destructive transition

26 November 2026. Status: **proposal, rehearsed on a disposable database only.** The real
database is unchanged. Migration remains NO-GO until the operator actions below are done and
explicitly approved. Findings are candidate/observed evidence, not approval.

> **Update 26 Nov 2026:** the DBA inspection confirmed the three legacy tables are empty with no write activity (details and the executable procedure: [database-transition-runbook.md](database-transition-runbook.md)). The "Not known" paragraph below is the earlier state.

## What is known (read-only evidence, Phase 3) and what is not

Known: `finance.ledger_account`, `finance.ledger_period_balance` and `finance.commitment_snapshot`
exist on CHASM:5433 `finance_reporting` (PostgreSQL 17.12), owned by `postgres`, with a column and
constraint shape matching the design-only V002 at `b61f0de`. `finance_writer` has no SELECT/INSERT
on them. The V001 `sync_run_domain_check` still allows only CLASSIFICATION/JOB. No revised Phase 2
objects exist.

**Not known** (writer cannot read them): row counts, who or what wrote them, installation history,
views/functions/consumers depending on them, grants beyond the writer's, default privileges.
Do not assume the original V002 was never applied, and do not assume the tables are empty.

## Comparison with revised V002 + V003

| Aspect | Legacy (b61f0de) | Revised V002/V003 | Consequence |
| --- | --- | --- | --- |
| Names | `finance.ledger_account`, `finance.ledger_period_balance`, `finance.commitment_snapshot` | `ops.ledger_run/event`, `stage.ledger_*`, `finance.ledger_generation`, `finance.ledger_snapshot_*`, `finance.ledger_current`, `finance.v_ledger_*`, `ledger_*` functions | No name collision. Note `stage.ledger_account` and `finance.ledger_account` are different relations. |
| Amounts | `numeric(20,4)`, `financial_year smallint NOT NULL` | unconstrained `numeric`, optional year label, immutable snapshots | Legacy tables cannot hold source precision; not reused or migrated. |
| Writes | none by this pipeline | only through SECURITY DEFINER functions | Legacy tables stay untouched. |
| Shared object | FK `last_run_id -> ops.sync_run(run_id)` | V002 alters only the `sync_run_domain_check` CHECK | FKs unaffected; V002 needs `sync_run` ownership. |

## Proposed transition: coexist, preserve, never edit legacy

1. Operator runs the read-only inspection (below). A DBA decides what the legacy tables are.
2. If the legacy tables are empty/unused: leave them in place; a later, separately approved change may
   retire them. If they hold data: keep them; this pipeline neither reads nor migrates them.
3. DBA preparation `db/transition/P000_dba_prepare_migration_owner.sql` (creates non-login
   `finance_migration_owner`, a login that can `SET ROLE` to it, schema grants, and moves ownership of
   `ops.sync_run` only).
4. Backup, restore test, then in one session as the owner: `P001_preflight_assertions.sql`,
   `V002`, `V003`, `db/grants_ledger.sql` (roles substituted). Never re-run the old V002.
5. Ledger endpoints stay disabled.

Rehearsal evidence (`tests/test_legacy_transition.py`, PostgreSQL 18.6, synthetic data): legacy
rows/definitions/owners/ACLs identical after P000 and after V002+V003 and after a published synthetic
run; writer privileges on `sync_run` unchanged; new objects owned by the owner role; writer cannot read
new or legacy tables; preflight refuses a superuser, an unprepared owner, and an already migrated
database; a deliberately conflicting object makes V002 roll back completely; the pre-migration
`pg_dump -Fc` restores to the identical baseline in an isolated database.

Rollback: before V002 commits, nothing to undo (ownership move reversible per P000 footer). After V002
commits there is no down migration: restore the backup to an isolated database, verify, and obtain approval
for cutover; account for Phase 1 writes since the backup. Never drop legacy tables or immutable snapshots.

## Remaining prerequisites (operator/DBA)

DBA review of the inspection result and transition decision; approved owner and actual role names;
backup of the real database and an isolated restore on a client compatible with 17.12; maintenance
window and explicit approval naming target, scripts and hashes. TLS (SEC-002) and credential handling
(SEC-001) stay separate risks.

## Operator action: consolidated read-only inspection in pgAdmin

1. In pgAdmin connect as the DBA (today `postgres`) to server CHASM:5433, database `finance_reporting`.
2. Right-click the database, **Query Tool**.
3. Open `db/inspection/legacy-ledger-readonly-inspection.sql` (File > Open) or paste it. Run all (F5).
   It sets the session read-only, executes one SELECT and returns **one** grid.
4. Use **Download as CSV** and save it somewhere protected. It contains table/role names, counts,
   ledger names, year numbers and timestamps; **no balances, account numbers or commitment values**.
5. Return the CSV. Do not run anything else against the database.
