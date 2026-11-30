# DP Monitoring (TEST) - preliminary Power BI project

Open `DPMonitoring.pbip` in Power BI Desktop (developer mode / PBIR + TMDL; enable "Power BI Project (.pbip) save option" and "Store reports using enhanced metadata format (PBIR)" preview features if prompted).
Source: PostgreSQL `chasm:5433` / `finance_reporting`, schema `dp_monitoring`, five `v_*` views, Import mode. Server and database are model parameters (`ServerName`, `DatabaseName`).
No credentials are stored. On first refresh choose **Database** authentication and sign in as `powerbi_finance`. PostgreSQL SSL is disabled on this instance (SEC-002); if the connector insists on encryption, untick "Encrypt connections" in the credential dialog.

Pages: DP Overview, Failure Analysis, Outstanding Jobs. All figures are DAX measures over the views (no hardcoded values).
- Views already expose only the latest batch per snapshot kind, so refreshes never double count older imports.
- Every page shows the data banner: TEST DATA, source environment, each snapshot reference time labelled INFERRED (latest observed activity, not the actual capture time) or operator-supplied, import time, and "age at query/refresh" (minutes between the reference time and the moment the data was last refreshed, not live age).
- `batch_id` (uuid) and `time_quality_flags` (text[]) are deliberately not imported.
- Success rate = C / (C + F); CA is reported separately and excluded. Candidate stale = outstanding, not started, scheduled time <= reference time (unverified, not a failure).
- Server null is shown as "(not recorded)". "Process" in the failure charts is the job type.
- Outstanding data covers jobs created today only. The finished snapshot reference time is inferred, not captured.
