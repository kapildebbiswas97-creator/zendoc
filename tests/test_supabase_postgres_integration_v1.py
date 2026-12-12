from __future__ import annotations

import sys
import types
import copy
from pathlib import Path
from contextlib import contextmanager

import pytest

from zendoc.database_migrations import (
    MigrationError,
    apply_migrations,
    discover_migrations,
    migration_plan,
    rollback_migration,
)
from zendoc.postgres_backend import (
    PostgreSQLConnection,
    connect_postgresql,
    create_postgresql_pool,
    normalize_transaction_pooler_url,
    translate_sql,
)
from scripts.database_schema_inventory import InventoryError, collect_inventory, verify_nonproduction_target


class FakeStatus:
    def __init__(self, name):
        self.name = name


class FakeCursor:
    rowcount = 1

    def fetchone(self):
        return {"id": 9, "user_id": 7, "role": "patient"}

    def fetchall(self):
        return [self.fetchone()]


class FakeInfo:
    transaction_status = 0


class FakeConnection:
    def __init__(self):
        self.info = FakeInfo()
        self.closed = False
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, tuple(params or ())))
        if sql.strip().upper().startswith(("COMMIT", "ROLLBACK")):
            self.info.transaction_status = 0
        else:
            self.info.transaction_status = FakeStatus("INTRANS")
        return FakeCursor()

    def rollback(self):
        self.calls.append(("ROLLBACK", ()))
        self.info.transaction_status = 0

    def commit(self):
        self.calls.append(("COMMIT", ()))
        self.info.transaction_status = 0


class FakePool:
    def __init__(self):
        self.connection = FakeConnection()
        self.returned = []

    def getconn(self, timeout):
        assert timeout >= 1
        return self.connection

    def putconn(self, connection):
        self.returned.append(connection)


def test_supabase_transaction_pooler_url_requires_tls_and_preserves_options():
    url = normalize_transaction_pooler_url(
        "postgresql://postgres.ref@aws-0-us-east-1.pooler.supabase.com:6543/postgres?application_name=zendoc",
        require_ssl=False,
    )
    assert "sslmode=require" in url
    assert "application_name=zendoc" in url
    assert "aws-0-us-east-1.pooler.supabase.com" in url


def test_supabase_pooler_refuses_explicit_tls_disable():
    with pytest.raises(ValueError, match="TLS is required"):
        normalize_transaction_pooler_url(
            "postgresql://postgres.ref@aws.pooler.supabase.com:6543/postgres?sslmode=disable"
        )


def test_local_uri_can_opt_out_of_forced_ssl_only_when_not_supabase():
    assert normalize_transaction_pooler_url(
        "postgresql://zendoc@localhost/zendoc?sslmode=disable", require_ssl=False
    ).endswith("sslmode=disable")


def test_pool_creation_uses_bounded_settings_and_disables_prepared_statements(monkeypatch):
    captured = {}

    class StubPool:
        check_connection = staticmethod(lambda conn: None)

        def __init__(self, **kwargs):
            captured.update(kwargs)

    psycopg = types.ModuleType("psycopg")
    psycopg.__path__ = []
    rows = types.ModuleType("psycopg.rows")
    rows.dict_row = object()
    pool_module = types.ModuleType("psycopg_pool")
    pool_module.ConnectionPool = StubPool
    monkeypatch.setitem(sys.modules, "psycopg", psycopg)
    monkeypatch.setitem(sys.modules, "psycopg.rows", rows)
    monkeypatch.setitem(sys.modules, "psycopg_pool", pool_module)

    create_postgresql_pool("postgresql://user:pw@localhost/zendoc", max_size=100, require_ssl=False)
    assert captured["max_size"] == 8
    assert captured["min_size"] == 0
    assert captured["timeout"] == 3
    assert captured["kwargs"]["connect_timeout"] == 10
    assert captured["kwargs"]["prepare_threshold"] is None
    assert captured["open"] is True


def test_connection_context_is_transaction_local_and_returned_to_pool():
    pool = FakePool()
    db = connect_postgresql(
        "postgresql://not-used/zendoc",
        pool=pool,
        statement_timeout_ms=12000,
        lock_timeout_ms=2500,
        idle_transaction_timeout_ms=7000,
    )
    db.set_request_identity(7, "patient")
    db.execute("SELECT 1")
    settings_calls = [call for call in pool.connection.calls if "set_config" in call[0]]
    assert settings_calls
    assert settings_calls[0][1] == ("12000", "2500", "7000")
    assert "zendoc.user_id" not in settings_calls[0][0]
    assert "zendoc.role" not in settings_calls[0][0]
    db.commit()
    db.execute("SELECT 2")
    assert sum("set_config" in call[0] for call in pool.connection.calls) == 2
    db.close()
    assert pool.returned == [pool.connection]
    assert pool.connection.info.transaction_status == 0


