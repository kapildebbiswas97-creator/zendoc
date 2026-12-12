"""Short-lived, owner-bound authorization for direct private Blob uploads."""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from .community_media import (
    ALLOWED_MEDIA_TYPES,
    EXTENSIONS,
    MAX_COMMUNITY_MEDIA_BYTES,
    MESSAGE_MEDIA_TYPES,
    validate_community_upload,
)
from .db import get_db, now_iso
from .report_intelligence import validate_report_upload
from .vercel_blob_store import VercelBlobStore


MEDICAL_MAX_BYTES = 10 * 1024 * 1024
DIRECT_UPLOAD_INTENT_TTL_SECONDS = 5 * 60
DIRECT_UPLOAD_PROCESSING_LEASE_SECONDS = 5 * 60
DIRECT_UPLOAD_CLEANUP_LEASE_SECONDS = 2 * 60
DIRECT_UPLOAD_CLEANUP_GRACE_SECONDS = 60
DIRECT_UPLOAD_MIN_REMAINING_SECONDS = 60
CLEANUP_BACKOFF_SECONDS = (30, 120, 600, 3600, 21600)
DIRECT_UPLOAD_LOCK_PREFIX = "zendoc-upload-locks/"
PURPOSES = {"medical_record", "community_post", "community_story", "message_media"}
MEDICAL_TYPES = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "txt": "text/plain",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class UploadIntentError(ValueError):
    """An upload intent is invalid, expired, unauthorized, or already consumed."""


