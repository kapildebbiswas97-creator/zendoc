"""Shared durable dependency, event, and evidence journal for agent tasks.

The journal stores references and bounded operational metadata. It does not
copy clinical payloads or mark domain evidence independently verified.
"""
from __future__ import annotations

import hashlib
import json
import re

from .audit_privacy import redact_operational_text
from .db import get_db, now_iso


_SAFE_EVENT_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_TERMINAL_SUCCESS = {"completed"}
_MAX_GRAPH_EDGES = 10000


def _actor_id(actor) -> int | None:
    if actor is None:
        return None
    value = actor.get("id") if isinstance(actor, dict) else None
    try:
        actor_id = int(value)
    except (TypeError, ValueError):
        return None
    return actor_id if actor_id > 0 else None


def _safe_details(details: dict | None) -> str:
    safe = {}
    for key, value in (details or {}).items():
        name = str(key or "").strip().lower()
        if not _SAFE_EVENT_KEY.fullmatch(name):
            continue
        if isinstance(value, bool) or value is None:
            safe[name] = value
        elif isinstance(value, (int, float)):
            safe[name] = value
        elif isinstance(value, str):
            safe[name] = redact_operational_text(value, 120)
    return json.dumps(safe, separators=(",", ":"), sort_keys=True)


def record_task_event(
    task_id: int,
    event_type: str,
    *,
    from_status: str | None = None,
    to_status: str | None = None,
    actor=None,
    evidence_id: int | None = None,
    details: dict | None = None,
) -> int:
    """Append one bounded event in the caller's current database transaction."""
    event_type = str(event_type or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", event_type):
        raise ValueError("Invalid task event type.")
    cursor = get_db().execute(
        """INSERT INTO agent_task_events
           (task_id,evidence_id,event_type,from_status,to_status,actor_id,details_json,created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            int(task_id), evidence_id, event_type,
            str(from_status)[:64] if from_status else None,
            str(to_status)[:64] if to_status else None,
            _actor_id(actor), _safe_details(details), now_iso(),
        ),
    )
    return int(cursor.lastrowid)


def add_task_evidence(
    task_id: int,
    *,
    evidence_type: str,
    source: str,
    source_reference: str | None = None,
    content_sha256: str | None = None,
    summary: str = "",
    idempotency_key: str | None = None,
    source_verified: bool = False,
    verified_by: int | None = None,
    _defer_commit: bool = False,
) -> int:
    """Record evidence metadata without asserting that its source was checked."""
    evidence_type = str(evidence_type or "").strip().lower()[:64]
    source = str(source or "").strip().lower()[:64]
    if not evidence_type or not source:
        raise ValueError("Evidence type and source are required.")
    if content_sha256 and not re.fullmatch(r"[0-9a-f]{64}", str(content_sha256).lower()):
        raise ValueError("Evidence content hash must be a SHA-256 hex digest.")
    if source_verified and (not verified_by or int(verified_by) < 1):
        raise ValueError("Verified evidence must identify the verifying actor.")
    key = str(idempotency_key or "").strip()[:200] or None
    db = get_db()
    if key:
        row = db.execute(
            "SELECT id,task_id FROM agent_task_evidence WHERE idempotency_key=?", (key,)
        ).fetchone()
        if row:
            if int(row["task_id"]) != int(task_id):
                raise ValueError("Evidence idempotency key is already bound to another task.")
            return int(row["id"])
    verified_at = now_iso() if source_verified else None
    cursor = db.execute(
        """INSERT INTO agent_task_evidence
           (task_id,evidence_type,source,source_reference,content_sha256,summary,
            source_verified,verified_by,verified_at,idempotency_key,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            int(task_id), evidence_type, source,
            str(source_reference)[:500] if source_reference else None,
            str(content_sha256).lower() if content_sha256 else None,
            redact_operational_text(str(summary or ""), 300),
            1 if source_verified else 0,
            int(verified_by) if source_verified else None,
            verified_at, key, now_iso(),
        ),
    )
    evidence_id = int(cursor.lastrowid)
    record_task_event(
        int(task_id), "evidence.recorded", evidence_id=evidence_id,
        details={"evidence_type": evidence_type, "source_verified": bool(source_verified)},
    )
    if not _defer_commit:
        db.commit()
    return evidence_id


def add_task_dependency(
    task_id: int,
    depends_on_task_id: int,
    *,
    actor=None,
    required_status: str = "completed",
    _defer_commit: bool = False,
) -> None:
    """Add a same-requester dependency, rejecting self-edges and cycles."""
    task_id, depends_on_task_id = int(task_id), int(depends_on_task_id)
    if task_id == depends_on_task_id:
        raise ValueError("A task cannot depend on itself.")
    if str(required_status) not in _TERMINAL_SUCCESS:
        raise ValueError("Task dependencies may advance only after verified successful completion.")
    db = get_db()
    rows = db.execute(
        "SELECT id,requested_by FROM agent_tasks WHERE id IN (?,?)",
        (task_id, depends_on_task_id),
    ).fetchall()
    tasks = {int(row["id"]): row for row in rows}
    if task_id not in tasks or depends_on_task_id not in tasks:
        raise LookupError("Both dependency tasks must exist.")
    if tasks[task_id]["requested_by"] != tasks[depends_on_task_id]["requested_by"]:
        raise PermissionError("Tasks from different requesters cannot be linked.")
    if tasks[task_id]["requested_by"] is None:
        raise PermissionError("Tasks without an authenticated requester cannot be linked.")
    if actor is not None:
        actor_id = _actor_id(actor)
        if actor_id is None or actor_id != int(tasks[task_id]["requested_by"] or 0):
            from .security import is_owner

            if not is_owner(actor):
                raise PermissionError("Only the task requester or an owner may add a dependency.")

    if getattr(db, "dialect", "sqlite") == "postgresql":
        db.execute("SELECT pg_advisory_xact_lock(741020261212)")
        existing = db.execute(
            "SELECT 1 FROM agent_task_dependencies WHERE task_id=? AND depends_on_task_id=?",
            (task_id, depends_on_task_id),
        ).fetchone()
        if existing:
            return

    existing = db.execute(
        "SELECT 1 FROM agent_task_dependencies WHERE task_id=? AND depends_on_task_id=?",
        (task_id, depends_on_task_id),
    ).fetchone()
    if existing:
        return
    edges = db.execute(
        "SELECT task_id,depends_on_task_id FROM agent_task_dependencies LIMIT ?",
        (_MAX_GRAPH_EDGES + 1,),
    ).fetchall()
    if len(edges) > _MAX_GRAPH_EDGES:
        raise ValueError("Dependency graph exceeds the bounded validation limit.")
    graph: dict[int, list[int]] = {}
    for edge in edges:
        graph.setdefault(int(edge["task_id"]), []).append(int(edge["depends_on_task_id"]))
    pending = [depends_on_task_id]
    visited = set()
    while pending:
        current = pending.pop()
        if current == task_id:
            raise ValueError("Task dependency would create a cycle.")
        if current in visited:
            continue
        visited.add(current)
        pending.extend(graph.get(current, []))
    db.execute(
        """INSERT INTO agent_task_dependencies
           (task_id,depends_on_task_id,required_status,created_by,created_at)
           VALUES (?,?,?,?,?)""",
        (task_id, depends_on_task_id, required_status, _actor_id(actor), now_iso()),
    )
    record_task_event(
        task_id, "dependency.added", actor=actor,
        details={"depends_on_task_id": depends_on_task_id, "required_status": required_status},
    )
    if not _defer_commit:
        db.commit()


def task_dependencies_ready(task_id: int) -> tuple[bool, list[dict]]:
    rows = get_db().execute(
        """SELECT d.depends_on_task_id,d.required_status,t.status
           FROM agent_task_dependencies AS d
           JOIN agent_tasks AS t ON t.id=d.depends_on_task_id
           WHERE d.task_id=? ORDER BY d.depends_on_task_id""",
        (int(task_id),),
    ).fetchall()
    pending = [
        {"task_id": int(row["depends_on_task_id"]), "required_status": row["required_status"], "status": row["status"]}
        for row in rows if row["status"] != row["required_status"]
    ]
    return not pending, pending


def release_ready_dependents(completed_task_id: int, *, commit: bool = True) -> list[int]:
    """Requeue dependency waiters once all of their prerequisites succeeded."""
    db = get_db()
    rows = db.execute(
        """SELECT DISTINCT child.id
           FROM agent_task_dependencies AS edge
           JOIN agent_tasks AS child ON child.id=edge.task_id
           WHERE edge.depends_on_task_id=? AND child.status='waiting_dependency'
             AND NOT EXISTS (
               SELECT 1 FROM agent_task_dependencies AS pending
               JOIN agent_tasks AS prerequisite ON prerequisite.id=pending.depends_on_task_id
               WHERE pending.task_id=child.id AND prerequisite.status<>pending.required_status
             )
           ORDER BY child.id""",
        (int(completed_task_id),),
    ).fetchall()
    released = []
    for row in rows:
        task_id = int(row["id"])
        updated = db.execute(
            "UPDATE agent_tasks SET status='queued',result_summary=NULL,updated_at=? WHERE id=? AND status='waiting_dependency'",
            (now_iso(), task_id),
        )
        if int(updated.rowcount or 0) != 1:
            continue
        record_task_event(
            task_id, "dependency.ready", from_status="waiting_dependency", to_status="queued",
            details={"completed_dependency_task_id": int(completed_task_id)},
        )
        released.append(task_id)
    if released and commit:
        db.commit()
    return released


def import_domain_evidence_reference(
    task_id: int, source: str, reference: str, item, *, _defer_commit: bool = False,
) -> int:
    """Import a stable pointer to existing domain evidence without copying it."""
    canonical = json.dumps(item, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(canonical.encode("utf-8", errors="replace")).hexdigest()
    key = f"domain:{int(task_id)}:{source[:32]}:{digest}"
    return add_task_evidence(
        task_id,
        evidence_type="domain_evidence_reference",
        source=source,
        source_reference=reference,
        content_sha256=digest,
        summary="Evidence pointer copied from a domain workflow; independent source verification is not asserted.",
        idempotency_key=key,
        source_verified=False,
        _defer_commit=_defer_commit,
    )