def test_connection_rejects_invalid_actor_context_and_releases_transaction():
    pool = FakePool()
    db = PostgreSQLConnection(pool.connection, pool)
    with pytest.raises(ValueError):
        db.set_request_identity(7, "unknown_role")
    db.execute("SELECT 1")
    db.close()
    assert pool.connection.calls[-1][0] == "ROLLBACK"
    assert pool.returned == [pool.connection]


def test_connection_binds_hmac_actor_assertion_without_mutable_guc(monkeypatch):
    import hashlib
    import hmac
    import json

    pool = FakePool()
    db = PostgreSQLConnection(
        pool.connection, pool, actor_context_enabled=True,
        actor_hmac_key=bytes(range(32)), actor_key_id="unit-test",
    )
    db.set_request_identity(7, "patient")
    calls = pool.connection.calls
    binder = next(call for call in calls if "bind_actor_assertion" in call[0])
    payload, signature = binder[1]
    assert hmac.compare_digest(signature, hmac.new(bytes(range(32)), payload, hashlib.sha256).digest())
    assert json.loads(payload)["actor_id"] == 7
    assert "zendoc.user_id" not in " ".join(sql for sql, _ in calls)
    assert "zendoc.role" not in " ".join(sql for sql, _ in calls)


def test_connection_requires_key_before_enabling_signed_actor_context():
    pool = FakePool()
    with pytest.raises(RuntimeError, match="key is unavailable"):
        PostgreSQLConnection(pool.connection, pool, actor_context_enabled=True)


def test_connection_failure_returns_safe_message_without_uri():
    class FailingPool:
        def getconn(self, timeout):
            raise TimeoutError("internal pool detail")

    with pytest.raises(RuntimeError, match="could not provide a healthy connection") as error:
        connect_postgresql("postgresql://secret:never-print@localhost/db", pool=FailingPool())
    assert "never-print" not in str(error.value)


def test_identity_token_function_query_is_parameterized():
    sql, _ = translate_sql(
        "SELECT user_id, role FROM zendoc_private.resolve_api_token(?, ?)",
        return_inserted_id=False,
    )
    assert sql.endswith("resolve_api_token(%s, %s)")


def test_identity_migration_is_paired_and_non_cascading():
    migration_dir = Path(__file__).parents[1] / "zendoc" / "migrations"
    migrations = discover_migrations(migration_dir)
    assert [item.version for item in migrations] == ["0000", "0001", "0002", "0003", "0004", "0005", "0006"]
    assert "SECURITY DEFINER" in migrations[1].up_sql
    assert "REVOKE ALL" in migrations[1].up_sql
    assert "DROP SCHEMA zendoc_private CASCADE" not in migrations[1].down_sql.upper()
    assert "ENABLE ROW LEVEL SECURITY" not in migrations[2].up_sql
    assert "FORCE ROW LEVEL SECURITY" not in migrations[2].up_sql
    assert "direct_upload_intents" in migrations[3].up_sql
    assert "diagnostic_bookings" in migrations[3].up_sql
    assert "refusing rollback" in migrations[3].down_sql
    assert "SECURITY DEFINER" in migrations[4].up_sql
    assert "HMAC(" in migrations[4].up_sql.upper()
    assert "agent_task_events" in migrations[5].up_sql
    assert "public.vector" in migrations[6].up_sql


def test_migration_discovery_rejects_missing_down_file(tmp_path):
    (tmp_path / "V0002__unsafe.up.sql").write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(MigrationError, match="missing rollback"):
        discover_migrations(tmp_path)


