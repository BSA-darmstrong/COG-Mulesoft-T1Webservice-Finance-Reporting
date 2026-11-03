-- Substitute roles provisioned by your DBA. Do NOT store passwords in SQL scripts.
-- Example: dedicated ETL role has no DDL permissions; Power BI is read only.
GRANT USAGE ON SCHEMA ops, stage, finance TO t1_mule_writer;
GRANT SELECT, INSERT, UPDATE ON ops.sync_run TO t1_mule_writer;
GRANT SELECT, INSERT ON ops.sync_attempt TO t1_mule_writer;
GRANT SELECT ON ops.sync_policy TO t1_mule_writer;
GRANT SELECT, INSERT, UPDATE ON stage.classification, stage.job_candidate, stage.job_master TO t1_mule_writer;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA ops TO t1_mule_writer;
GRANT SELECT, INSERT, UPDATE ON finance.classification, finance.job_master TO t1_mule_writer;
GRANT EXECUTE ON FUNCTION finance.publish_classifications(uuid), finance.publish_jobs(uuid) TO t1_mule_writer;
GRANT USAGE ON SCHEMA finance TO finance_powerbi_reader;
GRANT SELECT ON finance.v_job, finance.v_job_classification, finance.v_job_quality TO finance_powerbi_reader;
-- For stricter least privilege, avoid granting underlying finance base tables to Power BI.
