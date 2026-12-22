-- The performance collector's database role (tracker row 81). Run by the deploy on every
-- update, as the server's superuser, connected to `postgres`; safe to repeat. The caller
-- sets monitor_pw (\set) before this file.
--
-- pd_monitor reads the server's statistics views through the built-in pg_monitor role,
-- for the collector's PostgreSQL exporter (deploy/telemetry/config.alloy). It owns
-- nothing and is granted no table: it can't read a diary.
\set ON_ERROR_STOP on

SELECT 'CREATE ROLE pd_monitor LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pd_monitor')\gexec

-- The password follows app.env every time, so changing it there and redeploying takes.
-- A few connections at most: the exporter needs one.
ALTER ROLE pd_monitor WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT CONNECTION LIMIT 3 PASSWORD :'monitor_pw';
SELECT 'GRANT pg_monitor TO pd_monitor'
 WHERE NOT pg_has_role('pd_monitor', 'pg_monitor', 'MEMBER')\gexec
