import os
from pathlib import Path

from zendoc.config import load_config, resolve_database_config
from zendoc import _normalize_hosted_environment


def test_vercel_runtime_paths_use_writable_tmp_and_keep_durability_gate(monkeypatch, tmp_path):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("ZENDOC_ENV", "production")
    monkeypatch.delenv("ZENDOC_REQUIRE_DURABLE_DATABASE", raising=False)
    monkeypatch.setenv("ZENDOC_PERSISTENCE_VERIFIED", "false")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ZENDOC_DATABASE_PATH", raising=False)
    monkeypatch.setenv("ZENDOC_SECRET_KEY", "test-secret")

    database = resolve_database_config(Path(__file__).parents[1], "production")
    config = load_config(Path(__file__).parents[1])

    assert Path(database["DATABASE"]) == tmp_path / "zendoc" / "instance" / "zendoc.db"
    assert Path(config["UPLOAD_FOLDER"]) == tmp_path / "zendoc" / "uploads"
    assert Path(config["DATABASE_BACKUP_DIR"]) == (tmp_path / "zendoc" / "instance" / "backups").resolve()
    assert config["REQUIRE_DURABLE_DATABASE"] is True
    assert config["PERSISTENCE_VERIFIED"] is False
    assert database["DATABASE_DURABILITY"] == "integration_required"


def test_vercel_defaults_to_production_security_unless_preview_is_explicit(monkeypatch):
    monkeypatch.delenv("ZENDOC_ENV", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    try:
        _normalize_hosted_environment()
        assert os.environ["ZENDOC_ENV"] == "production"
    finally:
        # Hosted-mode inference is process-global; do not leak it to tests that
        # create an explicitly configured local test application afterward.
        os.environ.pop("ZENDOC_ENV", None)
