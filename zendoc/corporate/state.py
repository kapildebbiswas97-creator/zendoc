"""Human controls and permission enforcement for the Corporate AI Office.

The founder is the only subject allowed to change controls, grant or revoke
permissions, or decide approvals. Every execution path re-reads persisted state
so a pause, safe-mode switch or revocation takes effect on the next action.
"""
from __future__ import annotations

import json

from ..db import get_db
from ..security import assert_owner
from .common import audit, dumps, human_actor, human_id, new_uid, rows, scalar, utc_now
from .organization import (
    AGENTS,
    HUMAN_ONLY_PERMISSIONS,
    PERMISSION_CATALOG,
    get_corporate_agent,
)


PAID_PROVIDERS = {
    "anthropic",
    "azure_openai",
    "bedrock",
    "google",
    "openai",
    "openai_compatible",
}
FREE_PROVIDER_POLICY = "free_only"


class CorporateControlError(RuntimeError):
    """Raised when a human control blocks the requested corporate action."""


DEFAULT_CONTROLS = {
    "global_execution": ("active", "All corporate AI execution is enabled."),
    "safe_mode": ("off", "Safe mode limits corporate agents to read-only analysis."),
    "provider_policy": (
        FREE_PROVIDER_POLICY,
        "Paid inference is denied by design. Only local or verified free providers may run.",
    ),
    "emergency_note": ("", "Reason for the most recent emergency control action."),
}


def state_map() -> dict:
    result = {key: value for key, (value, _note) in DEFAULT_CONTROLS.items()}
    for record in rows("SELECT state_key,state_value,note,updated_at FROM corporate_system_state"):
        result[record["state_key"]] = record["state_value"]
    return result


def state_note(key: str) -> str:
    record = rows(
        "SELECT note FROM corporate_system_state WHERE state_key=? LIMIT 1", (key,)
    )
    return record[0]["note"] if record else ""


def set_state(key: str, value: str, *, actor, note: str = "") -> None:
    get_db().execute(
        """
        INSERT INTO corporate_system_state (state_key,state_value,updated_by,updated_at,note)
        VALUES (?,?,?,?,?)
        ON CONFLICT(state_key) DO UPDATE SET
            state_value=excluded.state_value,
            updated_by=excluded.updated_by,
            updated_at=excluded.updated_at,
            note=excluded.note
        """,
        (key, value, human_id(actor), utc_now(), note[:500]),
    )


def is_paused() -> bool:
    return state_map().get("global_execution") == "paused"


def is_safe_mode() -> bool:
    return state_map().get("safe_mode") == "on"


def assert_execution_allowed(risk_level: str) -> None:
    """Backend gate used by every corporate task execution path."""
    controls = state_map()
    if controls.get("global_execution") == "paused":
        raise CorporateControlError(
            "Corporate execution is paused by the human founder. Resume it before running tasks."
        )
    if controls.get("safe_mode") == "on" and risk_level != "read_only":
        raise CorporateControlError(
            "Safe mode is on. Only read-only analysis may run until a human turns safe mode off."
        )


def assert_provider_allowed(provider: str) -> None:
    provider = str(provider or "").strip().lower()
    if not provider:
        raise ValueError("A model provider is required.")
    if provider in PAID_PROVIDERS:
        raise PermissionError(
            "Corporate policy denies paid inference. Use the deterministic planner or an approved local provider."
        )


def has_agent_permission(agent_key: str, permission_key: str) -> bool:
    agent = get_corporate_agent(agent_key)
    if agent is None:
        return False
    if permission_key in HUMAN_ONLY_PERMISSIONS:
        return False
    if permission_key not in PERMISSION_CATALOG:
        return False
    active = scalar(
        """
        SELECT COUNT(*) FROM corporate_permissions
        WHERE subject_type='agent' AND subject_key=? AND permission_key=? AND status='active'
        """,
        (agent_key, permission_key),
        default=0,
    )
    return bool(int(active or 0))


def active_permissions_for_agent(agent_key: str) -> set[str]:
    return {
        record["permission_key"]
        for record in rows(
            """
            SELECT permission_key FROM corporate_permissions
            WHERE subject_type='agent' AND subject_key=? AND status='active'
            """,
            (agent_key,),
        )
        if record["permission_key"] in PERMISSION_CATALOG
    }


def department_for_agent(agent_key: str) -> str:
    agent = get_corporate_agent(agent_key)
    return agent.department if agent else "unassigned"


def grant_permission(actor, subject_key: str, permission_key: str, note: str = "") -> dict:
    """Owner-only. AI agents cannot grant, request-in-code or escalate permissions."""
    assert_owner(actor)
    agent = get_corporate_agent(subject_key)
    if agent is None:
        raise ValueError("Unknown corporate agent.")
    permission_key = str(permission_key or "").strip()
    if permission_key in HUMAN_ONLY_PERMISSIONS or permission_key not in PERMISSION_CATALOG:
        raise PermissionError("That permission is human-only or outside the approved catalogue.")
    if has_agent_permission(subject_key, permission_key):
        return {"status": "already_active", "permission_key": permission_key}
    grant_uid = new_uid("grant")
    actor_type, actor_key, _actor_id = human_actor(actor)
    get_db().execute(
        """
        INSERT INTO corporate_permissions
        (permission_uid,subject_type,subject_key,permission_key,scope_json,status,
         granted_by,granted_at,revoked_by,revoked_at,note)
        VALUES (?,?,?,?,?,'active',?,?,NULL,NULL,?)
        """,
        (
            grant_uid,
            "agent",
            subject_key,
            permission_key,
            dumps({"department": agent.department, "source": "founder_grant"}),
            human_id(actor),
            utc_now(),
            note[:500],
        ),
    )
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="permission.grant",
        entity_type="corporate_permission",
        entity_id=grant_uid,
        detail={"agent": subject_key, "permission": permission_key, "note": note[:300]},
    )
    get_db().commit()
    return {"status": "granted", "permission_uid": grant_uid, "permission_key": permission_key}


