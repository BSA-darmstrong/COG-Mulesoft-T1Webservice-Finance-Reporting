# RaaS ingestion: gap analysis, proposed mapping and memory options

Status 30 Nov 2026 (updated for the 31-field contract and the isolated implementation). Sections 1-5 are the original proposal; **section 5A records what was implemented and measured**. The implementation (V004 schema `raas`, `raas.xml`) is isolated: it changes none of the working MuleSoft extraction, published snapshots or Power
BI, and has not been applied to the shared database. The live reconciliation is a technical comparison against the existing TEST snapshot (generation 3), not Finance sign-off or production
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

**Operator-reported result (30 Nov 2026, TEST; recorded for Finance as FIN-09):** 26 exceptions, all active 27JLACT accounts; net difference
-$3,558.27; sum of absolute differences $6,858.27; maximum individual difference $1,650.00. **Unresolved:** the cause is not established, the
Finance materiality assessment and acceptance are outstanding, and technical development proceeds with the exceptions explicitly open. The
repository holds these aggregates only (the investigation's per-account detail stays in the ignored local JSON; patterns and the retained-source
evidence below are in that output, not in this document). The earlier saved report held only the 32,688-equal / 26-not-equal aggregate, so nothing
beyond the operator's figures is stated here.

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

## 3A. Expanded 31-field contract (verified TEST discovery, 30 Nov 2026)

The service now exposes 31 fields: the original 12 plus ACCOUNT, ACCOUNTDESCRIPTION, CHARTNAME, LEDGERACCOUNTSTATUS, SECTION, JOB, ACCOUNTTYPE,
NATURALACCOUNTCOMPONENT, JOBDESCRIPTION, DIRECTORATE, DIRECTORATEDESCRIPTION, PROGRAM, PROGRAMDESCRIPTION, SUBPROGRAM, SUBPROGRAMDESCRIPTION,
JOBCLASSIFICATION, JOBCLASSIFICATIONDESCRIPTION, AMOUNT2 and UNITS2. A 100-record sample was parsed independently (consistent structure, unique
identities, populated account metadata, no error messages); `TotalRecordCount` stays 206,639. **No full 31-field reconciliation has been run yet.**
Everything in the table below is a hypothesis the utility now tests; none is established.

| RaaS field(s) | Candidate target | What the utility tests (exact string equality unless stated) | Replaces |
| --- | --- | --- | --- |
| ACCOUNT | `account_number_external` | per account vs the snapshot value; trim-only differences counted separately | external-account lookup |
| ACCOUNT split on `-` | `raw_components` | split equals the snapshot array for every account | external-account **parsing** in the pipeline |
| SECTION, JOB, ACCOUNTTYPE, NATURALACCOUNTCOMPONENT, DIRECTORATE, PROGRAM, SUBPROGRAM | components of the account | exact-match matrix against each snapshot component index and each ACCOUNT split index; the position is measured, not assumed | positional parsing rules (JOB is observed as component 2) |
| CHARTNAME | `chart_name` | exact per account | chart constant |
| LEDGERACCOUNTSTATUS | `status` (A/I) | crosstab with the snapshot status; the value mapping is observed and reported, never assumed; one-to-one check | the separate A and I enumerations |
| ACCOUNTDESCRIPTION | `AccountName` / `AccountName2` | exact vs each; population differences (RaaS-only, snapshot-only) separated | account name enumeration |
| JOB, JOBDESCRIPTION, JOBCLASSIFICATION, JOBCLASSIFICATIONDESCRIPTION | snapshot `job_context` (job number, description, classification code and description) | exact per account, with RaaS-only / snapshot-only / both-blank counts | job and classification lookups for the **snapshot context** |
| AMOUNT2, UNITS2 | second amount set | five hypotheses with residuals against `balance2` / `debit2 - credit2` / running sum; UNITS2 vs `units2` | none (separate debit2/credit2 still absent) |
| DIRECTORATE*, PROGRAM*, SUBPROGRAM* (and their descriptions) | none in the current snapshot | completeness and consistency across periods only | new reporting hierarchy (not in the existing contract) |

Also checked for every field: constant per account across periods; blank counts; distinct values; codes returned as JSON numbers (reported as a
contract issue because leading zeros could be lost at source). Text is stored and compared exactly: nothing is stripped, padded or cast.

**Does the expanded contract remove other steps?** The utility's `expanded_contract_assessment` answers per step with SUPPORTED_BY_THIS_RUN
(exact agreement on every compared account in one TEST run) or NOT_ESTABLISHED, with the counts as the basis. Limits that apply whatever the result:
- The job/classification comparison is against the job context copied into generation 3 at publication, i.e. reference data loaded earlier from an
  environment not recorded (open item 5 in the development state). Agreement shows consistency with that copy, not with live reference tables;
  the reader role cannot read the reference tables, so they are not compared.
