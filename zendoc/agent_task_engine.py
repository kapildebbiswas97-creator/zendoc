"""
ZENDOC Agent Task Engine — Milestone 8
Persistent agent tasks with status tracking, idempotency, retry logic.

Task statuses: queued → running → waiting_approval / waiting_human → completed / failed / cancelled
Retry only temporary failures. Permanent failures do not retry.
Never runs uncontrolled loops in Flask requests.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .db import get_db, now_iso
from .audit_privacy import redact_operational_text


# ── Failure categories ─────────────────────────────────────────────────────────
class FailureCategory:
    TEMPORARY          = "temporary"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    TIMEOUT            = "timeout"
    PERMISSION_DENIED  = "permission_denied"
    CONSENT_REQUIRED   = "consent_required"
    APPROVAL_REQUIRED  = "approval_required"
    INVALID_INPUT      = "invalid_input"
    PERMANENT          = "permanent"
    UNKNOWN            = "unknown"


RETRIABLE_FAILURES = {
    FailureCategory.TEMPORARY,
    FailureCategory.PROVIDER_UNAVAILABLE,
    FailureCategory.TIMEOUT,
}

# Task limits
MAX_STEPS = 20
MAX_RETRIES_DEFAULT = 3
EXECUTION_TIMEOUT_SECONDS = 30
TASK_STATUSES = {
    "queued", "running", "waiting_dependency", "waiting_approval", "waiting_human",
    "waiting_provider", "cancellation_requested", "completed", "failed", "cancelled",
}
TASK_TRANSITIONS = {
    "queued": {"running", "waiting_dependency", "waiting_approval", "waiting_human", "waiting_provider", "failed", "cancelled"},
    "running": {"queued", "completed", "failed", "waiting_approval", "waiting_human", "waiting_provider", "cancellation_requested"},
    "waiting_dependency": {"queued", "running", "waiting_approval", "waiting_human", "waiting_provider", "failed", "cancelled"},
    "waiting_approval": {"queued", "running", "waiting_human", "failed", "cancelled"},
    "waiting_human": {"queued", "running", "waiting_approval", "waiting_provider", "completed", "failed", "cancelled"},
    "waiting_provider": {"queued", "running", "waiting_human", "completed", "failed", "cancelled"},
    "cancellation_requested": {"completed", "failed", "waiting_human"},
    "failed": {"queued", "running", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}
TASK_PRIORITIES = {"low", "normal", "high", "critical"}


@dataclass(frozen=True)
class TaskExecutionOutcome:
    """Bounded handler result with an optional truthful nonterminal state."""

    summary: str
    waiting_status: str | None = None


def _value(actor, key, default=None):
    if actor is None:
        return default
    if hasattr(actor, "keys") and key in actor.keys():
        return actor[key]
    return actor.get(key, default) if isinstance(actor, dict) else default


def _can_access_task(actor, task: dict) -> bool:
    from .security import is_owner
    return bool(is_owner(actor) or int(_value(actor, "id", 0) or 0) == int(task["requested_by"] or 0))


def _make_idempotency_key(*parts: str) -> str:
    return ":".join(str(p) for p in parts if p)


def create_agent_task(
    task_type: str,
    requested_by: int,
    assigned_agent: str,
    priority: str = "normal",
    risk_level: str = "low_risk",
    max_attempts: int = MAX_RETRIES_DEFAULT,
    timeout_seconds: int = EXECUTION_TIMEOUT_SECONDS,
    idempotency_key: str | None = None,
    metadata: dict | None = None,
    actor=None,
    _defer_commit: bool = False,
) -> dict:
    """Create a persistent agent task. Returns the created task dict."""
    from .agent_registry import get_agent
    if not str(task_type or "").strip():
        raise ValueError("task_type is required.")
    if not get_agent(assigned_agent):
        raise ValueError(f"Unknown specialized agent '{assigned_agent}'.")
    if priority not in TASK_PRIORITIES:
        raise ValueError("Invalid task priority.")
    max_attempts = max(1, min(int(max_attempts or MAX_RETRIES_DEFAULT), 5))
    timeout_seconds = max(1, min(int(timeout_seconds or EXECUTION_TIMEOUT_SECONDS), 300))
    if actor is not None:
        from .security import is_owner
        if not is_owner(actor) and int(_value(actor, "id", 0) or 0) != int(requested_by):
            raise PermissionError("Users may create agent tasks only for themselves.")
    db = get_db()
    idempotency_key = str(idempotency_key or "").strip()[:160] or None
    if idempotency_key:
        existing = db.execute(
            "SELECT * FROM agent_tasks WHERE idempotency_key=?",
            (idempotency_key,),
        ).fetchone()
        if existing:
            return dict(existing)

    import json
    now = now_iso()
    cursor = db.execute(
        """
        INSERT INTO agent_tasks
        (task_type, requested_by, assigned_agent, status, priority, risk_level,
         attempt_count, max_attempts, timeout_seconds, idempotency_key, metadata_json, created_at, updated_at)
        VALUES (?, ?, ?, 'queued', ?, ?, 0, ?, ?, ?, ?, ?, ?)
        """,
        (
            task_type,
            requested_by,
            assigned_agent,
            priority,
            risk_level,
            max_attempts,
            timeout_seconds,
            idempotency_key,
            json.dumps(metadata or {}),
            now,
            now,
        ),
    )
    task_id = cursor.lastrowid
    from .execution_journal import record_task_event
    record_task_event(int(task_id), "task.created", to_status="queued", actor=actor)
    if not _defer_commit:
        db.commit()
    task = get_agent_task(task_id)
    if not _defer_commit:
        _publish_task_event(task, actor, "created")
    return task


def sync_linked_task(task_id: int, status: str, summary: str = "") -> dict:
    """Update a shared task from a domain workflow within its current transaction."""
    if status not in TASK_STATUSES:
        raise ValueError("Invalid linked task status.")
    now = now_iso()
    terminal = status in {"completed", "failed", "cancelled"}
    db = get_db()
    previous = db.execute("SELECT status FROM agent_tasks WHERE id=?", (int(task_id),)).fetchone()
    if previous and str(previous["status"]) != status:
        current = str(previous["status"])
        reconciled_completion = status == "completed" and current in {
            "queued", "waiting_dependency", "waiting_approval", "waiting_human", "waiting_provider",
        }
        if current in {"completed", "cancelled"} or (
            not reconciled_completion and status not in TASK_TRANSITIONS.get(current, set())
        ):
            raise ValueError(f"Invalid domain-synchronized task transition: {current} -> {status}.")
    get_db().execute(
        """UPDATE agent_tasks SET status=?,result_summary=?,updated_at=?,
                  completed_at=CASE WHEN ? THEN ? ELSE completed_at END,
                  started_at=CASE WHEN ?='running' THEN ? ELSE started_at END
           WHERE id=?""",
        (status, redact_operational_text(summary, 300), now, terminal, now, status, now, int(task_id)),
    )
    if previous and str(previous["status"]) != status:
        from .execution_journal import record_task_event
        record_task_event(
            int(task_id), "domain.state_synchronized",
            from_status=str(previous["status"]), to_status=status,
        )
    if status == "completed":
        from .execution_journal import release_ready_dependents
        release_ready_dependents(int(task_id), commit=False)
    return get_agent_task(int(task_id))


def get_agent_task(task_id: int, actor=None) -> dict:
    row = get_db().execute("SELECT * FROM agent_tasks WHERE id=?", (int(task_id),)).fetchone()
    if not row:
        raise LookupError(f"Agent task #{task_id} not found.")
    task = dict(row)
    if actor is not None and not _can_access_task(actor, task):
        raise PermissionError("You cannot access this agent task.")
    return task


def list_agent_tasks(status: str | None = None, limit: int = 50, actor=None) -> list[dict]:
    db = get_db()
    limit = max(1, min(int(limit or 50), 200))
    if status and status not in TASK_STATUSES:
        raise ValueError("Invalid task status filter.")
    from .security import is_owner
    owner_scope = actor is None or is_owner(actor)
    if status and owner_scope:
        rows = db.execute(
            "SELECT * FROM agent_tasks WHERE status=? ORDER BY created_at DESC LIMIT ?",
            (status, limit),
        ).fetchall()
    elif owner_scope:
        rows = db.execute(
            "SELECT * FROM agent_tasks ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    elif status:
        rows = db.execute(
            "SELECT * FROM agent_tasks WHERE status=? AND requested_by=? ORDER BY created_at DESC LIMIT ?",
            (status, int(_value(actor, "id", 0) or 0), limit),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM agent_tasks WHERE requested_by=? ORDER BY created_at DESC LIMIT ?",
            (int(_value(actor, "id", 0) or 0), limit),
        ).fetchall()
    return [dict(r) for r in rows]


def execute_safe_task(task_id: int, actor: dict, handler_fn=None) -> dict:
    """
    Execute a single agent task synchronously (safe for request context).
    Returns updated task dict.
    handler_fn: optional callable(task_dict) -> result_summary str
    """
    task = get_agent_task(task_id)
    if not _can_access_task(actor, task):
        raise PermissionError("You cannot execute this agent task.")
    if task["status"] not in ("queued", "failed", "waiting_dependency"):
        raise ValueError(f"Task #{task_id} is in '{task['status']}' state and cannot be executed.")
    if task["attempt_count"] >= task["max_attempts"]:
        raise ValueError(f"Task #{task_id} has exhausted max attempts ({task['max_attempts']}).")

    if task["risk_level"] == "critical_blocked":
        raise PermissionError("CRITICAL_BLOCKED tasks cannot be executed.")
    if task["risk_level"] == "owner_approval":
        from .security import assert_owner
        assert_owner(actor)
    if handler_fn is None:
        raise LookupError(f"No bounded handler is registered for task type '{task['task_type']}'.")

    from .execution_journal import task_dependencies_ready
    dependencies_ready, pending_dependencies = task_dependencies_ready(int(task_id))
    if not dependencies_ready:
        summary = "Waiting for prerequisite task(s): " + ", ".join(
            str(item["task_id"]) for item in pending_dependencies
        )
        _update_task(int(task_id), "waiting_dependency", result_summary=summary, event_type="dependency.blocked")
        return get_agent_task(int(task_id))

    _update_task(task_id, "running", attempt_delta=1)
    started = time.perf_counter()
    try:
        handler_result = handler_fn(task)
        waiting_status = None
        if isinstance(handler_result, TaskExecutionOutcome):
            result_summary = str(handler_result.summary or "Task execution recorded.")
            waiting_status = handler_result.waiting_status
            if waiting_status not in {None, "waiting_approval", "waiting_human", "waiting_provider"}:
                raise ValueError("Task handler returned an unsupported waiting state.")
        else:
            result_summary = str(handler_result or "Task completed.")
        duration = int((time.perf_counter() - started) * 1000)
        safe_summary = redact_operational_text(result_summary, 300)
        current = get_agent_task(task_id)
        timeout_seconds = max(1, min(int(task.get("timeout_seconds") or EXECUTION_TIMEOUT_SECONDS), 300))
        if duration > timeout_seconds * 1000:
            timeout_note = (
                "Execution exceeded the bounded request time. Its outcome may be unknown; "
                "it was not replayed and needs human verification."
            )
            _update_task(
                task_id, "waiting_human", result_summary=timeout_note,
                last_error_category=FailureCategory.TIMEOUT, duration_ms=duration,
                event_type="execution.timeout_unverified",
            )
            _record_attempt(task_id, "waiting_human", timeout_note,
                            error_category=FailureCategory.TIMEOUT, duration_ms=duration)
            return get_agent_task(task_id)
        cancellation_pending = current["status"] == "cancellation_requested"
        if cancellation_pending:
            safe_summary = (
                "A cancellation request arrived after execution started. The handler returned; "
                "the result below records its outcome and does not claim that cancellation stopped it. "
                + safe_summary
            )[:500]
        if waiting_status:
            safe_summary = redact_operational_text(safe_summary, 300)
            _update_task(
                task_id, waiting_status, result_summary=safe_summary, duration_ms=duration,
                event_type="execution.waiting_for_authorized_continuation",
            )
            _record_attempt(task_id, waiting_status, safe_summary, duration_ms=duration)
            return get_agent_task(task_id)
        _update_task(
            task_id, "completed", result_summary=safe_summary, duration_ms=duration,
            event_type="execution.completed_after_cancellation_request" if cancellation_pending else None,
        )
        _record_attempt(task_id, "completed", safe_summary, duration_ms=duration)
        completed = get_agent_task(task_id)
        _publish_task_event(completed, actor, "completed")
        return completed
    except PermissionError as exc:
        _fail_task(task_id, started, str(exc), FailureCategory.PERMISSION_DENIED)
        raise
    except Exception as exc:
        category = _classify_error(exc)
        _fail_task(task_id, started, str(exc), category)
        return get_agent_task(task_id)


def retry_task(task_id: int, actor: dict) -> dict:
    """Retry a failed task if it has retriable failure category and attempts remaining."""
    task = get_agent_task(task_id)
    if not _can_access_task(actor, task):
        raise PermissionError("You cannot retry this agent task.")
    if task["status"] != "failed":
        raise ValueError(f"Task #{task_id} is not in 'failed' state.")
    if task["last_error_category"] not in RETRIABLE_FAILURES:
        raise ValueError(f"Task #{task_id} failed permanently ('{task['last_error_category']}') and cannot be retried.")
    if task["attempt_count"] >= task["max_attempts"]:
        raise ValueError(f"Task #{task_id} has exhausted its {task['max_attempts']} max attempts.")
    _update_task(task_id, "queued")
    retried = get_agent_task(task_id)
    _publish_task_event(retried, actor, "retry_queued")
    return retried


def request_approval_for_task(task_id: int, requested_by_user_id: int, action_type: str, payload_summary: str) -> dict:
    """Create an owner approval request linked to this task."""
    from .agent_approvals import create_approval
    task = get_agent_task(task_id)
    _update_task(task_id, "waiting_approval")
    return create_approval(
        requested_by_user_id=requested_by_user_id,
        action_type=action_type,
        task_id=task_id,
        payload_summary=payload_summary[:500],
        risk_level=task["risk_level"],
    )


def set_task_waiting(task_id: int, status: str, summary: str = "") -> dict:
    if status not in {"waiting_approval", "waiting_human", "waiting_provider"}:
        raise ValueError("Task may wait only for approval, human action, or an authoritative provider response.")
    _update_task(task_id, status, result_summary=redact_operational_text(summary, 300))
    return get_agent_task(task_id)


def recover_stale_agent_tasks(actor, stale_before: str) -> dict:
    """Move stale running healthcare tasks to human review without replaying them."""
    from .security import assert_owner

    assert_owner(actor)
    cutoff = str(stale_before or "").strip()
    if not cutoff:
        raise ValueError("An explicit stale-task cutoff is required.")
    db = get_db()
    rows = db.execute(
        "SELECT id FROM agent_tasks WHERE status='running' AND started_at IS NOT NULL AND started_at<=? ORDER BY id",
        (cutoff,),
    ).fetchall()
    recovered = []
    for row in rows:
        task_id = int(row["id"])
        _update_task(
            task_id,
            "waiting_human",
            result_summary=(
                "A stale worker was found after interruption. The execution outcome is unknown; "
                "the task was not resumed or replayed and needs human verification."
            ),
            last_error_category=FailureCategory.UNKNOWN,
            event_type="execution.recovered_for_review",
        )
        recovered.append(task_id)
    return {"recovered_task_ids": recovered, "executed_tasks": 0, "replayed_tasks": 0}


# ── Internal helpers ───────────────────────────────────────────────────────────
def _update_task(
    task_id: int,
    status: str,
    result_summary: str | None = None,
    attempt_delta: int = 0,
    duration_ms: int | None = None,
    last_error_category: str | None = None,
    actor=None,
    event_type: str | None = None,
    expected_status: str | None = None,
):
    db = get_db()
    now = now_iso()
    previous = db.execute("SELECT status FROM agent_tasks WHERE id=?", (int(task_id),)).fetchone()
    if previous and str(previous["status"]) != status:
        current = str(previous["status"])
        if current in {"completed", "cancelled"} or status not in TASK_TRANSITIONS.get(current, set()):
            raise ValueError(f"Invalid shared task transition: {current} -> {status}.")
    # Build dynamic SQL safely
    sets = ["status=?"]
    params_ordered = [status]

    if status == "running":
        sets.append("started_at=?")
        params_ordered.append(now)
    if status == "cancellation_requested":
        sets.append("cancellation_requested_at=?")
        params_ordered.append(now)
    if status in ("completed", "failed", "cancelled"):
        sets.append("completed_at=?")
        params_ordered.append(now)
    if result_summary is not None:
        sets.append("result_summary=?")
        params_ordered.append(result_summary)
    if last_error_category is not None:
        sets.append("last_error_category=?")
        params_ordered.append(last_error_category)
    if attempt_delta:
        sets.append("attempt_count=attempt_count+1")
    if duration_ms is not None:
        sets.append("duration_ms=?")
        params_ordered.append(max(0, int(duration_ms)))

    sets.append("updated_at=?")
    params_ordered.append(now)
    params_ordered.append(int(task_id))

    where = "WHERE id=?"
    params = list(params_ordered)
    if expected_status is not None:
        where += " AND status=?"
        params.append(str(expected_status))
    updated = db.execute(
        f"UPDATE agent_tasks SET {', '.join(sets)} {where}",
        params,
    )
    if expected_status is not None and int(updated.rowcount or 0) != 1:
        raise ValueError("The task state changed before the requested transition could be recorded.")
    if status == "completed" and result_summary is not None:
        db.execute(
            """UPDATE agent_tasks SET result_summary=CASE
                   WHEN cancellation_requested_at IS NOT NULL THEN ? ELSE ? END
               WHERE id=?""",
            (
                ("A cancellation request arrived after execution started. The handler returned; "
                 "the result does not claim that cancellation stopped it. " + result_summary)[:900],
                result_summary,
                int(task_id),
            ),
        )
        latest = db.execute(
            "SELECT cancellation_requested_at FROM agent_tasks WHERE id=?", (int(task_id),)
        ).fetchone()
        if latest and latest["cancellation_requested_at"]:
            event_type = "execution.completed_after_cancellation_request"
    if previous and str(previous["status"]) != status:
        from .execution_journal import record_task_event
        record_task_event(
            int(task_id), event_type or "task.state_changed",
            from_status=str(previous["status"]), to_status=status, actor=actor,
            details={"error_category": last_error_category} if last_error_category else None,
        )
    db.commit()
    if status == "completed":
        from .execution_journal import release_ready_dependents
        release_ready_dependents(int(task_id))


def _fail_task(task_id: int, started: float, error_msg: str, category: str):
    duration = int((time.perf_counter() - started) * 1000)
    safe_error = redact_operational_text(error_msg, 300)
    _update_task(task_id, "failed", result_summary=safe_error, last_error_category=category, duration_ms=duration)
    _record_attempt(task_id, "failed", safe_error, error_category=category, duration_ms=duration)


def _record_attempt(task_id: int, status: str, message: str = "", error_category: str | None = None, duration_ms: int | None = None):
    db = get_db()
    db.execute(
        "INSERT INTO agent_task_attempts (task_id, status, message, error_category, duration_ms, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (task_id, status, message[:500] if message else "", error_category, duration_ms, now_iso()),
    )
    from .execution_journal import record_task_event
    record_task_event(
        int(task_id), "execution.attempt_recorded",
        details={"attempt_status": status, "error_category": error_category, "duration_ms": duration_ms},
    )
    db.commit()


def _classify_error(exc: Exception) -> str:
    msg = str(exc).lower()
    if "permission" in msg or "unauthorized" in msg or "forbidden" in msg:
        return FailureCategory.PERMISSION_DENIED
    if "consent" in msg:
        return FailureCategory.CONSENT_REQUIRED
    if "approval" in msg:
        return FailureCategory.APPROVAL_REQUIRED
    if "timeout" in msg or "timed out" in msg:
        return FailureCategory.TIMEOUT
    if "unavailable" in msg or "connection" in msg or "refused" in msg:
        return FailureCategory.PROVIDER_UNAVAILABLE
    if "invalid" in msg or "value" in msg:
        return FailureCategory.INVALID_INPUT
    return FailureCategory.UNKNOWN


def _publish_task_event(task: dict, actor, transition: str):
    try:
        from .event_bus import publish_event
        publish_event(
            f"agent.task.{transition}",
            actor=actor,
            entity_type="agent_task",
            entity_id=str(task["id"]),
            status=task["status"],
            agent_name=task["assigned_agent"],
            payload={"task_type": task["task_type"], "attempt_count": task["attempt_count"]},
        )
    except Exception:
        pass