def revoke_permission(actor, permission_id: int, note: str = "") -> dict:
    assert_owner(actor)
    record = get_db().execute(
        "SELECT * FROM corporate_permissions WHERE id=? AND status='active'", (permission_id,)
    ).fetchone()
    if record is None:
        return {"status": "not_active"}
    record = dict(record)
    get_db().execute(
        """
        UPDATE corporate_permissions
        SET status='revoked',revoked_by=?,revoked_at=?,note=?
        WHERE id=? AND status='active'
        """,
        (human_id(actor), utc_now(), note[:500] or record.get("note"), permission_id),
    )
    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="permission.revoke",
        entity_type="corporate_permission",
        entity_id=str(permission_id),
        detail={
            "agent": record.get("subject_key"),
            "permission": record.get("permission_key"),
            "note": note[:300],
        },
    )
    get_db().commit()
    return {"status": "revoked", "permission_key": record.get("permission_key")}


def revoke_agent_permission(actor, agent_key: str, permission_key: str, note: str = "") -> int:
    """Revoke every active row for one agent/permission pair. Owner-only."""
    assert_owner(actor)
    active_rows = rows(
        """
        SELECT id FROM corporate_permissions
        WHERE subject_type='agent' AND subject_key=? AND permission_key=? AND status='active'
        """,
        (agent_key, permission_key),
    )
    for record in active_rows:
        revoke_permission(actor, int(record["id"]), note=note)
    return len(active_rows)


def apply_control(actor, action: str, note: str = "") -> dict:
    """Owner-only pause, resume, safe-mode and emergency-stop controls."""
    assert_owner(actor)
    action = str(action or "").strip().lower()
    note = str(note or "").strip()
    if action == "pause":
        set_state("global_execution", "paused", actor=actor, note=note or "Paused by the founder.")
    elif action == "resume":
        set_state("global_execution", "active", actor=actor, note=note or "Resumed by the founder.")
    elif action == "safe_mode_on":
        set_state("safe_mode", "on", actor=actor, note=note or "Safe mode enabled by the founder.")
    elif action == "safe_mode_off":
        set_state("safe_mode", "off", actor=actor, note=note or "Safe mode disabled by the founder.")
    elif action == "emergency_stop":
        set_state("global_execution", "paused", actor=actor, note=note or "Emergency stop.")
        set_state("safe_mode", "on", actor=actor, note=note or "Emergency stop.")
        set_state("emergency_note", note or "Emergency stop activated.", actor=actor, note=note)
    else:
        raise ValueError("Unsupported control action.")
    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action=f"control.{action}",
        entity_type="corporate_control",
        entity_id="global",
        detail={"note": note[:300], "state": state_map()},
    )
    get_db().commit()
    return {"status": "ok", "controls": state_map()}


def set_agent_status(actor, agent_key: str, status: str) -> dict:
    assert_owner(actor)
    agent = get_corporate_agent(agent_key)
    if agent is None:
        raise ValueError("Unknown corporate agent.")
    status = str(status or "").strip().lower()
    if status not in {"active", "paused"}:
        raise ValueError("Agent status must be active or paused.")
    get_db().execute(
        "UPDATE corporate_agents SET status=?,updated_at=? WHERE agent_key=?",
        (status, utc_now(), agent_key),
    )
    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="agent.status",
        entity_type="corporate_agent",
        entity_id=agent_key,
        detail={"status": status},
    )
    get_db().commit()
    return {"status": "ok", "agent": agent_key, "agent_status": status}


def ensure_system_state() -> None:
    for key, (value, note) in DEFAULT_CONTROLS.items():
        get_db().execute(
            """
            INSERT INTO corporate_system_state (state_key,state_value,updated_by,updated_at,note)
            SELECT ?,?,NULL,?,?
            WHERE NOT EXISTS (SELECT 1 FROM corporate_system_state WHERE state_key=?)
            """,
            (key, value, utc_now(), note, key),
        )


def controls_summary() -> dict:
    controls = state_map()
    return {
        "global_execution": controls.get("global_execution", "active"),
        "safe_mode": controls.get("safe_mode", "off"),
        "provider_policy": controls.get("provider_policy", FREE_PROVIDER_POLICY),
        "emergency_note": controls.get("emergency_note", ""),
        "paused": controls.get("global_execution") == "paused",
        "safe_mode_on": controls.get("safe_mode") == "on",
    }


def permission_catalog() -> list[dict]:
    return [
        {
            "key": key,
            "description": description,
            "human_only": key in HUMAN_ONLY_PERMISSIONS,
        }
        for key, description in sorted(PERMISSION_CATALOG.items())
    ]
