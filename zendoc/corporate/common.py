"""Shared helpers for the additive ZENDOC Corporate AI Office.

These helpers keep the corporate layer boring and auditable: UUID-based public
identifiers, JSON columns with safe parsing, aggregate-only reads, and an
append-only corporate audit trail.
"""
from __future__ import annotations

import json
import hashlib
import re
import uuid
from datetime import datetime, timezone

from ..db import get_db, now_iso


def new_uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def utc_now() -> str:
    return now_iso()


def parse_datetime(value) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def dumps(value) -> str:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return "{}"


def loads(raw, default=None):
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list, tuple)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def as_dict(row) -> dict | None:
    if row is None:
        return None
    try:
        return dict(row)
    except (TypeError, ValueError):
        return None


def as_list(rows) -> list[dict]:
    return [item for item in (as_dict(row) for row in rows or ()) if item is not None]


def scalar(sql: str, params=(), default=None, limit: int = None, offset: int = None):
    """Return one scalar, or a safe default when an optional table is absent.

    Additive pagination support: limit and offset can be specified to
    constrain the query result set. When limit is provided, the query
    uses LIMIT clause; offset is applied as OFFSET clause.
    """
    # Build query with LIMIT/OFFSET if specified
    sql_parts = [sql.strip()]
    if limit is not None:
        # Ensure we don't add LIMIT if already present in sql
        sql_upper = sql_parts[0].upper()
        if "LIMIT" not in sql_upper:
            sql_parts[0] = f"{sql_parts[0].rstrip()} LIMIT {int(limit)}"
    if offset is not None:
        sql_upper = sql_parts[0].upper()
        if "OFFSET" not in sql_upper:
            sql_parts[0] = f"{sql_parts[0].rstrip()} OFFSET {int(offset)}"
    full_sql = " ".join(sql_parts)
    try:
        row = get_db().execute(full_sql, tuple(params or ())).fetchone()
    except Exception:
        return default
    if row is None:
        return default
    try:
        return row[0]
    except (KeyError, IndexError, TypeError):
        try:
            return dict(row).get("value")
        except Exception:
            return default


def rows(sql: str, params=()) -> list[dict]:
    try:
        # Add pagination support: limit and offset
        sql_parts = [sql.strip()]
        # Note: limit/offset not added at this layer; callers can use
        # the sql string directly with LIMIT/OFFSET clauses.
        return as_list(get_db().execute(sql, tuple(params or ())).fetchall())
    except Exception:
        return []


def row(sql: str, params=()) -> dict | None:
    try:
        return as_dict(get_db().execute(sql, tuple(params or ())).fetchone())
    except Exception:
        return None


def sanitize_text(value, limit: int = 2000) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return text[:limit]


AUDIT_GENESIS_HASH = "GENESIS"


