import json

from tests.test_milestone1 import make_app
from tests.test_specialist_agent_os_v1 import _seed_booking_provider
from zendoc.db import get_db, now_iso
from zendoc.specialist_workflow_store import run_persisted_specialist_workflow


def _seed_patient(app, email="durable-dispatch@example.test"):
    with app.app_context():
        db = get_db()
        stamp = now_iso()
        user_id = db.execute(
            """INSERT INTO users
               (name,email,email_normalized,password_hash,role,active,city,created_at,updated_at)
               VALUES ('Durable Dispatch Patient',?,?, 'unused','patient',1,'Kalyani',?,?)""",
            (email, email, stamp, stamp),
        ).lastrowid
        db.commit()
        return dict(db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())


def test_shared_task_exists_before_healthcare_tools_and_keeps_redacted_evidence(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    actor = _seed_patient(app)

    from zendoc import care_chain, specialist_orchestrator

    execute = specialist_orchestrator.execute_plan
    prepare = care_chain.prepare_care_chain
    observed = {}

    def inspect_task_then_prepare(*args, **kwargs):
        row = get_db().execute(
            """SELECT id,status FROM agent_tasks
               WHERE requested_by=? AND task_type='specialist_workflow:health_records'
               ORDER BY id DESC LIMIT 1""",
            (actor["id"],),
        ).fetchone()
        assert row is not None and row["status"] == "running"
        observed["care_chain_task_id"] = int(row["id"])
        return prepare(*args, **kwargs)

    def inspect_task_then_execute(plan, user, **kwargs):
        row = get_db().execute(
            """SELECT id,status,task_type,requested_by FROM agent_tasks
               WHERE requested_by=? AND task_type='specialist_workflow:health_records'
               ORDER BY id DESC LIMIT 1""",
            (actor["id"],),
        ).fetchone()
        assert row is not None
        assert row["status"] == "running"
        observed["task_id"] = int(row["id"])
        return execute(plan, user, **kwargs)

    monkeypatch.setattr(specialist_orchestrator, "execute_plan", inspect_task_then_execute)
    monkeypatch.setattr(care_chain, "prepare_care_chain", inspect_task_then_prepare)
    with app.app_context():
        result = run_persisted_specialist_workflow(
            actor, "Summarize my recent health history", {},
        )
        task_id = result["workflow_task"]["id"]
        assert observed["task_id"] == task_id
        assert observed["care_chain_task_id"] == task_id
        assert result["workflow_task"]["status"] == "completed"

        task = get_db().execute(
            "SELECT metadata_json,status FROM agent_tasks WHERE id=?", (task_id,),
        ).fetchone()
        metadata = json.loads(task["metadata_json"])
        assert task["status"] == "completed"
        assert metadata["raw_prompt_stored"] is False
        assert metadata["tool_payload_stored"] is False
        assert metadata["execution_trace"]["run_id"]
        assert metadata["execution_trace"]["tool_calls"]
        assert all("output" not in call for call in metadata["execution_trace"]["tool_calls"])

        evidence = get_db().execute(
            """SELECT evidence_type,source,source_reference,content_sha256,summary,source_verified
               FROM agent_task_evidence WHERE task_id=?""",
            (task_id,),
        ).fetchone()
        assert evidence is not None
        assert evidence["evidence_type"] == "tool_execution_trace"
        assert evidence["source"] == "platform_events"
        assert evidence["source_reference"] == (
            "correlation_id:" + metadata["execution_trace"]["run_id"]
        )
        assert evidence["content_sha256"]
        assert evidence["source_verified"] == 0
        assert "output" not in evidence["summary"].lower()
        correlated_events = get_db().execute(
            """SELECT event_type FROM platform_events WHERE correlation_id=?
               ORDER BY id""",
            (metadata["execution_trace"]["run_id"],),
        ).fetchall()
        event_types = {row["event_type"] for row in correlated_events}
        assert "agent.plan.started" in event_types
        assert "agent.tool.completed" in event_types
        assert "agent.plan.completed" in event_types


def test_booking_discovery_is_persisted_before_tools_and_waits_for_patient(tmp_path, monkeypatch):
    monkeypatch.setenv("ZENDOC_PLACES_PROVIDER", "none")
    app = make_app(tmp_path)
    actor, profile_id, target = _seed_booking_provider(app)

    from zendoc import specialist_orchestrator

    execute = specialist_orchestrator.execute_plan
    seen = []

    def inspect_task_then_execute(plan, user, **kwargs):
        row = get_db().execute(
            """SELECT id,status FROM agent_tasks
               WHERE requested_by=? AND task_type='specialist_workflow:appointment_booking'
               ORDER BY id DESC LIMIT 1""",
            (actor["id"],),
        ).fetchone()
        assert row is not None and row["status"] == "running"
        seen.append(int(row["id"]))
        return execute(plan, user, **kwargs)

    monkeypatch.setattr(specialist_orchestrator, "execute_plan", inspect_task_then_execute)
    with app.app_context():
        result = run_persisted_specialist_workflow(
            actor,
            "Book appointment with a cardiologist",
            {"provider_profile_id": profile_id, "date": target.isoformat()},
        )
        assert seen == [result["workflow_task"]["id"]]
        assert result["workflow_task"]["status"] == "waiting_human"
        assert result["care_journey"]["state"] == "APPOINTMENT_STAGED"
        assert get_db().execute(
            "SELECT COUNT(*) AS n FROM appointments WHERE patient_id=?", (actor["id"],),
        ).fetchone()["n"] == 0


def test_tool_failure_leaves_durable_failed_task_without_success_claim(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    actor = _seed_patient(app, "durable-failure@example.test")

    from zendoc import specialist_orchestrator

    def fail_before_tool(_plan, _user, **_kwargs):
        raise TimeoutError("temporary read source timeout")

    monkeypatch.setattr(specialist_orchestrator, "execute_plan", fail_before_tool)
    with app.app_context():
        result = run_persisted_specialist_workflow(
            actor, "Summarize my recent health history", {},
        )
        assert result["workflow_task"]["status"] == "failed"
        assert result["execution_status"] == "failed"
        task = get_db().execute(
            "SELECT status,last_error_category,result_summary FROM agent_tasks WHERE id=?",
            (result["workflow_task"]["id"],),
        ).fetchone()
        assert task["status"] == "failed"
        assert task["last_error_category"] == "timeout"
        assert "completed" not in task["result_summary"].lower()


def test_exhausted_read_only_tool_retry_persists_degraded_trace_and_waits(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    actor = _seed_patient(app, "durable-degraded@example.test")

    from zendoc import agent_executor

    attempts = []

    def unavailable(_actor, _arguments):
        attempts.append(1)
        raise ConnectionError("temporary read source unavailable")

    monkeypatch.setitem(agent_executor.TOOL_HANDLERS, "get_health_memory_context", unavailable)
    with app.app_context():
        result = run_persisted_specialist_workflow(
            actor, "Summarize my recent health history", {},
        )
        task_id = result["workflow_task"]["id"]
        assert result["execution_status"] == "degraded"
        assert result["workflow_task"]["status"] == "waiting_human"
        assert len(attempts) == 2

        task = get_db().execute(
            "SELECT metadata_json,status FROM agent_tasks WHERE id=?", (task_id,),
        ).fetchone()
        metadata = json.loads(task["metadata_json"])
        trace = metadata["execution_trace"]
        assert task["status"] == "waiting_human"
        assert trace["retry_count"] == 1
        assert trace["failure_category"] == "provider_unavailable"
        assert trace["tool_calls"] == [{
            "sequence": 1,
            "tool_name": "get_health_memory_context",
            "status": "unavailable",
            "attempts": 2,
            "duration_ms": trace["tool_calls"][0]["duration_ms"],
            "error_category": "provider_unavailable",
        }]

        evidence = get_db().execute(
            "SELECT source_reference,source_verified FROM agent_task_evidence WHERE task_id=?",
            (task_id,),
        ).fetchone()
        assert evidence["source_verified"] == 0
        assert evidence["source_reference"] == "correlation_id:" + trace["run_id"]
        events = get_db().execute(
            "SELECT event_type FROM platform_events WHERE correlation_id=?",
            (trace["run_id"],),
        ).fetchall()
        event_types = {row["event_type"] for row in events}
        assert "agent.tool.retry" in event_types
        assert "agent.plan.degraded" in event_types
