from __future__ import annotations

from pathlib import Path

from zendoc.database_reliability import (
    _trusted_identity_boundary_requirements,
    backup_readiness,
    create_sqlite_backup,
    deployment_identity,
    migration_status,
    readiness_report,
    schema_status,
    sqlite_integrity_status,
)
from zendoc.db import get_db
from tests.test_milestone1 import make_app


def test_health_is_liveness_and_ready_checks_database(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()

    live = client.get("/api/v1/health")
    assert live.status_code == 200
    assert live.get_json()["check"] == "liveness"

    ready = client.get("/api/v1/ready")
    assert ready.status_code == 200
    payload = ready.get_json()
    assert payload["status"] == "ready"
    assert payload["database"] == "reachable"
    assert payload["migrations"]["ready"] is True
    assert payload["schema"]["ready"] is True


def test_required_migrations_and_tables_are_present(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        migration = migration_status()
        schema = schema_status()
        assert migration["ready"] is True
        assert migration["missing_migrations"] == []
        assert schema["ready"] is True
        assert schema["missing_tables"] == []


def test_sqlite_quick_check_reports_ok(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        status = sqlite_integrity_status()
        assert status["supported"] is True
        assert status["status"] == "ok"


def test_sqlite_backup_creation_is_consistent_and_non_destructive(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        db = get_db()
        before = db.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
        result = create_sqlite_backup(tmp_path / "backups")
        assert result["status"] == "created"
        backup = Path(result["path"])
        assert backup.exists()
        assert backup.stat().st_size > 0
        after = db.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
        assert after == before


def test_backup_readiness_is_truthful_for_sqlite(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        result = backup_readiness()
        assert result["engine"] == "sqlite"
        assert result["status"] == "READY"
        assert result["database_path_exists"] is True


def test_readiness_fails_when_required_migration_is_missing(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        db = get_db()
        db.execute(
            "DELETE FROM schema_migrations WHERE version='post_submission_concurrency_v1'"
        )
        db.commit()

        report = readiness_report()
        assert report["status"] == "not_ready"
        assert "post_submission_concurrency_v1" in report["migrations"]["missing_migrations"]


def test_owner_database_readiness_endpoint_is_protected(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()

    denied = client.get("/owner/database-readiness")
    assert denied.status_code in {302, 401, 403}


def test_postgres_adapter_returns_ids_for_tenancy_tables():
    from zendoc.postgres_backend import translate_sql

    for table in ("provider_organizations", "organization_locations", "organization_memberships"):
        sql, returns_id = translate_sql(f"INSERT INTO {table} (id) VALUES (?)")
        assert returns_id is True
        assert "RETURNING id" in sql


def test_postgres_adapter_translates_begin_immediate_and_qmark_parameters():
    from zendoc.postgres_backend import translate_sql

    sql, returns_id = translate_sql("BEGIN IMMEDIATE", return_inserted_id=False)
    assert sql.strip().upper() == "BEGIN"
    assert returns_id is False

    sql, _ = translate_sql(
        "SELECT * FROM users WHERE id=? AND email_normalized=?",
        return_inserted_id=False,
    )
    assert "%s" in sql
    assert "?" not in sql


def test_postgres_adapter_escapes_literal_percent_when_binding_parameters():
    from zendoc.postgres_backend import translate_sql

    sql, _ = translate_sql(
        "SELECT COUNT(*) FROM platform_events WHERE created_at>=? "
        "AND (event_type LIKE '%.emergency%' OR action LIKE '%emergency%')",
        return_inserted_id=False,
    )

    assert "created_at>=%s" in sql
    assert "LIKE '%%.emergency%%'" in sql
    assert "LIKE '%%emergency%%'" in sql


def test_postgres_adapter_does_not_double_percent_without_bound_parameters():
    from zendoc.postgres_backend import translate_sql

    sql, _ = translate_sql("SELECT '100%' AS label", return_inserted_id=False)
    assert "100%" in sql
    assert "100%%" not in sql


def test_deployment_identity_uses_render_metadata(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_SERVICE_NAME", "zendoc-production")
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv-test")
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "zendoc-test.onrender.com")
    monkeypatch.setenv("RENDER_GIT_COMMIT", "0123456789abcdef0123456789abcdef01234567")

    identity = deployment_identity()

    assert identity["platform"] == "render"
    assert identity["service_name"] == "zendoc-production"
    assert identity["service_id"] == "srv-test"
    assert identity["external_hostname"] == "zendoc-test.onrender.com"
    assert identity["git_commit"] == "0123456789abcdef0123456789abcdef01234567"
    assert identity["git_commit_short"] == "0123456789ab"


def test_deployment_identity_supports_explicit_oci_metadata(monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("RENDER_SERVICE_NAME", raising=False)
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_HOSTNAME", raising=False)
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    monkeypatch.setenv("ZENDOC_DEPLOYMENT_PLATFORM", "oci")
    monkeypatch.setenv("ZENDOC_SERVICE_NAME", "zendoc")
    monkeypatch.setenv("ZENDOC_EXTERNAL_HOSTNAME", "app.example.test")
    monkeypatch.setenv("ZENDOC_GIT_COMMIT", "abcdef0123456789abcdef0123456789abcdef01")

    identity = deployment_identity()

    assert identity["platform"] == "oci"
    assert identity["service_name"] == "zendoc"
    assert identity["external_hostname"] == "app.example.test"
    assert identity["git_commit"] == "abcdef0123456789abcdef0123456789abcdef01"
    assert identity["git_commit_short"] == "abcdef012345"


def test_explicit_deployment_platform_takes_precedence_over_render_autodetection(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("ZENDOC_DEPLOYMENT_PLATFORM", "oci")

    identity = deployment_identity()

    assert identity["platform"] == "oci"


def test_rls_identity_boundary_rejects_mutable_session_guc_identity():
    requirements = _trusted_identity_boundary_requirements({
        "actor_id_fn": 1,
        "actor_role_fn": 2,
        "api_token_fn": 3,
        "actor_id_source": "SELECT current_setting('zendoc.user_id', true)",
        "actor_role_source": "SELECT current_setting('zendoc.role', true)",
    }, runtime_role="zendoc_runtime")

    assert "signed_assertion_verifier" in requirements
    assert "actor_id_does_not_trust_mutable_guc" in requirements
    assert "actor_role_does_not_trust_mutable_guc" in requirements


def test_rls_identity_boundary_requires_signed_transaction_bound_private_context():
    requirements = _trusted_identity_boundary_requirements({
        "assertion_fn": 99,
        "assertion_security_definer": True,
        "assertion_owner": "zendoc_identity_owner",
        "actor_id_source": "SELECT user_id FROM zendoc_private.actor_context",
        "actor_role_source": "SELECT role FROM zendoc_private.actor_context",
        "assertion_source": (
            "verify hmac(assertion, key); check nonce, expires_at, "
            "pg_backend_pid(), txid_current()"
        ),
    }, runtime_role="zendoc_runtime")

    assert requirements == []
