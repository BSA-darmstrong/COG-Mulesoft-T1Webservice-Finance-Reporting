# Finance knowledge contribution register

Updated: 30 November 2026 (AWST; KC-32..KC-37 added at the isolated-ingestion checkpoint). Status: local preparation only; **nothing published**.
Destination: [City integration knowledge](https://github.com/COG-Business-Systems/city-integration-knowledge).
Publication is a separate controlled step and never a Finance development gate.

## Programme alignment and provenance

Reviewed shared `main` at `bb4b4364ac40738bd139b410d0e756e04ba38c71` and local
knowledge checkout at `d47ebb2ec39ed98bc3c68b9963125c6872da82db`: `AI-START-HERE.md`,
`ai/knowledge-capture.md`, `ai/source-ingestion.md`, `ai/evidence-rules.md`,
`learning/README.md`, existing observation/source/repository formats and overlapping
reconciliation/TechnologyOne findings. The shared revision was rechecked during
this contribution task; no shared ledger_publish finding was found. The local
observation index already records reconciliation safety gates and documentation
reconciliation: extend those links rather than inventing a new capability catalogue.

Observation drafts use existing YAML fields: evidence_class, sources, confidence,
limitations, authoritative=false, normative=false, review_status=NOT_REVIEWED.
No governance, reuse-readiness, dependency-confidence or Exchange promotion is
proposed. Last-verified dates on historical drafts mean source review, not a new test.

Source references used below (Finance commits are local, remote availability unproven):

- **P1:** `f31f7c5c854f08ace6aa4bc7f5e7e68a9f1fa670`, accepted Phase 1.
- **R:** `9942beb432718a2dd9f57dcd1bcd16a10e7d51a4`, runtime selection.
- **DB:** `9eca9265d3c106f75508bf35adac41ce4b6ad631`, V002/fixtures/16 SQL tests.
- **M:** `b4192a421c94d1f390686fdf56193954dd87b927`, Mule orchestration and guards;
  includes DB changes. **D:** `95a8244ee0d5b44fae7b1bb8fae13820a3158a36`, recorded results.
- Configured Finance remote: `https://github.com/BSA-darmstrong/COG-Mulesoft-T1Webservice-Finance-Reporting.git`.
  This is source provenance, not proof that the cited local commits are remotely available.

## Incremental findings

All rows remain non-authoritative. No row establishes repeated operational reliability.
Dates refer to original tests/reports; this register was prepared retrospectively.

| ID | Finding: expected / observed | Scope, version, evidence and destination | Readiness / Finance interpretation |
| --- | --- | --- | --- |
| KC-01 | Earlier compact 50-item ReadGlAccount reportedly succeeded; pretty equivalent reportedly failed WEBSVC0020. A successful size is not a maximum. Paged selection/chart shapes do not establish complete inventory. | 29 Oct 2026 transcription in P1 `docs/source_contract.md`; T1 invocation environment and version UNKNOWN. Links existing ChartAccountGL/ReadGlAccount, ListGlAccounts, SelectionCode/ListSelectionCodeV2 definitions and discovery record. [Historical draft](knowledge-contribution-drafts/OBS-T1-FINANCE-PHASE1-TRANSPORT-PROVENANCE.yaml). | Retained with provenance gaps; confirm original environment/revision or explicitly publish as historical. Financial meaning remains for Finance. |
| KC-02 | Missing-session contract expects HTTP 400/no upstream request. Operator reports successful with/without-session checks and health UP/database REACHABLE. Raw status/response evidence was not independently retained. | 26 Nov 2026 operator report, retained in D `DEVELOPMENT-STATE.md`; P1 `common.xml` proves implementation only. T1 environment/version UNKNOWN. No new source call. Same historical draft; never label this PROD or agent-executed. | Reported observation, not new integration verification; historical publication only until provenance resolved. No financial acceptance implied. |
| KC-03 | Expected complete pair publishes once; duplicate/missing/mismatched/stale inputs reject without pointer replacement; history/context immutable; signs/precision preserved; reader/writer restricted. Observed 16/16 database tests PASS. | 26 Nov 2026, disposable local PostgreSQL 18.6 with synthetic data, **not T1 TEST or PROD**; T1 version N/A. DB/M `tests/test_ledger_postgres.py`, fixtures and V002; D records full 25/25 PASS in 47.041 s. [Paired-publication draft](knowledge-contribution-drafts/OBS-FINANCE-PAIRED-LEDGER-RELIABILITY.yaml). | Content ready for controlled publication as application-local explicit integration tests; live source completeness/transport unverified. Finance interpretation pending. |
| KC-04 | Expected disabled trigger and package success; guard check passed, package BUILD SUCCESS (49.801 s, 14:00:07 AWST). Build uses 4.13.0 framework while selected runtime is 4.12.4; exact deployment remains untested. | 26 Nov 2026 local Windows, Java 17; T1 environment/version N/A. M `ledger.xml`, configuration, test_scaffold; D build record. P1 fixes full Log4j config/leading DataWeave newline. R recovery reports evaluation expiry 26 Dec 2026; isolated runtime test does not prove Finance deployment. [Tooling draft](knowledge-contribution-drafts/OBS-FINANCE-BUILD-AND-OFFLINE-TEST-BOUNDARIES.yaml). | Content ready for controlled publication within recorded build/tooling scope. Financial interpretation N/A. |
| KC-05 | Shared harvest documents 218 operations; stronger local reconciled package documents 249 operations/236 services across the same 239 configured services. A newer commit does not imply more complete evidence. | Shared/local revisions above; D KNOWLEDGE-001 and indexed harvests. Existing OBS-T1-CIANYWHERE-DOCUMENTATION-RECONCILIATION plus relevant API index/navigation are the reconciliation destinations. No endpoint test, T1 environment/version not established by coverage counts. | Reconcile provenance/paths before proposing an amendment to the existing record. No duplicate API package. Finance interpretation N/A. |
| KC-06 | Initial disposable Windows launcher expected to return after server readiness but held captured output pipes open. Its isolated cluster was stopped; corrected output redirection allowed tests and cleanup to finish. | 26 Nov 2026 developer-observed run transcript, summarised here; original raw log not retained. M `test_ledger_postgres.py` contains corrected harness. PostgreSQL 18.6/Windows; T1 environment/version N/A. Tooling draft. | Reusable failed-approach lesson with explicit retention limit; not a T1 or financial-data failure. Finance interpretation N/A. |
| KC-07 | Expected exact-runtime startup despite 4.13 packaging framework; observed unchanged Phase 2 JAR DEPLOYED on Mule EE 4.12.4, INFO logging, health 200, headerless session 400, disabled ledger 503 and clean STOP 0. Initial wrapper JAVA_HOME quoting error corrected before startup. | Agent-executed 26 Nov 2026 14:24–14:27 AWST, Windows, Java 17.0.15, package at clean e55f0d6 / M, SHA-256 295e494d56ff92bc1807c2fce5c8e58f5cc12c1a51d2ec1a80e756b8b16f38a2. Local runtime/Finance DB only; T1 invocation N/A. [Retained milestone](phase3-controlled-acceptance.md); raw temporary logs identified there. | ESTATE-OBSERVED BEHAVIOUR; strengthens KC-04 only for this artifact's startup. No enabled ledger transport/numeric or general compatibility claim. Safe response format exception KC-08. |
| KC-08 | Expected JSON objects; observed all three safe HTTP responses as JSON strings containing escaped JSON. Status guards pass; raw body contract does not. | Same package/environment/time as KC-07; raw HTTP checks and response files, retained P3-01 in milestone. Existing set-payload/write expressions are implementation evidence; precise serializer cause/fix needs focused verification. No source call. | Negative operational evidence; defect OPEN, no corrected-code claim. Structural tests/package success did not detect it. No financial interpretation. |
| KC-09 | Earlier report said ledger tables absent; read-only catalogue inspection found legacy ledger_account, ledger_period_balance and commitment_snapshot matching original design-only V002 at b61f0de (file initial commit f2eb53e). V001 domain constraint remains unchanged; revised Phase 2 objects absent in inspected schemas. Direct legacy count query denied. | Agent-executed CHASM:5433 finance_reporting, PostgreSQL 17.12, finance_writer, 26 Nov 2026; no data writes. Existing owners postgres; no schema CREATE for writer; example roles not found. 9,681 jobs/180 classifications observed. Milestone P3-02 and bounded catalogue SQL/results. Local knowledge revision unchanged d47ebb2. | ESTATE-OBSERVED BEHAVIOUR; correct earlier absence claim without asserting migration history or empty legacy data. Migration NO-GO pending transition/owner/backup review. No new lineage or Finance approval. |
| KC-10 | Expected secure database transport remains unverified; actual read-only psql preflight reported ssl=false. Extraction endpoint inspection also confirms automatic publication after extraction, with no stage-only switch. | Same PostgreSQL target/session as KC-09; pg_stat_ssl for own backend only. Endpoint source M ledger.xml at e55f0d6. No live T1 request or enabled endpoint invocation. [Current approval sequence](phase3-controlled-acceptance.md). | Non-TLS observation strengthens SEC-002 for this session only, not server capability or Mule TLS proof. Automatic publication is IMPLEMENTATION EXAMPLE; requires explicit publication authority before invocation. No business sign-off implied. |
| KC-11 | Expected set-payload(write(...)) to give a JSON object; observed it gives a String that the Mule 4.12.4 HTTP listener serialises again (body = JSON string of escaped JSON). Replacing it with ee:transform `output application/json indent=false` returned structured objects with application/json. Supersedes KC-08's open cause. | Local only: Mule EE 4.12.4 (copied runtime), Java 17.0.15, HTTP 1.12.0, DB 1.16.6, 26 Nov 2026; unchanged 295e494 artifact reproduced the defect, then the rebuilt artifact passed 11 runtime checks against a disposable PostgreSQL and loopback HTTPS stub. tests/local_runtime_acceptance.py. No T1 request. | OBSERVED (synthetic, one runtime). Not evidence of T1 behaviour or operational reliability. Candidate reusable Mule pattern only. No financial interpretation. |
| KC-12 | Expected exact decimals through Mule; observed the standard adapter step `output application/java` converts a source decimal (-12345678901234567890.123456789) to double (stored -12345678901234567000). Preserving the raw UTF-8 response text and casting it to jsonb in PostgreSQL kept the exact value. DataWeave `indent=false` bodies are single-line but keep a space after ':'. | Same local runtime/stub as KC-11; synthetic fixtures. The stub does not show how real T1 formats numbers; live decimal transport remains unverified. | OBSERVED negative then positive result for this adapter. Any Mule flow that parses JSON to Java before storing money values is at risk. Not a T1 finding; no financial interpretation. |
| KC-13 | Expected the legacy ledger tables to block or conflict with revised V002; a rehearsal on a disposable database reproducing the discovered legacy state (V001 + design-only V002 from b61f0de, superuser-owned, synthetic rows) showed revised V002/V003 coexist by name and leave legacy definitions, rows, owner and ACLs identical; ops.sync_run needs an ownership move to a dedicated owner; a failed V002 rolls back atomically; the pre-migration pg_dump restores to the baseline. | PostgreSQL 18.6 disposable cluster, tests/test_legacy_transition.py, db/transition/, db/inspection/. REHEARSAL only: real legacy contents, history and dependencies remain unknown pending the DBA inspection. | CANDIDATE transition; not an approved procedure and not a description of the real database. No Finance interpretation. |
| KC-14 | Expected the DBA inspection to show whether the legacy ledger tables hold data; observed three empty tables with no write counters, postgres-owned schemas, PostgreSQL 17.12, Phase 1 data 9,681 jobs/180 classifications/11 runs, no Phase 2/3 objects. Observed (DBA read-only inspection, 26 Nov 2026). Implication for design (candidate): keep the legacy tables, give new objects a non-superuser owner because SECURITY DEFINER functions must not be superuser-owned. Harness lesson (candidate): on Windows, `Start-Process -Wait` waits for a started server's whole process tree and hangs; stop test clusters only by exact data directory. Not approval; Finance acceptance unaffected. |
| KC-15 | Expected an optional typed `[string]$Password = $null` to mean 'no password' so an inherited `PGPASSWORD` would be used; observed (actual backup run on chasm, PowerShell 5.1) it becomes an empty string, and a `$null -ne` test then overrides the inherited password with an empty one. Fix: leave the parameter untyped and override only when `-not [string]::IsNullOrEmpty(...)`. Candidate reusable pattern for any wrapper that passes credentials by environment. Not approval. |
| KC-16 | Expected a restored-copy rehearsal to be reusable evidence; observed on the actual Finance backup (17.12, 806,054-byte dump) that 140 fingerprint keys matched after restore, the full ledger migration produced 16 documented changes, 105 new ledger keys and 52/52 assertions, and restoring the backup reproduced the original including `sync_run` ownership and grants. Candidate migration pattern for City PostgreSQL integrations: dry-run-by-default wrapper that binds the typed target, data directory, exact version, backup hash, approved script-bundle hash, identical-to-backup fingerprint and an idle integration before any change; stop-and-restore rather than automatic rollback. Observed, not an accepted standard. Finance acceptance is separate. |
| KC-17 | Expected the guarded wrapper to carry the rehearsed migration to the real database; observed (operator, 27 Nov 2026 10:28 AWST, PostgreSQL 17.12) every guard passed and P000-P003 succeeded with legacy tables and Phase 1 data preserved, 13 expected fingerprint changes, 105 new ledger keys and 52/52 assertions. Observed on a temporary development database, not a production standard. |
| KC-18 | Expected `db:select` results to release their connection once a target variable is set; observed (live TEST, Mule EE 4.12.x, mule-db-connector 1.16.6) every un-consumed select kept a connection until the flow event ended: about 92 batches / 920 accounts exhausted a 100-connection PostgreSQL 17.12 (SQLState 53300, DB:CONNECTIVITY). Run `c585c00c-0023-419f-bb76-c2aed357b2b6`, baseline `0ad0846`. | Operator-observed 27 Nov 2026; Finance `ledger.xml`. Connector behaviour also read from the 1.16.6 plugin jar descriptor and `javap` of the paging provider (sticky connections; release on `close()` or `FlowListener.onComplete`). Exact Mule runtime build: confirm. [Draft](knowledge-contribution-drafts/OBS-FINANCE-MULE-DB-CURSOR-RETENTION.yaml). | Candidate evidence only; not approved. Vendor-documentation verification still required. |
| KC-19 | Expected a 5-connection pool to bound the problem; observed it only moved failure earlier (10 accounts, 19 balance rows). Run `34944634-dff7-41ed-907e-6ce0db1084af`, commit `343f29c`. | Operator-observed live TEST 27 Nov 2026. | Pool limits bound, but do not cure, retained cursors. |
| KC-20 | Expected `targetValue="#[output application/java --- payload]"` to materialise a select; observed it did not release cursors (same run as KC-19). Cause inferred: the Java output left a lazy iterator unread; no DataWeave internals were inspected. | As KC-19. Inference from outcome plus connector release rules, not proven. | Inference; label as such. |
| KC-21 | Expected full consumption to release connections; observed `read(write(payload,'application/json'),'application/json')` on all eight ledger selects, pool kept at 5, completed a full TEST extraction (32,714 accounts, 206,639 period records, about 59 min 29 s, generation 3, run `9cbf3882-7e90-41df-a0e9-f1ec6d8bfac4`, commit `6437c8b`). | Operator-observed live TEST. One successful run; repeatability, memory cost and other Mule versions not shown. | One-run integration observation; not repeated operational reliability. |
| KC-22 | Operator states period balance rows are cumulative balances rather than movements, and account-level values repeat per period row so must not be summed across them. Existing Power BI cumulative Q1 logic retained. | Operator statement plus the 27 Nov 2026 report migration; no independent Finance confirmation or reconciliation. TEST dashboard totals (Q1 budget $1,146,927.00, actual $1,110,948.53) are not reconciled. | Finance interpretation pending; do not publish as validated accounting semantics. |
| KC-23 | Expected ingestion and reporting access to be separable; observed Power BI connected as `powerbi_finance` (inherits `finance_reader`, host-specific `pg_hba.conf` entry), saw only the two reporting views and refreshed without TechnologyOne authentication. | Operator-observed 27 Nov 2026, PostgreSQL 17.12 on the development host. TLS still unverified (SEC-002). | Development-only; production access and TLS acceptance open. |
| KC-24 | Expected a Data Model RaaS service derived from GL Period Balances Analyser to reproduce the existing paired-ledger snapshot far faster; observed (live TEST, one run, 30 Nov 2026, custom service `COGFinanceLedgerExtractionTest`, chart JOBCHRT2, ledgers 27JLACT and 27JLBUDA, commitments disabled) 206,639 records on both sides, every (ledger, account, period) identity matched, zero duplicate/missing/unexpected, PERIOD = snapshot `source_period`, AMOUNT = `debit - credit` on all 206,639 rows, running sum of AMOUNT (snapshot sequence order) = `balance` on all rows, UNITS = `units1` on all rows; extraction 5,772 ms against about 59 min for the standard extraction. | Operator-run `tools/raas_reconcile.py` (commit 53ee20a and successors), existing session-cookie authentication, read-only PostgreSQL 17.12 reader. Snapshot = published generation 3. T1 TEST version not recorded. | TECHNICAL RECONCILIATION against one existing snapshot; not Finance sign-off, not production approval, not repeated reliability. The service is a candidate source only. |
| KC-25 | Observed RaaS envelope `DataSet` (array), `TotalRecordCount` (integer), `Key` (string), `Messages` (array); an error returns `Messages` without `DataSet` (CPM0014 handled). Twelve fields via Default Display, exact names including the truncated `RECEIVEDPURCHASEORDERCOMMITMEN` and `PURCHASEREQUISITIONCOMMITMENTA`; three configured fields (Commitment Amount 1 Total, Expense Commitment Amount 1 Total, Travel and Expense Commitment Amount 1) cause database execution errors and stay excluded; Enable Commitments stays off. Live run: no contract issues, all 12 fields in every row. | Operator-supplied verification plus live report; same run as KC-24. | Observed contract for this one service; field truncation is a Data Model display property, confirm before generalising. |
| KC-26 | Observed gzip transfer 1,513,877 bytes decoding to 73,949,777 bytes (48.85x) in 5,772 ms. Inference (not tested): the earlier Postman 50 MB rejection is consistent with a decoded size above 50 MB. Memory-conscious Mule options (paging, streamed chunks) are proposals only; no memory measurement was taken. | Live report; MuleSoft documentation read for streaming behaviour (verify on the installed 4.12.4); estate record ECM-REL-011 shows large TechnologyOne payload OOM history. [Design](raas-ingestion-design.md). | Measured transfer sizes; the memory conclusions are unmeasured proposals. |
| KC-27 | Observed all six commitment categories constant across periods for all 32,714 ledger accounts (so repeated account-level values must not be summed across periods); sum of the six equals the snapshot `CommitmentTotal` for 32,688 accounts with **26 exceptions**; no RaaS counterpart for the total while the three Total/Travel fields are excluded. Operator-reported investigation (TEST, 30 Nov 2026): all 26 are active 27JLACT accounts; net difference -$3,558.27; sum of absolute differences $6,858.27; maximum individual difference $1,650.00. Cause not established; recorded for Finance as FIN-09 and left open while technical development continues. The utility's `--investigate-commitments` keeps per-account detail only in the ignored local JSON. | Same run. Snapshot keeps only the account `CommitmentTotal` (no per-category values), so categories are unmapped. | Exceptions open (FIN-09, Finance materiality assessment and acceptance outstanding); no explanation is published. No Finance interpretation of commitments. |
| KC-28 | Reconciliation methodology (reusable, technical): key identity (ledger, account, period) with the period basis chosen by measured overlap; duplicate/missing/unexpected counts; exact Decimal comparison (JSON parsed with Decimal, no floats); several hypotheses for what AMOUNT is, each reporting match rate and residuals, where ranking is explicitly not verification; commitment consistency across periods without cross-period sums; heuristic source-drift vs interface classification; read-only access (psql read-only transaction), authentication isolated in one replaceable class, reports kept in an ignored folder, and refusal to write them inside an unignored work tree. | Repository `tools/` and `tests/test_raas_reconcile.py` (30 offline tests, synthetic data, loopback stub). | Candidate pattern evidence for reconciling any RaaS or API extract against a published snapshot; not an approved standard. |
| KC-29 | Observed RaaS alone cannot populate the existing snapshot contract: missing are separate debit and credit, `balance2`/`debit2`/`credit2`/`units2`, `period_sequence_number` (a key column), external account number and raw components (needed for the job context join), status A/I, chart, account-level balance values and the commitment total. `balance` is derivable only by a running sum. Proposed staging mapping and validation are in the design document. Power BI column usage is unverified (report not in the repository). | Comparison of `finance.v_ledger_history` columns and V002 stage functions with the RaaS field list. [Design](raas-ingestion-design.md). | Gap analysis and a proposal, not an implemented or approved mapping. |
| KC-30 | Expanded RaaS contract (31 fields, TEST, 30 Nov 2026): adds ACCOUNT, ACCOUNTDESCRIPTION, CHARTNAME, LEDGERACCOUNTSTATUS, SECTION, JOB, ACCOUNTTYPE, NATURALACCOUNTCOMPONENT, JOBDESCRIPTION, DIRECTORATE(+DESCRIPTION), PROGRAM(+DESCRIPTION), SUBPROGRAM(+DESCRIPTION), JOBCLASSIFICATION(+DESCRIPTION), AMOUNT2 and UNITS2. A 100-record sample parsed independently showed a consistent structure, unique identities, populated account metadata, no error messages; `TotalRecordCount` stayed 206,639. The utility now compares these with the generation 3 snapshot (exact strings, no trimming or casting, codes kept as strings; position of each component measured against the snapshot array and the ACCOUNT split; status mapping observed not assumed; AMOUNT2 tested against five hypotheses with residuals). Whether the contract removes separate account enumeration, external-account parsing and classification lookups is reported as SUPPORTED_BY_THIS_RUN or NOT_ESTABLISHED per step. | Operator-supplied discovery; utility and 49 offline tests (synthetic) at this milestone. The full 31-field live comparison has NOT been run. Snapshot job context is a publication-time copy of reference data; the reader role cannot read reference tables. [Design](raas-ingestion-design.md). | Design hypothesis plus tooling, not a verified result. No debit, credit or period sequence values are fabricated; they remain unavailable from RaaS. |
| KC-31 | Methodology lessons (technical): (1) once a mapping is established by a live run (AMOUNT = debit minus credit), make it an explicit, named expectation of the next run; otherwise the verdict logic mislabels the known semantics as an interface difference; (2) never overwrite captured evidence: exclusive file creation and a before/after SHA-256 check of the output folder in the runner; (3) synthetic scale test (about 206k rows, 31 fields, about 166 MB JSON) took about 18 s and peaked near 1.34 GB working set in Python, about 8x the JSON, an indicative object-model overhead (not a Mule measurement); (4) on this Windows shell, quoting of multi-line scripts is fragile, so keep patch and generator scripts as files. | Repository `tools/` and tests; scratch measurements local. | Candidate working practice; the memory figure is one synthetic Python observation. |

| KC-32 | Description differences between the 31-field RaaS and the generation 3 job context (TEST, 30 Nov 2026 03:39Z, saved local evidence): 29 job descriptions and 22,932 classification descriptions differ while job number and classification code match on all 32,714 accounts. Within RaaS each job and each classification code has exactly one description (118 codes, 117 distinct descriptions; one description serves two codes), so descriptions are not unique keys. Samples suggest the snapshot holds a short form (`IT`) where RaaS holds the long form, consistent with the publication copying `classification.description` while `full_description` is also stored (hypothesis, untested), and asset-specific job text in the snapshot vs generic RaaS text (candidate: job edited after the reference load, source environment of which is unrecorded). | Local report `recon-20261130-113902` and saved payload (ignored `tmp/`); FIN-10, FIN-11 in the Finance register. | Observation plus hypotheses; cause unresolved; one read-only owner query would test them. |
| KC-33 | Utility scope correction: the label `NO_DIFFERENCE` and exit code 0 overstated a run that still had commitment and description differences. Now `NO_DIFFERENCE_IN_IDENTITY_AND_AMOUNT_SCOPE` states its scope, outstanding exceptions are listed separately, and exit 3 means scope clean with exceptions remaining. General lesson: a verdict label must name the scope it covers. | `tools/raas_reconcile.py`, 54 offline tests. | Candidate working practice. |
| KC-34 | Isolated RaaS ingestion design (implemented, not applied to the shared database): separate schema, TEST-only constraint, append-only chunked staging with per-chunk hash and sequence, account attributes stored once and required identical on every period row, strict JSON type checks (a JSON number where a text code is required is rejected because leading zeros may already be lost), no fabricated fields, constrained `NOT_PROMOTED`, no grant to reporting roles, a read-only database-side comparison returning counts only. 15 disposable-PostgreSQL tests, including a catalogue fingerprint proving V001-V003 objects, grants and constraints unchanged. | `db/migrations/V004__*.sql`, `tests/test_raas_ingestion_postgres.py`. | Verified offline on PostgreSQL 18; not applied to chasm. |
| KC-35 | Mule 4.12 / HTTP connector 1.12.0 (local runtime copy, synthetic data): the requester does not decompress gzip (JSON reader fails at 0x1F), so identity encoding must be requested or a compression module added; the file-store streaming strategy is `ee:repeatable-file-store-stream`; a packaged app loads from `artifact.ast`, so XML edits inside a built jar are ignored unless the AST is removed; packaged XML uses CRLF; a flow that returns only safe error classes and logs nothing needs a debug copy to diagnose. | `tests/local_runtime_raas.py`, `tests/experiments/raas_stream_variants.py`. | Observed on one runtime version; vendor documentation not re-checked for the decompression setting. |
| KC-36 | Memory (local runtime, synthetic): 60,000 rows staged successfully within the installed 1024 MB heap (30 chunks, about 23-27 s); **206,639 rows (about 208 MB decoded) failed with OutOfMemoryError within 1024 MB**. The envelope pass alone left 770-919 MB of old generation in use at 60,000 rows, so the streaming reader may materialise the DataSet (hypothesis). Full-volume memory qualification is outstanding. | `tmp/raas-measurements/` (ignored), design 5A. | Negative result on one design; not TechnologyOne behaviour. |
| KC-37 | **Invalid comparison, recorded as a correction:** the 1024/512/256 MB runs were not different heap sizes. `wrapper-additional.conf` properties and `-Xmx` additions did not override the installed `wrapper.conf` (1024 MB); `jstat` showed about 1,023 MB in use in all three. Lesson: verify the effective JVM limit (`jstat -gc`/`jcmd VM.flags`) before comparing heap settings; edit the private runtime copy's `wrapper.conf`. | Measurement JSON, harness fix. | Corrects an earlier plan, not a finding about Mule memory. |

### Milestone increment, 30 Nov 2026 (RaaS reconciliation)

KC-24..KC-31 are new local rows (sanitised: aggregates only; no account numbers, per-account amounts or credentials). KC-27 now records the operator-reported exception aggregates (FIN-09). Evidence: operator-run live TEST
reconciliation against generation 3, plus offline tests. Nothing published (destination commit/PR NONE). Open: the 26 commitment exceptions (Finance), the full 31-field live comparison, a
second run, ordering/paging behaviour, Power BI column usage, supported authentication, and memory benchmarks.

### Milestone increment, 27 Nov 2026

KC-18..KC-23 are new local register rows. KC-21 resolves the open cursor question; the original failures stay recorded. Evidence status:
operator-reported live TEST observations plus a read of connector 1.16.6 internals; no PROD access; nothing published (destination commit/PR NONE).
Open follow-ups: apply the pattern to `jobs.xml` and `classifications.xml`; verify against current MuleSoft documentation before any pattern claim.

### Phase 3 evidence increment

KC-07..KC-10 are new local register entries with retained milestone evidence, not
new canonical records or approved capabilities. KC-07 supersedes KC-04's historical
“exact deployment untested” status for the identified JAR only; preserve the original
build observation. KC-09 corrects the absent-ledger operator observation while
retaining uncertainty about installation history and table contents. No broad
offline tests or broad source discovery were repeated. No observation-draft or
publication-mechanism duplication was introduced. Canonical publication remains
with the separate knowledge workstream: actually published NONE; destination
commit/PR NONE. The local City repository was read at d47ebb2 and not modified.

## What is strengthened, and what remains unknown

KC-01 refines the earlier chart-discovery chronology; it must not overwrite the
shared discovery record's narrower verified scope without reconciliation. KC-03
adds executable Finance evidence for guarded publication/replay/immutability,
complementing existing reconciliation patterns. It does not make those patterns
approved or the Finance implementation safely generalised. KC-04 corrects the old
scaffold-only status while preserving the package-versus-deployment distinction.
KC-05 is a programme provenance correction, not a new endpoint capability.

Existing API definitions remain the schema authority; no definitions are copied.
Link KC-03 to Ledger/ListAccountsByLedgerName and PeriodBalancesByLedgerName and to
GL Period Balances (`89d4511e-18b3-45a1-acaa-6d3c6fbfd6ef`) / Ledger Account Balances
(`9d48e08b-33cc-4476-843a-9f3ddf13e935`) metadata, retaining the PROD/TEST inventory
fingerprints in [development state](../DEVELOPMENT-STATE.md#evidence-revisions-reuse-these-before-repeating-discovery).
An Analyser column mapping/query join is documented metadata, not a physical FK.
API-to-SQL lineage remains candidate/unverified. Same UUID across environments does
not merge their evidence. No new operational dependency was verified.

Pending targeted tests: actual endpoint permissions/authentication, complete A/I
listing without truncation/security filtering, account identity round trips, empty
responses, batch limits, deployed numeric transport, period semantics and source
cutoff stability. Balance requests document no pagination/year-period filter;
local batch size 10 and bound 100 are safety settings, not measured vendor limits.
The ledger endpoints have not been live-tested in Phase 2. See the
[controlled test procedure](phase2-migration-and-live-tests.md).

## Evidence distinctions for future increments

| Evidence description | How to record it without changing authority |
| --- | --- |
| Documented capability | Existing exported contract plus revision; no permission/execution claim. |
| Observed behaviour | Specific invocation/report, environment, version if known, expected/actual; mark operator-reported or transcribed evidence explicitly. |
| Explicit test | Executed named case, integration revision/date, synthetic/live scope and outcome; a written test plan is not execution evidence. |
| Integration-verified behaviour | Precisely bounded end-to-end path exercised. Here the real local SQL path is verified; the deployed HTTP-to-T1-to-PostgreSQL path is not. |
| Repeated operational reliability | Requires retained multi-run evidence, periods, volume/failure/recovery scope and deployment identity. Not established by rerunning offline tests or one successful endpoint invocation. |

Use the City's existing evidence_class and confidence fields; these descriptions
clarify test scope, not a competing governance scale. Financial interpretation is
separately tracked in [Finance acceptance requirements](finance-acceptance-requirements.md).
Finance sign-off and knowledge publication do not gate independent technical work.

## Controlled publication handoff

Prepared locally under `docs/knowledge-contribution-drafts/`:

- Two content-ready observation drafts (KC-03/KC-04/KC-06); one historical draft
  (KC-01/KC-02) requiring provenance review.
- `repositories.additions.yaml` and `sources.additions.yaml`: proposed additions to
  the existing `sources/repositories.yaml` and `sources/registry.yaml`, not a second registry.
  REPO-T1-FINANCE / SRC-T1-FINANCE-IMPLEMENTATION-20261126 are proposed IDs, not registered facts.

**Actually published: NONE. Destination commit/PR: NONE.** The City local checkout
and shared repository have not been changed. Finance commits have not been pushed.

Publication blockers/actions, for a separately authorised step:

1. Recheck destination main/guidance and duplicate records; reconcile proposed IDs
   and source ownership. Make cited Finance revisions accessible through an authorised
   source-publication route; do not silently push them or substitute latest main.
2. Complete security review and historical provenance decisions. Retain UNKNOWN
   environment/version where evidence is absent; never copy cookies, credentials,
   personal details, confidential values or unrestricted production payloads.
3. Merge registry additions into existing files and observation drafts into
   `learning/observations/`, update its index and appropriate existing system/evidence
   links. Keep confidence/authority limits and Finance interpretation flags intact.
4. Run the destination's repository validators and relevant targeted checks, then
   commit/push a task branch and open the controlled PR. No automatic merge,
   governance promotion, Exchange support declaration or lineage promotion.
5. After publication, append actual destination branch/commit/PR and included row
   IDs here; pending publication never blocks Finance development.

At each subsequent development step, append a stable finding ID and provenance as
soon as material evidence is learned. At each accepted milestone report new findings,
strengthened/corrected knowledge, supporting evidence, ready drafts, actual publication
references and outstanding blockers. Preserve superseded claims with dated corrections.
This register is an incremental contribution queue, not an authoritative API catalogue.
