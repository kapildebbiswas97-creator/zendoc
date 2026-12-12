import hashlib
import json

from .db import get_db, is_integrity_error, now_iso
from .organization_service import provider_resource_context, assert_resource_tenant
from .provider_service import require_verified_provider, require_verified_provider_id
from .security import is_owner
from .telehealth_provider import get_telehealth_provider


DOCTOR_STATUSES = ("available", "busy", "offline", "consultation_only")
CONSULTATION_TYPES = ("chat", "voice", "video")
CONSULTATION_STATUSES = ("requested", "accepted", "rejected", "scheduled", "ended", "cancelled")
CONSULTATION_TRANSITIONS = {
    "requested": {"accepted", "rejected", "scheduled", "cancelled"},
    "accepted": {"scheduled", "ended", "cancelled"},
    "scheduled": {"accepted", "ended", "cancelled"},
    "rejected": set(),
    "ended": set(),
    "cancelled": set(),
}
PATIENT_MESSAGE_POLICIES = ("nobody", "existing_patient", "appointment", "accepted_consultation", "anyone")


def _value(user, key, default=None):
    if user is None:
        return default
    if hasattr(user, "keys") and key in user.keys():
        return user[key]
    return user.get(key, default) if isinstance(user, dict) else default


def _user_id(user):
    return int(_value(user, "id", 0) or 0)


def _doctor_row(doctor_id):
    return get_db().execute(
        "SELECT * FROM users WHERE id=? AND role IN ('doctor','hospital') AND active=1",
        (int(doctor_id),),
    ).fetchone()


def set_doctor_availability(actor, data):
    if _value(actor, "role") not in {"doctor", "hospital", "admin"}:
        raise PermissionError("Only doctors, hospitals, or admins can update doctor availability.")
    doctor_id = int(data.get("doctor_id") or _user_id(actor))
    if _value(actor, "role") != "admin" and doctor_id != _user_id(actor):
        raise PermissionError("Doctors can only update their own availability.")
    if not _doctor_row(doctor_id):
        raise LookupError("Doctor account not found.")
    require_verified_provider_id(doctor_id, allowed_roles={"doctor", "hospital"})
    if _value(actor, "role") in {"doctor", "hospital"}:
        require_verified_provider(actor, allowed_roles={"doctor", "hospital"})
    status = str(data.get("status") or "offline").strip().lower()
    if status not in DOCTOR_STATUSES:
        raise ValueError("Invalid doctor availability status.")
    provider_status = get_telehealth_provider().status()
    if data.get("accepts_voice") and not provider_status.get("supports_voice"):
        raise ValueError("Voice telehealth is not available on this deployment.")
    if data.get("accepts_video") and not provider_status.get("supports_video"):
        raise ValueError("Video telehealth is not available on this deployment.")
    patient_message_policy = str(data.get("patient_message_policy") or "accepted_consultation").strip().lower()
    if patient_message_policy not in PATIENT_MESSAGE_POLICIES:
        raise ValueError("Invalid patient message policy.")
    now = now_iso()
    get_db().execute(
        """
        INSERT INTO doctor_availability
        (doctor_id, status, accepts_chat, accepts_voice, accepts_video, patient_message_policy,
         allow_voice_requests, allow_video_requests, allow_new_consultation_requests, note, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(doctor_id) DO UPDATE SET
            status=excluded.status,
            accepts_chat=excluded.accepts_chat,
            accepts_voice=excluded.accepts_voice,
            accepts_video=excluded.accepts_video,
            patient_message_policy=excluded.patient_message_policy,
            allow_voice_requests=excluded.allow_voice_requests,
            allow_video_requests=excluded.allow_video_requests,
            allow_new_consultation_requests=excluded.allow_new_consultation_requests,
            note=excluded.note,
            updated_at=excluded.updated_at
        """,
        (
            doctor_id,
            status,
            1 if data.get("accepts_chat", True) else 0,
            1 if data.get("accepts_voice") else 0,
            1 if data.get("accepts_video") else 0,
            patient_message_policy,
            1 if data.get("allow_voice_requests") else 0,
            1 if data.get("allow_video_requests") else 0,
            1 if data.get("allow_new_consultation_requests", True) else 0,
            str(data.get("note") or "").strip()[:300] or None,
            now,
        ),
    )
    get_db().commit()
    return get_doctor_availability(doctor_id)


