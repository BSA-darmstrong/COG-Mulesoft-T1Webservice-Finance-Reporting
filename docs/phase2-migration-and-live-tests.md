# Phase 2 migration and controlled live testing

Status: proposed operator procedure, not executed against the existing Finance DB.
Only disposable local PostgreSQL tests have applied V001/V002 during development.
No TechnologyOne requests, existing sync triggers or scheduled execution occurred.

**Phase 3 update, 26 November 2026:** exact package deployed on 4.12.4; safe HTTP
statuses verified, encoded-string response defect remains open. Existing database
preflight found legacy ledger/commitment tables matching the original design-only
V002 shape. **Stop this first-application procedure** until DBA-approved legacy
transition/coexistence, ownership and restore rehearsal are complete. The endpoint
automatically publishes; extraction approval alone cannot authorise its execution.
Use [the current gated procedure and evidence](phase3-controlled-acceptance.md)
for exact target findings, grants, backup, rollback and source-verification sequence.

## Implemented contract

Manual `POST /internal/sync/ledgers` uses the existing loopback listener and
request-scoped `x-t1-session`. It returns 503 while disabled and 400 for a missing
session when enabled, before database/T1 activity. There is no Scheduler.

One run enumerates A and I for each of 27JLACT/27JLBUDA using
`ListAccountsByLedgerName`, `Search=""`, `AccountsWithABalance=false`. There are no
invented pagination arguments. Both enumerations seal each ledger's expected
account manifest. `PeriodBalancesByLedgerName` requests use those internal account
identities, in compact bounded batches. No source values are inferred as zero.

Account source JSON retains all documented scalar account fields, including
returned CommitmentTotal/TotalBalance as opaque source values. No commitments
model, retrieval, calculation or separate commitment snapshot is introduced.

SQL rejects duplicate/conflicting identities, mismatched requested/returned sets,
period identities, duplicate periods/sequences, missing numeric values and source
messages. Reordered account responses are correlated by ledger/internal identity.
Staging and audit are run-keyed. Each staging call commits independently; a failed
batch rolls back that batch and the run cannot publish until complete.

`finance.ledger_publish(uuid)` publishes both ledgers in one transaction. It checks
sealed manifests, account floors/decrease policy and a response receipt for every
expected account. It copies raw values and optional existing job/classification
context, creates an immutable generation and advances the environment's pointer.
Publication locks and database-issued generation ordering reject runs older than
the current published run. Exact successful replay returns its original generation
without moving a newer pointer backwards. Changed in-run replays are rejected.

`finance.v_ledger_current` and `finance.v_ledger_history` expose source balances,
period/sequence, both amount sets, units, source environment, optional configured
year label, raw components, and frozen job context. Unknown job mapping remains null;
there is no inner-join exclusion, period summation, sign reversal or inferred year.
`job_number_candidate` only uses the previously observed JOBCHRT2 component-2
mapping for a matching full account shape. No natural/function meanings are assigned.
Job context is copied at publication, not asserted to be ledger-specific classification.
`extraction_started_at`/`published_at` bound an extraction window, not a transactional
source cutoff. Filter every report/query to the intended environment and generation. Account
current totals repeat across period rows as source JSON; do not sum them across those rows.

## Offline reproduction

Requires Python and locally installed PostgreSQL binaries; no running DB required.
The suite creates its own temporary cluster, NOLOGIN roles, random loopback port,
and database. It strips ambient PG connection variables, explicitly selects that
new cluster for every call, and stops/removes it on completion. No existing database
or business-system credentials are used. Temporary loopback trust authentication is
only for the disposable synthetic cluster. No production data is loaded.

```powershell
$env:FINANCE_OFFLINE_PG_BIN = 'C:\Program Files\PostgreSQL\18\bin'
python -B -m unittest discover -s tests -v
mvn clean package
```

Without FINANCE_OFFLINE_PG_BIN, database tests explicitly SKIP; structural tests
still run. Do not describe a skipped run as database validation. Tests execute
V001, revised V002 and the example grants under a dedicated non-login owner.
Synthetic fixtures include signed, high-precision decimals, leading-zero account
IDs, and source periods 0 and 13 with sequences 100 and 113.

## Proposed migration (requires separate execution authorisation)

1. Review the local commits and migrations, back up the approved target and record
   its identity, owners/roles, V001 installation and migration history. Confirm V002
   has never been applied: this is a first-application migration, not an upgrade of
   an older V002 schema. If old ledger objects exist, stop that migration and design
   an explicit reviewed transition; never drop existing data automatically.
2. Use the dedicated migration owner with the required V001 privileges, ideally the
   same non-login owner as V001. The Mule writer must not own schemas/functions.
   Review SECURITY DEFINER functions (fixed pg_catalog/pg_temp search path, fully
   qualified objects, PUBLIC execution revoked). Verify schema CREATE is not granted
   to application/reporting roles and check inherited/default privileges.
