"""Keep Native Flask deployment and OCI boundary checks together."""
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_one_vercel_config_includes_flask_ai_blob_and_cleanup_routes():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))

    assert not (ROOT / "vercel.ts").exists()
    assert config["functions"]["app.py"]["maxDuration"] == 60
    assert "api/**" in config["functions"]["app.py"]["excludeFiles"]
    assert config["functions"]["api/**/*.ts"]["maxDuration"] == 60
    assert config["functions"]["api/blob-upload.js"]["maxDuration"] == 30
    assert config["crons"] == [
        {"path": "/internal/cron/direct-upload-cleanup", "schedule": "0 * * * *"}
    ]


def test_native_flask_entry_and_node_manifest_keep_both_integrations():
    entry = (ROOT / "app.py").read_text(encoding="utf-8")
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))

    assert "from run import app" in entry
    assert "ZENDOC_ORIGIN_URL" not in entry
    assert package["engines"]["node"] == "24.x"
    assert package["dependencies"]["@vercel/blob"] == "2.4.0"
    assert package["dependencies"]["@ai-sdk/google"] == "4.0.137"
    assert package["dependencies"]["ai"] == "7.1.4"
    assert package["scripts"]["build"] == "tsc --noEmit"


def test_postgres_is_not_published_from_oci_compose():
    text = (ROOT / "deploy" / "oci" / "compose.yaml").read_text(encoding="utf-8")
    db_block = text.split("  db:", 1)[1].split("\n  web:", 1)[0]

    assert "ports:" not in db_block
    assert "internal: true" in text
    assert 'DATABASE_URL: "postgresql://db:5432/${POSTGRES_DB:-zendoc}"' in text
    assert "PGUSER: ${POSTGRES_USER:-zendoc}" in text
    assert "PGPASSWORD: ${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in deploy/oci/.env}" in text
    assert ":${POSTGRES_PASSWORD}@db" not in text


def test_public_url_and_oci_origin_are_distinct_and_restore_guard_is_preserved():
    env = (ROOT / "deploy" / "oci" / ".env.example").read_text(encoding="utf-8")
    compose = (ROOT / "deploy" / "oci" / "compose.yaml").read_text(encoding="utf-8")

    assert "ZENDOC_DOMAIN=origin.zendoc.example" in env
    assert "ZENDOC_PUBLIC_BASE_URL=https://zendoc-sage.vercel.app" in env
    assert "ZENDOC_POSTGRES_RESTORE_ALLOW_RESET=false" in env
    assert "ZENDOC_PUBLIC_BASE_URL:" not in compose
    assert "ZENDOC_POSTGRES_RESTORE_ALLOW_RESET:" in compose


def test_oci_origin_requires_gateway_auth_except_health_probes():
    caddy = (ROOT / "deploy" / "oci" / "Caddyfile").read_text(encoding="utf-8")
    compose = (ROOT / "deploy" / "oci" / "compose.yaml").read_text(encoding="utf-8")
    env = (ROOT / "deploy" / "oci" / ".env.example").read_text(encoding="utf-8")

    assert "@public_health path /api/v1/health /api/v1/ready" in caddy
    assert "@vercel_gateway header X-Zendoc-Gateway-Token {$ZENDOC_GATEWAY_TOKEN}" in caddy
    assert 'header_up X-Zendoc-Gateway-Verified "1"' in caddy
    assert caddy.count("header_up -X-Zendoc-Gateway-Verified") >= 2
    assert caddy.count("header_up -X-Zendoc-Gateway-Token") >= 2
    assert "header_up -X-Vercel-Forwarded-For" in caddy
    assert 'respond "Forbidden" 403' in caddy
    assert "ZENDOC_GATEWAY_TOKEN:" in compose
    assert "ZENDOC_GATEWAY_TOKEN=replace-with-a-long-random-gateway-only-secret" in env
