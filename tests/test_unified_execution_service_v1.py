"""Shared task-service regressions across healthcare and Corporate AI domains."""
from __future__ import annotations

import pytest

from zendoc import create_app
from zendoc.corporate import engine as corporate_engine
from zendoc.db import get_db
from zendoc.execution_service import (
    cancel_execution_task,
    create_execution_task,
    execute_execution_task,
)
from tests.test_milestone1 import api_token


@pytest.fixture()
def app(tmp_path):
    return create_app({
        "TESTING": True,
        "DATABASE": str(tmp_path / "zendoc-unified-execution.db"),
        "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        "SECRET_KEY": "unified-execution-test-only",
        "ADMIN_EMAIL": "admin@example.com",
        "ADMIN_PASSWORD": "AdminStrong123",
        "RATE_LIMIT_PER_MINUTE": 1000,
        "AUTH_RATE_LIMIT_PER_MINUTE": 1000,
    })


def _actors():
    row = get_db().execute(
        "SELECT * FROM users WHERE email_normalized='admin@example.com' LIMIT 1"
    ).fetchone()
    return dict(row)


def test_shared_service_executes_healthcare_task_with_existing_bounded_handler(app):
    with app.app_context():
        owner = _actors()
        task = create_execution_task(
            domain="healthcare",
            task_type="shared_healthcare_read",
            requested_by=owner["id"],
            assigned_agent="OperationsAgent",
            idempotency_key="shared-healthcare-read-v1",
            actor=owner,
        )
        result = execute_execution_task(
            task["id"], owner, healthcare_handler=lambda _task: "Bounded healthcare read completed."
        )
        assert result["execution_domain"] == "healthcare"
        assert result["status"] == "completed"
        attempts = get_db().execute(
            "SELECT COUNT(*) AS n FROM agent_task_attempts WHERE task_id=?", (task["id"],)
        ).fetchone()["n"]
        assert int(attempts) == 1


def test_shared_service_dispatches_linked_corporate_task_through_governed_engine(app, monkeypatch):
    with app.app_context():
        owner = _actors()
        objective = corporate_engine.create_objective(owner, {
            "title": "Unified internal operating snapshot",
            "description": "Summarize only the currently recorded internal operating state.",
            "priority": "normal",
        })
        corporate_engine.plan_objective(int(objective["id"]), owner)
        linked = get_db().execute(
            "SELECT id,agent_task_id,tool_key FROM corporate_tasks WHERE objective_id=? ORDER BY sequence LIMIT 1",
            (int(objective["id"]),),
        ).fetchone()
        assert linked is not None and linked["agent_task_id"] is not None

        called = {}

        def governed_executor(task_id, actor):
            called["task_id"] = int(task_id)
            called["actor_id"] = int(actor["id"])
            return corporate_engine.get_task(int(task_id))

        monkeypatch.setattr(corporate_engine, "execute_task", governed_executor)
        shared = execute_execution_task(int(linked["agent_task_id"]), owner)
        assert shared["execution_domain"] == "corporate"
        assert called == {"task_id": int(linked["id"]), "actor_id": int(owner["id"])}


def test_shared_service_records_running_cancellation_as_unconfirmed_request(app):
    with app.app_context():
        owner = _actors()
        task = create_execution_task(
            task_type="inflight_healthcare_task",
            requested_by=owner["id"],
            assigned_agent="OperationsAgent",
            actor=owner,
        )
        get_db().execute(
            "UPDATE agent_tasks SET status='running' WHERE id=?", (int(task["id"]),)
        )
        get_db().commit()
        result = cancel_execution_task(int(task["id"]), owner)
        assert result["status"] == "cancellation_requested"
        assert result["cancellation_confirmed"] is False


def test_running_cancellation_does_not_claim_handler_was_stopped(app):
    with app.app_context():
        owner = _actors()
        task = create_execution_task(
            task_type="cancellation_race_healthcare_task",
            requested_by=owner["id"],
            assigned_agent="OperationsAgent",
            actor=owner,
        )

        def handler(current):
            response = cancel_execution_task(int(current["id"]), owner)
            assert response["status"] == "cancellation_requested"
            return "Handler completed after the request."

        result = execute_execution_task(int(task["id"]), owner, healthcare_handler=handler)
        assert result["status"] == "completed"
        assert "does not claim that cancellation stopped it" in result["result_summary"]
        events = get_db().execute(
            "SELECT event_type,to_status FROM agent_task_events WHERE task_id=? ORDER BY id",
            (int(task["id"]),),
        ).fetchall()
        transitions = [row for row in events if row["to_status"] is not None]
        assert [row["to_status"] for row in transitions] == ["queued", "running", "cancellation_requested", "completed"]
        assert transitions[-1]["event_type"] == "execution.completed_after_cancellation_request"
        assert events[-1]["event_type"] == "execution.attempt_recorded"


def test_shared_service_cancels_an_authorized_queued_healthcare_task(app):
    with app.app_context():
        owner = _actors()
        task = create_execution_task(
            task_type="queued_healthcare_task",
            requested_by=owner["id"],
            assigned_agent="OperationsAgent",
            actor=owner,
        )
        cancelled = cancel_execution_task(int(task["id"]), owner, "Owner cancelled before execution.")
        assert cancelled["status"] == "cancelled"
        assert "Owner cancelled" in cancelled["result_summary"]


def test_agent_task_cancel_api_uses_shared_service_for_requester_owned_task(app):
    client = app.test_client()
    token = api_token(client, "task-cancel@example.com")
    with app.app_context():
        actor = dict(get_db().execute(
            "SELECT * FROM users WHERE email_normalized='task-cancel@example.com' LIMIT 1"
        ).fetchone())
        task = create_execution_task(
            task_type="api_cancellable_task",
            requested_by=actor["id"],
            assigned_agent="OperationsAgent",
            actor=actor,
        )

    response = client.post(
        f"/api/v1/agent/tasks/{task['id']}/cancel",
        json={"reason": "Cancel before dispatch."},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.get_json()["task"]["status"] == "cancelled"
