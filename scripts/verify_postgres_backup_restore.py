#!/usr/bin/env python3
"""Perform a destructive-to-scratch PostgreSQL backup/restore smoke test.

This script NEVER resets the source DATABASE_URL. It requires a second,
explicit scratch database URL and an opt-in reset flag. The restored scratch
schema is removed again by default after verification.

Use a scratch database protected to the same standard as production because the
restore briefly contains a copy of production data.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

def _connect_postgresql(*args, **kwargs):
    """Load psycopg only when the guarded restore drill reaches DB access."""
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL restore verification requires an available psycopg/libpq installation."
        ) from error
    return psycopg.connect(*args, **kwargs)


# Keep validation helpers importable on machines without libpq. Tests/operators
# may inject a connection implementation without making module import connect.
psycopg = SimpleNamespace(connect=_connect_postgresql)

SOURCE_ENV = "DATABASE_URL"
TARGET_ENV = "ZENDOC_BACKUP_VERIFY_DATABASE_URL"
RESET_ENV = "ZENDOC_BACKUP_VERIFY_ALLOW_RESET"
KEEP_ENV = "ZENDOC_BACKUP_VERIFY_KEEP_RESTORE"
SOURCE_REF_ENV = "ZENDOC_EXPECTED_SUPABASE_PROJECT_REF"
TARGET_REF_ENV = "ZENDOC_BACKUP_VERIFY_TARGET_PROJECT_REF"
PRODUCTION_REF_ENV = "ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF"
SYNTHETIC_SOURCE_ENV = "ZENDOC_BACKUP_VERIFY_ALLOW_SYNTHETIC_SOURCE"

CORE_TABLES = (
    "users",
    "appointments",
    "medical_records",
    "health_timeline_events",
    "health_metrics",
)


def _parse_pg_url(value: str, label: str):
    parsed = urlparse(value)
    if parsed.scheme not in {"postgresql", "postgres"}:
        raise RuntimeError(f"{label} must be a PostgreSQL URL.")
    database = unquote((parsed.path or "").lstrip("/"))
    if not parsed.hostname or not database:
        raise RuntimeError(f"{label} must include a host and database name.")
    return parsed, database


def _validate_nonproduction_targets(source_url: str, target_url: str, environ=None):
    """Require explicitly identified, isolated Supabase projects and synthetic source data."""
    env = os.environ if environ is None else environ
    if str(env.get("ZENDOC_DATABASE_ENV") or "").strip().lower() != "nonproduction":
        raise RuntimeError("ZENDOC_DATABASE_ENV must be nonproduction for a backup/restore drill.")
    if str(env.get(SYNTHETIC_SOURCE_ENV) or "").strip().lower() != "true":
        raise RuntimeError(f"{SYNTHETIC_SOURCE_ENV}=true is required; source must contain synthetic test data only.")
    source_ref = str(env.get(SOURCE_REF_ENV) or "").strip()
    target_ref = str(env.get(TARGET_REF_ENV) or "").strip()
    production_ref = str(env.get(PRODUCTION_REF_ENV) or "").strip()
    if not source_ref or not target_ref or not production_ref:
        raise RuntimeError("Set explicit source, scratch, and known production project refs in the operator environment.")
    if source_ref.lower() == production_ref.lower() or target_ref.lower() == production_ref.lower():
        raise RuntimeError("Source and scratch Supabase refs must both differ from the known production ref.")

    for label, raw_url, expected_ref in (
        (SOURCE_ENV, source_url, source_ref),
        (TARGET_ENV, target_url, target_ref),
    ):
        parsed, database = _parse_pg_url(raw_url, label)
        if (parsed.hostname or "").lower() != f"db.{expected_ref}.supabase.co".lower():
            raise RuntimeError(f"{label} must match its explicit non-production Supabase project ref and use a direct host.")
        if parsed.port == 6543 or "pooler.supabase.com" in (parsed.hostname or "").lower():
            raise RuntimeError(f"{label} must use a direct connection for pg_dump/pg_restore.")
        if not any(marker in database.lower() for marker in ("verify", "scratch")):
            raise RuntimeError(f"{label} database name must contain 'verify' or 'scratch'.")


def _pg_env(url: str):
    parsed, database = _parse_pg_url(url, "PostgreSQL URL")
    # pg_dump/pg_restore need only a minimal process environment. Do not pass
    # unrelated ZENDOC admin, SMTP, AI-provider, payment or storage secrets to
    # database utility subprocesses.
    env = {
        key: value
        for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP")
        if (value := os.environ.get(key))
    }
    env.update(
        {
            "PGHOST": parsed.hostname or "",
            "PGPORT": str(parsed.port or 5432),
            "PGDATABASE": database,
            "PGUSER": unquote(parsed.username or ""),
            "PGPASSWORD": unquote(parsed.password or ""),
        }
    )
    query = parse_qs(parsed.query or "")
    if query.get("sslmode"):
        env["PGSSLMODE"] = query["sslmode"][0]
    return env


def _table_count(conn, table: str):
    exists = conn.execute(
        """
        SELECT EXISTS(
          SELECT 1 FROM information_schema.tables
          WHERE table_schema='public' AND table_name=%s
        )
        """,
        (table,),
    ).fetchone()[0]
    if not exists:
        return None
    # table is selected from the fixed CORE_TABLES constant, never user input.
    return conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]


def _reset_scratch(conn):
    conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
    conn.execute("CREATE SCHEMA public")
    conn.commit()


def _assert_scratch_schema_empty(conn):
    row = conn.execute(
        """SELECT EXISTS(
             SELECT 1 FROM pg_class c
             JOIN pg_namespace n ON n.oid=c.relnamespace
             WHERE n.nspname='public'
             UNION ALL
             SELECT 1 FROM pg_proc p
             JOIN pg_namespace n ON n.oid=p.pronamespace
             WHERE n.nspname='public'
             UNION ALL
             SELECT 1 FROM pg_type t
             JOIN pg_namespace n ON n.oid=t.typnamespace
             WHERE n.nspname='public' AND t.typtype IN ('c','d','e','r','m')
           ) AS has_objects"""
    ).fetchone()
    if row and bool(row[0]):
        raise RuntimeError("Scratch public schema is not empty; refusing to drop or overwrite existing objects/data.")


def main() -> int:
    source_url = str(os.environ.get(SOURCE_ENV) or "").strip()
    target_url = str(os.environ.get(TARGET_ENV) or "").strip()
    allow_reset = str(os.environ.get(RESET_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}
    keep_restore = str(os.environ.get(KEEP_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}

    if not source_url or not target_url:
        print(
            f"FAIL: both {SOURCE_ENV} and {TARGET_ENV} are required.",
            file=sys.stderr,
        )
        return 2
    if not allow_reset:
        print(
            f"FAIL: {RESET_ENV}=true is required because the scratch database will be reset.",
            file=sys.stderr,
        )
        return 2

    try:
        _validate_nonproduction_targets(source_url, target_url)
    except RuntimeError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 2

    source_parsed, source_db = _parse_pg_url(source_url, SOURCE_ENV)
    target_parsed, target_db = _parse_pg_url(target_url, TARGET_ENV)
    if (
        source_parsed.hostname == target_parsed.hostname
        and (source_parsed.port or 5432) == (target_parsed.port or 5432)
        and source_db == target_db
    ):
        print("FAIL: source and scratch database resolve to the same database.", file=sys.stderr)
        return 2
    if "verify" not in target_db.lower() and "scratch" not in target_db.lower():
        print(
            "FAIL: scratch database name must contain 'verify' or 'scratch' as an additional safety guard.",
            file=sys.stderr,
        )
        return 2

    pg_dump = shutil.which("pg_dump")
    pg_restore = shutil.which("pg_restore")
    if not pg_dump or not pg_restore:
        print("FAIL: pg_dump and pg_restore must be installed.", file=sys.stderr)
        return 2

    dump_path = None
    target_conn = None
    try:
        with tempfile.NamedTemporaryFile(prefix="zendoc-backup-", suffix=".dump", delete=False) as handle:
            dump_path = Path(handle.name)

        subprocess.run(
            [pg_dump, "--format=custom", "--no-owner", "--no-acl", "--file", str(dump_path)],
            env=_pg_env(source_url),
            check=True,
        )
        if not dump_path.exists() or dump_path.stat().st_size <= 0:
            raise RuntimeError("pg_dump produced an empty backup file.")

        target_conn = psycopg.connect(target_url, autocommit=False)
        _assert_scratch_schema_empty(target_conn)
        _reset_scratch(target_conn)

        subprocess.run(
            [pg_restore, "--no-owner", "--no-acl", "--exit-on-error", "--dbname", target_db, str(dump_path)],
            env=_pg_env(target_url),
            check=True,
        )

        with psycopg.connect(source_url) as source_conn:
            source_counts = {table: _table_count(source_conn, table) for table in CORE_TABLES}
        with psycopg.connect(target_url) as restored_conn:
            restored_counts = {table: _table_count(restored_conn, table) for table in CORE_TABLES}
            restored_conn.execute("SELECT 1").fetchone()

        if source_counts != restored_counts:
            raise RuntimeError(
                f"Restored core-table counts do not match source: source={source_counts}, restored={restored_counts}"
            )

        print("PASS: PostgreSQL pg_dump -> scratch pg_restore -> core count verification succeeded.")
        print("Verified table counts:", source_counts)
        print(
            "This proves one backup/restore cycle. Also verify your hosting provider's scheduled backup/PITR "
            "retention before setting ZENDOC_BACKUP_VERIFIED=true."
        )
        return 0
    except Exception as exc:
        print(f"FAIL: backup/restore verification failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if target_conn is not None:
            try:
                if not keep_restore:
                    _reset_scratch(target_conn)
            finally:
                target_conn.close()
        if dump_path is not None:
            dump_path.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
