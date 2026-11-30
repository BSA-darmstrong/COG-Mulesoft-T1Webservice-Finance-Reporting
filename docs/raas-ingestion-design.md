# RaaS ingestion: gap analysis, proposed mapping and memory options

Status 30 Nov 2026. **Proposal only.** Nothing here changes the working MuleSoft extraction, the database schema, published snapshots or Power
BI. The live reconciliation is a technical comparison against the existing TEST snapshot (generation 3), not Finance sign-off or production
approval. RaaS is a candidate source, not an approved replacement.

Sources: local evidence (this repository, V002/V003, the live report of 30 Nov 2026) and MuleSoft vendor documentation, kept distinct below.

## 1. Verified live result (technical, TEST, one run)

| Check | Result |
| --- | --- |
| Records | 206,639 both sides; all (ledger, account, period) identities matched; no duplicate, missing or unexpected identities |
| Identity mapping | PERIOD = snapshot `source_period` |
| AMOUNT | equals `debit - credit` on all 206,639 rows; running sum of AMOUNT (ordered by snapshot `period_sequence_number`) reproduces `balance` on all rows |
| UNITS | equals `units1` on all rows |
| Commitments | six categories constant across periods for all 32,714 accounts; sum of six equals snapshot `CommitmentTotal` for 32,688 accounts; **26 exceptions** |
| Contract | no issues; 12 fields in every row; no known-failing field present |
| Performance | extraction 5,772 ms; gzip 1,513,877 bytes; decoded 73,949,777 bytes (48.85x); parse about 3.1 s in the Python tool |

Not covered by that run: ACCOUNTSHORTDESCRIPTION vs the snapshot's AccountName/AccountName2 (not compared); whether PERIOD ordering alone
reproduces the sequence ordering used for the running balance; row-order determinism across calls; repeatability on a second run.

## 2. The 26 commitment-total exceptions

**Status: not yet quantified.** The saved report holds only the aggregate (32,688 equal, 26 not equal). Account-level values were not retained, and
the raw response was not saved, so no honest absolute/net difference, ledger split or pattern can be stated from the existing local results.
Nothing is estimated here.

The utility now answers this in one more RaaS GET plus a read-only account query (not the standard extraction):

```powershell
.\tools\Run-RaasReconciliation.ps1 -InvestigateCommitments -SaveRaas
```

It reports, aggregate in the report and per-account detail only in the ignored local JSON: counts by ledger, status and chart; net, absolute,
maximum and minimum differences; sign counts; descriptive patterns (snapshot total zero while RaaS sum is not; difference equal to exactly one
category; negative category present); and what the retained snapshot source values say. The retained account values per account are
`CommitmentTotal`, `BalanceAmount1`, `BalanceUnits1`, `TotalBalance`, `Status`, `ChartName`. The tool tests whether
`TotalBalance - BalanceAmount1 = CommitmentTotal` holds in the snapshot (for exceptions and, as a base rate, for equal accounts) and whether the RaaS
six-category sum equals that difference. Together these indicate whether an exception is a definition difference (a total that includes something
outside the six; the three excluded fields are candidates) or source change since the snapshot (RaaS six agree with a fresh balance relation).
Source change cannot be excluded without a fresh pipeline snapshot. Record the aggregate results in KC-27 after the run.

## 3. What the current contracts need that RaaS does not supply

Current contract = `finance.v_ledger_history` / `v_ledger_current` (what Power BI reads) over `finance.ledger_snapshot_account` and
`ledger_snapshot_balance`. The Power BI report itself is not in this repository, so which view columns it actually uses is **unverified**; the
operator must confirm before any column is declared unneeded.

