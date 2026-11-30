# Finance acceptance requirements

Updated: 30 November 2026 (Australia/Perth; FIN-10/FIN-11 added). Status: open handover register;
no Finance financial acceptance is implied. Phase 2 technical implementation/offline testing is now authorised and implemented;
existing-system migration and live execution remain separately gated.

## Ownership and gates

Finance validates and accepts financial accuracy, business interpretation and
fitness of the reports for operational reliance. Financial sign-off gates formal
business acceptance and operational reliance, not development or technical testing.
Finance input, reconciliation sign-off and reporting-rule confirmation must not
be prerequisites for technical development.

Business Systems owns accurate/complete source retrieval, source-to-target
integrity, documented API-contract implementation, reliable staging/validation/
publication, traceability, immutable snapshots and technical correctness of
transformations/reporting calculations. Business Systems must investigate missing,
duplicated, altered or incorrectly calculated data; those are not deferred to Finance.

## Development rules while business interpretation is open

- Preserve original retrieved financial values, signs, account identities, period
  identifiers and amount sets within the agreed source-data scope. Retain technical
  provenance; this does not require retaining complete sensitive HTTP payloads.
- Document assumptions and uncertainty alongside the source evidence. Keep source
  values distinguishable from provisional derived calculations.
- Make business-specific transformations configurable where practical; version the
  applied configuration with each snapshot so results can be reproduced.
- Do not silently filter expenditure, reverse signs, choose an amount basis, treat
  missing rows as zero, infer a financial year or overwrite historical values.
- Continue independent technical development and mock/integrity testing. Restrict
  only the specific action whose technical prerequisites are missing or unsafe.
- Clearly distinguish technically validated snapshots from Finance-accepted reporting.

## Questions, assumptions, evidence and proposed UAT

All entries below remain OPEN unless a dated decision and evidence are recorded.
The proposed activities are future handover work, not completed tests or prerequisites
for developing the technical pipeline.

