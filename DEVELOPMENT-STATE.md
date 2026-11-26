# Finance integration development state

Updated: 26 November 2026 (Australia/Perth). Scope: Phase 1 baseline acceptance.

## Accepted baseline and scope

- Starting baseline: `main`, `b61f0de2031d8901aa38f6ce97d714e7e0c8a900`.
- Runtime recovery commit: `9942beb432718a2dd9f57dcd1bcd16a10e7d51a4` (selects Mule Enterprise 4.12.4).
- Phase 1 acceptance commit: `f31f7c5c854f08ace6aa4bc7f5e7e68a9f1fa670`.
  Later documentation clarifications do not change the packaged baseline.
  Commits remain local pending review.
- Preserve compact JSON serialisation directly into the UTF-8 HTTP body and the
  working DataWeave `matches(...)` job-pattern implementation.
- Remove the leading DataWeave blank line and temporary classification request
  logger. Restore a complete INFO-level Log4j configuration with Console appender;
  HTTP wire logging is not enabled by this application configuration.
- Preserve the launch configurations' external settings reference. No secrets,
  ignored IDE settings or generated artifacts belong in these commits.
- No ledger synchronisation is implemented. V002 is unchanged and must not be
  applied. No migrations, PostgreSQL writes or live TechnologyOne calls were
  performed during this acceptance work. The City knowledge repository is unchanged.

The user accepted the knowledge-driven financial source assessment and proposed
ledger architecture as the basis for subsequent Phase 2 work. Finance owns financial
accuracy, business interpretation and formal business acceptance. Finance input,
reporting-rule confirmation and financial reconciliation sign-off are not
prerequisites for technical development or testing. Business Systems owns source
retrieval completeness, source-to-target integrity, API-contract implementation,
staging/publication reliability, traceability, immutable snapshots and technical
correctness of transformations/calculations.

Unconfirmed semantics require preserved source values, explicit assumptions and
configurable business transformations where practical. Do not silently exclude,
reinterpret or modify financial values. Track Finance questions and eventual UAT
in [Finance acceptance requirements](docs/finance-acceptance-requirements.md).
Financial sign-off gates formal business acceptance and operational reliance.
This clarification does not authorise Phase 2 implementation or establish a
verified API-to-database mapping, supported Exchange asset or production approval.

## Operational evidence supplied by the operator

As at 26 November 2026; these checks were not repeated during acceptance:

- Java 17 and Maven 3.9.9 operational; application operational after runtime recovery.
- `/internal/health`: HTTP 200, status UP, database REACHABLE.
- `/internal/test/t1-session`: successful tests with and without a temporary session.
  The no-session contract is HTTP 400 with no upstream call; a supplied valid
  session exercises one read-only JBCLASS request.
- PostgreSQL CHASM:5433, database `finance_reporting`: 9,681 jobs and
  180 classifications. Ledger tables are absent.
- Counts demonstrate the observed local state, not independently reconciled source
  completeness. Do not compare 180 total classifications to the older 177-active
  observation without matching status and date scope.