class FakeMigrationConnection:
    def __init__(self):
        self.has_ledger = False
        self.applied = {}
        self.executed_scripts = []
        self.fail_on = None

    @contextmanager
    def transaction(self):
        snapshot = (self.has_ledger, copy.deepcopy(self.applied), list(self.executed_scripts))
        try:
            yield self
        except Exception:
            self.has_ledger, self.applied, self.executed_scripts = snapshot
            raise

    def execute(self, sql, params=()):
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("simulated interrupted migration")
        if "to_regclass" in sql:
            return types.SimpleNamespace(fetchone=lambda: {"name": "ledger" if self.has_ledger else None})
        if "information_schema.columns" in sql:
            rows = [
                {"table_name": table, "column_name": column}
                for table, column in {
                    ("users", "id"), ("users", "role"), ("users", "active"),
                    ("api_tokens", "user_id"), ("api_tokens", "token_hash"),
                    ("api_tokens", "token_type"), ("api_tokens", "revoked_at"),
                }
            ]
            return types.SimpleNamespace(fetchall=lambda: rows)
        if "current_user" in sql and "member_schema_owner" in sql:
            return types.SimpleNamespace(fetchone=lambda: {
                "rolname": "zendoc_migrator", "rolcanlogin": True, "rolsuper": False,
                "rolbypassrls": False, "rolcreatedb": False, "rolcreaterole": False,
                "rolinherit": False, "member_schema_owner": True, "member_identity_owner": True,
            })
        if "rolname IN ('zendoc_schema_owner','zendoc_identity_owner')" in sql:
            return types.SimpleNamespace(fetchall=lambda: [
                {"rolname": name, "rolcanlogin": False, "rolsuper": False,
                 "rolbypassrls": False, "rolcreatedb": False, "rolcreaterole": False}
                for name in ("zendoc_schema_owner", "zendoc_identity_owner")
            ])
        if "pg_has_role('zendoc_runtime'" in sql:
            return types.SimpleNamespace(fetchone=lambda: {
                "oid": 42, "rolcanlogin": True, "rolsuper": False,
                "rolbypassrls": False, "rolcreatedb": False, "rolcreaterole": False,
                "rolinherit": False, "can_own_schema": False, "can_own_identity": False,
            })
        if "FROM pg_roles" in sql:
            return types.SimpleNamespace(fetchone=lambda: {
                "oid": 42, "rolcanlogin": True, "rolsuper": False, "rolbypassrls": False,
            })
        if "owned_count" in sql:
            return types.SimpleNamespace(fetchone=lambda: {"owned_count": 0})
        if "SELECT version, checksum" in sql:
            rows = [{"version": key, "checksum": value} for key, value in sorted(self.applied.items())]
            return types.SimpleNamespace(fetchall=lambda: rows)
        if sql.startswith("CREATE TABLE IF NOT EXISTS public.zendoc_schema_migrations"):
            self.has_ledger = True
        elif sql.startswith("INSERT INTO public.zendoc_schema_migrations"):
            assert "%s" in sql and "?" not in sql
            self.applied[str(params[0])] = str(params[2])
        elif sql.startswith("DELETE FROM public.zendoc_schema_migrations"):
            assert "%s" in sql and "?" not in sql
            self.applied.pop(str(params[0]), None)
        elif any(marker in sql for marker in (
            "CREATE TABLE public.", "DROP TABLE public.",
            "CREATE SCHEMA zendoc_private", "DROP SCHEMA zendoc_private",
        )):
            self.executed_scripts.append(sql)
        return types.SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])


def test_versioned_migration_apply_and_rollback_are_explicit_and_reversible():
    connection = FakeMigrationConnection()
    plan = migration_plan(connection)
    assert plan["pending"] == ["0000", "0001", "0002", "0003", "0004", "0005", "0006"]
    applied = apply_migrations(connection)
    assert applied["applied_now"] == ["0000", "0001", "0002", "0003", "0004", "0005", "0006"]
    assert applied["safe_to_apply"] is True
    assert connection.executed_scripts and "CREATE TABLE public.users" in connection.executed_scripts[0]
    for version in ("0006", "0005", "0004", "0003"):
        rollback_migration(connection, version)
    rolled_back_test_table = rollback_migration(connection, "0002")
    assert rolled_back_test_table["rolled_back"] == "0002"
    rolled_back_identity = rollback_migration(connection, "0001")
    rollback_migration(connection, "0000")
    assert rolled_back_identity["rolled_back"] == "0001"
    assert not connection.applied
    assert any("DROP SCHEMA zendoc_private;" in item for item in connection.executed_scripts)


def test_repeated_migration_apply_is_idempotent():
    connection = FakeMigrationConnection()
    apply_migrations(connection)
    repeated = apply_migrations(connection)
    assert repeated["applied_now"] == []
    assert repeated["applied"] == ["0000", "0001", "0002", "0003", "0004", "0005", "0006"]


def test_interrupted_migration_rolls_back_ddl_and_ledger_write():
    connection = FakeMigrationConnection()
    connection.fail_on = "CREATE TABLE public.zendoc_persistence_verification"
    with pytest.raises(MigrationError, match="0002 failed and was rolled back"):
        apply_migrations(connection)
    migrations = {item.version: item for item in discover_migrations()}
    assert connection.applied == {"0000": migrations["0000"].checksum, "0001": migrations["0001"].checksum}
    assert all("CREATE TABLE public.zendoc_persistence_verification" not in sql for sql in connection.executed_scripts)