- One run is not repeatability; later reference-data changes are not covered.
- Replacing the separate steps in an implementation is a design decision for later; nothing in the working application changes.

**Still unavailable, and not fabricated:** separate debit and credit (AMOUNT is their difference), debit2 and credit2 separately,
`period_sequence_number`, account-level BalanceAmount1/BalanceUnits1/TotalBalance, the commitment total, and the A/I enumeration and per-account
balance receipts. For `period_sequence_number` the utility reports evidence only: whether the snapshot's sequence is a function of PERIOD and
whether ordering by PERIOD agrees with it. Even a perfect mapping would be reference data to source and verify, so no value is generated.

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
| account_external, chart_name, account_status, account_description, section, job, account_type, natural_account_component, directorate(+description), program(+description), subprogram(+description), job_description, job_classification(+description) | ACCOUNT, CHARTNAME, LEDGERACCOUNTSTATUS, ACCOUNTDESCRIPTION, SECTION, JOB, ACCOUNTTYPE, NATURALACCOUNTCOMPONENT, DIRECTORATE..., PROGRAM..., SUBPROGRAM..., JOBDESCRIPTION, JOBCLASSIFICATION... (31-field contract) | `text`, exact as supplied; no trimming, padding or numeric cast (codes keep leading zeros); account-level, so stored once per account in a separate account staging table rather than 206,639 times; populated only after the 31-field reconciliation passes |
| amount2, units2 | AMOUNT2, UNITS2 | exact `numeric`; balance2 derived as a running sum only if the reconciliation supports it |
| debit, credit, debit2, credit2, period_sequence_number | none | not populated; promotion to the existing snapshot contract is blocked until a source is chosen (no values are fabricated) |

Validation before promotion (replaces the per-account receipts): row count equals `TotalRecordCount`; no duplicate (ledger, account, period);
both ledgers present; envelope `Messages` empty; contract fields present on every row; count and account count within the technical policy
floors; generation freshness through the existing database-issued ordering. Finance interpretation (sign, cumulative semantics, commitment
meaning) stays with Finance; the observed identities above are technical.

## 5. Memory-conscious ingestion options (about 74 MB decoded)

Local evidence: about 358 decoded bytes per row for the 12-field response. The 31-field response is larger (decoded size to be recorded by the
first full run; account text repeats on every period row, which is the case for removing it from the row grain, see section 4). Indicative only:
the Python utility at about 166 MB of synthetic 31-field JSON peaked at about 1.34 GB working set (roughly 8x the JSON) with string interning, which
illustrates the object-model overhead that option C would meet in Mule; it is not a Mule measurement. The estate's technical debt register already records out-of-memory failures moving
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

## 5A. Implementation and measurements (30 Nov 2026, local, synthetic)

Implemented, all disabled/isolated: [V004](../db/migrations/V004__raas_test_ingestion_isolated.sql) (schema `raas`: run, chunk, account, period_balance; five writer functions; TEST-only; `promotion_status` constrained to `NOT_PROMOTED`;
append-only facts), [raas.xml](../src/main/mule/raas.xml) (manual loopback trigger `/internal/sync/raas/stage`, `raas.enabled=false` by default, one GET without retry, **single-pass streamed staging**, seal), operator scripts and the
[execution procedure](raas-test-execution-procedure.md). Design choices: account-level attributes stored once per account (required identical on every period row, otherwise the run fails); no fabricated debit, credit,
period sequence, balance or commitment total; RaaS description fields stored under RaaS-specific names (FIN-10/FIN-11); the existing classification lookup and standard extraction are untouched.

**Streaming design (qualified).** One GET; the response is a *non-repeatable* stream read once by the DataWeave streaming reader, iterating the envelope's top-level fields in document order: `DataSet` is consumed in batches of 2,000 rows (each staged by one `raas.stage_chunk` call), then `TotalRecordCount`, `Key` and `Messages` (which the source emits after the DataSet) are read from the same pass. The run is sealed (VALIDATED) only by `raas.run_complete`, which checks declared total = staged rows, empty Messages, contiguous chunk sequence, identity uniqueness (primary key), account-attribute consistency, expected ledgers and floors. A missing DataSet (error envelope), non-empty Messages or a wrong declared total fail the run (runtime tests `tampered_*`, `error_envelope`).

Evidence (disposable PostgreSQL 18; **private copy of the installed Mule EE 4.12.4 runtime**; loopback HTTPS stub serving a SYNTHETIC 31-field response of the live size class; no TechnologyOne request, no financial data):