The local recovery report `finance-runtime-recovery-20261126-110239/recovery-test-report.txt`
(in the operator's temporary directory) separately records isolated runtime startup,
restart and controlled shutdown, followed by approved installation of 4.12.4.
That report's recovery test did not deploy Finance; application/DB observations
above are later operator-supplied evidence. The replacement licence remains an
**evaluation licence expiring 26 December 2026**; recovery does not establish an
enduring commercial development entitlement.

## Acceptance verification

- `python -B -m unittest discover -s tests -v`: **8/8 PASS** on 26 November 2026.
- `mvn clean package`: **BUILD SUCCESS**, exit 0; 17.311 seconds;
  completed 26 November 2026 at 13:05:20 AWST. Artifact:
  `target/technologyone-finance-sync-0.1.0-SNAPSHOT-mule-application.jar`.
  SHA-256: `5e05cfacf69462afed374d0bceb2d01696d0c3b40e1e6006dc284e42fb44f267`.
- Log4j root/appender-reference/no-DEBUG structural checks, launch-reference
  validation and `git diff --check`: PASS. V002 and ignored settings unchanged.
- Build warnings: user `.m2/settings.xml` has an unrecognised `server` element;
  duplicate framework modules; unconsumed stream validation skipped; loopback
  admin HTTP listener flagged as insecure. No build failure or deployment occurred.
- Build output selected a **4.13.0 packaging framework** while ACB `app.runtime`
  selects **4.12.4**. Packaging success does not certify exact 4.12.4 runtime
  compatibility; confirm deployment on that runtime before operational acceptance.
- Maven reported no Java test sources; the eight Python tests were run separately.
- Structural tests and packaging do not establish deployed DataWeave behaviour,
  live TechnologyOne permissions, source completeness or PostgreSQL rollback.
- No new live acceptance test or synchronisation was authorised in this milestone.

## Evidence revisions: reuse these before repeating discovery

Canonical local City knowledge: `C:/Dev/MuleWorkspace/city-integration-knowledge`.
Shared repository: `https://github.com/COG-Business-Systems/city-integration-knowledge`.
Local extraction: `C:/Dev/EdgeSnippets/T1DataExtraction`.

| Evidence | Exact revision/fingerprint | Scope and retrieval |
| --- | --- | --- |
| Shared City knowledge `main` inspected during assessment | `bb4b4364ac40738bd139b410d0e756e04ba38c71` | Read AI-START-HERE, ai/navigation, catalogues, relevant standards/ADRs; API harvest is under `harvested/technologyone/`. |
| Local City knowledge checkout inspected | `d47ebb2ec39ed98bc3c68b9963125c6872da82db` | Reconciled API package and capability-discovery routing under `vendors/technologyone/`; uncommitted import material is not assumed published. |
| Extraction repository code revision | `c876faced00f059bc6dc511bfb4be023023089ee` | Generated/ignored outputs need their own hashes; a code commit does not version those outputs. |
| PROD metadata inventory | SHA-256 `fb98865bea5d66eac01cdbf7d1507b1edc494bfe66af26032bbbdcf9f71aee10` | `derived/inventory/inventory.json`; dataSources/6 GL Period Balances, /7 General Ledger Chart Accounts, /9 SelectionCode. |
| Accepted TEST inventory | SHA-256 `e45b1b257850b707ad3d1c322228786275dde8d84d75533407c778e2a111948a` | `derived/t1test-security-audit-acceptance-2026-11-18/test-inventory/inventory.json`; /dataSources/12 GL Period Balances, /13 Ledger Account Balances. Acceptance receipt is `acceptance-validation.json` in its parent directory. |
| Accepted TEST relationships | SHA-256 `405c18637670da060c886be70f11d48220a4cf0aa05b2489d23aad069d69e8e2` | Same acceptance directory, `relationships/catalogue-relationships.json`; 19 declarative relationships, zero verified operational dependencies. |
| Accepted TEST reporting handover | SHA-256 `3ec9364b171c0edefc82363aa6327b11181e580f671928a803b8907d08189faf` | `derived/t1test-catalogue-scale-2026-11-18/reporting-handover.json`; 94 accepted definitions. Quarantined/pending records are excluded. |

These are assessment-time versions, not a claim that current remote main will
remain unchanged. Keep TEST and PROD provenance separate even when UUIDs match.
Accepted extraction metadata means accepted capture/derivation, not approval of
an architecture or verification of API execution. Analyser joins are query
configuration, not proven database foreign keys. API/column similarities remain
candidates until controlled comparison verifies them.

Targeted source contracts already inspected at the shared revision:
`harvested/technologyone/openapi/specs/ledger/{listaccountsbyledgername,
periodbalancesbyledgername,readaccountbyledgername,listledgers,
fundsavailablebyledgername}.openapi.json`, plus
`chartaccountgl/listglaccounts.openapi.json` and
`calendar/getcalendarperiodsbyeffectivedate.openapi.json` under the same specs root.
Also consult `harvested/technologyone/verified-finance-job-discovery.md`.

Relevant local metadata already inspected:

- PROD GL Period Balances: UUID `89d4511e-18b3-45a1-acaa-6d3c6fbfd6ef`,
  version `2411.12.0.286.0`; 1,383 fields, 97 joins, two parameters.
  PBAL joins ledger accounts by ledger plus the account criterion in join 14;
  period control maps period to `GLF_LDG_CTL_PSEQ.SEQNBR`.
- PROD General Ledger Chart Accounts: UUID `2d7c2a0d-f306-48af-b85f-64cce67588c7`,
  version `2411.12.0.96.0`; 217 fields, seven joins, one parameter.
- PROD SelectionCode: UUID `d2ef17db-9652-4ae6-9754-b88ff433b507`,
  version `2411.12.0.128.0`; dictionary key is selection type plus code.
- TEST Ledger Account Balances: UUID `9d48e08b-33cc-4476-843a-9f3ddf13e935`,
  version `2411.12.0.286.0`; Custom Read definition references
  `F1GLF_MAX_PBAL_VW` and calculated displayed amounts. It is not an evidenced
  bulk period-history API.
- GL chart `SELN_TYPE4_CODE`, ledger description `SELN_CODE4`, and transaction
  classification contexts must not be equated solely by field-name similarity.
- Known chart observation: JOBCHRT2 is GL, component 2 is Job, reporting index 4
  is JBCLASS. Do not repeat the known-invalid ListComponents(JOBCHRT2) test.

## Separate programme issue: KNOWLEDGE-001

**Open: shared/local catalogue coverage and routing discrepancy.** At the
assessment revisions, shared `harvested/technologyone/` contains 239 configured
services and 218 documented operations; local `vendors/technologyone/` contains
236 documented services and 249 operations across the same 239 configured
services. Shared navigation and Financials catalogue records also lag the harvest.
A newer repository commit does not guarantee a more complete evidence package.

Programme follow-up: knowledge maintainers should reconcile package provenance,
paths, indexes and navigation through a separately reviewed change. Do not copy
local generated extraction outputs into shared knowledge or assume publication.
No knowledge-repository edits, reharvesting or remote pushes are part of this task.

## Outstanding operational and correctness risks

- **OPS-001: evaluation licence expires 26 December 2026.** Operator must confirm
  a durable supported development licensing mechanism before expiry.
- **SEC-001: ignored local IDE settings contain a literal DB password in JVM
  arguments.** No value is reproduced here. Git exclusion does not prevent
  process/diagnostic exposure. An approved protected mechanism and independent
  rotation remain outstanding; personal T1 cookies are development-only.
- **SEC-002: PostgreSQL connection lacks explicit verified TLS configuration.**
  Production authentication, networking and least-privilege acceptance remain open.
- **DATA-001: source completeness remains unproven**, especially zero-activity
  jobs; do not deactivate missing records or turn missing balance rows into zero.
- **DATA-002: Phase 1 thresholds are safety floors, not reconciliation.** Retry
  attempts are not individually DB-audited; retained staging needs a retention policy.
- **STATE-001: existing publication locks serialize publication but do not ensure
  extraction freshness ordering.** Phase 2 must reject stale publication and keep
  immutable facts and reporting classifications.
- **TEST-001: offline tests are structural/fixture checks, not Mule/MUnit or DB
  integration coverage.** Controlled deployment and failure checks remain necessary.

## Accepted Phase 2 plan: pending separate authorisation

1. Establish evidenced 27JLACT/27JLBUDA source identities and ledger-to-chart/year/
   calendar metadata. Preserve unresolved values/mappings explicitly; proceed with
   source-preserving development and technical testing while Finance questions
   remain open in the separate acceptance register.
2. Verify internal/external identity round trips, A/I and zero-balance completeness,
   opening/adjustment periods, cumulative-vs-movement semantics and amount sets.
3. Retain ledger enumeration plus bounded compact batched period balances. The
   inspected ledger APIs have no pagination fields or documented batch maximum;
   balance requests return periods without a requested year/period filter.
4. Amend V002 before any migration: explicit ledger/year scope, run-keyed staging,
   account manifests, immutable account-period snapshots, frozen/pinned dimensions,
   paired actual/budget publication, stale-run rejection, audit and view-only grants.
5. Implement only job actuals and amended budgets using the existing adapter and
   transactional publication approach. Preserve source amount sets and signs.
   Keep provisional derived calculations explicit and business rules configurable
   where practical; test technical calculations independently of Finance approval.
6. Test identity correlation, omissions/duplicates, precision, replay, partial runs,
   rollback, stale publication, historical immutability and database permissions.
   Source-to-target reconciliation is Business Systems' responsibility. Finance
   separately reconciles business reporting outcomes through UAT; its sign-off
   does not gate technical development, testing or authorised technical loads.

No alternative inspected has an evidenced Finance bulk balance contract that
justifies replacing this approach. Further harvesting is warranted only for a
material demonstrated gap. Commitments, general-ledger ingestion, Power BI
redesign and scheduling are outside the current milestone.

## Technical blockers versus Finance acceptance

A missing usable source contract or authorised source access, an unresolved
identity that prevents deterministic mapping, or failed integrity/completeness
checks can block the affected live test or publication. They do not automatically
block independent development or mock testing. Never label an unsafe/incomplete
extract technically accepted merely because business acceptance is deferred.

Open sign conventions, expenditure exclusions, classification interpretation,
report comparisons and Finance tolerances are Finance acceptance requirements,
not development blockers. Preserve raw values and document provisional mappings.
Current Phase 2 inactivity is an authorisation/scope boundary, not a Finance gate.

## Operator acceptance checks

- Review both local commits and confirm no push until reviewed.
- Confirm ACB selects 4.12.4 and the built artifact can deploy with the existing
  local configuration. Check startup for Log4j configuration/appender errors and
  confirm INFO output without HTTP wire/body logging or secrets.
- If performing a separately authorised post-deployment smoke test, repeat health
  and the missing-session rejection check. A valid-session test contacts T1 and
  must remain separately authorised; no synchronisation is required here.
- Confirm licence follow-up, secret/TLS ownership and the separate knowledge
  reconciliation issue before proceeding toward shared/production environments.
