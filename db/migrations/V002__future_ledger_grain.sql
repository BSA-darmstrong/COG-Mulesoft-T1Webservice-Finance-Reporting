-- Design-only foundation for phase 2; no Mule load flow is enabled yet.
-- Grain: one distinct ledger account per ledger, and one period per account.
BEGIN;
CREATE TABLE IF NOT EXISTS finance.ledger_account (
    ledger_name text NOT NULL,
    account_number_internal text NOT NULL,
    account_number_external text,
    chart_name text,
    job_number text,
    natural_account text,
    function_code text,
    status text CHECK (status IN ('A','I')),
    last_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_run_id uuid REFERENCES ops.sync_run(run_id),
    PRIMARY KEY (ledger_name, account_number_internal)
);
CREATE INDEX IF NOT EXISTS ledger_account_job_idx ON finance.ledger_account (job_number, ledger_name);

CREATE TABLE IF NOT EXISTS finance.ledger_period_balance (
    ledger_name text NOT NULL,
    account_number_internal text NOT NULL,
    financial_year smallint NOT NULL,
    period_sequence_number integer NOT NULL,
    source_period text,
    -- TechnologyOne Balance is cumulative at a point in time, NOT a period movement.
    cumulative_balance numeric(20,4),
    debit numeric(20,4),
    credit numeric(20,4),
    units1 numeric(20,4),
    units2 numeric(20,4),
    as_at timestamptz NOT NULL,
    last_run_id uuid REFERENCES ops.sync_run(run_id),
    PRIMARY KEY (ledger_name, account_number_internal, financial_year, period_sequence_number),
    FOREIGN KEY (ledger_name,account_number_internal)
      REFERENCES finance.ledger_account(ledger_name,account_number_internal)
);
CREATE INDEX IF NOT EXISTS ledger_period_balance_year_idx
  ON finance.ledger_period_balance (financial_year, period_sequence_number);

-- Commitments are time-varying; don't overwrite historical outstanding values.
CREATE TABLE IF NOT EXISTS finance.commitment_snapshot (
    as_at timestamptz NOT NULL,
    ledger_name text NOT NULL,
    account_number_internal text NOT NULL,
    amount numeric(20,4) NOT NULL,
    source_context text,
    PRIMARY KEY (as_at, ledger_name, account_number_internal),
    FOREIGN KEY (ledger_name,account_number_internal)
      REFERENCES finance.ledger_account(ledger_name,account_number_internal)
);
COMMIT;