| ID | Finance acceptance requirement | Current evidence / explicit assumption | Proposed Finance UAT |
| --- | --- | --- | --- |
| FIN-01 | Confirm actual/amended-budget ledger interpretation and year/calendar meaning. | 27JLACT/27JLBUDA are accepted source candidates. No business year inferred from the name. API balance response has no financial-year field. | Compare ledger labels and opening/closing/adjustment periods with the intended reporting year. |
| FIN-02 | Accept cumulative balances, period movements and opening-balance presentation. | Earlier POC supports cumulative treatment; schema alone does not settle all period semantics. Retain Balance, Period and PeriodSequenceNumber. Derived movement remains explicit/provisional until supported. | Compare consecutive periods, opening balance, year end and adjustment periods to a trusted Finance report. |
| FIN-03 | Accept debit/credit/sign and reversal presentation. | Preserve source Balance/Debit/Credit and the second amount set. No automatic sign reversal. | Trace positive expenditure, credits, corrections and reversals; confirm displayed totals and variance direction. |
| FIN-04 | Confirm expenditure population and treatment of funding transfers or other non-expenditure naturals. | No silent exclusions. Natural/function component business meanings remain unconfirmed. | Review included account population and document any requested configurable exclusions with examples. |
| FIN-05 | Accept job/account classification interpretation and aggregation. | JOBCHRT2 component 2 is observed as Job; JBCLASS reporting index 4 is observed. Chart, ledger-description and transaction classification contexts are not assumed equivalent. | Compare representative jobs/accounts, inactive/unclassified records and any classification changes; confirm drill-up totals and handling of exceptions. |
| FIN-06 | Confirm reporting amount basis, precision and units. | API exposes Balance2/Debit2/Credit2 and Units1/Units2. Preserve supported source values rather than silently select or discard an amount basis. | Compare both amount sets and units where populated; agree reporting basis and rounding presentation. |
| FIN-07 | Accept amended-budget and historical snapshot presentation. | Technical plan preserves immutable snapshots and records applied mapping/configuration versions. Finance has not selected a business comparison convention. | Compare before/after budget amendments; confirm prior snapshots and their classifications remain reproducible. |
| FIN-08 | Agree reconciliation report, cutoff, scope and financial acceptance tolerances. | Existing 9,681 jobs/180 classifications are operator observations, not financial sign-off. Source and target comparisons must use matching scope/cutoff. | Finance supplies/selects reference reports and assesses job/account/period totals, exceptions and explanations. |
| FIN-09 | Investigate and accept or reject the 26 commitment-total discrepancies between the RaaS commitment categories and the existing snapshot `CommitmentTotal`; assess materiality. | **Recorded at handover, unresolved (operator-reported figures from the commitment-exception investigation, TEST, 30 Nov 2026):** 26 exceptions, all active 27JLACT accounts; net difference -$3,558.27; sum of absolute differences $6,858.27; maximum individual difference $1,650.00 (sign convention of the net figure: as reported by the investigation output). The sum of the six RaaS categories equals `CommitmentTotal` for 32,688 of 32,714 accounts. Cause not established (a total that includes something outside the six categories, a source change since generation 3, or another definition difference are all possible). Technical development continues with the exceptions explicitly open; the three Total/Travel commitment fields remain excluded (database execution errors). | Finance reviews the 26 accounts (list held locally in `tmp/`, not in Git), explains the differences, decides materiality against its tolerance, and accepts, rejects or requests a change. **Finance materiality assessment and acceptance outstanding.** |
| FIN-10 | Confirm which job description is authoritative for reporting where the RaaS `JOBDESCRIPTION` differs from the description copied into the generation 3 job context (29 of 32,714 accounts). | **Recorded, unresolved (RaaS TEST vs generation 3, 30 Nov 2026 03:39Z run; saved local evidence only).** Identity is not affected: `JOB` matches for all 32,714 accounts. Across the RaaS payload every job has exactly one description (1,419 jobs, no job with two descriptions), so the 29 differences are between sources, not within RaaS. The ten locally saved samples cover four jobs: the snapshot holds asset-specific text (for example a vehicle registration style label) where RaaS holds generic text for the same job number. Candidate explanations, none established: job descriptions edited in TechnologyOne after the reference data was loaded (the source environment and load date of the jobs table are not recorded, development-state item 5); jobs loaded from a different environment; a different source field (`Description1` is stored; `ShortDescription` is also retained). **Treatment:** RaaS values are ingested exactly as supplied into the RaaS-specific account table, never merged into or substituted for the existing job context; no snapshot is modified. | Finance/Business Systems decide which description the report should show. Business Systems can settle the cause with one read-only owner query on `finance.job_master` for the affected jobs (last run, description, short description). **Open; does not block technical ingestion.** |
| FIN-11 | Confirm the meaning of `JOBCLASSIFICATIONDESCRIPTION` against the classification description in the existing job context before either is used for reporting labels (22,932 of 32,714 accounts differ; 9,782 are identical). | **Recorded, unresolved (same run).** Classification **code** matches for all 32,714 accounts. Within RaaS each code has exactly one description (118 codes); 117 distinct descriptions because `Sports Facilities` is used for both C026 and M026 (descriptions are not unique keys). The ten saved samples show a pattern: the snapshot value is an abbreviation or short form (`Sig. Proj`, `IT`) where RaaS holds the long form (`Significant Projects`, `IT Equipment - Capital`). **Working hypothesis, not tested:** the publication function copies `finance.classification.description` while the classification table also retains `full_description`; RaaS may carry the full description. This is a semantic (field choice) difference, not a data fault, and not necessarily stale data. **Treatment:** the original classification lookup stays in the existing pathway (separate lookup replacement is **not** established); RaaS text is stored under its own name and is never written into the existing `classification_description`. | Business Systems can test the hypothesis with one read-only owner query comparing RaaS descriptions with `finance.classification.description` and `full_description`; Finance then chooses the label. **Open; does not block technical ingestion.** |

## Reconciliation and handover package

