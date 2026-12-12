"""Shared task lifecycle interface for healthcare and Corporate AI workflows.

``agent_tasks`` is the shared execution identity and idempotency boundary.
Domain records remain authoritative for domain-specific permissions, evidence,
dependencies, approval rules, tools, and result details. This module dispatches
through those existing guarded engines instead of duplicating their policy.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .agent_task_engine import (
    _can_access_task,
    _publish_task_event,
    create_agent_task,
    execute_safe_task,
    get_agent_task,
    retry_task,
)
from .audit_privacy import redact_operational_text
from .db import get_db, now_iso
from .execution_journal import import_domain_evidence_reference, task_dependencies_ready


DOMAINS = {"healthcare", "corporate"}
_DOMAIN_METADATA_KEY = "_zendoc_execution"


def create_execution_task(
    *,
    domain: str = "healthcare",
    task_type: str,
    requested_by: int,
    assigned_agent: str,
    priority: str = "normal",
    risk_level: str = "low_risk",
    max_attempts: int = 3,
    timeout_seconds: int = 30,
    idempotency_key: str | None = None,
    metadata: dict | None = None,
    actor=None,
    _defer_commit: bool = False,
) -> dict:
    """Create a shared task while retaining the caller's domain metadata."""
    domain = str(domain or "healthcare").strip().lower()
    if domain not in DOMAINS:
        raise ValueError("Unsupported execution task domain.")
    task_metadata = dict(metadata or {})
    prior = task_metadata.get(_DOMAIN_METADATA_KEY)
    if isinstance(prior, dict) and prior.get("domain") not in (None, domain):
        raise ValueError("Execution task domain metadata conflicts with the requested domain.")
    task_metadata[_DOMAIN_METADATA_KEY] = {"domain": domain}
    if domain == "corporate" and not task_metadata.get("corporate_task_uid"):
        raise ValueError("Corporate execution tasks must link to their governed domain record.")
    if domain == "healthcare" and task_metadata.get("corporate_task_uid"):
        raise ValueError("Healthcare execution tasks cannot claim a Corporate task link.")
    normalized_key = str(idempotency_key or "").strip()[:160]
    if normalized_key:
        existing = get_db().execute(
            "SELECT * FROM agent_tasks WHERE idempotency_key=?", (normalized_key,)
        ).fetchone()
        if existing and _domain(dict(existing)) != domain:
            raise ValueError("The idempotency key is already assigned to another execution domain.")
    task = create_agent_task(
        task_type=task_type,
        requested_by=requested_by,
        assigned_agent=assigned_agent,
        priority=priority,
        risk_level=risk_level,
        max_attempts=max_attempts,
        timeout_seconds=timeout_seconds,
        idempotency_key=idempotency_key,
        metadata=task_metadata,
        actor=actor,
        _defer_commit=_defer_commit,
    )
    if _domain(task) != domain:
        raise ValueError("The idempotency key resolved to a task from another execution domain.")
    return task


