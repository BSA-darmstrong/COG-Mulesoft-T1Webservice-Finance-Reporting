# Local PostgreSQL demonstration setup (Windows 11)

Use PostgreSQL **18.6 (x64)** (current stable release 29 Oct 2026), with the
EDB interactive installer including pgAdmin 4 and command-line tools.
The PostgreSQL 19 release candidate should not be used for this demonstration.

## Installer

- Default install path `C:\Program Files\PostgreSQL\18` and data directory.
- Install PostgreSQL Server, pgAdmin 4 and Command Line Tools.
- Windows service automatic; listen on port 5432.
- Set a strong `postgres` administrator password and save it securely.
- Stack Builder is optional; no extensions required.
- Keep `listen_addresses = 'localhost'`; do not open inbound firewall port 5432.
- Review `pg_hba.conf` and use `scram-sha-256`, not `trust`.

## Create database

In pgAdmin, connect to the default **postgres** maintenance database and open
Query Tool. Execute **alone** (not with other statements):

```sql
CREATE DATABASE finance_demo WITH ENCODING 'UTF8' TEMPLATE template0;
```

Refresh Databases, connect Query Tool to `finance_demo` and verify:

```sql
SELECT current_database(), current_user, version();
SHOW server_encoding;
SHOW listen_addresses;
SHOW port;
SHOW password_encryption;
```

If needed, check the authentication configuration file with `SHOW hba_file;`.

## Apply versioned schema

Open **PowerShell** in the project root where `db/migrations` exists.
Use the same PostgreSQL major version of `psql` as the installed server:

```powershell
$psql = 'C:\Program Files\PostgreSQL\18\bin\psql.exe'
& $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -U postgres -d finance_demo -f '.\db\migrations\V001__finance_foundation.sql'
if ($LASTEXITCODE -ne 0) { throw 'V001 failed; inspect output before proceeding.' }
& $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -U postgres -d finance_demo -f '.\db\migrations\V002__future_ledger_grain.sql'
if ($LASTEXITCODE -ne 0) { throw 'V002 failed; inspect output before proceeding.' }
```

The two scripts use transactions. Do not rerun V001 without understanding
existing objects: V001 is a baseline migration, not a repeatable migration.
Avoid saving the `postgres` password in a command or Git-tracked file.

## Create application users and grant privileges

In pgAdmin **Login/Group Roles**, create two login roles with unique passwords:

- `t1_mule_writer`: LOGIN yes; SUPERUSER/CREATEDB/CREATEROLE no.
- `finance_powerbi_reader`: LOGIN yes; SUPERUSER/CREATEDB/CREATEROLE no.

Then in Query Tool connected to `finance_demo` as `postgres` execute:

```sql
REVOKE ALL ON DATABASE finance_demo FROM PUBLIC;
GRANT CONNECT ON DATABASE finance_demo TO t1_mule_writer, finance_powerbi_reader;
```

Apply the grants from the project root:

```powershell
& $psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -U postgres -d finance_demo -f '.\db\grants_example.sql'
if ($LASTEXITCODE -ne 0) { throw 'Role grants failed.' }
```

These are **development-only** role grants for phase-1 tables. Review and extend
privileges when phase-2 ingestion is implemented. Do not give the reader the
`postgres` password or direct access to the staging and audit tables.

## Verify schema / grants

Run as `postgres` in Query Tool connected to `finance_demo`:

```sql
SELECT schema_name FROM information_schema.schemata
 WHERE schema_name IN ('ops','stage','finance') ORDER BY schema_name;
SELECT table_schema, table_name FROM information_schema.tables
 WHERE table_schema IN ('ops','stage','finance') ORDER BY 1,2;
SELECT has_table_privilege('finance_powerbi_reader','finance.v_job','SELECT') AS can_read_view,
       has_table_privilege('finance_powerbi_reader','finance.job_master','INSERT') AS can_write_jobs,
       has_table_privilege('t1_mule_writer','stage.job_master','INSERT') AS writer_can_stage;
SELECT count(*) FROM finance.v_job;
```

Expected: 3 schemas, the project-defined tables and views,
`can_read_view=true`, `can_write_jobs=false`, `writer_can_stage=true`,
and `count(*)=0` until the first successful Mule synchronisation.

Test logging in via pgAdmin with both role credentials or `psql` for proof that
password authentication and scoped privileges work.

## Mule and Power BI

Set runtime properties securely, not in `config.yaml` or Git:
`PG_HOST=127.0.0.1`, `PG_DATABASE=finance_demo`,
`PG_WRITER_USERNAME=t1_mule_writer`, `PG_WRITER_PASSWORD=<secret>`.
Mule uses 5432 from `config.yaml`. Call local `/internal/health` after launch.

Power BI Desktop (on the same computer): Get Data > PostgreSQL database.
Server `127.0.0.1:5432`; Database `finance_demo`; Import mode;
credentials `finance_powerbi_reader`. Browse `finance.v_job` and
`finance.v_job_classification` after the first successful sync.

For other computers, `127.0.0.1` means *their own* computer, not yours.
Do not relax local-only access until the team has approved network and data
access controls. The proof-of-concept should contain only data approved for
storage on the developer workstation.

## Notes

- Versioned migrations contain schema, no real financial records.
- The SQL script was corrected to disambiguate the `status` column in the
  `finance.v_job_quality` view.
- The package has passed *offline structural checks only*. PostgreSQL and Mule
  execution must still be validated on your workstation.