3. With explicit operator-supplied connection selection and approved secret handling,
   apply only `db/migrations/V002__future_ledger_grain.sql`, using psql `-X` and
   `-v ON_ERROR_STOP=1`. V002 includes BEGIN/COMMIT. Do not rerun V001 on the existing
   database, execute from Mule startup, or treat `CREATE IF NOT EXISTS` as migration
   history. Record the reviewed migration hash and completion outcome.
4. Adapt `db/grants_example.sql` to actual provisioned roles and apply the reviewed
   Phase 2 grants. Ledger writer gets execution of begin/manifest/stage/fail/publish
   functions, without direct DML/sequence rights on new ledger tables. Reporting
   reader gets only the two reporting views. Keep existing Phase 1 permissions.
5. Verify the writer cannot read/mutate snapshot tables or current pointers directly;
   reader cannot access staging, run internals or ingestion functions. Test immutability
   and concurrent publication in an isolated target before shared operation.
6. Deploy the reviewed JAR with `ledger.enabled=false`. Verify exact 4.12.4 startup,
   logging and existing Phase 1 operation. The package build currently uses a 4.13.0
   packaging framework; packaging alone is not exact-runtime deployment evidence.

## Configuration before a separately authorised live test

| Property | Development default / interpretation |
| --- | --- |
| `ledger.enabled` | `false`; explicit enablement required after migration/testing approval. |
| `ledger.sourceEnvironment` | `UNCONFIGURED`; set TEST or PROD to match the actual T1 target. Environment evidence cannot be inferred from UUIDs. Prefer separate DBs/configuration per environment. |
| `ledger.financialYear` | Empty: stored as NULL, never inferred from ledger prefix. An explicit label may be supplied without claiming Finance verification. |
| `ledger.actualLedger`, `ledger.budgetLedger` | Exactly 27JLACT / 27JLBUDA; DB limits this increment to that pair. |
| `ledger.batchSize` | 10, locally bounded 1..100. This is a safety configuration, not a vendor limit or measured performance claim. |
| `ledger.minAccounts`, `ledger.maxAccounts` | 1 / 50000 per ledger; review against technical source inventory. |
| `ledger.minPreviousRatio` | 0.80 relative to previous generation in the same environment/year-label scope; a guard, not completeness proof. |
| `ledger.allowEmptyPeriods` | false. If controlled source evidence establishes legitimate empty collections, enable explicitly; retain an empty receipt/null reporting balance, never manufacture zero. |

Use protected runtime configuration. Do not save browser cookies in source, scripts,
logs or saved request collections. Existing personal-session authentication remains
supervised development only. FINANCE_OFFLINE_PG_BIN is a test runner setting, not
application connection configuration.

## Targeted subsequent tests, not development blockers

1. On an approved TEST target, confirm internal-account request round trips and
   case/leading-zero preservation. Verify API envelopes/messages, all numeric fields,
   returned period uniqueness and empty-account behaviour against one known account.
2. Confirm the account listing really returns the complete A/I population without
   truncation, security filtering or undocumented caps; include accounts with zero
   current balance but earlier activity. No response total or pagination is documented.
   The manifest proves coverage of returned accounts, not unseen source omissions.
3. Measure 1, 10 and larger safe balance batches, including reordered/missing items,
   exact decimal transport through the deployed DataWeave/JDBC path, memory use and
   HTTP failures. SQL fixtures do not prove live Mule transport precision or permissions.
4. Only after authorised full-pair extraction, compare source-to-target identities,
   period counts and all numeric values at a matched extraction window. Fail either
   ledger and verify current generation unchanged. Test restart/abandoned RUNNING
   runs and retain their staging for investigation. No automatic schedule is enabled.
5. Use mock/failure-injection tests for throttling/auth/DB failures. An unavailable
   audit DB cannot record failure; the endpoint reports auditRecorded=false. Transport
   retries remain bounded in the existing adapter but are not separately DB-audited.
6. Record technical outcomes separately from the Finance UAT register. Finance sign-off
   gates business acceptance/operational reliance, not authorised technical testing.

## Recovery and limitations

Failed or partial runs retain staging and do not change the current pointer. Retry
with a new run; exact function-level replay of staged items is also safe. A client
retry of the manual HTTP endpoint starts a new run; no HTTP idempotency-key contract
is claimed. If success acknowledgement is lost, inspect run/generation audit before
retrying. Do not re-point to an older snapshot by calling publish on an old run.

Disable the endpoint to stop further extraction. Transactional migration failures
roll back V002; successful migrations require a reviewed restore/forward-fix plan.
Do not delete or modify successful snapshots as a rollback shortcut. No retention
purge or abandoned-run watchdog is implemented. Staging/run growth and source-drift
reconciliation require operational ownership before scheduling/production use.

> **Phase 3 remediation:** apply `V003__ledger_stage_validate_and_controlled_publish.sql` after V002, then `db/grants_ledger.sql`. On a database that already holds the legacy design-only ledger tables follow [legacy-ledger-reconciliation.md](legacy-ledger-reconciliation.md) (P000, P001) instead of running V002 directly.
