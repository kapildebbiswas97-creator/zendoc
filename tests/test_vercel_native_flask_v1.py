import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_vercel_serves_the_existing_flask_wsgi_entrypoint_as_a_function():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert config["functions"]["app.py"]["maxDuration"] == 60
    assert "from run import app" in (ROOT / "app.py").read_text(encoding="utf-8")
    assert "app = create_app()" in (ROOT / "run.py").read_text(encoding="utf-8")
    assert "ZENDOC_ORIGIN_URL" not in json.dumps(config)
    assert "ZENDOC_GATEWAY_TOKEN" not in json.dumps(config)


def test_vercel_runtime_uses_postgresql_and_blob_without_aws_or_oci_packages():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "psycopg" in requirements
    assert "vercel-blob" in requirements
    assert "boto3" not in requirements
    assert "oci" not in requirements
