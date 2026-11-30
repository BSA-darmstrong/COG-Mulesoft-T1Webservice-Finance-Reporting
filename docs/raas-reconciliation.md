# RaaS vs PostgreSQL snapshot reconciliation

Status (30 Nov 2026): **utility built and offline-tested; the live reconciliation has NOT been run.** This session had no TEST session
cookie and no database login, so no live figures appear here. Run the command below and paste the generated report into this file.

## Candidate under test

Custom RaaS web service `COGFinanceLedgerExtractionTest` (TEST; Online Data Model derived from GL Period Balances Analyser; chart JOBCHRT2;
ledgers 27JLACT and 27JLBUDA; commitments off). Operator-observed in Postman: 206,639 records, TotalRecordCount 206,639, 3,127 ms.
Fields: LEDGERNAME, INTERNALACCOUNT, ACCOUNTSHORTDESCRIPTION, PERIOD, AMOUNT, UNITS. The snapshot to compare is published generation 3
(206,639 rows). Candidate only: not an approved replacement for the preserved ListAccountsByLedgerName + PeriodBalancesByLedgerName baseline.

## Run it

```powershell
$env:T1_SESSION_COOKIE = '<TEST session cookie value>'     # never a CLI argument; never written to the report
$env:PGHOST='chasm'; $env:PGPORT='5433'; $env:PGDATABASE='finance_reporting'
$env:PGUSER='powerbi_finance'; $env:PGPASSWORD='<reader password>'   # reader login only; the tool needs SELECT on finance.v_ledger_current
python tools/raas_reconcile.py --env TEST --out tmp/recon `
  --raas-url "https://<T1 host>/Api/RaaS/v1/COGFinanceLedgerExtractionTest?pageSize=250000&page=1"
```

Offline alternatives: `--raas-file saved.json` (Postman "Save response") and `--snapshot-csv`. Exit 0 = exact; 1 = differences; 2 = could not run.
Outputs `recon-<timestamp>.md/.json` under `--out` (`tmp/` is git-ignored).

## What it does

- **Read-only.** Postgres is read through `psql` inside `BEGIN READ ONLY` with `default_transaction_read_only=on`; one SELECT on
  `finance.v_ledger_current` (published snapshot only). RaaS is a single GET. Python standard library only; no new dependencies.
- **Decimal-safe.** JSON parsed with `parse_float=Decimal`, CSV values via `Decimal(str)`; all arithmetic is Decimal.
- **Identity** is (ledger, internal account, period). The snapshot column PERIOD corresponds to (`source_period` or `period_sequence_number`)
  is *measured by key overlap*, not assumed. Ledger names are matched exactly (case-insensitive); unmapped names are reported, never guessed.
- **Counts by ledger; duplicate, missing and unexpected keys** (samples listed); whole accounts present on one side only are counted separately.
- **AMOUNT semantics** is tested, not asserted. Exact-equality scores for: AMOUNT = `balance`; = `balance2`; = `debit - credit`;
  AMOUNT = balance minus previous period balance (movement); running sum of AMOUNT = `balance` (cumulative). Highest exact ratio wins.
  The DEVELOPMENT-STATE lesson says snapshot `balance` rows are cumulative; this check settles whether RaaS AMOUNT is the same quantity.
- **Equivalence:** direct AMOUNT vs `balance` mismatches, exact net difference, sign-inversion/zero patterns, UNITS vs `units1`/`units2`.
- **Timing:** RaaS extraction (live only), parse, snapshot read, reconciliation. Synthetic 196k-row run: parse about 1.1 s, reconcile about 5 s.

## Source drift vs interface difference

The classification is a heuristic and is labelled so in the report:

| Evidence | Reading |
| --- | --- |
| Duplicate keys, unmapped ledgers, AMOUNT fits another quantity better, over 50% of rows differ, mostly sign flips | `INTERFACE_DIFFERENCE_SUSPECTED` |
| Few isolated amount differences, no pattern; whole accounts appearing or disappearing | `SOURCE_DRIFT_CANDIDATE` (new/closed accounts, late postings) |
| Nothing differs | `NO_DIFFERENCE` |

The snapshot was extracted on 27 Nov over about 59 minutes; RaaS is a single point-in-time call, so some drift is plausible, particularly in
the current period. A definitive split needs the RaaS call and a fresh pipeline snapshot close together, which is a separate, operator-approved
run. Differences in prior closed periods are more likely interface than drift.

## Limits

- Envelope shape of the RaaS JSON was not available; the parser takes the first list of objects and the `TotalRecordCount` key. If the live
  response differs, `parse_raas` reports the envelope keys.
- RaaS and snapshot each cover 206,639 rows by count only until the tool runs; matching counts do not prove matching identities or amounts.
- Single page (`pageSize=250000`); if the service ever returns more than that, the utility does not paginate, and the declared-total check will flag it.
- Passing this reconciliation shows technical equivalence only. Finance reconciliation, sign conventions and acceptance remain open
  (FIN items); this does not approve RaaS as a replacement.
