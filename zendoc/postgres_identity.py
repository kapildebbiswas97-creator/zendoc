"""Server-side HMAC assertions for transaction-bound PostgreSQL actors."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import uuid


class ActorAssertionError(ValueError):
    """Raised when trusted PostgreSQL actor assertion configuration is invalid."""


def decode_hmac_key(encoded: str) -> bytes:
    try:
        key = base64.b64decode(str(encoded or ""), validate=True)
    except Exception as error:
        raise ActorAssertionError("Actor assertion key configuration is invalid.") from error
    if len(key) < 32:
        raise ActorAssertionError("Actor assertion key must contain at least 256 bits.")
    return key


def make_actor_assertion(
    user_id: int,
    role: str,
    key: bytes,
    key_id: str,
    *,
    now_epoch: int | None = None,
    ttl_seconds: int = 120,
    nonce: str | None = None,
) -> tuple[bytes, bytes]:
    """Return exact canonical payload bytes and its HMAC-SHA256 signature."""
    if not isinstance(key, bytes) or len(key) < 32:
        raise ActorAssertionError("Actor assertion key must contain at least 256 bits.")
    actor_id = int(user_id)
    actor_role = str(role or "").strip().lower()
    selected_key_id = str(key_id or "").strip()
    if actor_id < 1 or not actor_role or len(actor_role) > 64:
        raise ActorAssertionError("Actor assertion identity is invalid.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", selected_key_id):
        raise ActorAssertionError("Actor assertion key id is invalid.")
    ttl = max(1, min(int(ttl_seconds), 300))
    expires_at = int(now_epoch if now_epoch is not None else time.time()) + ttl
    assertion_nonce = str(uuid.UUID(str(nonce))) if nonce else str(uuid.uuid4())
    payload = json.dumps(
        {
            "actor_id": actor_id,
            "expires_at": expires_at,
            "key_id": selected_key_id,
            "nonce": assertion_nonce,
            "role": actor_role,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return payload, hmac.new(key, payload, hashlib.sha256).digest()
