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

## Future tables (V002; not populated in this release)

* `finance.ledger_account`: ledger + internal account number, with chart/job/
  natural/function to keep detail-grain intact.
* `finance.ledger_period_balance`: ledger + account + FY + period sequence;
  `cumulative_balance` is cumulative, NOT to be summed over months.
* `finance.commitment_snapshot`: temporal snapshots of outstanding amounts.

FY26/27 source ledgers include `27JLACT`, `27JLBUDA`, and `27JLBUD`; future
load design must cover both active/inactive ledger accounts, budget/actual
separately, and distinguish funding-transfer naturals from expenditure.
