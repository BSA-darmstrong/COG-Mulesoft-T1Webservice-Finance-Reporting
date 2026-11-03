# Acceptance test protocol

Prerequisites: PostgreSQL migrations applied, controlled test service account
confirmed, private network path to TechnologyOne established. Do not use POC
browser session cookies in this integration.

1. Import project into Studio; resolve connector artifacts; validate Mule XML
   and DataWeave. Ensure secrets are runtime-only. Use `Test Connection` for
   PostgreSQL and a non-mutating TechnologyOne API call.
2. POST `/internal/sync/classifications` on loopback. Expect `SUCCEEDED`;
   `SELECT count(*) FROM finance.classification WHERE status='A' AND
   selection_type='JBCLASS'` is expected to be 177 as at 29 Oct 2026.
   Compare specific `C016`, `C017`, `C019`, `C099` descriptions.
3. POST `/internal/sync/jobs`. Expect `SUCCEEDED`; check `10747` description
   `DRPAC Mural` and `C016`. Compare *all* candidate job IDs to a trusted
   TechnologyOne job catalogue / financial report and inspect discrepancies.
4. Rerun both syncs; row counts stable and no duplicate natural keys. Confirm
   `last_seen_at` and the run IDs advance, and history remains in staging.
5. Fault injection with an isolated mock service: return 400 / WEBSVC0020 for
   any request with >25 Items. Initial 50 must split to 25+25. A failure
   for >1 Items must keep halving until a singleton is isolated. A failed
   singleton must fail the entire run and publish zero changes.
6. Return 401 or 403: job sync fails without splitting. Return 429: abort
   without amplifying request volume. Return 500: bounded technical retries,
   then fail without publishing.
7. Force page 2 to fail or report more pages than maxPages. Confirm status FAILED,
   prior curated rows untouched, partial staging available for diagnosis.
8. Validate finance read-only role: access to finance.v_job is allowed; write
   access to stage and ops is denied.
9. Confirm financial classifications without mapping show up in
   finance.v_job_quality, rather than being silently grouped into "Other".

Monitoring queries:

```sql
SELECT run_id, domain, status, started_at, finished_at, records_published,
       error_code FROM ops.sync_run ORDER BY started_at DESC LIMIT 20;
SELECT endpoint, scope, requested_size, received_size, outcome
FROM ops.sync_attempt WHERE run_id = '<run UUID>' ORDER BY attempt_id;
SELECT classification_quality, count(*)
FROM finance.v_job_quality GROUP BY 1 ORDER BY 1;
SELECT job_number, job_description, classification_code, classification_description
FROM finance.v_job WHERE job_number='10747';
```

Not yet tested here: live Mule app deploy, real PostgreSQL execution, the 192
OpenAPI contract JSON compile, production unattended authentication, full
master discovery, or Power BI gateway networking.
