# TechnologyOne Finance Sync — Mule 4 / PostgreSQL

**Release:** Phase 2 technical foundation (26 November 2026), offline validated. The Phase 1 application
is operational on Mule Enterprise 4.12.4 with Java 17. Operator-supplied checks
confirm HTTP 200 / UP / database REACHABLE at `/internal/health`, successful
session-test behaviour with and without temporary authentication, and 9,681 jobs
plus 180 classifications in PostgreSQL `finance_reporting` on CHASM:5433.
These observations were not repeated during baseline acceptance.

See [DEVELOPMENT-STATE.md](DEVELOPMENT-STATE.md) for validation results, evidence
revisions, operational risks and the accepted Phase 2 plan. Ledger extraction and immutable paired publication are implemented but disabled
by default. Revised V002 is tested only in disposable PostgreSQL; it remains
unapplied to the existing Finance database. The replacement
evaluation licence expires **26 December 2026**.

## What this first increment implements

- Manual loopback trigger for JBCLASS code sync and job master sync.
- Read-only T1 source adapter (`t1-post-json`) with **compact DataWeave JSON**,
  60-second timeout, per-request browser session cookie (development only), and bounded technical retries.
- `ListSelectionCodeV2` active/inactive pagination and idempotent database staging.
- `ListGlAccounts` active/inactive pagination to discover **job candidates**.
- `ReadGlAccount` compact 50-item POSTs and **iterative** reduction to smaller
  batches (50 → 25 → 12/13 → ... → 1) on parse/data errors.
- PostgreSQL staging, run/attempt audit, count/completeness gates, SQL
  upsert functions, and finance Power BI views. A broken source run cannot
  publish incomplete curated data.
- Disabled manual ledger-pair extraction, run-keyed account/balance staging,
  manifest validation and immutable paired actual/amended-budget snapshots (V002).
- Phase 2 reporting views, controlled ingestion functions and synthetic database
  tests. No commitments ingestion or scheduled execution is implemented.

## Source details

The three Phase 1 endpoints, response fields, source confidence, account mask
and earlier test results are in `docs/source_contract.md`. That document records
the original scaffold provenance. The accepted knowledge-driven assessment and
its exact evidence revisions are recorded in [DEVELOPMENT-STATE.md](DEVELOPMENT-STATE.md).
Phase 2 source choices remain subject to targeted financial verification;
metadata and OpenAPI availability do not establish live permissions or completeness.

For the Windows 11 local demonstration, follow `docs/local_postgres_setup.md`
(PostgreSQL 18.6 and two separate login roles).

## 1. Database provisioning

For a new environment, use an approved PostgreSQL database/account. A DBA may
apply V001 after review; the existing local database is already operational.
Do not rerun provisioning against it as an acceptance check.

```bash
psql -X -v ON_ERROR_STOP=1 -h YOUR_PG_HOST -U YOUR_DBA_USER -d YOUR_DB \
  -f db/migrations/V001__finance_foundation.sql
```

**Do not apply V002 to the existing Finance database without separate execution
authorisation.** The revision is implemented and disposable-cluster tested. Follow
[the proposed migration and live-test procedure](docs/phase2-migration-and-live-tests.md).

Run `db/grants_example.sql` **only after** creating the separately managed
roles `t1_mule_writer` and `finance_powerbi_reader`. Do not run DB migrations
from Mule on startup. Migrations should be tracked in your team's release
process (Flyway/Liquibase is a future improvement).

## 2. Import into Anypoint Studio

Use **File → Import → Maven → Existing Maven Projects** and select the
unzipped root directory. Target Mule runtime 4.12 / Java 17 (adjust versions
in `pom.xml` and `mule-artifact.json` as required by your provisioned runtime).
The local project selects Mule 4.12.4; Java 17 and Maven 3.9.9 are available.
Verify connectors and classloader on any new deployment target. Local packaging
and offline test results are recorded in DEVELOPMENT-STATE.md.

Maven dependencies: HTTP Connector 1.12.0, DB Connector 1.16.6,
PostgreSQL JDBC 42.7.14, Mule Maven plugin 4.10.3. These are version-pinned
for reproducibility but can be aligned with your platform's approved BOM.

## 3. Runtime properties (never commit secrets)

`config.yaml` reads the following externally supplied properties:

| Property | Meaning |
|---|---|
| `T1_HOST` | Hostname **only**, e.g. `t1.example.internal` (no protocol/path) |
| `T1_BASE_PATH` | CiAnywhere prefix before `/Api/T1/WS/v1/...`, typically `/T1Prod/CiAnywhere/Web/T1PROD` |
| `x-t1-session` request header | Temporary TechnologyOne Cookie header for an authorised manual sync request; never store or log it |
| `PG_HOST`, `PG_PORT`, `PG_DATABASE`, `PG_WRITER_USERNAME`, `PG_WRITER_PASSWORD` | PostgreSQL writer connection |

Tracked `.vscode/launch.json` uses `${config:mule.runtime.defaultArguments}` and
contains no credential literals. Current ignored `.vscode/settings.json` supplies
local runtime arguments, including a literal database password. This preserves
the working development configuration but leaves process-argument and diagnostic
exposure risk. Do not commit or share that file; an approved protected secret
mechanism remains outstanding.

