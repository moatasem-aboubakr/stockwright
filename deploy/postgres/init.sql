-- Stockwright database bootstrap (ARCHITECTURE §4, roles).
--
-- Run as a superuser while connected to the application database. Safe to re-run: roles are created when
-- missing and their attributes and passwords are (re)applied. Inputs are session settings, so the script is
-- plain SQL that psql (deploy/postgres/init.sh) and the test suite (tests/conftest.py) execute identically:
--
--   SELECT set_config('stockwright.owner_password', '<owner password>', false);
--   SELECT set_config('stockwright.api_password', '<api password>', false);
--
-- Roles:
--   stockwright_owner  LOGIN. Owns the database and the public schema; runs Alembic migrations.
--   stockwright_app    NOLOGIN group. Holds DML grants (applied by the migrations); never owner, never BYPASSRLS.
--   stockwright_api    LOGIN role used by the API and worker processes; inherits stockwright_app.
--
-- Caution: ALTER ROLE ... PASSWORD sends the password in the statement text; keep log_statement off while
-- running this script.

DO $bootstrap$
DECLARE
    owner_password text := current_setting('stockwright.owner_password', true);
    api_password   text := current_setting('stockwright.api_password', true);
BEGIN
    IF coalesce(owner_password, '') = '' OR coalesce(api_password, '') = '' THEN
        RAISE EXCEPTION 'set stockwright.owner_password and stockwright.api_password before running init.sql';
    END IF;

    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'stockwright_owner') THEN
        CREATE ROLE stockwright_owner;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'stockwright_app') THEN
        CREATE ROLE stockwright_app;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'stockwright_api') THEN
        CREATE ROLE stockwright_api;
    END IF;

    EXECUTE format(
        'ALTER ROLE stockwright_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS '
        'PASSWORD %L',
        owner_password
    );
    ALTER ROLE stockwright_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    EXECUTE format(
        'ALTER ROLE stockwright_api LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS '
        'PASSWORD %L',
        api_password
    );

    -- Inherit the group's privileges, but forbid SET ROLE to it (PostgreSQL 16+ grant options).
    GRANT stockwright_app TO stockwright_api WITH INHERIT TRUE, SET FALSE;

    EXECUTE format('ALTER DATABASE %I OWNER TO stockwright_owner', current_database());
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO stockwright_app', current_database());
END
$bootstrap$;

ALTER SCHEMA public OWNER TO stockwright_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO stockwright_app;
