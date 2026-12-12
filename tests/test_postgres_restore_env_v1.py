from scripts import verify_postgres_backup_restore


def test_restore_drill_pg_environment_excludes_unrelated_zendoc_secrets(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("ZENDOC_ADMIN_PASSWORD", "admin-secret")
    monkeypatch.setenv("ZENDOC_SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setenv("ZENDOC_AI_API_KEY", "ai-secret")
    monkeypatch.setenv("ZENDOC_S3_SECRET_ACCESS_KEY", "storage-secret")
    monkeypatch.setenv("DATABASE_URL", "must-not-be-inherited")

    env = verify_postgres_backup_restore._pg_env(
        "postgresql://zendoc_user:p%40ss@db.internal:5432/zendoc_verify?sslmode=require"
    )

    assert env["PATH"] == "/usr/bin"
    assert env["PGHOST"] == "db.internal"
    assert env["PGPORT"] == "5432"
    assert env["PGDATABASE"] == "zendoc_verify"
    assert env["PGUSER"] == "zendoc_user"
    assert env["PGPASSWORD"] == "p@ss"
    assert env["PGSSLMODE"] == "require"

    assert "DATABASE_URL" not in env
    assert "ZENDOC_ADMIN_PASSWORD" not in env
    assert "ZENDOC_SMTP_PASSWORD" not in env
    assert "ZENDOC_AI_API_KEY" not in env
    assert "ZENDOC_S3_SECRET_ACCESS_KEY" not in env


def test_restore_drill_requires_explicit_nonproduction_synthetic_targets():
    source = "postgresql://user:secret@db.stageverify.supabase.co:5432/zendoc_verify?sslmode=require"
    target = "postgresql://user:secret@db.scratchverify.supabase.co:5432/zendoc_scratch?sslmode=require"
    env = {
        "ZENDOC_DATABASE_ENV": "nonproduction",
        "ZENDOC_BACKUP_VERIFY_ALLOW_SYNTHETIC_SOURCE": "true",
        "ZENDOC_EXPECTED_SUPABASE_PROJECT_REF": "stageverify",
        "ZENDOC_BACKUP_VERIFY_TARGET_PROJECT_REF": "scratchverify",
        "ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF": "prodref",
    }
    verify_postgres_backup_restore._validate_nonproduction_targets(source, target, env)


def test_restore_drill_refuses_production_source_before_any_database_action():
    source = "postgresql://user:secret@db.prodref.supabase.co:5432/zendoc_verify?sslmode=require"
    target = "postgresql://user:secret@db.scratchverify.supabase.co:5432/zendoc_scratch?sslmode=require"
    env = {
        "ZENDOC_DATABASE_ENV": "nonproduction",
        "ZENDOC_BACKUP_VERIFY_ALLOW_SYNTHETIC_SOURCE": "true",
        "ZENDOC_EXPECTED_SUPABASE_PROJECT_REF": "prodref",
        "ZENDOC_BACKUP_VERIFY_TARGET_PROJECT_REF": "scratchverify",
        "ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF": "prodref",
    }
    try:
        verify_postgres_backup_restore._validate_nonproduction_targets(source, target, env)
    except RuntimeError as error:
        assert "differ from the known production ref" in str(error)
    else:
        raise AssertionError("production project ref was accepted")


def test_restore_drill_refuses_pooler_hosts_for_dump_and_restore():
    source = "postgresql://user:secret@region.pooler.supabase.com:6543/zendoc_verify?sslmode=require"
    target = "postgresql://user:secret@db.scratchverify.supabase.co:5432/zendoc_scratch?sslmode=require"
    env = {
        "ZENDOC_DATABASE_ENV": "nonproduction",
        "ZENDOC_BACKUP_VERIFY_ALLOW_SYNTHETIC_SOURCE": "true",
        "ZENDOC_EXPECTED_SUPABASE_PROJECT_REF": "stageverify",
        "ZENDOC_BACKUP_VERIFY_TARGET_PROJECT_REF": "scratchverify",
        "ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF": "prodref",
    }
    try:
        verify_postgres_backup_restore._validate_nonproduction_targets(source, target, env)
    except RuntimeError as error:
        assert "direct host" in str(error)
    else:
        raise AssertionError("pooler host was accepted for pg_dump/pg_restore")


def test_restore_drill_refuses_nonempty_scratch_before_schema_reset():
    class ScratchConnection:
        def execute(self, sql):
            assert "pg_class" in sql and "public" in sql
            return self

        def fetchone(self):
            return (True,)

    try:
        verify_postgres_backup_restore._assert_scratch_schema_empty(ScratchConnection())
    except RuntimeError as error:
        assert "refusing to drop or overwrite" in str(error)
    else:
        raise AssertionError("non-empty scratch schema was accepted")