| Target column / need | RaaS today | Assessment |
| --- | --- | --- |
| ledger_name, account_number_internal | LEDGERNAME, INTERNALACCOUNT | Supplied; verified |
| source_period | PERIOD | Supplied; verified |
| debit, credit (separate) | only AMOUNT = debit - credit | **Gap.** The two components cannot be recovered from the difference |
| balance | derived: running sum of AMOUNT per account | Verified using snapshot sequence ordering; needs a verified ordering by PERIOD alone and every period present |
| balance2, debit2, credit2, units2 | none | **Gap** (second amount set; meaning unconfirmed with Finance) |
| units1 | UNITS | Supplied; verified |
| period_sequence_number (primary-key column) | none | **Gap.** Not derivable from PERIOD without evidence (fixtures show PERIOD 0/13 against sequence 100/113) |
| account_number_external, raw_components | none | **Gap.** Drives the job-number candidate and the job/classification context join |
| chart_name | none (fixed by data-model parameter: JOBCHRT2) | Gap; constant today, unverified as a general rule |
| status (A/I) | none | **Gap** (the manifest records A and I separately) |
| AccountName, AccountName2 | ACCOUNTSHORTDESCRIPTION (unverified) | Possible partial; comparison not done |
| BalanceAmount1, BalanceUnits1, TotalBalance (account level) | none | Gap; derivable only as the latest-period balance, unproven |
| CommitmentTotal | sum of six, 26 exceptions | **Not equivalent** until the exceptions are explained |
| ledger_role (ACTUAL / AMENDED_BUDGET) | none | Derivable from configured ledger names |
| per-ledger A/I enumeration receipts, per-account balance receipts, source hashes | none | The current completeness model has no RaaS equivalent; replaced by identity and count validation (below) |
| period_source_values / account_source_values | none | New RaaS-shaped source values would be stored instead |

Practical consequence: RaaS alone cannot populate the existing snapshot contract. A job-aware reporting view needs the external account number
(or a join to ListGlAccounts/ReadGlAccount, which keeps part of the slow API path), and Power BI's use of debit and credit separately, `balance2`
and `units2` must be confirmed. Two more candidate columns can be requested from the Data Model: external account number, status, chart and the
debit/credit components. This is for the data-model owner to assess and not assumed available.

## 4. Proposed source-to-target mapping (future RaaS path)

Principle: preserve source values; add a parallel RaaS staging grain; do not alter existing tables. A new migration (for example V004, not written)
would add `stage.raas_period_balance`; a promotion function would populate existing snapshot structures only for columns that are verified.

| Stage column (proposed) | Source | Transformation |
| --- | --- | --- |
| run_id | pipeline | issued by the run |
| source_key | envelope `Key` | stored as text (not a business key) |
| ledger_name | LEDGERNAME | trimmed text; must equal a configured ledger (27JLACT / 27JLBUDA) |
| account_number_internal | INTERNALACCOUNT | text, never numeric (leading zeros) |
| account_short_description | ACCOUNTSHORTDESCRIPTION | text, kept as supplied |
| source_period | PERIOD | integer, exact; reject fractions |
| amount | AMOUNT | exact `numeric`; parse the JSON number from text, never through a double (KC-12) |
| units1 | UNITS | exact `numeric` |
| commitment_contract, commitment_po_received, commitment_expense, commitment_po, commitment_requisition, commitment_revenue | CONTRACTCOMMITMENTAMOUNT1, RECEIVEDPURCHASEORDERCOMMITMEN, EXPENSECOMMITMENTAMOUNT1, PURCHASEORDERCOMMITMENTAMOUNT1, PURCHASEREQUISITIONCOMMITMENTA, REVENUECOMMITMENTAMOUNT1 | exact `numeric`; exact API names retained in a mapping table; account-level, repeated per period, never summed across periods |
| balance (derived) | running sum of amount per (ledger, account) ordered by source_period | computed in SQL, not Mule; stored beside the source amount; validated against the existing snapshot while both exist |
| debit, credit, balance2, debit2, credit2, units2, period_sequence_number, account_number_external, status, chart_name | none | not populated; promotion to the existing snapshot contract is blocked until a source is chosen |

