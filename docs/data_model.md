# Logical model (Phase 1)

```
TechnologyOne documented read-only APIs
    ListSelectionCodeV2 (JBCLASS A/I)
       |    ListGlAccounts (JOBCHRT2 A/I, paged)
       |                  |
       |           job_candidate (unique chart, job)
       |                  |
       |         ReadGlAccount (compact 50; split 25/12/.../1)
       v                  v
stage.classification   stage.job_master       <-- keyed by run_id
       |                  |
    publish_*()      publish_*()              <-- atomic PostgreSQL SQL functions
       v                  v
finance.classification finance.job_master
       |                  |
       +------ finance.v_job ---------------> Power BI (read-only)
                       |
              finance.v_job_quality

ops.sync_run  1 --- * ops.sync_attempt  (success, split, page metadata)
```

Raw complete HTTP responses are not stored (some T1 source objects include
unneeded fields). Staging retains normalized data for every attempted run so
operator investigation and before/after comparisons are possible. Source
`Key` fields are deliberately excluded because they are not business keys.

`finance.job_master` grain = `(chart_name, job_number)`.
`finance.classification` grain = `(selection_type, selection_code)`.

No automatic deletion or deactivation on absence. Only an explicitly returned
status change (A or I) changes the curated status; the extraction may omit
inactive or zero-activity jobs. `last_seen_at` is available for freshness
monitoring.

`ops.sync_policy` provides conservative first-pass floors and protects against
large decreases relative to the last successful extract. Set thresholds after
reconciling the actual population. `publish_*` functions perform the entire
upsert inside one database transaction; a failed or partial Mule run cannot
publish a subset.

## Phase 2 (revised V002; not applied to the existing Finance DB)

`ops.ledger_run` records a database-issued generation order, source environment,
explicit optional year label and per-run technical policy. Each ledger requires A/I
`stage.ledger_enumeration` receipts, which seal its `stage.ledger_account` manifest.
`stage.ledger_balance_receipt` tracks every expected account, including explicitly
allowed empty responses. `stage.ledger_period_balance` retains source period,
sequence, all six amounts and both units as exact unrestricted PostgreSQL numeric.

`finance.ledger_publish(uuid)` validates both 27JLACT and 27JLBUDA, rejects stale or
incomplete runs and atomically inserts `finance.ledger_generation`,
`finance.ledger_snapshot_account` and `finance.ledger_snapshot_balance`, then moves
`finance.ledger_current` for that source environment. Snapshot updates/deletes/
truncation are prohibited; writer ingestion uses restricted functions, not direct
snapshot DML. Job/classification context is copied into each generation.

Views `finance.v_ledger_current` / `finance.v_ledger_history` retain ledger role,
source identities, raw components, periods, signed values, optional year label and
frozen candidate job context. They do not sum periods, infer financial years,
exclude account categories or reverse signs. No commitment objects are created.
See [the implemented contract and proposed procedure](phase2-migration-and-live-tests.md).
