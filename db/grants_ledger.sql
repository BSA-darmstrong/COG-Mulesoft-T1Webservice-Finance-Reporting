-- Phase 2 + Phase 3 ledger grants ONLY. Apply after V002 and V003, as the dedicated migration owner.
-- Substitute the DBA-confirmed writer/reader roles. Deliberately contains NO Phase 1 grants (the Phase 1 ALL SEQUENCES
-- grant in grants_example.sql would also cover new ops sequences). Do NOT store passwords in SQL scripts.
-- Phase 2: apply only after V002, as the dedicated migration/function owner.
-- No direct table/sequence DML is required for the ledger ingestion path.
GRANT EXECUTE ON FUNCTION
 ops.ledger_begin(uuid,text,text,text,text,integer,integer,numeric,boolean),
 ops.ledger_pending_accounts(uuid,text),ops.ledger_fail(uuid,text),
 stage.ledger_accounts(uuid,text,text,jsonb),stage.ledger_balances(uuid,jsonb,jsonb) TO t1_mule_writer;
-- Reader access to the ledger views is separate and needs its own approval: db/grants_ledger_reader.sql.
-- Function owner must be a dedicated non-login migration owner, not the writer.
-- Verify no inherited/default grants give the writer or reader ledger base-table DML.

-- Phase 3 remediation: apply only after V003, as the same dedicated owner. The writer may
-- validate a staged run and publish an identified, validated run. The writer is deliberately NOT
-- granted finance.ledger_publish itself (it bypasses the validation receipt): only the owner/DBA
-- holds that. The Mule triggers for each step are separately disabled by default.
-- ledger_assert_complete stays internal (no grant).
GRANT EXECUTE ON FUNCTION ops.ledger_stage_validate(uuid),
 finance.ledger_publish_staged(uuid) TO t1_mule_writer;
