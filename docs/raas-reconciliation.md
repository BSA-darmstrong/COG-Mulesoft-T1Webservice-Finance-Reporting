# RaaS vs PostgreSQL snapshot reconciliation

Status (30 Nov 2026): **live TEST reconciliation completed** (operator-run, one run, existing session cookie). Technical reconciliation against the
published generation 3 snapshot only: not Finance sign-off, not production approval, and RaaS is a candidate source, not a replacement.

Live results: 206,639 records both sides; all identities matched, zero duplicate/missing/unexpected; PERIOD = source_period; AMOUNT = debit minus
credit on all rows; running sum of AMOUNT reproduces balance on all rows; UNITS = units1 on all rows; six commitment categories consistent across
periods for all 32,714 accounts; their sum equals CommitmentTotal for 32,688 accounts (**26 exceptions, not yet investigated**); extraction 5,772 ms;
gzip 1,513,877 bytes, decoded 73,949,777 bytes; no response contract issues. Follow-ups: [ingestion design and gap analysis](raas-ingestion-design.md),
commitment exceptions via `-InvestigateCommitments -SaveRaas`, sanitised lessons in KC-24..KC-29.
cookie and no database login, so no live figures appear here. Run the command below and paste the generated report into this file.

## Candidate under test

Custom RaaS web service `COGFinanceLedgerExtractionTest` (TEST; Online Data Model derived from GL Period Balances Analyser; chart JOBCHRT2;
ledgers 27JLACT and 27JLBUDA; commitments off). Operator-observed in Postman: 206,639 records, TotalRecordCount 206,639, 3,127 ms.
Fields: LEDGERNAME, INTERNALACCOUNT, ACCOUNTSHORTDESCRIPTION, PERIOD, AMOUNT, UNITS. The snapshot to compare is published generation 3
(206,639 rows). Candidate only: not an approved replacement for the preserved ListAccountsByLedgerName + PeriodBalancesByLedgerName baseline.

## Run it (operator)

