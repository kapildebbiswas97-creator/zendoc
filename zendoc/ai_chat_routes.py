"""Conversation-first web UI for ZENDOC AI and Doctor AI.

This is a presentation/orchestration layer over the existing safety-first
ZendocIntelligence engine. It does not add autonomous clinical actions.
"""
from __future__ import annotations

import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, session, url_for

from .ai_types import IntelligenceResult
from .db import get_db, now_iso
from .intelligence import ZendocIntelligence
from .security import login_required


bp = Blueprint("ai_chat", __name__)
DOCTOR_PREFIX = "[Doctor AI] "
DOCTOR_ALLOWED = {
    "emergency", "symptoms", "appointment", "doctor", "hospital", "clinic",
    "pharmacy", "medicine", "mental_wellness", "sleep", "health_records",
    "report_history", "report_intelligence", "medical_report", "health_profile",
    "health_monitoring", "general_assistant",
}
DOCTOR_HEALTH_TERMS = {
    "pain", "fever", "cough", "cold", "rash", "headache", "blood", "heart",
    "chest", "breath", "doctor", "hospital", "clinic", "medicine", "medical",
    "symptom", "report", "test", "health", "sleep", "stress", "injury", "skin",
    "eye", "ear", "stomach", "nausea", "vomit", "weak", "dizzy", "pressure",
    "sugar", "diabetes", "pregnan", "child", "mental", "anxiety", "depress",
}


COPILOT_CONTEXT_KEYS = {
    "operations",
    "provider_connect",
    "provider_workspace",
    "government_workspace",
    "find_care",
    "health_memory",
    "appointments",
    "connect",
    "mental_wellness",
    "family",
    "fitness",
    "community",
    "health_shop",
    "payments",
    "diagnostics",
    "connected_care",
    "carefin",
    "pharmacy",
    "monitoring",
    "dashboard",
    "general",
}


def _source_context(value):
    key = " ".join(str(value or "").strip().split()).lower()[:80]
    return key if key in COPILOT_CONTEXT_KEYS else None


def _mode(value):
    return "doctor" if str(value or "").strip().lower() == "doctor" else "zendoc"


def _conversation_title(message, mode):
    clean = " ".join(str(message or "").strip().split())[:60] or "New conversation"
    return f"{DOCTOR_PREFIX}{clean}" if mode == "doctor" else clean


def _conversation_for_user(conversation_id, user_id):
    if not conversation_id:
        return None
    try:
        conversation_id = int(conversation_id)
    except (TypeError, ValueError):
        return None
    return get_db().execute(
        "SELECT * FROM ai_conversations WHERE id=? AND user_id=?",
        (conversation_id, user_id),
    ).fetchone()


def _conversation_mode(conversation):
    title = str(conversation["title"] or "") if conversation else ""
    return "doctor" if title.startswith(DOCTOR_PREFIX) else "zendoc"


def _create_conversation(user_id, message, mode):
    now = now_iso()
    cursor = get_db().execute(
        "INSERT INTO ai_conversations (user_id,title,created_at,updated_at) VALUES (?,?,?,?)",
        (user_id, _conversation_title(message, mode), now, now),
    )
    get_db().commit()
    return get_db().execute("SELECT * FROM ai_conversations WHERE id=?", (cursor.lastrowid,)).fetchone()


def _recent_conversations(user_id, mode):
    if mode == "doctor":
        return get_db().execute(
            "SELECT * FROM ai_conversations WHERE user_id=? AND title LIKE ? ORDER BY updated_at DESC LIMIT 30",
            (user_id, f"{DOCTOR_PREFIX}%"),
        ).fetchall()
    return get_db().execute(
        "SELECT * FROM ai_conversations WHERE user_id=? AND (title IS NULL OR title NOT LIKE ?) ORDER BY updated_at DESC LIMIT 30",
        (user_id, f"{DOCTOR_PREFIX}%"),
    ).fetchall()


def _history(user_id, conversation_id):
    if not conversation_id:
        return []
    return get_db().execute(
        """
        SELECT * FROM ai_interactions
        WHERE user_id=? AND conversation_id=?
        ORDER BY created_at ASC,id ASC LIMIT 100
        """,
        (user_id, conversation_id),
    ).fetchall()


