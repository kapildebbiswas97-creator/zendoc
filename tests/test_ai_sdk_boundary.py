import re

from tests.test_milestone1 import login_web, make_client, register_web
from zendoc.db import get_db


def _csrf(client):
    page = client.get("/ai?mode=zendoc&new=1")
    match = re.search(rb'name="csrf_token" value="([^"]+)"', page.data)
    assert match
    return match.group(1).decode()


def _prepare(client, token, message, conversation_id=None):
    return client.post(
        "/api/v1/ai/sdk/prepare",
        json={"mode": "zendoc", "message": message, "conversation_id": conversation_id},
        headers={"X-CSRF-Token": token, "Origin": "http://localhost"},
    )


def test_online_ai_boundary_blocks_health_content_before_cloud_context(tmp_path):
    _app, client = make_client(tmp_path)
    register_web(client, "patient", "ai-boundary@example.com", "AI Boundary")
    login_web(client, "patient", "ai-boundary@example.com")

    response = _prepare(client, _csrf(client), "I have a fever and chest pain")
    assert response.status_code == 422
    assert b"public, non-personal" in response.data


def test_online_ai_prepare_and_completion_are_owner_scoped_and_idempotent(tmp_path):
    app, client = make_client(tmp_path)
    register_web(client, "patient", "ai-owner@example.com", "AI Owner")
    login_web(client, "patient", "ai-owner@example.com")
    token = _csrf(client)

    prepared = _prepare(client, token, "How can I open the provider directory?")
    assert prepared.status_code == 200
    payload = prepared.get_json()
    assert payload["model"] == "gemini-3.5-flash-lite"
    assert payload["messages"][-1]["content"] == "How can I open the provider directory?"
    assert payload["knowledge"]

    completion = {
        "request_id": payload["request_id"],
        "output": "Provider profiles are shown from the configured ZENDOC directory.",
        "provider": "google",
        "model": "gemini-3.5-flash-lite",
    }
    headers = {"X-CSRF-Token": token}
    first = client.post("/api/v1/ai/sdk/complete", json=completion, headers=headers)
    second = client.post("/api/v1/ai/sdk/complete", json=completion, headers=headers)
    assert first.status_code == 200
    assert second.get_json()["idempotent"] is True
    with app.app_context():
        row = get_db().execute(
            "SELECT COUNT(*) AS total FROM ai_interactions WHERE provider='google:gemini-3.5-flash-lite'",
        ).fetchone()
        assert row["total"] == 1


def test_online_ai_cannot_prepare_another_users_conversation(tmp_path):
    app, first_client = make_client(tmp_path)
    register_web(first_client, "patient", "ai-first@example.com", "AI First")
    login_web(first_client, "patient", "ai-first@example.com")
    prepared = _prepare(first_client, _csrf(first_client), "How can I open the provider directory?")
    conversation_id = prepared.get_json()["conversation_id"]

    second_client = app.test_client()
    register_web(second_client, "patient", "ai-second@example.com", "AI Second")
    login_web(second_client, "patient", "ai-second@example.com")
    response = _prepare(second_client, _csrf(second_client), "How can I open the provider directory?", conversation_id)
    assert response.status_code == 404
