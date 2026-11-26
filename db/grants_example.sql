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

-- Phase 2: apply only after V002, as the dedicated migration/function owner.
-- No direct table/sequence DML is required for the ledger ingestion path.
GRANT EXECUTE ON FUNCTION
 ops.ledger_begin(uuid,text,text,text,text,integer,integer,numeric,boolean),
 ops.ledger_pending_accounts(uuid,text),ops.ledger_fail(uuid,text),
 stage.ledger_accounts(uuid,text,text,jsonb),stage.ledger_balances(uuid,jsonb,jsonb) TO t1_mule_writer;
GRANT SELECT ON finance.v_ledger_current,finance.v_ledger_history TO finance_powerbi_reader;
-- Function owner must be a dedicated non-login migration owner, not the writer.
-- Verify no inherited/default grants give the writer or reader ledger base-table DML.

-- Phase 3 remediation: apply only after V003, as the same dedicated owner. The writer may
-- validate a staged run and publish an identified, validated run. The writer is deliberately NOT
-- granted finance.ledger_publish itself (it bypasses the validation receipt): only the owner/DBA
-- holds that. The Mule triggers for each step are separately disabled by default.
-- ledger_assert_complete stays internal (no grant).
GRANT EXECUTE ON FUNCTION ops.ledger_stage_validate(uuid),
 finance.ledger_publish_staged(uuid) TO t1_mule_writer;
