"""Synthetic CRUD, rollback, concurrent pool and RLS checks for a non-prod Supabase DB.

The tool writes only to the dedicated zendoc_persistence_verification table
introduced by V0002. It refuses production-labelled targets and never prints
connection strings, credentials, or stored test values.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts.database_schema_inventory import InventoryError, verify_nonproduction_target
from zendoc.postgres_backend import connect_postgresql, create_postgresql_pool


TABLE = "zendoc_persistence_verification"


class VerificationError(RuntimeError):
    pass


def _actors(run_id: str) -> tuple[int, int]:
    digest = hashlib.sha256(run_id.encode("utf-8")).digest()
    first = 8_000_000_000_000_000_000 + int.from_bytes(digest[:6], "big")
    return first, first + 1


def _set_actor(db, actor_id: int | None):
    if actor_id is None:
        db.set_request_identity(None)
    else:
        db.set_request_identity(actor_id, "patient")


def _with_db(pool, callback):
    db = connect_postgresql("<configured-runtime-url>", pool=pool, pool_timeout=3)
    try:
        return callback(db)
    finally:
        db.close()


def _verify_target(database_url: str, environ=None) -> dict:
    import psycopg

    with psycopg.connect(
        database_url,
        connect_timeout=10,
        sslmode="require",
        prepare_threshold=None,
    ) as conn:
        return verify_nonproduction_target(conn, database_url, environ, allow_pooler=True)


def _verify_runtime_role(pool):
    def check(db):
        row = db.execute(
            "SELECT r.rolname,r.rolsuper,r.rolbypassrls "
            "FROM pg_roles r WHERE r.rolname=current_user"
        ).fetchone()
        table = db.execute(
            """SELECT c.relrowsecurity,c.relforcerowsecurity,
                      c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) AS owned
               FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='public' AND c.relname=?""",
            (TABLE,),
        ).fetchone()
        if not row or row["rolsuper"] or row["rolbypassrls"]:
            raise VerificationError("Runtime database role is missing or bypasses RLS.")
        if not table or not table["relrowsecurity"] or not table["relforcerowsecurity"] or table["owned"]:
            raise VerificationError("Synthetic verification table is not FORCE RLS under a non-owner runtime role.")
        return {"runtime_role": str(row["rolname"]), "rls_table_ready": True}

    return _with_db(pool, check)


def _write_sentinel(pool, run_id: str, actor_id: int, key: str, value: str):
    def write(db):
        _set_actor(db, actor_id)
        db.execute(
            f"INSERT INTO public.{TABLE}(owner_id,run_id,test_key,test_value) VALUES (?,?,?,?)",
            (actor_id, run_id, key, value),
        )
        db.commit()

    _with_db(pool, write)


def _check_sentinel(pool, run_id: str, actor_id: int, key: str) -> bool:
    def check(db):
        _set_actor(db, actor_id)
        row = db.execute(
            f"SELECT test_value FROM public.{TABLE} WHERE run_id=? AND test_key=?",
            (run_id, key),
        ).fetchone()
        db.commit()
        return bool(row)

    return _with_db(pool, check)


def create_verification_run(pool, run_id: str) -> dict:
    actor_a, actor_b = _actors(run_id)
    sentinel_value = uuid.uuid4().hex
    _write_sentinel(pool, run_id, actor_a, "restart-a", sentinel_value)
    _write_sentinel(pool, run_id, actor_b, "restart-b", uuid.uuid4().hex)

    def exercise_crud(db):
        _set_actor(db, actor_a)
        db.execute(
            f"INSERT INTO public.{TABLE}(owner_id,run_id,test_key,test_value) VALUES (?,?,?,?)",
            (actor_a, run_id, "crud", "created"),
        )
        db.commit()
        _set_actor(db, actor_a)
        row = db.execute(
            f"SELECT test_value FROM public.{TABLE} WHERE run_id=? AND test_key='crud'",
            (run_id,),
        ).fetchone()
        if not row or row["test_value"] != "created":
            raise VerificationError("RLS owner read after create failed.")
        db.execute(
            f"UPDATE public.{TABLE} SET test_value=? WHERE run_id=? AND test_key='crud'",
            ("updated", run_id),
        )
        db.commit()

        _set_actor(db, actor_b)
        hidden = db.execute(
            f"SELECT test_value FROM public.{TABLE} WHERE run_id=? AND test_key='crud'",
            (run_id,),
        ).fetchone()
        changed = db.execute(
            f"UPDATE public.{TABLE} SET test_value=? WHERE run_id=? AND test_key='crud'",
            ("cross-user-write", run_id),
        )
        if hidden is not None or int(changed.rowcount) != 0:
            raise VerificationError("Cross-user read or update was not denied by RLS.")
        db.commit()

        _set_actor(db, None)
        anonymous = db.execute(
            f"SELECT test_value FROM public.{TABLE} WHERE run_id=? AND test_key='crud'",
            (run_id,),
        ).fetchone()
        if anonymous is not None:
            raise VerificationError("Missing identity received a row under RLS.")
        db.commit()

        _set_actor(db, actor_a)
        db.execute(
            f"INSERT INTO public.{TABLE}(owner_id,run_id,test_key,test_value) VALUES (?,?,?,?)",
            (actor_a, run_id, "rollback", "uncommitted"),
        )
        db.rollback()
        _set_actor(db, actor_a)
        rolled_back = db.execute(
            f"SELECT test_value FROM public.{TABLE} WHERE run_id=? AND test_key='rollback'",
            (run_id,),
        ).fetchone()
        if rolled_back is not None:
            raise VerificationError("Transaction rollback left an inserted row behind.")
        db.commit()

        _set_actor(db, actor_a)
        deleted = db.execute(
            f"DELETE FROM public.{TABLE} WHERE run_id=? AND test_key='crud'",
            (run_id,),
        )
        db.commit()
        if int(deleted.rowcount) != 1:
            raise VerificationError("Owner delete did not remove its synthetic CRUD row.")

    _with_db(pool, exercise_crud)

    def concurrent_read(actor_id, key):
        return _check_sentinel(pool, run_id, actor_id, key)

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(
            lambda args: concurrent_read(*args),
            ((actor_a, "restart-a"), (actor_b, "restart-b")),
        ))
    if outcomes != [True, True]:
        raise VerificationError("Concurrent pooled identity reads did not remain isolated.")
    return {"run_id": run_id, "crud": "passed", "rollback": "passed", "concurrency": "passed", "rls": "passed"}


def verify_after_restart(pool, run_id: str) -> dict:
    actor_a, actor_b = _actors(run_id)
    present = (
        _check_sentinel(pool, run_id, actor_a, "restart-a")
        and _check_sentinel(pool, run_id, actor_b, "restart-b")
    )
    if not present:
        raise VerificationError("Synthetic persistence sentinel did not survive the separate process run.")
    return {"run_id": run_id, "restart_persistence": "passed"}


def cleanup_run(pool, run_id: str) -> dict:
    actor_a, actor_b = _actors(run_id)
    deleted_count = 0
    for actor_id in (actor_a, actor_b):
        def delete(db):
            _set_actor(db, actor_id)
            cursor = db.execute(f"DELETE FROM public.{TABLE} WHERE run_id=?", (run_id,))
            db.commit()
            return int(cursor.rowcount or 0)

        deleted_count += _with_db(pool, delete)
    return {"run_id": run_id, "synthetic_rows_removed": deleted_count}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--create", action="store_true", help="Run synthetic CRUD/RLS/concurrency and retain restart sentinels.")
    modes.add_argument("--verify-run-id", help="Read sentinels left by --create after a separate app/process restart.")
    modes.add_argument("--cleanup-run-id", help="Remove only synthetic rows owned by this verification run.")
    args = parser.parse_args(argv)

    database_url = str(os.environ.get("DATABASE_URL") or "").strip()
    if not database_url:
        print("BLOCKED: set DATABASE_URL to a non-production runtime pooler URI in the secure environment.", file=sys.stderr)
        return 2
    run_id = str(args.verify_run_id or args.cleanup_run_id or uuid.uuid4().hex)
    try:
        target = _verify_target(database_url)
        pool = create_postgresql_pool(
            database_url,
            max_size=4,
            timeout=3,
            connect_timeout=10,
            statement_timeout_ms=15000,
            lock_timeout_ms=5000,
            idle_transaction_timeout_ms=10000,
            require_ssl=True,
        )
        try:
            role = _verify_runtime_role(pool)
            if args.create:
                result = create_verification_run(pool, run_id)
            elif args.verify_run_id:
                result = verify_after_restart(pool, run_id)
            else:
                result = cleanup_run(pool, run_id)
            print({"target": target, **role, **result})
        finally:
            pool.close()
        return 0
    except (InventoryError, VerificationError, RuntimeError, ValueError) as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"FAILED: verification encountered {type(error).__name__}.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
