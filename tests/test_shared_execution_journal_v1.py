from __future__ import annotations

import pytest

from zendoc import create_app
from zendoc.agent_task_engine import execute_safe_task, recover_stale_agent_tasks
from zendoc.corporate import engine as corporate_engine
from zendoc.corporate.engine import CorporateTaskError
from zendoc.db import get_db
from zendoc.execution_journal import (
    add_task_dependency,
    import_domain_evidence_reference,
    task_dependencies_ready,
)
from zendoc.execution_service import create_execution_task, cancel_execution_task, execute_execution_task


@pytest.fixture()
def app(tmp_path):
    return create_app({
        "TESTING": True,
        "DATABASE": str(tmp_path / "zendoc-execution-journal.db"),
        "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        "SECRET_KEY": "execution-journal-test-only",
        "ADMIN_EMAIL": "journal-owner@example.com",
        "ADMIN_PASSWORD": "JournalStrong123",
        "RATE_LIMIT_PER_MINUTE": 1000,
        "AUTH_RATE_LIMIT_PER_MINUTE": 1000,
    })


def _owner():
    row = get_db().execute(
        "SELECT * FROM users WHERE email_normalized='journal-owner@example.com'"
    ).fetchone()
    return dict(row)


def _task(owner, key):
    return create_execution_task(
        task_type="journal_test_task",
        requested_by=int(owner["id"]),
        assigned_agent="OperationsAgent",
        idempotency_key=key,
        actor=owner,
    )


def test_shared_dependency_graph_blocks_until_success_and_rejects_cycles(app):
    with app.app_context():
        owner = _owner()
        parent = _task(owner, "journal-parent")
        child = _task(owner, "journal-child")
        add_task_dependency(child["id"], parent["id"], actor=owner)

        ready, pending = task_dependencies_ready(child["id"])
        assert ready is False
        assert pending[0]["task_id"] == parent["id"]
        add_task_dependency(child["id"], parent["id"], actor=owner)
        blocked = execute_execution_task(child["id"], owner, healthcare_handler=lambda _task: "must not run")
        assert blocked["status"] == "waiting_dependency"
        with pytest.raises(ValueError, match="cycle"):
            add_task_dependency(parent["id"], child["id"], actor=owner)

        from zendoc.agent_task_engine import _update_task

        _update_task(parent["id"], "running")
        _update_task(parent["id"], "completed", result_summary="Unit test completed.")
        assert task_dependencies_ready(child["id"]) == (True, [])
        assert get_db().execute(
            "SELECT status FROM agent_tasks WHERE id=?", (child["id"],)
        ).fetchone()["status"] == "queued"

        events = get_db().execute(
            "SELECT event_type FROM agent_task_events WHERE task_id=? ORDER BY id",
            (child["id"],),
        ).fetchall()
        assert [row["event_type"] for row in events] == [
            "task.created", "dependency.added", "dependency.blocked", "dependency.ready",
        ]


def test_terminal_task_state_cannot_transition_back_to_running(app):
    with app.app_context():
        owner = _owner()
        task = _task(owner, "journal-terminal-state")
        from zendoc.agent_task_engine import _update_task

        _update_task(task["id"], "running")
        _update_task(task["id"], "completed", result_summary="Done.")
        with pytest.raises(ValueError, match="completed -> running"):
            _update_task(task["id"], "running")


def test_shared_dependency_cannot_cross_requesters(app):
    with app.app_context():
        owner = _owner()
        db = get_db()
        other_id = db.execute(
            """INSERT INTO users(name,email,email_normalized,password_hash,role,active,created_at,updated_at)
               VALUES('Other User','other-journal@example.com','other-journal@example.com','unused-hash','patient',1,datetime('now'),datetime('now'))"""
        ).lastrowid
        db.commit()
        own_task = _task(owner, "journal-own")
        other_task = create_execution_task(
            task_type="journal_other_task",
            requested_by=int(other_id),
            assigned_agent="OperationsAgent",
            idempotency_key="journal-other",
            actor=owner,
        )
        with pytest.raises(PermissionError, match="different requesters"):
            add_task_dependency(own_task["id"], other_task["id"], actor=owner)


