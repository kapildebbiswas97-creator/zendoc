-- Run once as the database administrator against an explicitly identified
-- non-production database. Set LOGIN credentials only through a secret manager.
DO $roles$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='zendoc_schema_owner') THEN
        EXECUTE 'CREATE ROLE zendoc_schema_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='zendoc_identity_owner') THEN
        EXECUTE 'CREATE ROLE zendoc_identity_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='zendoc_migrator') THEN
        EXECUTE 'CREATE ROLE zendoc_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='zendoc_runtime') THEN
        EXECUTE 'CREATE ROLE zendoc_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
END
$roles$;

GRANT zendoc_schema_owner,zendoc_identity_owner TO zendoc_migrator;
GRANT zendoc_identity_owner TO zendoc_schema_owner;
GRANT USAGE ON SCHEMA public TO zendoc_migrator,zendoc_runtime;
GRANT CREATE ON SCHEMA public TO zendoc_schema_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC,zendoc_runtime,zendoc_migrator;
DO $connect$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO zendoc_migrator,zendoc_runtime', current_database());
END
$connect$;

-- No application-table grants are added here. They remain blocked until the
-- per-table policy map and database-backed RLS tests are approved.