def _metadata(task: dict) -> dict:
    try:
        value = json.loads(task.get("metadata_json") or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _domain(task: dict) -> str:
    metadata = _metadata(task)
    execution = metadata.get(_DOMAIN_METADATA_KEY)
    domain = execution.get("domain") if isinstance(execution, dict) else None
    # Corporate tasks created before the shared-interface rollout already
    # carry this stable cross-reference in their metadata.
    if domain is None and metadata.get("corporate_task_uid"):
        domain = "corporate"
    domain = str(domain or "healthcare").lower()
    if domain not in DOMAINS:
        raise ValueError("Task contains an unsupported execution domain.")
    return domain


def _corporate_record(shared_task: dict) -> dict | None:
    metadata = _metadata(shared_task)
    task_uid = metadata.get("corporate_task_uid")
    if not task_uid:
        return None
    row = get_db().execute(
        "SELECT id,task_uid,agent_task_id FROM corporate_tasks WHERE task_uid=? AND agent_task_id=?",
        (str(task_uid), int(shared_task["id"])),
    ).fetchone()
    return dict(row) if row else None


def get_execution_task(task_id: int, actor=None) -> dict:
    """Return the canonical shared task with its resolved domain label."""
    task = get_agent_task(int(task_id), actor=actor)
    task["execution_domain"] = _domain(task)
    if task["execution_domain"] == "corporate":
        from .security import assert_owner

        assert_owner(actor)
        corporate = _corporate_record(task)
        if corporate is None:
            raise LookupError("Corporate task link is missing or inconsistent.")
        task["domain_task_id"] = int(corporate["id"])
    else:
        task["domain_task_id"] = int(task["id"])
    return task


def execute_execution_task(
    task_id: int,
    actor,
    *,
    healthcare_handler: Callable[[dict], Any] | None = None,
) -> dict:
    """Execute one shared task through its existing domain-specific engine."""
    task = get_agent_task(int(task_id), actor=actor)
    domain = _domain(task)
    if domain == "corporate":
        from .security import assert_owner

        assert_owner(actor)
        corporate = _corporate_record(task)
        if corporate is None:
            raise LookupError("Corporate task link is missing or inconsistent.")
        from .corporate.engine import execute_task as execute_corporate_task

        result = execute_corporate_task(int(corporate["id"]), actor)
        _sync_corporate_evidence(int(task_id), corporate)
        refreshed = get_agent_task(int(task_id), actor=actor)
        refreshed["execution_domain"] = domain
        refreshed["domain_status"] = result.get("status")
        return refreshed
    ready, pending = task_dependencies_ready(int(task_id))
    if not ready:
        from .agent_task_engine import _update_task

        _update_task(
            int(task_id), "waiting_dependency",
            result_summary="Waiting for prerequisite task(s): " + ", ".join(str(row["task_id"]) for row in pending),
            event_type="dependency.blocked",
        )
        result = get_agent_task(int(task_id), actor=actor)
    else:
        result = execute_safe_task(int(task_id), actor, handler_fn=healthcare_handler)
    result["execution_domain"] = domain
    result["domain_status"] = result.get("status")
    return result


def retry_execution_task(task_id: int, actor) -> dict:
    """Retry a healthcare task or advance a Corporate task already requeued.

    Corporate retry scheduling remains controlled by the corporate engine; it
    sets bounded retries and backoff itself. This method never bypasses that
    scheduler or replays a terminal/exhausted attempt.
    """
    task = get_agent_task(int(task_id), actor=actor)
    domain = _domain(task)
    if domain == "healthcare":
        result = retry_task(int(task_id), actor)
        result["execution_domain"] = domain
        return result

    from .security import assert_owner

    assert_owner(actor)
    corporate = _corporate_record(task)
    if corporate is None:
        raise LookupError("Corporate task link is missing or inconsistent.")
    record = get_db().execute(
        "SELECT status FROM corporate_tasks WHERE id=?", (int(corporate["id"]),)
    ).fetchone()
    if not record or record["status"] != "queued":
        raise ValueError("Corporate retries are available only when its bounded engine has requeued the task.")
    from .corporate.engine import execute_task as execute_corporate_task

    result = execute_corporate_task(int(corporate["id"]), actor)
    _sync_corporate_evidence(int(task_id), corporate)
    refreshed = get_agent_task(int(task_id), actor=actor)
    refreshed["execution_domain"] = domain
    refreshed["domain_status"] = result.get("status")
    return refreshed


def cancel_execution_task(task_id: int, actor, reason: str = "Cancelled by an authorized user.") -> dict:
    """Cancel a task only before execution has begun, using domain policy."""
    task = get_agent_task(int(task_id), actor=actor)
    domain = _domain(task)
    if domain == "corporate":
        from .security import assert_owner

        assert_owner(actor)
        corporate = _corporate_record(task)
        if corporate is None:
            raise LookupError("Corporate task link is missing or inconsistent.")
        from .corporate.engine import cancel_task

        cancel_task(actor, int(corporate["id"]))
        result = get_agent_task(int(task_id), actor=actor)
        result["execution_domain"] = domain
        return result

    if not _can_access_task(actor, task):
        raise PermissionError("You cannot cancel this agent task.")
    if task["status"] == "running":
        from .agent_task_engine import _update_task

        _update_task(
            int(task_id), "cancellation_requested",
            result_summary="Cancellation requested after execution started; stop is not confirmed.",
            actor=actor, event_type="execution.cancellation_requested", expected_status="running",
        )
        result = get_agent_task(int(task_id), actor=actor)
        result["execution_domain"] = domain
        result["cancellation_confirmed"] = False
        return result
    if task["status"] == "cancellation_requested":
        task["execution_domain"] = domain
        task["cancellation_confirmed"] = False
        return task
    if task["status"] not in {"queued", "waiting_dependency", "waiting_approval", "waiting_human", "waiting_provider"}:
        raise ValueError("This task state cannot be safely cancelled.")

    db = get_db()
    pending = db.execute(
        "SELECT id FROM agent_approvals WHERE task_id=? AND status='pending' ORDER BY id",
        (int(task_id),),
    ).fetchall()
    if pending:
        from .security import is_owner

        if not is_owner(actor):
            raise PermissionError("An authorized approver must resolve the pending approval before cancellation.")
        now = now_iso()
        approval_ids = []
        for approval in pending:
            approval_id = int(approval["id"])
            db.execute(
                "UPDATE agent_approvals SET status='cancelled',decided_at=?,resolved_at=?,resolved_by=? "
                "WHERE id=? AND status='pending'",
                (now, now, int(actor["id"]), approval_id),
            )
            approval_ids.append(approval_id)

    safe_reason = redact_operational_text(reason, 300) or "Cancelled by an authorized user."
    now = now_iso()
    from .agent_task_engine import _update_task

    _update_task(int(task_id), "cancelled", result_summary=safe_reason, actor=actor)
    if pending:
        from .agent_approvals import _publish_approval_event

        for approval_id in approval_ids:
            _publish_approval_event(approval_id, actor, "cancelled")
    result = get_agent_task(int(task_id), actor=actor)
    _publish_task_event(result, actor, "cancelled")
    result["execution_domain"] = domain
    return result


def _sync_corporate_evidence(shared_task_id: int, corporate_record: dict) -> None:
    """Attach non-verified pointers to evidence already retained by Corporate."""
    row = get_db().execute(
        "SELECT task_uid,evidence_json FROM corporate_tasks WHERE id=? AND agent_task_id=?",
        (int(corporate_record["id"]), int(shared_task_id)),
    ).fetchone()
    if not row:
        return
    try:
        values = json.loads(row["evidence_json"] or "[]")
    except (TypeError, ValueError):
        return
    if not isinstance(values, list):
        return
    for value in values:
        import_domain_evidence_reference(
            int(shared_task_id), "corporate", f"corporate_tasks:{row['task_uid']}", value,
            _defer_commit=True,
        )
    get_db().commit()


def execute_corporate_task(task_id: int, actor) -> dict:
    """Corporate route adapter that enters through the shared task interface."""
    from .security import assert_owner

    assert_owner(actor)
    row = get_db().execute(
        "SELECT id,agent_task_id FROM corporate_tasks WHERE id=?", (int(task_id),)
    ).fetchone()
    if not row:
        raise ValueError("Corporate task not found.")
    if row["agent_task_id"] is None:
        # Preserve pre-link legacy records with the original governed executor.
        from .corporate.engine import execute_task as execute_corporate_task_impl

        return execute_corporate_task_impl(int(task_id), actor)
    linked_task = get_agent_task(int(row["agent_task_id"]), actor=actor)
    if _domain(linked_task) != "corporate":
        raise LookupError("Corporate task points to a shared task from another execution domain.")
    execute_execution_task(int(row["agent_task_id"]), actor)
    from .corporate.engine import get_task

    result = get_task(int(task_id))
    if result is None:
        raise LookupError("Corporate task disappeared after execution.")
    return result


def cancel_corporate_task(task_id: int, actor) -> dict:
    """Corporate route adapter for governed cancellation through this service."""
    from .security import assert_owner

    assert_owner(actor)
    row = get_db().execute(
        "SELECT id,agent_task_id FROM corporate_tasks WHERE id=?", (int(task_id),)
    ).fetchone()
    if not row:
        raise ValueError("Corporate task not found.")
    if row["agent_task_id"] is None:
        from .corporate.engine import cancel_task as cancel_corporate_task_impl

        return cancel_corporate_task_impl(actor, int(task_id))
    cancel_execution_task(int(row["agent_task_id"]), actor, "Cancelled by the human founder.")
    from .corporate.engine import get_task

    result = get_task(int(task_id))
    if result is None:
        raise LookupError("Corporate task disappeared after cancellation.")
    return result


def recover_execution_tasks(actor, stale_after_seconds: int = 900) -> dict:
    """Reconcile stale task state into human review; never replays work."""
    from .security import assert_owner
    from .agent_task_engine import recover_stale_agent_tasks

    assert_owner(actor)
    age = max(60, min(int(stale_after_seconds or 900), 86400))
    stale_before = (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(timespec="seconds")
    healthcare = recover_stale_agent_tasks(actor, stale_before)
    from .corporate.engine import recover_stale_tasks

    corporate = recover_stale_tasks(actor, stale_after_seconds=age)
    return {
        "healthcare": healthcare,
        "corporate": corporate,
        "executed_tasks": 0,
        "replayed_tasks": 0,
        "note": "Recovery marks uncertain outcomes for human review and does not resume or replay work.",
    }