Validation before promotion (replaces the per-account receipts): row count equals `TotalRecordCount`; no duplicate (ledger, account, period);
both ledgers present; envelope `Messages` empty; contract fields present on every row; count and account count within the technical policy
floors; generation freshness through the existing database-issued ordering. Finance interpretation (sign, cumulative semantics, commitment
meaning) stays with Finance; the observed identities above are technical.

## 5. Memory-conscious ingestion options (about 74 MB decoded)

Local evidence: about 358 decoded bytes per row. The estate's technical debt register already records out-of-memory failures moving
200 MB+ payloads from TechnologyOne ECM (ECM-REL-011) mitigated only by worker size, so assume a single in-memory parse of this payload is a risk to
be measured, not a certainty. Local Finance evidence: the working extraction materialises `db:select` results to bound memory and
connections (KC-18..KC-21), and raw response text keeps decimals exact (KC-12).

Vendor documentation (MuleSoft, current): repeatable file-store streaming starts with a 512 KB in-memory buffer and spills to disk (Mule EE
only); DataWeave has indexed, in-memory and streaming readers, and the streaming reader reads sequentially so selectors can only move forward;
For Each over a JSON array is listed among the cases that disable repeatable streaming; unconsumed streams hold resources. Verify the exact
behaviour on the installed Mule EE 4.12.4 before relying on it: [streaming overview](https://docs.mulesoft.com/mule-runtime/latest/streaming-about),
[repeatable vs non-repeatable](https://docs.mulesoft.com/mule-runtime/latest/tuning-repeatable-nonrepeatable),
[JSON format and readers](https://docs.mulesoft.com/dataweave/latest/dataweave-formats-json).

| Option | How | Memory | Risks / unknowns |
| --- | --- | --- | --- |
| A. Paged RaaS calls | Same endpoint with `pageSize` about 25,000 (about 9 MB decoded) and `page=1..9`; insert each page in chunks | Bounded to one page | **Unverified: stable row order across page calls** and consistency if source data changes between pages. Mitigate by the end-of-run identity and count validation; test two runs. More HTTP calls (about 9) |
| B. Single call, streamed in chunks | Keep one call; non-repeatable stream; DataWeave streaming reader over `DataSet`; chunk of 1,000-5,000 rows to a stage function as a jsonb array | One chunk plus buffers | `TotalRecordCount` comes after `DataSet` in the envelope; reading it after streaming may not be possible, so count rows while chunking. Streaming behaviour with the foreach/batch component must be tested; gzip decoding by the HTTP requester must be confirmed |
| C. Single call, in-memory parse | `payload.DataSet` as a Java/DataWeave object | Full object model (typically several times the 74 MB JSON; unmeasured) | Highest memory and GC risk on this runtime; contradicts the lesson of KC-18..21 |
| D. Raw text to PostgreSQL | One 74 MB jsonb parameter, parsed in SQL | At least the decoded text, held in the driver and server | Large single statement; no chunk-level retry; not recommended |

Recommendation (candidate, for benchmark): prefer A with B as the alternative. Benchmark on the existing runtime with Mule heap and
database connection counts recorded (each chunk stage call uses the materialised-select/consumed pattern; one pool of 5 connections as now),
compare run time against the 59 minute baseline, and keep the standard extraction as the preserved comparison baseline. Do not set larger
limits on MuleSoft or PostgreSQL until measured. Open decisions: which option the City platform standard permits (check the pattern catalogue and
ADR register; large-payload sizing is an open ADR topic), supported non-interactive authentication (separate workstream), and whether
Finance accepts RaaS as the source of truth once the gaps in section 3 are closed.

## 6. Limitations

- One live run; no repeatability, no overlapping-change test and no PROD evidence.
- The 26 exceptions are unexplained until the investigation run completes.
- Mapping and options are a proposal: no schema, flow or report was changed or tested for them.
- Technical reconciliation only; Finance sign-off and production approval are separate.