def test_applied_checksum_mismatch_refuses_apply_and_rollback():
    connection = FakeMigrationConnection()
    apply_migrations(connection)
    connection.applied["0001"] = "not-the-current-checksum"
    with pytest.raises(MigrationError, match="history drift"):
        apply_migrations(connection)
    with pytest.raises(MigrationError, match="Checksum mismatch"):
        rollback_migration(connection, "0001")
    assert "0001" in connection.applied


def test_rollback_refuses_to_skip_a_later_applied_migration():
    connection = FakeMigrationConnection()
    apply_migrations(connection)
    rollback_migration(connection, "0006")
    before = dict(connection.applied)
    with pytest.raises(MigrationError, match="out-of-order rollback"):
        rollback_migration(connection, "0001")
    assert connection.applied == before


def test_failed_rollback_preserves_migration_ledger():
    connection = FakeMigrationConnection()
    apply_migrations(connection)
    for version in ("0006", "0005", "0004", "0003"):
        rollback_migration(connection, version)
    before = dict(connection.applied)
    connection.fail_on = "DROP TABLE public.zendoc_persistence_verification"
    with pytest.raises(MigrationError, match="Rollback of 0002 failed and was rolled back"):
        rollback_migration(connection, "0002")
    assert connection.applied == before


class InventoryConnection:
    def __init__(self, database_name="zendoc_verify"):
        self.database_name = database_name
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append(sql)
        if "current_database()" in sql:
            return types.SimpleNamespace(fetchone=lambda: {
                "database_name": self.database_name,
                "schema_name": "public",
                "server_version": "17",
            })
        return types.SimpleNamespace(fetchone=lambda: None)


def test_schema_inventory_guard_requires_explicit_nonproduction_project_and_db():
    conn = InventoryConnection()
    result = verify_nonproduction_target(
        conn,
        "postgresql://postgres@db.projectref.supabase.co:5432/postgres",
        {
            "ZENDOC_DATABASE_ENV": "nonproduction",
            "ZENDOC_EXPECTED_SUPABASE_PROJECT_REF": "projectref",
            "ZENDOC_EXPECTED_DATABASE_NAME": "zendoc_verify",
            "ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF": "productionref",
        },
    )
    assert result["project_ref_verified"] is True
    assert "BEGIN READ ONLY" in conn.calls[0]


def test_schema_inventory_guard_rejects_missing_or_mismatched_target():
    conn = InventoryConnection()
    env = {
        "ZENDOC_DATABASE_ENV": "nonproduction",
        "ZENDOC_EXPECTED_SUPABASE_PROJECT_REF": "otherref",
        "ZENDOC_EXPECTED_DATABASE_NAME": "zendoc_verify",
        "ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF": "productionref",
    }
    with pytest.raises(InventoryError, match="project ref"):
        verify_nonproduction_target(
            conn,
            "postgresql://postgres@db.projectref.supabase.co:5432/postgres",
            env,
        )
    assert conn.calls == []


def test_schema_inventory_guard_requires_separate_known_production_ref():
    conn = InventoryConnection()
    env = {
        "ZENDOC_DATABASE_ENV": "nonproduction",
        "ZENDOC_EXPECTED_SUPABASE_PROJECT_REF": "productionref",
        "ZENDOC_EXPECTED_DATABASE_NAME": "zendoc_verify",
        "ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF": "productionref",
    }
    with pytest.raises(InventoryError, match="marked as production"):
        verify_nonproduction_target(
            conn,
            "postgresql://postgres@db.productionref.supabase.co:5432/postgres",
            env,
        )
    assert conn.calls == []


def test_schema_inventory_refuses_explicit_production_environment_without_querying():
    conn = InventoryConnection()
    with pytest.raises(InventoryError, match="nonproduction"):
        verify_nonproduction_target(
            conn,
            "postgresql://postgres@db.projectref.supabase.co:5432/postgres",
            {
                "ZENDOC_DATABASE_ENV": "production",
                "ZENDOC_EXPECTED_SUPABASE_PROJECT_REF": "projectref",
                "ZENDOC_EXPECTED_DATABASE_NAME": "zendoc_verify",
                "ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF": "productionref",
            },
        )
    assert conn.calls == []


def test_schema_inventory_reads_catalogs_only_without_application_rows():
    class CatalogConnection:
        def __init__(self):
            self.calls = []

        def execute(self, sql, params=()):
            self.calls.append(sql)
            if "to_regclass" in sql:
                return types.SimpleNamespace(fetchone=lambda: {
                    "legacy_ledger": None,
                    "versioned_ledger": None,
                })
            return types.SimpleNamespace(fetchall=lambda: [])

    connection = CatalogConnection()
    inventory = collect_inventory(connection)
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in connection.calls)
    assert all("FROM PUBLIC." not in sql.upper() for sql in connection.calls)
    assert inventory["tables"] == []
