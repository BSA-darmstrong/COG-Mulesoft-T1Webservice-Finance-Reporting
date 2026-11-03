# TechnologyOne source contract: job/classification phase

Extracted from Finance PowerBI Reporting project sources (29 October 2026):
`finance_and_job_api_discovery.md`, `TechnologyOne_Integration_Project_Handoff.md`,
verified live response samples `Pasted text(4).txt`, `Pasted text(7).txt`,
`Pasted text(8).txt`, and `technologyone_readglaccount_50_compact.json`.

The larger `technologyone_openapi_reference_pack.zip` is present in the project's
Library but its raw bytes were not available to the file runtime used to build
this project. Thus these source contracts are transcribed from the project
findings and live samples, NOT represented as a freshly validated copy of the
full OpenAPI JSON. Studio schema/runtime validation remains necessary.

| Operation | Request shape | Response shape | Confidence |
|---|---|---|---|
| `SelectionCode/ListSelectionCodeV2` | `Items:[{SelectionType:"JBCLASS",Status:"A"/"I",Search:"",PageNumber:1,PageSize:100}]` | `Items[0].ReadSelectionCodes[]`: SelectionCode, Description, FullDescription, Status | Verified live: 177 active values |
| `ChartAccountGL/ListGlAccounts` | `Items:[{ChartName:"JOBCHRT2",Status:"A"/"I",Search:"",PageNumber:1,PageSize:100}]` | `Items[0].ReadGlAccounts[]`, job-level wildcard entries e.g. `**-10747-****-***` | Verified live for `JOBCHRT2`; full-catalogue coverage still unproven |
| `ChartAccountGL/ReadGlAccount` | `Items:[{ChartName:"JOBCHRT2",AccountNumber:"**-10747-****-***"}]` | `Items[]`: AccountNumberExternal, Description1, Status, SelectionCode4, Messages[] | Verified 50-item compact POST (~10 s) |

Observed chart mask: `NN-NNNNN-NNNN-NNN`. Component 2 = Job.
`SelectionCode4` maps to classification type `JBCLASS` (reporting index 4).
`ListComponents` MUST NOT be used with `JOBCHRT2` (`CHARTS0047`: not CO chart).

The HTTP source adapter uses compact JSON writer `indent:false`, making a
transport string with no unnecessary whitespace. A pretty-formatted 50-item
request previously failed `WEBSVC0020`, whereas a compact equivalent worked.

### Boundaries

* Source retrieval is read-only. Do not call UpdateGlAccount/CreateGlAccount.
* Only `**-<five digits>-****-***` rows are job candidates. Other wildcard
  component records are not treated as jobs.
* Retain active and inactive statuses. Missing jobs are not automatically marked inactive.
* A count-complete `ListGlAccounts` response has NOT yet been established as a
  complete inventory of jobs with zero ledger activity. Reconcile before production reporting.
* Do not assume unattended BasicAuth is enabled just because OpenAPI advertises it.