def test_common_evidence_pointer_is_idempotent_and_not_marked_verified(app):
    with app.app_context():
        owner = _owner()
        task = _task(owner, "journal-evidence")
        item = {"status": "recorded", "source": "domain-test"}
        evidence_id = import_domain_evidence_reference(task["id"], "corporate", "corporate_tasks:test", item)
        repeated_id = import_domain_evidence_reference(task["id"], "corporate", "corporate_tasks:test", item)
        row = get_db().execute(
            "SELECT source_verified,summary FROM agent_task_evidence WHERE id=?", (evidence_id,)
        ).fetchone()
        count = get_db().execute(
            "SELECT COUNT(*) AS n FROM agent_task_evidence WHERE task_id=?", (task["id"],)
        ).fetchone()["n"]
        assert evidence_id == repeated_id
        assert int(row["source_verified"]) == 0
        assert "independent source verification is not asserted" in row["summary"]
        assert int(count) == 1


def test_timeout_is_held_for_human_verification_and_never_retried(app, monkeypatch):
    with app.app_context():
        owner = _owner()
        task = _task(owner, "journal-timeout")
        get_db().execute("UPDATE agent_tasks SET timeout_seconds=1 WHERE id=?", (task["id"],))
        get_db().commit()
        ticks = iter([1.0, 2.031])
        monkeypatch.setattr("zendoc.agent_task_engine.time.perf_counter", lambda: next(ticks))
        result = execute_safe_task(task["id"], owner, handler_fn=lambda _task: "possibly side-effecting return")
        assert result["status"] == "waiting_human"
        assert result["last_error_category"] == "timeout"
        assert "not replayed" in result["result_summary"]
        assert get_db().execute(
            "SELECT COUNT(*) AS n FROM agent_task_attempts WHERE task_id=?", (task["id"],)
        ).fetchone()["n"] == 1


def test_stale_healthcare_execution_is_recovered_for_review_without_replay(app):
    with app.app_context():
        owner = _owner()
        task = _task(owner, "journal-recovery")
        get_db().execute(
            "UPDATE agent_tasks SET status='running',started_at='2000-01-01T00:00:00+00:00' WHERE id=?",
            (task["id"],),
        )
        get_db().commit()
        result = recover_stale_agent_tasks(owner, "2020-01-01T00:00:00+00:00")
        refreshed = get_db().execute("SELECT status,result_summary FROM agent_tasks WHERE id=?", (task["id"],)).fetchone()
        assert result == {"recovered_task_ids": [task["id"]], "executed_tasks": 0, "replayed_tasks": 0}
        assert refreshed["status"] == "waiting_human"
        assert "not resumed or replayed" in refreshed["result_summary"]


def test_corporate_running_task_cannot_be_reported_as_cancelled(app):
    with app.app_context():
        owner = _owner()
        objective = corporate_engine.create_objective(owner, {
            "title": "Internal operating snapshot",
            "description": "Review recorded internal company operations only.",
            "priority": "normal",
        })
        corporate_engine.plan_objective(int(objective["id"]), owner)
        row = get_db().execute(
            "SELECT id FROM corporate_tasks WHERE objective_id=? ORDER BY sequence LIMIT 1",
            (int(objective["id"]),),
        ).fetchone()
        get_db().execute("UPDATE corporate_tasks SET status='running' WHERE id=?", (row["id"],))
        get_db().commit()
        with pytest.raises(CorporateTaskError, match="cannot claim it was stopped or cancelled"):
            corporate_engine.cancel_task(owner, int(row["id"]))
        assert corporate_engine.get_task(int(row["id"]))["status"] == "running"