From the repository root in PowerShell. The script runs the offline tests first, prompts for the TEST session cookie and the existing reader
password as masked input, keeps them in process-scoped environment variables only, and removes them afterwards. Do not paste credentials into
chat, files or Git.

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\Run-RaasReconciliation.ps1
# prompts: RaaS URL, TEST session cookie, PostgreSQL password for powerbi_finance (defaults: chasm:5433 finance_reporting)
```

Parameters: -RaasUrl, -PgHost, -PgPort, -PgDatabase, -PgUser, -Environment (TEST), -OutDir (default tmp/raas-reconciliation), -CommitmentMap (JSON file
{"RAAS_FIELD": "SnapshotKey"} for explicit commitment mappings). Reports (recon-<timestamp>.md/.json) contain financial samples; the tool refuses an
output folder inside a git work tree unless git ignores it. Result 0 = exact, 1 = differences, 2 = could not run (incl. RaaS error envelopes).

**Authentication is temporary and isolated.** Only SessionCookieAuth in the tool knows about the cookie; fetch_raas accepts any object with
headers(). When a dedicated TEST integration identity exists, replace that one class. No other authentication is implemented.

## Final expanded-contract run (31 fields)

Ready to run; **not yet run**. Same command as above; the endpoint URL is unchanged because the extra fields come from the Default Display
columns. Recommended switches: `-SaveRaas` (gzip copy of the response in the ignored output folder, so analysis can be repeated offline) and
`-InvestigateCommitments` (aggregates plus local-only per-account detail for the 26 known exceptions). The default
`-ExpectedAmount debit_minus_credit` encodes the mapping established by the first live run; pass `balance` to reproduce the original comparison.

What is new in the report: response-contract coverage for all 31 fields (JSON-number codes flagged); AMOUNT2/UNITS2 hypotheses with residuals;
account-level metadata comparison (ACCOUNT, CHARTNAME, status crosstab, ACCOUNTDESCRIPTION, JOB and classification fields against the snapshot's
retained account metadata and job context, component position matrices, ACCOUNT-split equivalence); period sequence evidence (never fabricated); and
an assessment of whether the contract removes separate enumeration, external-account parsing and classification lookups
(SUPPORTED_BY_THIS_RUN or NOT_ESTABLISHED, with counts). The runner hashes the existing files in the output folder before and after and warns if
any previously captured evidence changed; new files use exclusive creation so nothing is overwritten. Allow about 1.5 GB RAM for the tool.

The 26 commitment exceptions are recorded for Finance as FIN-09 (all active 27JLACT; net -$3,558.27; absolute $6,858.27; maximum $1,650.00).
Finance materiality assessment and acceptance are outstanding.

## What it does

- **Read-only.** Postgres is read through `psql` inside `BEGIN READ ONLY` with `default_transaction_read_only=on`; one SELECT on
  `finance.v_ledger_current` (published snapshot only). RaaS is a single GET. Python standard library only; no new dependencies.
- **Decimal-safe.** JSON parsed with `parse_float=Decimal`, CSV values via `Decimal(str)`; all arithmetic is Decimal.
- **Identity** is (ledger, internal account, period). The snapshot column PERIOD corresponds to (`source_period` or `period_sequence_number`)
  is *measured by key overlap*, not assumed. Ledger names are matched exactly (case-insensitive); unmapped names are reported, never guessed.
- **Counts by ledger; duplicate, missing and unexpected keys** (samples listed); whole accounts present on one side only are counted separately.
- **AMOUNT semantics** is tested, not asserted. Exact-equality scores for: AMOUNT = `balance`; = `balance2`; = `debit - credit`;
  AMOUNT = balance minus previous period balance (movement); running sum of AMOUNT = `balance` (cumulative). Each hypothesis reports its match rate and residual rows, net and maximum absolute residual. The highest rate is only a ranking: the report's
  equivalence status is EXACT_ON_EVALUATED_ROWS only when identities are clean and the top hypothesis matched every evaluated row, and even
  then it is a technical observation, not verified financial equivalence or Finance sign-off.
  The DEVELOPMENT-STATE lesson says snapshot `balance` rows are cumulative; this check settles whether RaaS AMOUNT is the same quantity.
- **Equivalence:** direct AMOUNT vs `balance` mismatches, exact net difference, sign-inversion/zero patterns, UNITS vs `units1`/`units2`.
- **Timing:** RaaS extraction (live only), parse, snapshot read, reconciliation. Synthetic 196k-row run: parse about 1.1 s, reconcile about 5 s.

## Response contract and fields (verified TEST discovery)

Envelope: DataSet (array), TotalRecordCount (integer), Key (string), Messages (array). The tool reads DataSet explicitly and reports contract issues.
A response with Messages and no DataSet (for example CPM0014) stops the run with the codes and message text (exit 2). Twelve fields are expected
(exact API names, truncated ones included): the six originals plus CONTRACTCOMMITMENTAMOUNT1, RECEIVEDPURCHASEORDERCOMMITMEN,
EXPENSECOMMITMENTAMOUNT1, PURCHASEORDERCOMMITMENTAMOUNT1, PURCHASEREQUISITIONCOMMITMENTA, REVENUECOMMITMENTAMOUNT1. Three configured fields
(Commitment Amount 1 Total, Expense Commitment Amount 1 Total, Travel and Expense Commitment Amount 1) cause database execution errors and
must stay excluded; the report flags them if they ever appear. Enable Commitments stays disabled.

## Commitments

Per category: consistency across periods within each (ledger, account); non-zero counts; nulls. Values are account-level and repeat per period, so
they are never summed across periods. The snapshot stores only commitment-like keys from its source values (query matches keys containing
"commit", e.g. CommitmentTotal); categories compare to a snapshot key only on an exact normalised name match or an explicit -CommitmentMap, else
reported as unavailable/ambiguous. Whether the six categories sum to the snapshot total is reported as an observation, never assumed. RaaS has no
total-commitment counterpart while the three Total/Travel fields are excluded.

## Payload

Records wire bytes, decoded bytes, Content-Encoding, Content-Length and ratio (gzip/deflate decoded in the tool), so the Postman 50 MB observation
can be explained. Operator-observed: 4.97 s, 1.45 MB displayed.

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

- RaaS and snapshot each cover 206,639 rows by count only until the tool runs; matching counts do not prove matching identities or amounts.
- Single page (`pageSize=250000`); if the service ever returns more than that, the utility does not paginate, and the declared-total check will flag it.
- Passing this reconciliation shows technical equivalence only. Finance reconciliation, sign conventions and acceptance remain open
  (FIN items); this does not approve RaaS as a replacement.
