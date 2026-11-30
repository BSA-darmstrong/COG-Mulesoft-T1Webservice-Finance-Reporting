-- RaaS TEST ingestion grants ONLY. Apply after V004, as the dedicated migration/function owner.
-- Substitute the DBA-confirmed writer role. Do NOT store passwords in SQL scripts.
-- The writer gets USAGE on the schema and EXECUTE on the ingestion functions. NO table, sequence or view privileges.
-- NOTHING in this file is granted to the reporting reader: the raas schema is invisible to Power BI.
-- raas.run_open, raas.text_fields/number_fields and the guard functions stay internal (no grant).
GRANT USAGE ON SCHEMA raas TO t1_mule_writer;
GRANT EXECUTE ON FUNCTION
 raas.run_begin(uuid,text,text,text,text[],integer,integer,numeric,jsonb),
 raas.stage_chunk(uuid,integer,jsonb),
 raas.run_complete(uuid,bigint,text,jsonb,bigint,bigint,text,bigint,jsonb),
 raas.run_fail(uuid,text),
 raas.compare_with_snapshot(uuid,uuid) TO t1_mule_writer;
