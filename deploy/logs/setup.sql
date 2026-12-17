-- The logs database (tracker row 115). Run by pd_logs_db_setup (scripts/nuc/lib/logs-db.sh)
-- on every deploy, as the server's superuser, connected to `postgres`; safe to repeat.
-- The caller sets writer_pw, reader_pw and pruner_pw (\set) before this file.
--
-- Apart from the app's database: not in the nightly backup (which dumps $POSTGRES_DB
-- only), and each role can do one job. Fluent Bit inserts, the admin panel reads, the
-- nightly prune deletes.
\set ON_ERROR_STOP on

SELECT 'CREATE DATABASE perfectday_logs'
 WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'perfectday_logs')\gexec

SELECT format('CREATE ROLE %I LOGIN', r)
  FROM unnest(ARRAY['pd_log_writer', 'pd_log_reader', 'pd_log_pruner']) AS r
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r)\gexec

-- Passwords follow app.env every time, so changing one there and redeploying takes.
ALTER ROLE pd_log_writer WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'writer_pw';
ALTER ROLE pd_log_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'reader_pw';
ALTER ROLE pd_log_pruner WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pruner_pw';

REVOKE ALL ON DATABASE perfectday_logs FROM PUBLIC;
GRANT CONNECT ON DATABASE perfectday_logs TO pd_log_writer, pd_log_reader, pd_log_pruner;

\connect perfectday_logs

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO pd_log_writer, pd_log_reader, pd_log_pruner;
-- Fluent Bit's pgsql output runs CREATE TABLE IF NOT EXISTS at every start, which
-- PostgreSQL refuses without CREATE on the schema even when the table exists. The
-- table below stays the superuser's, so the writer still can't read or delete it.
GRANT CREATE ON SCHEMA public TO pd_log_writer;

-- The layout Fluent Bit's pgsql output writes: tag, time (UTC, no zone), data (the record).
CREATE TABLE IF NOT EXISTS log_lines (
    tag  TEXT,
    time TIMESTAMP WITHOUT TIME ZONE,
    data JSONB
);
CREATE INDEX IF NOT EXISTS log_lines_time ON log_lines (time);
CREATE INDEX IF NOT EXISTS log_lines_severity_time ON log_lines ((data->>'severity'), time);
CREATE INDEX IF NOT EXISTS log_lines_service_time ON log_lines ((data->>'service'), time);

REVOKE ALL ON log_lines FROM PUBLIC;
GRANT INSERT ON log_lines TO pd_log_writer;
GRANT SELECT ON log_lines TO pd_log_reader;
GRANT SELECT, DELETE ON log_lines TO pd_log_pruner;