Business Systems supplies technical evidence independently of Finance sign-off:
request/response identity correlation, source and staged/published counts, duplicate
and missing-record checks, exact value/precision comparisons, calculation fixtures,
run IDs, source/environment/contract revisions, extraction windows, configuration
versions and snapshot identifiers. Failed technical checks prevent the affected
publication; count floors alone do not establish completeness.

Finance assesses financial meaning and reporting outcomes using the same identified
snapshot, cutoff, ledger/account population and period scope. Record comparison
results, differences and explanations separately from technical integrity results.
If Finance identifies a technical defect, return it to Business Systems for correction.

For each UAT activity record: owner, environment, snapshot/run, expected result,
actual result, supporting evidence, exception/defect and Finance decision/date.
Do not invent acceptance thresholds or record approval on Finance's behalf.
No UAT or financial sign-off has been performed by this development agent.

## Technical blockers and scope boundaries

Examples of genuine technical blockers are unavailable authorised source access
for a live test, an unusable contract, ambiguous identity preventing deterministic
mapping, or failed completeness/value-integrity checks for publication. Limit the
block to the affected operation and continue independent work where safe.
Unconfirmed business signs, exclusions, interpretations and Finance reconciliation
acceptance are not technical blockers. Preserve the source representation and
expose assumptions while progressing authorised development.

Phase 2 implementation and offline testing, including revised V002 in a disposable
cluster, are authorised. Applying V002 to the existing Finance database, live T1
calls and live sync triggers remain outside the execution authorisation.
This restriction is independent of Finance acceptance.

## Supporting evidence and future updates

Use the exact shared/local knowledge revisions, inventory hashes, source-definition
identities and API contract paths in [DEVELOPMENT-STATE.md](../DEVELOPMENT-STATE.md#evidence-revisions-reuse-these-before-repeating-discovery).
The [Phase 1 source contract](source_contract.md) records earlier scoped chart/job
observations. Keep TEST and PROD evidence separate; metadata joins and similar
field names do not verify API-to-database lineage.

Maintain this register during subsequent authorised development. Add dated Finance
decisions and evidence without silently replacing original assumptions; identify
which configuration/calculation version and snapshots each decision affects.

## Phase 3 controlled acceptance update — 26 November 2026

FIN-01 through FIN-08 remain OPEN; no Finance decision or business sign-off was
recorded. Local 4.12.4 deployment and disabled-endpoint checks add technical runtime
evidence only. No financial source data was extracted, transformed or published.
Legacy ledger tables found in the existing database have unverified contents and
provenance; their older financial_year/numeric(20,4) shape does not establish
approved period meaning, amount basis or an acceptable precision transformation.
Preserve them pending technical migration review; do not import their assumptions
into the source-preserving new model.

Technical migration blockers and the open HTTP response-format defect are tracked
in [Phase 3 acceptance](phase3-controlled-acceptance.md). A future invocation of the
manual pair endpoint automatically publishes and therefore requires explicit
publication approval. Finance UAT and financial interpretation remain separate
from independent technical work and operator execution authorisation.

## Phase 2 technical handover evidence

The source-preserving implementation now has disabled manual pair orchestration,
sealed account manifests, complete-response checks, exact numeric staging, immutable
snapshots and atomic actual/amended-budget publication. Sixteen disposable PostgreSQL
tests exercise the migration and grants, including reordering, omission, replay,
failure of either ledger, stale-run rejection and frozen job context. These are
technical tests, not Finance financial acceptance or live-source completeness evidence.

Year labels remain optional/unverified; raw components have no invented natural/
function semantics. Existing job context is a frozen candidate mapping, not a claim
that ledger/transaction classifications are interchangeable. No financial amount set
is discarded, no sign transformation/expenditure exclusion is applied, and empty
responses never silently become zero. FIN-01 through FIN-08 remain OPEN.

Use [the controlled testing procedure](phase2-migration-and-live-tests.md) for
technical source validation, then record Finance UAT results against identified
snapshot/configuration versions. No business-rule sign-off is needed to continue
independent authorised technical work.