| Result | Value | Status |
| --- | --- | --- |
| Small staging (600 rows, several chunks) | STAGED; 20-digit and 1e-18 decimals and leading-zero codes exact end to end; no `finance.*` change | passed |
| Tampered trailer (Messages present, declared total +1), error envelope, HTTP 500/401 | run FAILED (never VALIDATED), safe error class only, `finance.ledger_generation` unchanged | passed |
| 60,000 rows, first design | STAGED, about 23-27 s | passed (superseded design) |
| **206,639 rows (about 208 MB decoded), single-pass design, effective heap 1024 MB (confirmed by `jcmd VM.flags`)** | **STAGED and VALIDATED: 206,639 rows, 32,714 accounts, 104 chunks; 126 s in Mule (128.5 s wall); live heap after a forced full GC 223 MB; peak heap in use 953 MB (includes uncollected garbage; old generation peak 589 MB); 64 young/mixed collections totalling 0.82 s; no OutOfMemoryError** | **passed** (one synthetic run; not TechnologyOne timing) |

Headroom reading: what survives a full GC after the run is 223 MB of the 1,024 MB heap (mostly the runtime itself), so the live set of the flow is small and bounded by the batch size; the 953 MB peak is G1 not collecting until it must. This supports full volume within 1,024 MB but is one run: repeat runs, a bigger batch and concurrent runtime load are not measured, and the TEST payload will differ in content (not in size class).

**What caused the earlier OutOfMemoryError (experiments, all at 206,639 rows with the effective heap confirmed 1,024 MB; reproduce with `tests/experiments/raas_stream_variants.py` against the *first* flow, commit `ade0842`):**

| Variant | Result | Reading |
| --- | --- | --- |
| HTTP receive only, repeatable file-store stream, or non-repeatable, no parsing | no OOM; about 7 s | receiving 208 MB is not the problem |
| Envelope read on the repeatable file-store stream (`DataSet != null`, trailer fields) | **OOM** | a DataWeave read of the repeatable cursor builds an in-memory index/structure of the whole document |
| Same with explicit `input payload application/json streaming=true` | **OOM** | the explicit streaming declaration did not change that |
| Trailer-only read (no DataSet access) on the repeatable stream | **OOM** | even selecting only fields after the array does not avoid it |
| Non-repeatable stream + `foreach` over `payload.DataSet`, no second read | **no OOM**, all 104 chunks staged in 87 s | the DataWeave streaming reader does stream when the stream cannot be repeated |
| Trailer read after the foreach on the consumed non-repeatable stream | fails (stream consumed, `Unexpected character ' '`) | the trailer cannot be read afterwards |
| **One `foreach` over the envelope's top-level fields (`payload pluck`), nested batched `foreach` for the DataSet** | **STAGED with declared total, Key and Messages captured in the same pass; full volume passed (126 s)** | selected design |

Disk-backed streaming (the file-store strategy) is therefore not needed and is not used; it is exactly the configuration that failed. These are observations of Mule EE 4.12.4 with HTTP connector 1.12.0 and DataWeave on this machine, not universal product limits; vendor documentation was not re-checked for a tuned indexed reader.

**Earlier invalid comparison (retained as a correction).** The first full-volume runs at nominal 1024/512/256 MB all ran at the installed 1,024 MB (override ineffective; `jstat` showed 1,023 MB in use each time), so they are not a comparison. The harness now edits the private runtime's `wrapper.conf` and refuses a measurement whose effective `MaxHeapSize` (jcmd) differs from the intended one. The only sub-1024 MB attempt (256 MB) timed out with no result. Minimum heap was deliberately not investigated.

**Other findings.**
- The HTTP requester (connector 1.12.0, runtime 4.12.4) did **not** decompress a gzip response in these tests: the JSON reader failed at byte 0x1F. The flow therefore requests `Accept-Encoding: identity` (about 208 MB on the wire instead of about 3 MB); the TEST service honouring it is unverified. This is an observed connector behaviour here; a compression module or a connector setting was not evaluated because the single-pass design works without them.
- Mule 4.12 loads a packaged application from `META-INF/mule-artifact/artifact.ast`, so editing XML inside a built jar has no effect unless the AST is removed; packaged XML has CRLF line endings.
- `ee:repeatable-file-store-stream` (EE namespace) is the valid element in `http:request`; the core-namespace name is rejected.
- On a failing run the flow returns only a safe error class and logs nothing: diagnosis needs a debug copy (the experiment script builds one; the committed flow carries no debug handling).

## 6. Limitations

- One live run; no repeatability, no overlapping-change test and no PROD evidence.
- The 26 exceptions are unexplained until the investigation run completes.
- Mapping and options are a proposal: no schema, flow or report was changed or tested for them.
- Technical reconciliation only; Finance sign-off and production approval are separate.