def _audit_event_hash(previous_hash: str, event: dict) -> str:
    payload = json.dumps(
        {
            "previous_hash": previous_hash,
            "audit_uid": event["audit_uid"],
            "actor_type": event["actor_type"],
            "actor_key": event["actor_key"],
            "action": event["action"],
            "entity_type": event["entity_type"],
            "entity_id": event["entity_id"],
            "detail_json": event["detail_json"],
            "created_at": event["created_at"],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def audit(
    *,
    actor_type: str,
    actor_key: str,
    action: str,
    entity_type: str,
    entity_id=None,
    detail: dict | None = None,
) -> str:
    audit_uid = new_uid("audit")
    event = {
        "audit_uid": audit_uid,
        "actor_type": sanitize_text(actor_type, 40) or "system",
        "actor_key": sanitize_text(actor_key, 120) or "system",
        "action": sanitize_text(action, 120),
        "entity_type": sanitize_text(entity_type, 80),
        "entity_id": None if entity_id is None else sanitize_text(entity_id, 120),
        "detail_json": dumps(detail or {}),
        "created_at": utc_now(),
    }
    db = get_db()
    db.execute(
        """
        INSERT INTO corporate_audit
        (audit_uid,actor_type,actor_key,action,entity_type,entity_id,detail_json,created_at)
        VALUES (?,?,?,?,?,?,?,?)
        """,
        (
            event["audit_uid"],
            event["actor_type"],
            event["actor_key"],
            event["action"],
            event["entity_type"],
            event["entity_id"],
            event["detail_json"],
            event["created_at"],
        ),
    )
    inserted = db.execute(
        "SELECT id FROM corporate_audit WHERE audit_uid=?", (audit_uid,)
    ).fetchone()
    audit_id = int(dict(inserted)["id"])
    last = db.execute(
        "SELECT sequence,event_hash FROM corporate_audit_chain ORDER BY sequence DESC LIMIT 1"
    ).fetchone()
    previous_hash = str(last["event_hash"]) if last else AUDIT_GENESIS_HASH
    sequence = int(last["sequence"]) + 1 if last else 1
    event_hash = _audit_event_hash(previous_hash, event)
    db.execute(
        """
        INSERT INTO corporate_audit_chain (audit_id,sequence,prev_hash,event_hash,created_at)
        VALUES (?,?,?,?,?)
        """,
        (audit_id, sequence, previous_hash, event_hash, event["created_at"]),
    )
    return audit_uid


def verify_audit_chain() -> dict:
    """Recompute the additive SHA-256 chain without modifying audit history.

    Legacy events written before P8 remain readable and are reported as an
    unchained prefix. They are not deleted or rewritten.
    """
    chained = rows(
        """
        SELECT c.sequence,c.prev_hash,c.event_hash,c.audit_id,
               a.audit_uid,a.actor_type,a.actor_key,a.action,a.entity_type,
               a.entity_id,a.detail_json,a.created_at
        FROM corporate_audit_chain c
        JOIN corporate_audit a ON a.id=c.audit_id
        ORDER BY c.sequence
        """
    )
    total_events = int(scalar("SELECT COUNT(*) FROM corporate_audit", default=0) or 0)
    legacy_events = int(
        scalar(
            "SELECT COUNT(*) FROM corporate_audit WHERE id NOT IN "
            "(SELECT audit_id FROM corporate_audit_chain)",
            default=0,
        )
        or 0
    )
    if not chained:
        return {
            "status": "empty" if total_events else "empty",
            "verified": True,
            "chained_events": 0,
            "legacy_events": legacy_events,
            "total_events": total_events,
            "broken_at": None,
            "reason": "No P8 hash-chained events exist yet.",
        }
    previous_hash = AUDIT_GENESIS_HASH
    expected_sequence = 1
    for record in chained:
        sequence = int(record["sequence"])
        if sequence != expected_sequence:
            return {
                "status": "broken",
                "verified": False,
                "chained_events": len(chained),
                "legacy_events": legacy_events,
                "total_events": total_events,
                "broken_at": sequence,
                "reason": f"Sequence gap: expected {expected_sequence}, found {sequence}.",
            }
        if str(record["prev_hash"]) != previous_hash:
            return {
                "status": "broken",
                "verified": False,
                "chained_events": len(chained),
                "legacy_events": legacy_events,
                "total_events": total_events,
                "broken_at": sequence,
                "reason": "Previous-event hash link does not match.",
            }
        recomputed = _audit_event_hash(previous_hash, record)
        if recomputed != str(record["event_hash"]):
            return {
                "status": "broken",
                "verified": False,
                "chained_events": len(chained),
                "legacy_events": legacy_events,
                "total_events": total_events,
                "broken_at": sequence,
                "reason": "Event content does not match its stored hash.",
            }
        previous_hash = str(record["event_hash"])
        expected_sequence += 1
    return {
        "status": "verified",
        "verified": True,
        "chained_events": len(chained),
        "legacy_events": legacy_events,
        "total_events": total_events,
        "broken_at": None,
        "reason": "All P8 hash-chained events are internally consistent.",
    }


def human_actor(user) -> tuple[str, str, int | None]:
    """Return audit identity for the authenticated human owner."""
    if user is None:
        return "human", "unknown", None
    try:
        user_id = user["id"]
    except (KeyError, TypeError):
        user_id = getattr(user, "id", None)
    email = ""
    try:
        email = user["email_normalized"] or user["email"]
    except (KeyError, TypeError):
        email = getattr(user, "email", "") or ""
    return "human", sanitize_text(email, 120) or "owner", user_id


def human_id(user) -> int | None:
    if user is None:
        return None
    try:
        return int(user["id"])
    except (KeyError, TypeError, ValueError):
        try:
            return int(getattr(user, "id"))
        except (TypeError, ValueError):
            return None


def month_key(value: str | None = None) -> str:
    raw = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}", raw):
        return raw
    return datetime.now(timezone.utc).strftime("%Y-%m")
