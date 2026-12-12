"""Read-only inventory of a guarded, explicitly identified non-production database."""
from __future__ import annotations

import json
import os
import sys
from urllib.parse import unquote, urlsplit


class InventoryError(RuntimeError):
    pass


def verify_nonproduction_target(connection, database_url: str, environ=None, *, allow_pooler=False) -> dict:
    env = os.environ if environ is None else environ
    if str(env.get("ZENDOC_DATABASE_ENV") or "").strip().lower() != "nonproduction":
        raise InventoryError("Set ZENDOC_DATABASE_ENV=nonproduction for this explicitly isolated target.")
    expected_ref = str(env.get("ZENDOC_EXPECTED_SUPABASE_PROJECT_REF") or "").strip()
    expected_db = str(env.get("ZENDOC_EXPECTED_DATABASE_NAME") or "").strip()
    production_ref = str(env.get("ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF") or "").strip()
    if not expected_ref or not expected_db or not production_ref:
        raise InventoryError(
            "Set expected project/database and the known production project ref; values are never printed."
        )
    if expected_ref.lower() == production_ref.lower():
        raise InventoryError("Expected Supabase project ref is marked as production; refusing this target.")
    parsed = urlsplit(str(database_url or ""))
    if parsed.scheme not in {"postgres", "postgresql", "postgresql+psycopg"} or not parsed.hostname:
        raise InventoryError("DATABASE_URL must be a PostgreSQL URI.")
    direct_project_match = parsed.hostname.lower() == f"db.{expected_ref}.supabase.co".lower()
    username = unquote(parsed.username or "")
    pooler_project_match = (
        parsed.hostname.lower().endswith(".pooler.supabase.com")
        and username.endswith("." + expected_ref)
    )
    project_in_uri = direct_project_match or pooler_project_match
    if not project_in_uri:
        raise InventoryError("DATABASE_URL does not match the explicitly expected Supabase project ref.")
    if direct_project_match and parsed.hostname.lower() == f"db.{production_ref}.supabase.co".lower():
        raise InventoryError("Refusing the configured production Supabase project.")
    is_pooler = parsed.port == 6543 or (parsed.hostname or "").endswith(".pooler.supabase.com")
    if is_pooler and not allow_pooler:
        raise InventoryError("Use the Supabase direct connection for schema inventory/migrations, not a pooler.")
    connection.execute("BEGIN READ ONLY")
    row = connection.execute(
        "SELECT current_database() AS database_name, current_schema() AS schema_name, "
        "current_setting('server_version') AS server_version"
    ).fetchone()
    actual_db = str(row["database_name"])
    if actual_db != expected_db:
        raise InventoryError("Connected database does not match ZENDOC_EXPECTED_DATABASE_NAME.")
    return {
        "database_name": actual_db,
        "schema_name": str(row["schema_name"]),
        "server_version": str(row["server_version"]),
        "project_ref_verified": True,
        "connection_mode": "pooler" if is_pooler else "direct",
    }


def collect_inventory(connection) -> dict:
    """Collect PostgreSQL catalogs only; never select application-table rows."""
    tables = connection.execute(
        """SELECT n.nspname AS schema_name, c.relname AS table_name,
                  c.relrowsecurity AS rls_enabled, c.relforcerowsecurity AS rls_forced
           FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE c.relkind IN ('r','p') AND n.nspname NOT IN ('pg_catalog','information_schema')
           ORDER BY n.nspname,c.relname"""
    ).fetchall()
    columns = connection.execute(
        """SELECT table_schema, table_name, column_name, data_type, is_nullable,
                  column_default, ordinal_position
           FROM information_schema.columns
           WHERE table_schema NOT IN ('pg_catalog','information_schema')
           ORDER BY table_schema, table_name, ordinal_position"""
    ).fetchall()
    constraints = connection.execute(
        """SELECT tc.table_schema, tc.table_name, tc.constraint_name, tc.constraint_type,
                  pg_get_constraintdef(pc.oid) AS definition
           FROM information_schema.table_constraints tc
           JOIN pg_namespace pn ON pn.nspname=tc.table_schema
           JOIN pg_class pc ON pc.relnamespace=pn.oid AND pc.relname=tc.table_name
           JOIN pg_constraint con ON con.conrelid=pc.oid AND con.conname=tc.constraint_name
           ORDER BY tc.table_schema,tc.table_name,tc.constraint_name"""
    ).fetchall()
    indexes = connection.execute(
        """SELECT schemaname AS schema_name, tablename AS table_name, indexname, indexdef
           FROM pg_indexes WHERE schemaname NOT IN ('pg_catalog','information_schema')
           ORDER BY schemaname,tablename,indexname"""
    ).fetchall()
    policies = connection.execute(
        """SELECT schemaname AS schema_name, tablename AS table_name, policyname,
                  permissive, roles, cmd, qual, with_check
           FROM pg_policies ORDER BY schemaname,tablename,policyname"""
    ).fetchall()
    migration_ledger = connection.execute(
        """SELECT to_regclass('public.schema_migrations') AS legacy_ledger,
                  to_regclass('public.zendoc_schema_migrations') AS versioned_ledger"""
    ).fetchone()
    legacy_history = []
    if migration_ledger["legacy_ledger"]:
        legacy_history = connection.execute(
            "SELECT version, applied_at FROM public.schema_migrations ORDER BY version"
        ).fetchall()
    versioned_history = []
    if migration_ledger["versioned_ledger"]:
        versioned_history = connection.execute(
            "SELECT version, name, checksum, applied_at FROM public.zendoc_schema_migrations ORDER BY version"
        ).fetchall()

    def serial(rows):
        return [dict(row) for row in rows]

    return {
        "tables": serial(tables),
        "columns": serial(columns),
        "constraints": serial(constraints),
        "indexes": serial(indexes),
        "policies": serial(policies),
        "migration_ledger": {
            **dict(migration_ledger),
            "legacy_versions": serial(legacy_history),
            "versioned_versions": serial(versioned_history),
        },
    }


def main() -> int:
    database_url = str(os.environ.get("ZENDOC_SCHEMA_INVENTORY_DATABASE_URL") or "").strip()
    if not database_url:
        print("BLOCKED: set ZENDOC_SCHEMA_INVENTORY_DATABASE_URL in the secure non-production operator environment.", file=sys.stderr)
        return 2
    try:
        import psycopg

        with psycopg.connect(database_url, connect_timeout=10, sslmode="require", prepare_threshold=None) as conn:
            identity = verify_nonproduction_target(conn, database_url)
            inventory = collect_inventory(conn)
            conn.rollback()
        print(json.dumps({"target": identity, "inventory": inventory}, indent=2, default=str))
        return 0
    except Exception as error:
        print(f"FAILED: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