def get_doctor_availability(doctor_id):
    require_verified_provider_id(doctor_id, allowed_roles={"doctor", "hospital"})
    row = get_db().execute(
        """
        SELECT da.*, u.name doctor_name
        FROM doctor_availability da JOIN users u ON u.id=da.doctor_id
        WHERE da.doctor_id=?
        """,
        (int(doctor_id),),
    ).fetchone()
    if row:
        return dict(row)
    doctor = _doctor_row(doctor_id)
    if not doctor:
        raise LookupError("Doctor account not found.")
    return {
        "doctor_id": int(doctor_id),
        "doctor_name": doctor["name"],
        "status": "offline",
        "accepts_chat": 0,
        "accepts_voice": 0,
        "accepts_video": 0,
        "patient_message_policy": "accepted_consultation",
        "allow_voice_requests": 0,
        "allow_video_requests": 0,
        "allow_new_consultation_requests": 1,
        "note": None,
    }


def _resolve_consultation_appointment_id(db, patient_id: int, doctor_id: int, raw_appointment_id) -> int | None:
    """Validate an explicit appointment_id or auto-link an eligible connected appointment."""
    if raw_appointment_id not in (None, ""):
        try:
            appt_id = int(raw_appointment_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("appointment_id must be a valid integer.") from exc
        appt = db.execute(
            "SELECT id, patient_id, provider_id, status FROM appointments WHERE id=?",
            (appt_id,),
        ).fetchone()
        if not appt:
            raise LookupError("Appointment not found.")
        if int(appt["patient_id"]) != int(patient_id):
            raise PermissionError("Cannot link a consultation to another patient's appointment.")
        if appt["provider_id"] is not None and int(appt["provider_id"]) != int(doctor_id):
            raise ValueError("The selected appointment belongs to a different provider.")
        return appt_id

    # GAP-6: Auto-link to an active care journey's staged appointment for this
    # patient & doctor, or fall back to the latest confirmed appointment.
    try:
        journeys = db.execute(
            """
            SELECT provenance_json FROM care_journeys
            WHERE patient_id=? AND status='active'
              AND state IN ('APPOINTMENT_STAGED', 'WAITING_PROVIDER', 'WAITING_VISIT')
            ORDER BY updated_at DESC, id DESC
            LIMIT 5
            """,
            (int(patient_id),),
        ).fetchall()
        for row in journeys:
            try:
                prov = json.loads(row["provenance_json"] or "{}")
            except Exception:
                prov = {}
            cand_id = prov.get("appointment_id")
            if cand_id:
                appt = db.execute(
                    """
                    SELECT id FROM appointments
                    WHERE id=? AND patient_id=? AND provider_id=? AND status IN ('requested', 'confirmed')
                    """,
                    (int(cand_id), int(patient_id), int(doctor_id)),
                ).fetchone()
                if appt:
                    return int(appt["id"])
    except Exception:
        pass

    confirmed = db.execute(
        """
        SELECT id FROM appointments
        WHERE patient_id=? AND provider_id=? AND status='confirmed'
        ORDER BY updated_at DESC, id DESC
        LIMIT 1
        """,
        (int(patient_id), int(doctor_id)),
    ).fetchone()
    return int(confirmed["id"]) if confirmed else None


def request_consultation(actor, data):
    if _value(actor, "role") != "patient":
        raise PermissionError("Only patients can request consultations.")
    doctor_id = int(data.get("doctor_id") or 0)
    if not _doctor_row(doctor_id):
        raise LookupError("Doctor account not found.")
    require_verified_provider_id(doctor_id, allowed_roles={"doctor", "hospital"})
    consultation_type = str(data.get("consultation_type") or "chat").strip().lower()
    if consultation_type not in CONSULTATION_TYPES:
        raise ValueError("Invalid consultation type.")
    provider_status = get_telehealth_provider().status()
    capability_key = f"supports_{consultation_type}"
    if not provider_status.get(capability_key):
        raise ValueError(
            f"{consultation_type.title()} telehealth is not available on this deployment."
        )
    availability = get_doctor_availability(doctor_id)
    if not availability.get("allow_new_consultation_requests", 1):
        raise ValueError("This provider is not accepting new consultation requests.")
    if consultation_type == "voice" and not (
        availability.get("accepts_voice") and availability.get("allow_voice_requests")
    ):
        raise ValueError("This provider is not accepting voice consultation requests.")
    if consultation_type == "video" and not (
        availability.get("accepts_video") and availability.get("allow_video_requests")
    ):
        raise ValueError("This provider is not accepting video consultation requests.")
    reason = str(data.get("reason") or "").strip()
    if not reason:
        raise ValueError("Consultation reason is required.")
    now = now_iso()
    tenant = provider_resource_context(doctor_id)
    db = get_db()
    resolved_appointment_id = _resolve_consultation_appointment_id(
        db, _user_id(actor), doctor_id, data.get("appointment_id")
    )
    fingerprint_source = "|".join(
        [
            str(_user_id(actor)),
            str(doctor_id),
            consultation_type,
            reason[:500],
            str(data.get("scheduled_for") or ""),
            str(resolved_appointment_id or ""),
        ]
    )
    request_fingerprint = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()
    existing = db.execute(
        """
        SELECT id FROM consultation_requests
        WHERE request_fingerprint=?
          AND status IN ('requested','accepted','scheduled')
        ORDER BY id DESC LIMIT 1
        """,
        (request_fingerprint,),
    ).fetchone()
    if existing:
        replay = get_consultation(actor, existing["id"])
        replay["idempotent_replay"] = True
        return replay

    try:
        cursor = db.execute(
            """
            INSERT INTO consultation_requests
            (patient_id, doctor_id, appointment_id, consultation_type, status, reason, scheduled_for,
             organization_id, organization_location_id, request_fingerprint, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'requested', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _user_id(actor),
                doctor_id,
                resolved_appointment_id,
                consultation_type,
                reason[:500],
                data.get("scheduled_for"),
                tenant["organization_id"],
                tenant["organization_location_id"],
                request_fingerprint,
                now,
                now,
            ),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            existing = db.execute(
                "SELECT id FROM consultation_requests WHERE request_fingerprint=?",
                (request_fingerprint,),
            ).fetchone()
            if existing:
                replay = get_consultation(actor, existing["id"])
                replay["idempotent_replay"] = True
                return replay
        raise
    db.commit()
    return get_consultation(actor, cursor.lastrowid)


def list_consultations(actor):
    uid = _user_id(actor)
    role = _value(actor, "role")
    if role == "admin":
        if not is_owner(actor):
            raise PermissionError("Only the configured ZENDOC owner may view all consultations.")
        where = "1=1"
        params = ()
    elif role in {"doctor", "hospital"}:
        require_verified_provider(actor, allowed_roles={"doctor", "hospital"})
        where = "cr.doctor_id=?"
        params = (uid,)
    else:
        where = "cr.patient_id=?"
        params = (uid,)
    rows = get_db().execute(
        f"""
        SELECT cr.*, patient.name patient_name, doctor.name doctor_name
        FROM consultation_requests cr
        JOIN users patient ON patient.id=cr.patient_id
        JOIN users doctor ON doctor.id=cr.doctor_id
        WHERE {where}
        ORDER BY cr.created_at DESC
        """,
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def get_consultation(actor, consultation_id):
    uid = _user_id(actor)
    role = _value(actor, "role")
    row = get_db().execute(
        """
        SELECT cr.*, patient.name patient_name, doctor.name doctor_name, room.id room_id,
               room.provider room_provider, room.status room_status
        FROM consultation_requests cr
        JOIN users patient ON patient.id=cr.patient_id
        JOIN users doctor ON doctor.id=cr.doctor_id
        LEFT JOIN consultation_rooms room ON room.consultation_id=cr.id
        WHERE cr.id=?
        """,
        (int(consultation_id),),
    ).fetchone()
    if not row:
        raise LookupError("Consultation not found.")
    if role == "admin":
        if not is_owner(actor):
            raise PermissionError("Only the configured ZENDOC owner may access arbitrary consultations.")
    elif uid not in {row["patient_id"], row["doctor_id"]}:
        raise PermissionError("You cannot access another consultation.")
    if role in {"doctor", "hospital"}:
        require_verified_provider(actor, allowed_roles={"doctor", "hospital"})
        assert_resource_tenant(actor, dict(row))
    return dict(row)


def update_consultation_status(actor, consultation_id, status, scheduled_for=None):
    consultation = get_consultation(actor, consultation_id)
    role = _value(actor, "role")
    uid = _user_id(actor)
    status = str(status or "").strip().lower()
    if status not in CONSULTATION_STATUSES:
        raise ValueError("Invalid consultation status.")
    if role not in {"admin", "doctor", "hospital"} or (role != "admin" and uid != consultation["doctor_id"]):
        raise PermissionError("Only the assigned doctor can accept, reject, schedule, or end this consultation.")
    if role == "admin":
        from .security import assert_owner
        assert_owner(actor)

    current_status = str(consultation.get("status") or "requested").strip().lower()
    if status == current_status:
        return consultation
    if status not in CONSULTATION_TRANSITIONS.get(current_status, set()):
        raise ValueError(f"Consultation cannot transition from {current_status} to {status}.")
    now = now_iso()
    db = get_db()
    updated = db.execute(
        """
        UPDATE consultation_requests
        SET status=?, scheduled_for=COALESCE(?, scheduled_for), updated_at=?
        WHERE id=? AND status=?
        """,
        (status, scheduled_for, now, consultation_id, current_status),
    )
    if updated.rowcount != 1:
        db.rollback()
        raise ValueError("Consultation changed concurrently; refresh before retrying.")

    room = None
    if status in {"accepted", "scheduled"} and not consultation.get("room_id"):
        room = get_telehealth_provider().create_room(consultation_id)
    if room:
        get_db().execute(
            """
            INSERT INTO consultation_rooms
            (consultation_id, room_token_hash, provider, status, organization_id, organization_location_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                consultation_id, room["room_token_hash"], room["provider"], room["status"],
                consultation.get("organization_id"), consultation.get("organization_location_id"), now
            ),
        )
    if status in {"accepted", "scheduled"}:
        try:
            ensure_consultation_conversation(actor, consultation_id)
        except (ValueError, LookupError, PermissionError):
            # The consultation state remains authoritative even if the messaging
            # surface cannot be opened yet; the detail page reports the limitation.
            pass
    if status == "ended":
        get_db().execute("UPDATE consultation_rooms SET status='ended', ended_at=? WHERE consultation_id=?", (now, consultation_id))
    db.commit()
    return get_consultation(actor, consultation_id)


def send_consultation_message(actor, consultation_id, data):
    consultation = get_consultation(actor, consultation_id)
    body = str(data.get("body") or "").strip()
    if not body:
        raise ValueError("Message body is required.")
    cursor = get_db().execute(
        """
        INSERT INTO consultation_messages
        (consultation_id, sender_id, body, attachment_record_id, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (consultation["id"], _user_id(actor), body[:2000], data.get("attachment_record_id"), now_iso()),
    )
    get_db().commit()
    return dict(get_db().execute("SELECT * FROM consultation_messages WHERE id=?", (cursor.lastrowid,)).fetchone())


def list_consultation_messages(actor, consultation_id):
    consultation = get_consultation(actor, consultation_id)
    uid = _user_id(actor)
    get_db().execute(
        "UPDATE consultation_messages SET read_at=COALESCE(read_at, ?) WHERE consultation_id=? AND sender_id<>?",
        (now_iso(), consultation["id"], uid),
    )
    get_db().commit()
    rows = get_db().execute(
        """
        SELECT cm.*, u.name sender_name, u.role sender_role
        FROM consultation_messages cm JOIN users u ON u.id=cm.sender_id
        WHERE cm.consultation_id=?
        ORDER BY cm.created_at ASC
        """,
        (consultation["id"],),
    ).fetchall()
    return [dict(row) for row in rows]



def get_consultation_conversation(actor, consultation_id: int):
    """Return the active ZENDOC Connect conversation scoped to a consultation."""
    consultation = get_consultation(actor, consultation_id)
    uid = _user_id(actor)
    row = get_db().execute(
        """
        SELECT c.*
        FROM conversations c
        JOIN conversation_participants cp ON cp.conversation_id=c.id
        WHERE c.status='active'
          AND cp.user_id=?
          AND c.context_type='consultation'
          AND c.context_id=?
        ORDER BY c.updated_at DESC,c.id DESC
        LIMIT 1
        """,
        (uid, str(int(consultation_id))),
    ).fetchone()
    return dict(row) if row else None


def ensure_consultation_conversation(actor, consultation_id: int):
    """Create/reuse a conversation after a consultation is accepted/scheduled."""
    consultation = get_consultation(actor, consultation_id)
    if str(consultation["status"]) not in {"accepted", "scheduled"}:
        raise ValueError("Consultation chat/call access begins after provider acceptance.")
    existing = get_consultation_conversation(actor, consultation_id)
    if existing:
        return existing
    if _value(actor, "role") == "admin":
        return None
    target_id = (
        int(consultation["doctor_id"])
        if int(consultation["patient_id"]) == _user_id(actor)
        else int(consultation["patient_id"])
    )
    from .connect import start_conversation
    conversation = start_conversation(
        actor,
        {
            "target_user_id": target_id,
            "context_type": "consultation",
            "context_id": str(int(consultation_id)),
            "title": f"Telehealth: {consultation['patient_name']} · {consultation['doctor_name']}",
        },
    )
    return conversation