Configured in `config.yaml`: `sync.jobBatchSize=50`,
`sync.pageSize=100`, `sync.maxPages=300`,
`sync.maxRetries=2`, `sync.retryDelayMs=2500`,
`t1.timeoutMs=60000`. Set higher batch sizes **only** after live measurement.

For authorised **local development only**, the manual synchronisation endpoints accept the caller's
short-lived TechnologyOne browser session in `x-t1-session`. Pass the exact
`Cookie` header value from an active session. Keep it out of Git, saved Postman
collections, shell history, logs, and the database. The endpoint binds to
`127.0.0.1`; do not expose it or schedule unattended runs using a personal cookie.
A missing session returns HTTP 400 without starting a sync run; an expired or
unauthorised session (401/403) fails the run without publication.

For production, provision an approved non-personal authentication method (for example,
OAuth 2.0 if supported by the required TechnologyOne APIs), secure the credentials
through an approved secrets facility, and require verified TLS for PostgreSQL.
The development database currently has no PostgreSQL TLS configuration and is
not approved by this project for transmitting sensitive financial data.

## 4. Run the first integration test

On the host running Mule, after schema install, successful database connection,
and approved source authentication:

```powershell
Invoke-RestMethod -Method Get -Uri 'http://127.0.0.1:8081/internal/health'
# In Postman, POST to /internal/sync/classifications with x-t1-session containing
# the Cookie header from your authenticated TechnologyOne browser session.
# After verifying classification sync, POST to /internal/sync/jobs likewise.
# Do not paste the cookie into commands, scripts, chat, or saved collections.
```

An HTTP response includes `runId`, `status`, `domain` and published count, or
an error category. This is a long-running **synchronous** admin trigger for
initial testing; schedule/background trigger and run-status REST endpoints
should be added after validating source performance and authentication.

The admin listener binds to `127.0.0.1` intentionally. Do not change it to
`0.0.0.0` in production without proper internal routing, access enforcement,
rate limiting and API Manager/security controls. Likewise, CloudHub 2.0
private-space deployment needs verified routing to the on-prem TechnologyOne
instance and PostgreSQL host.

## 5. SQL checks and next steps

```sql
SELECT count(*) FROM finance.classification
 WHERE selection_type='JBCLASS' AND status='A'; -- expected 177 as at 2026-10-29

SELECT job_number, job_description, classification_code, classification_description
FROM finance.v_job WHERE job_number='10747'; -- DRPAC Mural, C016

SELECT * FROM finance.v_job_quality WHERE classification_quality <> 'OK';

SELECT run_id, domain, status, records_published, error_code
FROM ops.sync_run ORDER BY started_at DESC LIMIT 20;
```

1. Verify `JBCLASS` complete, including inactive codes.
2. Validate the **full job-master candidate catalogue**, including jobs with
   no ledger accounts; `ListGlAccounts` full-catalogue completeness is still
   unproven. Do not mark missing jobs inactive on absence.
3. Test client errors (WEBSVC0020), bad records and rollback/partial staging
   with a development/mock source (see `docs/acceptance_tests.md`).
4. Confirm PostgreSQL role permissions, TLS, alerting and operational
   monitoring. Adjust `ops.sync_policy` floors to the reconciled baseline.
5. Review the implemented Phase 2 foundation in DEVELOPMENT-STATE.md. Existing-DB
   migration, deployment/live testing and scheduling have not been executed.
   Financial interpretation/UAT is tracked separately in
   [Finance acceptance requirements](docs/finance-acceptance-requirements.md).

## Failure policy

- HTTP 400 and invalid source records are split into smaller job batches. A
  bad singleton aborts the run. HTTP 401/403, 429 and exhausted 5xx retries
  abort without splitting; there is no silent omission.
- Sync runs are `RUNNING`, `SUCCEEDED`, `FAILED`, or `PARTIAL` (if staging
  exists); only `SUCCEEDED` executes publication.
- Each source page, successful job batch and split decision has an audit row.
  Transport retries inside `until-successful` are logged by the Mule runtime
  but are not yet separate database audit rows.
- Historical per-run staging is retained. Define a retention/archiving policy
  with Governance before production volumes are enabled.

## Contents

`src/main/mule` — source adapter and job/classification flows.
`src/main/resources/dw` — isolated DataWeave mappings.
`db/migrations` — curated, staging, audit and future ledger schema.
`docs` — source contract, architecture and test protocol.
`tests` — offline structural and fixture tests (not MUnit integration tests).

## Phase 2 offline verification

```powershell
$env:FINANCE_OFFLINE_PG_BIN = 'C:\Program Files\PostgreSQL\18\bin'
python -B -m unittest discover -s tests -v
mvn clean package
```

The database suite creates and removes a new temporary loopback-only PostgreSQL
cluster. It never selects an existing database and uses only synthetic fixtures.
Without the binary-directory setting, database tests explicitly skip. Latest
results: 25 tests passed (16 actual PostgreSQL tests, 8 Phase 1 regressions and
1 disabled-trigger structural check); Maven BUILD SUCCESS. Packaging does not
establish exact 4.12.4 deployment or live T1 compatibility.

`POST /internal/sync/ledgers` is manual, loopback-only and disabled through
`ledger.enabled=false`. No migrations run automatically. Source balances and signs
are preserved; a missing financial-year label stays NULL. Do not enable the endpoint
until the separately authorised migration and controlled test procedure is complete.
