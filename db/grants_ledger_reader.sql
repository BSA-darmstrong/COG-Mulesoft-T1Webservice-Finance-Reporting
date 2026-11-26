-- Ledger reporting views for the read-only reader role. SEPARATELY APPROVED. Apply only after V002/V003 and after
-- db/transition/P002_dba_create_reader_role.sql, as the dedicated migration owner (the owner of the views).
-- Substitute the reader role name if the DBA chose another (default proposal: finance_reader).
GRANT SELECT ON finance.v_ledger_current, finance.v_ledger_history TO finance_reader;