def ensure_upload_intent_schema():
    if current_app.extensions.get("zendoc_direct_upload_schema_ready"):
        return
    db = get_db()
    if current_app.config.get("DATABASE_ENGINE") == "postgresql":
        columns = {
            row["column_name"]
            for row in db.execute(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_schema=current_schema() AND table_name='direct_upload_intents'"""
            ).fetchall()
        }
        required = {
            "id", "owner_id", "purpose", "pathname", "original_filename", "mime_type",
            "expected_size_bytes", "maximum_size_bytes", "target_id", "conversation_id",
            "status", "expires_at", "created_at", "completed_at", "processing_lease_until",
            "cleanup_attempts", "cleanup_next_attempt_at", "cleanup_final_status",
            "cleanup_lease_until", "cleanup_object_done", "cleanup_lock_done",
        }
        if not required.issubset(columns):
            raise RuntimeError(
                "PostgreSQL direct-upload schema is not ready; apply the reviewed versioned migration first."
            )
        current_app.extensions["zendoc_direct_upload_schema_ready"] = True
        return
    get_db().execute(
        """
        CREATE TABLE IF NOT EXISTS direct_upload_intents (
            id TEXT PRIMARY KEY,
            owner_id INTEGER NOT NULL,
            purpose TEXT NOT NULL,
            pathname TEXT NOT NULL UNIQUE,
            original_filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            expected_size_bytes INTEGER NOT NULL,
            maximum_size_bytes INTEGER NOT NULL,
            target_id INTEGER,
            conversation_id INTEGER,
            status TEXT NOT NULL DEFAULT 'pending',
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            completed_at TEXT,
            processing_lease_until TEXT,
            cleanup_attempts INTEGER NOT NULL DEFAULT 0,
            cleanup_next_attempt_at TEXT,
            cleanup_final_status TEXT,
            cleanup_lease_until TEXT,
            cleanup_object_done INTEGER NOT NULL DEFAULT 0,
            cleanup_lock_done INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    columns = {
        "processing_lease_until": "TEXT",
        "cleanup_attempts": "INTEGER NOT NULL DEFAULT 0",
        "cleanup_next_attempt_at": "TEXT",
        "cleanup_final_status": "TEXT",
        "cleanup_lease_until": "TEXT",
        "cleanup_object_done": "INTEGER NOT NULL DEFAULT 0",
        "cleanup_lock_done": "INTEGER NOT NULL DEFAULT 0",
    }
    existing = {row["name"] for row in db.execute("PRAGMA table_info(direct_upload_intents)").fetchall()}
    for name, definition in columns.items():
        if name not in existing:
            db.execute(f"ALTER TABLE direct_upload_intents ADD COLUMN {name} {definition}")
    # A processing row without a lease can never become cleanup-eligible.
    # Backfill every such row, not only rows that predate the column.
    db.execute(
        "UPDATE direct_upload_intents SET processing_lease_until=expires_at "
        "WHERE status='processing' AND processing_lease_until IS NULL"
    )
    get_db().execute(
        "CREATE INDEX IF NOT EXISTS idx_direct_upload_owner_status ON direct_upload_intents(owner_id,status,expires_at)"
    )
    db.commit()
    current_app.extensions["zendoc_direct_upload_schema_ready"] = True


def _mime_and_path(purpose: str, filename: str, mime_type: str):
    safe = secure_filename(str(filename or ""))
    if not safe or "." not in safe:
        raise UploadIntentError("Upload filename is invalid.")
    extension = safe.rsplit(".", 1)[1].lower()
    mime = str(mime_type or "").strip().lower()
    if purpose == "medical_record":
        expected = MEDICAL_TYPES.get(extension)
        if not expected or mime not in {expected, "application/octet-stream"}:
            raise UploadIntentError("The medical file extension and type are not allowed.")
        return safe, expected, MEDICAL_MAX_BYTES, f"medical-records/{uuid.uuid4().hex}.{extension}"
    allowed = MESSAGE_MEDIA_TYPES if purpose == "message_media" else ALLOWED_MEDIA_TYPES
    if mime not in allowed or EXTENSIONS.get(mime) != f".{extension}":
        raise UploadIntentError("The media file extension and type are not allowed.")
    return safe, mime, MAX_COMMUNITY_MEDIA_BYTES, f"community-media/{uuid.uuid4().hex}{EXTENSIONS[mime]}"


def _sign_ticket(payload: dict) -> str:
    secret = str(current_app.config.get("SECRET_KEY") or "")
    if len(secret) < 32:
        raise RuntimeError("Secure upload signing is unavailable.")
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    signature = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    sig = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return f"{encoded}.{sig}"


def create_upload_intent(owner_id: int, purpose: str, filename: str, mime_type: str, size_bytes: int,
                         *, target_id: int | None = None, conversation_id: int | None = None) -> dict:
    if not current_app.config.get("DIRECT_UPLOADS_ENABLED"):
        raise RuntimeError("Direct uploads are not enabled for this deployment.")
    purpose = str(purpose or "").strip().lower()
    if purpose not in PURPOSES:
        raise UploadIntentError("Upload purpose is not supported.")
    try:
        size = int(size_bytes)
    except (TypeError, ValueError) as error:
        raise UploadIntentError("Upload size is invalid.") from error
    safe_name, mime, maximum, pathname = _mime_and_path(purpose, filename, mime_type)
    if size < 1 or size > maximum:
        label = "10 MiB" if purpose == "medical_record" else "25 MiB"
        raise UploadIntentError(f"This upload must be between 1 byte and {label}.")

    intent_id = uuid.uuid4().hex
    expires_epoch = int(time.time()) + DIRECT_UPLOAD_INTENT_TTL_SECONDS
    expires_at = datetime.fromtimestamp(expires_epoch, timezone.utc).isoformat(timespec="seconds")
    ensure_upload_intent_schema()
    cleanup_expired_upload_intents()
    get_db().execute(
        """INSERT INTO direct_upload_intents
           (id,owner_id,purpose,pathname,original_filename,mime_type,expected_size_bytes,
            maximum_size_bytes,target_id,conversation_id,status,expires_at,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,'pending',?,?)""",
        (intent_id, int(owner_id), purpose, pathname, safe_name, mime, size, maximum,
         int(target_id) if target_id is not None else None,
         int(conversation_id) if conversation_id is not None else None,
         expires_at, now_iso()),
    )
    get_db().commit()
    payload = {
        "exp": expires_epoch,
        "id": intent_id,
        "max": maximum,
        "mime": mime,
        "owner": int(owner_id),
        "path": pathname,
        "purpose": purpose,
        "size": size,
    }
    return {
        "intent_id": intent_id,
        "pathname": pathname,
        "mime_type": mime,
        "maximum_size_bytes": maximum,
        "upload_ticket": _sign_ticket(payload),
    }


def inspect_ticket(ticket: str) -> dict:
    try:
        encoded, signature = str(ticket or "").split(".", 1)
        secret = str(current_app.config.get("SECRET_KEY") or "").encode("utf-8")
        supplied = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        expected = hmac.new(secret, encoded.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(supplied, expected):
            raise ValueError
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        if int(payload["exp"]) <= int(time.time()):
            raise UploadIntentError("Upload authorization has expired. Select the file again.")
        row = get_db().execute("SELECT * FROM direct_upload_intents WHERE id=?", (payload["id"],)).fetchone()
        if not row or row["status"] != "pending":
            raise UploadIntentError("Upload authorization is no longer valid. Select the file again.")
        expected_fields = {
            "owner": int(row["owner_id"]), "purpose": row["purpose"], "path": row["pathname"],
            "mime": row["mime_type"], "max": int(row["maximum_size_bytes"]),
            "size": int(row["expected_size_bytes"]),
        }
        if any(payload.get(key) != value for key, value in expected_fields.items()):
            raise UploadIntentError("Upload authorization does not match its saved intent.")
        return payload
    except UploadIntentError:
        raise
    except Exception as error:
        raise UploadIntentError("Upload authorization is invalid.") from error


def get_upload_intent(intent_id: str):
    ensure_upload_intent_schema()
    return get_db().execute("SELECT * FROM direct_upload_intents WHERE id=?", (str(intent_id),)).fetchone()


def _iso_after(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=int(seconds))).isoformat(timespec="seconds")


def _iso_before(seconds: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=int(seconds))).isoformat(timespec="seconds")


def _expiry_plus_grace(expires_at: str, seconds: int) -> str:
    try:
        parsed = datetime.fromisoformat(str(expires_at))
    except (TypeError, ValueError):
        return _iso_after(seconds)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (parsed + timedelta(seconds=int(seconds))).isoformat(timespec="seconds")


def _cleanup_delay(attempts: int) -> int:
    index = max(0, min(int(attempts) - 1, len(CLEANUP_BACKOFF_SECONDS) - 1))
    return CLEANUP_BACKOFF_SECONDS[index]


def _schedule_cleanup_retry(intent_id: str, status: str, final_status: str, *, attempts: int | None = None):
    current = get_upload_intent(intent_id)
    if not current:
        return
    retry_count = int(current["cleanup_attempts"] or 0) + 1 if attempts is None else int(attempts)
    get_db().execute(
        """UPDATE direct_upload_intents
           SET status='cleanup_pending', cleanup_final_status=?, cleanup_attempts=?,
               cleanup_next_attempt_at=?, cleanup_lease_until=NULL, processing_lease_until=NULL
           WHERE id=? AND status=?""",
        (final_status, retry_count, _iso_after(_cleanup_delay(retry_count)), str(intent_id), status),
    )
    get_db().commit()


def _claim_cleanup(row, now: str, final_status: str, object_done: bool):
    source_status = str(row["status"])
    attempts = int(row["cleanup_attempts"] or 0) + 1
    lease_seconds = max(DIRECT_UPLOAD_CLEANUP_LEASE_SECONDS, _cleanup_delay(attempts))
    lease_until = _iso_after(lease_seconds)
    cursor = get_db().execute(
        """UPDATE direct_upload_intents
           SET status='cleanup_processing', cleanup_final_status=?, cleanup_lease_until=?,
               cleanup_next_attempt_at=NULL, cleanup_object_done=?,cleanup_attempts=?
           WHERE id=? AND status=?""",
        (final_status, lease_until, 1 if object_done else 0, attempts, str(row["id"]), source_status),
    )
    if cursor.rowcount != 1:
        get_db().rollback()
        return None
    get_db().commit()
    return get_upload_intent(str(row["id"]))


def cleanup_expired_upload_intents(limit: int = 50, *, intent_id: str | None = None):
    """Make one bounded, lease-protected cleanup attempt per eligible intent."""
    ensure_upload_intent_schema()
    now = now_iso()
    grace_cutoff = _iso_before(DIRECT_UPLOAD_CLEANUP_GRACE_SECONDS)
    query = """SELECT * FROM direct_upload_intents
        WHERE ((status='pending' AND expires_at<=?)
            OR (status='processing' AND processing_lease_until IS NOT NULL AND processing_lease_until<=?)
            OR (status='cleanup_pending' AND (cleanup_next_attempt_at IS NULL OR cleanup_next_attempt_at<=?))
            OR (status='cleanup_processing' AND cleanup_lease_until<=?)
            OR (status='completed' AND expires_at<=? AND cleanup_lock_done=0))"""
    params = [grace_cutoff, now, now, now, grace_cutoff]
    if intent_id:
        query += " AND id=?"
        params.append(str(intent_id))
    query += " ORDER BY COALESCE(cleanup_next_attempt_at,expires_at),created_at LIMIT ?"
    params.append(max(1, min(int(limit), 100)))
    rows = get_db().execute(query, tuple(params)).fetchall()
    attempted = 0

    for candidate in rows:
        row = get_upload_intent(str(candidate["id"]))
        if not row:
            continue
        reference = True if row["status"] == "completed" else _intent_object_is_referenced(row)
        final_status = str(row["cleanup_final_status"] or "expired")
        if reference is True:
            final_status = "completed"
        elif reference is None:
            _schedule_cleanup_retry(str(row["id"]), str(row["status"]), final_status)
            attempted += 1
            continue

        object_done = bool(row["cleanup_object_done"]) or reference is True or final_status == "completed"
        if reference is True and row["status"] not in {"cleanup_pending", "cleanup_processing"} and now < row["expires_at"]:
            # Preserve the one-use lock through the full ticket lifetime.
            get_db().execute(
                """UPDATE direct_upload_intents SET status='completed',completed_at=?,
                       processing_lease_until=NULL,cleanup_object_done=1,cleanup_final_status='completed'
                   WHERE id=? AND status=?""",
                (now, str(row["id"]), str(row["status"])),
            )
            get_db().commit()
            continue

        claimed = _claim_cleanup(row, now, final_status, object_done)
        if not claimed:
            continue
        attempted += 1
        delete_object = not bool(claimed["cleanup_object_done"]) and claimed["cleanup_final_status"] != "completed"
        delete_lock = not bool(claimed["cleanup_lock_done"]) and claimed["expires_at"] <= now_iso()
        object_deleted = True if not delete_object else delete_uploaded_object(claimed)
        object_done = bool(claimed["cleanup_object_done"]) or object_deleted
        # Keep the one-use signer lock until the object is confirmed gone (or
        # safely retained). Deleting the lock after a failed object deletion
        # would allow a replay to mint another upload URL for the same path.
        lock_ready = delete_lock and object_done
        lock_deleted = True if claimed["cleanup_lock_done"] else (
            delete_upload_lock(claimed) if lock_ready else False
        )
        lock_done = bool(claimed["cleanup_lock_done"]) or lock_deleted
        lock_deferred = not lock_done and not lock_ready
        if not object_deleted or (delete_lock and not lock_deleted):
            attempts = int(claimed["cleanup_attempts"] or 0)
            retry_after = _iso_after(_cleanup_delay(attempts))
            get_db().execute(
                """UPDATE direct_upload_intents SET status='cleanup_pending',cleanup_attempts=?,
                       cleanup_next_attempt_at=?,cleanup_lease_until=NULL,cleanup_object_done=?,cleanup_lock_done=?
                   WHERE id=? AND status='cleanup_processing'""",
                (attempts, retry_after, 1 if object_done else 0, 1 if lock_done else 0, str(claimed["id"])),
            )
            get_db().commit()
            continue

        if lock_deferred:
            get_db().execute(
                """UPDATE direct_upload_intents SET status='cleanup_pending',cleanup_next_attempt_at=?,
                       cleanup_lease_until=NULL,cleanup_object_done=?,cleanup_lock_done=?
                   WHERE id=? AND status='cleanup_processing'""",
                (
                    _expiry_plus_grace(claimed["expires_at"], DIRECT_UPLOAD_CLEANUP_GRACE_SECONDS),
                    1 if object_done else 0,
                    0,
                    str(claimed["id"]),
                ),
            )
        else:
            terminal = str(claimed["cleanup_final_status"] or "expired")
            completed_at = now_iso() if terminal == "completed" else None
            get_db().execute(
                """UPDATE direct_upload_intents SET status=?,completed_at=?,cleanup_attempts=0,
                       cleanup_next_attempt_at=NULL,cleanup_lease_until=NULL,processing_lease_until=NULL,
                       cleanup_object_done=?,cleanup_lock_done=1
                   WHERE id=? AND status='cleanup_processing'""",
                (terminal, completed_at, 1 if object_done else 0, str(claimed["id"])),
            )
        get_db().commit()
    return attempted


def _intent_object_is_referenced(row):
    purpose = str(row["purpose"])
    pathname = str(row["pathname"])
    try:
        if purpose == "medical_record":
            query = get_db().execute("SELECT 1 FROM medical_records WHERE stored_filename=? LIMIT 1", (pathname,))
        elif purpose == "community_post":
            query = get_db().execute(
                "SELECT 1 FROM health_social_posts WHERE media_storage_key=? AND moderation_status='published' LIMIT 1",
                (pathname,),
            )
        elif purpose == "community_story":
            query = get_db().execute(
                "SELECT 1 FROM health_social_stories WHERE media_storage_key=? AND moderation_status='published' LIMIT 1",
                (pathname,),
            )
        else:
            query = get_db().execute(
                """SELECT 1 FROM message_attachments ma
                   JOIN messages m ON m.id=ma.message_id
                   WHERE m.deleted_at IS NULL
                     AND ma.metadata_json LIKE ? AND ma.metadata_json LIKE ? LIMIT 1""",
                ('%"storage_key"%', f"%{pathname}%"),
            )
        return query.fetchone() is not None
    except Exception:
        # None means the reference check failed; cleanup must retry without
        # deleting or claiming the object is safely retained.
        current_app.logger.warning("direct_upload_reference_check_failed purpose=%s", purpose)
        return None


def set_upload_intent_status(intent_id: str, status: str):
    completed_at = now_iso() if status == "completed" else None
    get_db().execute("UPDATE direct_upload_intents SET status=?,completed_at=? WHERE id=?", (status, completed_at, str(intent_id)))
    get_db().commit()


def verify_uploaded_object(row):
    purpose = str(row["purpose"])
    maximum = int(row["maximum_size_bytes"])
    prefix = "medical-records/" if purpose == "medical_record" else "community-media/"
    store = VercelBlobStore(prefix)
    metadata = store._client().head_blob(store.key(row["pathname"]))
    actual_size = int(metadata.size)
    if actual_size < 1 or actual_size > maximum or actual_size != int(row["expected_size_bytes"]):
        raise UploadIntentError("Uploaded file size did not match the authorized size limit.")
    body, _stored_type = store.read(row["pathname"], maximum)
    if len(body) != actual_size:
        raise UploadIntentError("Uploaded file could not be verified.")
    upload = FileStorage(stream=io.BytesIO(body), filename=row["original_filename"], content_type=row["mime_type"])
    if purpose == "medical_record":
        validate_report_upload(upload)
        return upload, None
    allowed = MESSAGE_MEDIA_TYPES if purpose == "message_media" else ALLOWED_MEDIA_TYPES
    mime_type, safe_name = validate_community_upload(upload, allowed_media_types=allowed)
    from .community_media import StoredCommunityMedia

    stored = StoredCommunityMedia(
        provider="vercel_blob", storage_key=str(row["pathname"]), original_filename=safe_name,
        mime_type=mime_type, media_kind=allowed[mime_type], size_bytes=actual_size,
    )
    return upload, stored


def consume_uploaded_intent(intent_id: str, owner_id: int, purpose: str):
    row = get_upload_intent(intent_id)
    if not row:
        raise UploadIntentError("Upload authorization was not found.")
    if int(row["owner_id"]) != int(owner_id):
        raise PermissionError("Upload authorization belongs to another account.")
    if row["purpose"] != purpose:
        raise UploadIntentError("Upload authorization is for a different upload type.")
    if row["status"] != "pending" or row["expires_at"] <= now_iso():
        raise UploadIntentError("Upload authorization expired or was already used.")
    cursor = get_db().execute(
        """UPDATE direct_upload_intents SET status='processing',processing_lease_until=?
           WHERE id=? AND owner_id=? AND status='pending' AND expires_at>?""",
        (_iso_after(DIRECT_UPLOAD_PROCESSING_LEASE_SECONDS), str(intent_id), int(owner_id), now_iso()),
    )
    if cursor.rowcount != 1:
        get_db().rollback()
        raise UploadIntentError("Upload authorization expired or was already used.")
    get_db().commit()
    row = get_upload_intent(intent_id)
    try:
        return row, verify_uploaded_object(row)
    except Exception as error:
        if _blob_not_found(error):
            # The create-only PUT may still be in flight. Keep the intent and
            # its one-use lock until the ticket expiry plus a grace period,
            # then let cleanup decide whether an object actually exists.
            _queue_intent_cleanup(
                row,
                "failed",
                not_before=_expiry_plus_grace(row["expires_at"], DIRECT_UPLOAD_CLEANUP_GRACE_SECONDS),
            )
        else:
            _queue_intent_cleanup(row, "failed")
            cleanup_expired_upload_intents(intent_id=str(intent_id))
        raise


def _blob_not_found(error) -> bool:
    status = getattr(error, "status_code", None) or getattr(error, "status", None)
    code = str(getattr(error, "code", "") or "").lower()
    name = type(error).__name__.lower()
    return status == 404 or code in {"not_found", "blob_not_found"} or "notfound" in name


def _delete_blob_path(prefix: str, pathname: str, purpose: str) -> bool:
    try:
        store = VercelBlobStore(prefix)
        key = store.key(pathname)
        try:
            store._client().head_blob(key)
        except Exception as error:
            if _blob_not_found(error):
                return True
            raise
        store.delete(key)
        return True
    except Exception as error:
        current_app.logger.warning(
            "direct_upload_cleanup_failed purpose=%s error_type=%s",
            purpose,
            type(error).__name__,
        )
        return False


def delete_uploaded_object(row) -> bool:
    prefix = "medical-records/" if row["purpose"] == "medical_record" else "community-media/"
    return _delete_blob_path(prefix, str(row["pathname"]), str(row["purpose"]))


def delete_upload_lock(row) -> bool:
    intent_id = str(row["id"])
    if not re.fullmatch(r"[a-f0-9]{32}", intent_id):
        current_app.logger.warning("direct_upload_cleanup_invalid_lock_id")
        return False
    return _delete_blob_path(
        DIRECT_UPLOAD_LOCK_PREFIX,
        f"{DIRECT_UPLOAD_LOCK_PREFIX}{intent_id}.lock",
        str(row["purpose"]),
    )


def _queue_intent_cleanup(row, final_status: str, *, not_before: str | None = None):
    if final_status not in {"failed", "expired"}:
        final_status = "failed"
    get_db().execute(
        """UPDATE direct_upload_intents SET status='cleanup_pending',cleanup_final_status=?,
               cleanup_next_attempt_at=?,cleanup_lease_until=NULL,processing_lease_until=NULL
           WHERE id=? AND status IN ('pending','processing','cleanup_pending')""",
        (final_status, not_before or now_iso(), str(row["id"])),
    )
    get_db().commit()


def complete_uploaded_intent(intent_id: str):
    cursor = get_db().execute(
        """UPDATE direct_upload_intents SET status='completed',completed_at=?,
               processing_lease_until=NULL,cleanup_final_status='completed',cleanup_object_done=1
           WHERE id=? AND status='processing'""",
        (now_iso(), str(intent_id)),
    )
    if cursor.rowcount != 1:
        get_db().rollback()
        raise UploadIntentError("Upload authorization was already finalized or expired.")
    get_db().commit()


def fail_uploaded_intent(intent_id: str, row=None):
    if row is None:
        row = get_upload_intent(intent_id)
    if row:
        # A downstream handler may have committed metadata before a later
        # response/audit step failed. Never delete an object still referenced
        # by persisted application data.
        reference = _intent_object_is_referenced(row)
        if reference is True:
            get_db().execute(
                """UPDATE direct_upload_intents SET status='completed',completed_at=?,
                       processing_lease_until=NULL,cleanup_final_status='completed',cleanup_object_done=1
                   WHERE id=? AND status IN ('processing','cleanup_pending','cleanup_processing')""",
                (now_iso(), str(intent_id)),
            )
            get_db().commit()
            return
        _queue_intent_cleanup(row, "failed")
        cleanup_expired_upload_intents(intent_id=str(intent_id))