def _doctor_scope(result, message):
    if result.emergency:
        return result
    lower = str(message or "").lower()
    health_related = any(term in lower for term in DOCTOR_HEALTH_TERMS)
    if result.intent not in DOCTOR_ALLOWED or (result.intent == "general_assistant" and not health_related):
        return IntelligenceResult(
            intent="doctor_ai_scope",
            urgency="routine",
            message=(
                "Doctor AI is reserved for health concerns, symptoms, reports, medicines, care navigation, "
                "and deciding what type of clinician to contact. Use ZENDOC AI for other platform questions."
            ),
            follow_up_questions=["What health concern would you like help organizing?"],
            possible_actions=[{"type": "find_healthcare", "label": "Find healthcare"}],
            provider="doctor_ai_scope_guard",
            safety_notice="Educational guidance only. Doctor AI does not diagnose or prescribe.",
        )
    return result


def _log_interaction(user_id, conversation_id, message, result, latency_ms, mode, *, commit=True):
    db = get_db()
    db.execute(
        """
        INSERT INTO ai_interactions
        (user_id,conversation_id,feature,intent,input_text,output_text,risk_level,model_version,provider,emergency,success,latency_ms,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            user_id,
            conversation_id,
            "doctor_ai" if mode == "doctor" else "zendoc_ai",
            result.intent,
            message[:500],
            result.message,
            result.urgency,
            "zendoc-chat-v2",
            result.provider,
            1 if result.emergency else 0,
            1 if result.success else 0,
            latency_ms,
            now_iso(),
        ),
    )
    db.execute(
        "UPDATE ai_conversations SET last_intent=?,updated_at=? WHERE id=? AND user_id=?",
        (result.intent, now_iso(), conversation_id, user_id),
    )
    if commit:
        db.commit()


def _sdk_csrf_required():
    token = str(request.headers.get("X-CSRF-Token") or "")
    if not token or not secrets.compare_digest(token, str(session.get("csrf_token") or "")):
        abort(400, "Invalid request token")


def _public_sdk_message(value):
    from .slm import classify_privacy

    text = " ".join(str(value or "").split())
    return bool(text) and len(text) <= 3000 and classify_privacy(text, "navigation_help") == "PUBLIC"


@bp.post("/api/v1/ai/sdk/prepare")
@login_required
def prepare_sdk_chat():
    """Authorize public-only ZENDOC AI context before any cloud inference."""
    _sdk_csrf_required()
    if request.headers.get("Origin") and request.headers.get("Origin") != request.host_url.rstrip("/"):
        abort(403, "Cross-origin AI requests are not allowed")
    body = request.get_json(silent=True) or {}
    message = " ".join(str(body.get("message") or "").split())
    if body.get("mode") != "zendoc" or not _public_sdk_message(message):
        return jsonify({"error": "Cloud AI is limited to public, non-personal ZENDOC questions."}), 422

    db = get_db()
    recent = db.execute(
        "SELECT COUNT(*) AS total FROM ai_sdk_requests WHERE user_id=? AND created_at>=?",
        (g.user["id"], (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")),
    ).fetchone()
    if int(recent["total"] or 0) >= 20:
        return jsonify({"error": "The online AI daily request limit has been reached."}), 429
    conversation = _conversation_for_user(body.get("conversation_id"), g.user["id"])
    if body.get("conversation_id") and conversation is None:
        abort(404)
    if conversation is not None:
        if _conversation_mode(conversation) != "zendoc":
            abort(403)
        prior = _history(g.user["id"], conversation["id"])
        for item in prior:
            if not _public_sdk_message(item["input_text"]):
                return jsonify({"error": "This conversation contains private or health information. Continue with the ZENDOC local safety path."}), 422
    else:
        conversation = _create_conversation(g.user["id"], message, "zendoc")

    request_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO ai_sdk_requests (id,user_id,conversation_id,input_text,status,created_at) VALUES (?,?,?,?,'prepared',?)",
        (request_id, g.user["id"], conversation["id"], message, now_iso()),
    )
    db.commit()

    history = []
    for item in _history(g.user["id"], conversation["id"]):
        history.extend((
            {"role": "user", "content": item["input_text"]},
            {"role": "assistant", "content": item["output_text"]},
        ))
    history.append({"role": "user", "content": message})
    from .slm import retrieve_approved_knowledge

    return jsonify({
        "request_id": request_id,
        "conversation_id": conversation["id"],
        "messages": history[-20:],
        "knowledge": retrieve_approved_knowledge(message, "navigation_help", limit=3),
        "provider": "Google Gemini API",
        "model": "gemini-3.5-flash-lite",
    })


@bp.post("/api/v1/ai/sdk/complete")
@login_required
def complete_sdk_chat():
    """Persist a completed online response to the owner's existing chat history."""
    _sdk_csrf_required()
    body = request.get_json(silent=True) or {}
    request_id = str(body.get("request_id") or "")
    output = str(body.get("output") or "").strip()
    provider = str(body.get("provider") or "")
    model = str(body.get("model") or "")
    if not request_id or len(output) > 20000 or not output:
        abort(400, "Invalid completion")
    if provider != "google" or model != "gemini-3.5-flash-lite":
        abort(400, "Unapproved model route")

    db = get_db()
    record = db.execute(
        "SELECT * FROM ai_sdk_requests WHERE id=? AND user_id=?",
        (request_id, g.user["id"]),
    ).fetchone()
    if record is None:
        abort(404)
    if record["status"] == "completed":
        return jsonify({"ok": True, "idempotent": True})
    if record["status"] != "prepared":
        abort(409)

    from .ai_types import IntelligenceResult

    result = IntelligenceResult(
        intent="general_platform_question",
        urgency="routine",
        message=output,
        provider=f"google:{model}",
        success=True,
        conversation_id=record["conversation_id"],
        model_metadata={"provider": "google", "model": model, "sdk": "vercel-ai-sdk"},
    )
    claimed = db.execute(
        "UPDATE ai_sdk_requests SET status='completed',provider=?,model=?,completed_at=? WHERE id=? AND user_id=? AND status='prepared'",
        (provider, model, now_iso(), request_id, g.user["id"]),
    )
    if claimed.rowcount != 1:
        db.rollback()
        abort(409)
    _log_interaction(g.user["id"], record["conversation_id"], record["input_text"], result, 0, "zendoc", commit=False)
    db.commit()
    return jsonify({"ok": True, "conversation_id": record["conversation_id"]})


@bp.route("/ai", methods=("GET", "POST"))
@login_required
def chat_home():
    requested_mode = _mode(request.values.get("mode"))
    conversation = _conversation_for_user(request.values.get("conversation_id"), g.user["id"])
    if conversation:
        requested_mode = _conversation_mode(conversation)

    if request.method == "POST":
        # Compatibility with the previous guided symptom form keeps existing
        # safety regression tests and old bookmarks functional.
        message = (request.form.get("message") or request.form.get("symptoms") or "").strip()
        legacy_feature = str(request.form.get("feature") or "").strip().lower()
        if legacy_feature == "doctor":
            requested_mode = "doctor"
        if not message:
            return redirect(url_for("ai_chat.chat_home", mode=requested_mode))
        if conversation is None:
            conversation = _create_conversation(g.user["id"], message, requested_mode)

        result, latency_ms = ZendocIntelligence().respond(
            message,
            user=g.user,
            conversation=conversation,
            allow_agent_os=requested_mode == "zendoc",
        )
        if requested_mode == "doctor":
            result = _doctor_scope(result, message)
        result.conversation_id = conversation["id"]
        _log_interaction(g.user["id"], conversation["id"], message, result, latency_ms, requested_mode)
        return redirect(
            url_for("ai_chat.chat_home", mode=requested_mode, conversation_id=conversation["id"]) + "#chat-end"
        )

    new_chat = str(request.args.get("new") or "").lower() in {"1", "true", "yes"}
    conversations = _recent_conversations(g.user["id"], requested_mode)
    if new_chat:
        conversation = None
    elif conversation is None and conversations:
        conversation = conversations[0]
    history = _history(g.user["id"], conversation["id"] if conversation else None)
    draft = " ".join(str(request.args.get("draft") or "").strip().split())[:3000]
    source_context = _source_context(request.args.get("context"))
    return render_template(
        "ai_chat.html",
        mode=requested_mode,
        selected_conversation=conversation,
        conversations=conversations,
        history=history,
        draft=draft,
        source_context=source_context,
        online_ai_enabled=(os.environ.get("ZENDOC_AI_FREE_TIER_ONLY", "").lower() == "true" and bool(os.environ.get("GOOGLE_GENERATIVE_AI_API_KEY"))),
    )
