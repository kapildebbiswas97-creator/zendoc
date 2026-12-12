from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from .agent_core import admin_command_center_data, respond_with_core_agent
from .community_media import MESSAGE_MEDIA_TYPES, get_community_media_storage
from .call_signaling import list_incoming_calls
from .connect import (
    create_communication_permission,
    discover_contacts,
    get_conversation,
    get_message_media_access,
    list_communication_permissions,
    list_conversations,
    list_messages,
    mark_read,
    revoke_communication_permission,
    send_message,
    share_native_media_message,
    share_report_message,
    share_video_message,
    start_conversation,
    unread_count,
)
from .db import get_db
from .health_social import block_user, blocked_user_ids, unblock_user
from .direct_uploads import complete_uploaded_intent, consume_uploaded_intent, fail_uploaded_intent
from .human_operations import create_staff_task, list_staff_tasks, update_staff_task, upsert_staff_profile
from .pose_coach import POSE_EXERCISES, list_pose_sessions, save_pose_session
from .routes import audit, require_api_user
from .security import assert_owner, login_required, owner_required, role_required
from .telehealth_provider import get_telehealth_provider
from .telehealth import (
    ensure_consultation_conversation,
    get_consultation,
    get_consultation_conversation,
    get_doctor_availability,
    list_consultation_messages,
    list_consultations,
    request_consultation,
    send_consultation_message,
    set_doctor_availability,
    update_consultation_status,
)
from .video_guidance import build_video_guidance
from .video_intelligence import VIDEO_CATEGORIES, find_educational_video


bp = Blueprint("milestone7", __name__)


def _api_error(error):
    if isinstance(error, PermissionError):
        status = 403
    elif isinstance(error, LookupError):
        status = 404
    else:
        status = 400
    return jsonify({"error": {"code": status, "message": str(error)}}), status


@bp.route("/admin/agent-command-center", methods=("GET", "POST"))
@login_required
@owner_required
def admin_agent_command_center():
    agent_result = None
    if request.method == "POST":
        command = request.form.get("command", "")
        try:
            agent_result = respond_with_core_agent(g.user, command)
            audit("agent_command", "agent_run", str(agent_result["run_id"]))
            flash("Core Agent command completed.", "success")
        except (ValueError, PermissionError) as error:
            flash(str(error), "error")
    return render_template("admin_agent_command_center.html", data=admin_command_center_data(), agent_result=agent_result)


@bp.route("/doctor/availability", methods=("GET", "POST"))
@login_required
@role_required("doctor", "hospital")
def doctor_availability_page():
    if request.method == "POST":
        try:
            set_doctor_availability(g.user, request.form)
            audit("update", "doctor_availability", str(g.user["id"]))
            flash("Availability updated.", "success")
        except (ValueError, LookupError, PermissionError) as error:
            flash(str(error), "error")
        return redirect(url_for("milestone7.doctor_availability_page"))
    try:
        availability = get_doctor_availability(g.user["id"])
    except LookupError:
        availability = None
    return render_template(
        "doctor_availability.html",
        availability=availability,
        telehealth_status=get_telehealth_provider().status(),
    )


@bp.route("/messages", methods=("GET", "POST"))
@login_required
def messages_page():
    if request.method == "POST":
        action = request.form.get("action")
        intent_id = str(request.form.get("upload_intent_id") or "").strip()
        intent_row = None
        message_persisted = False
        try:
            if action == "start":
                conversation = start_conversation(g.user, request.form)
                audit("start", "conversation", str(conversation["id"]))
                flash("Conversation started.", "success")
                return redirect(url_for("milestone7.messages_page", conversation_id=conversation["id"]))
            if action == "send":
                conversation_id = int(request.form.get("conversation_id"))
                upload = request.files.get("media_file")
                stored = None
                if intent_id and current_app.config.get("DIRECT_UPLOADS_ENABLED"):
                    intent_row, (_verified_upload, stored) = consume_uploaded_intent(
                        intent_id, g.user["id"], "message_media"
                    )
                    if int(intent_row["conversation_id"] or 0) != conversation_id:
                        raise PermissionError("Upload authorization belongs to another conversation.")
                    message = share_native_media_message(
                        g.user,
                        conversation_id,
                        {
                            "body": request.form.get("body"),
                            "media_kind": stored.media_kind,
                            "storage_key": stored.storage_key,
                            "mime_type": stored.mime_type,
                            "original_name": stored.original_filename,
                            "size_bytes": stored.size_bytes,
                        },
                    )
                    message_persisted = True
                elif upload and getattr(upload, "filename", ""):
                    try:
                        stored = get_community_media_storage().save(upload, allowed_media_types=MESSAGE_MEDIA_TYPES)
                        message = share_native_media_message(
                            g.user,
                            conversation_id,
                            {
                                "body": request.form.get("body"),
                                "media_kind": stored.media_kind,
                                "storage_key": stored.storage_key,
                                "mime_type": stored.mime_type,
                                "original_name": stored.original_filename,
                                "size_bytes": stored.size_bytes,
                            },
                        )
                    except Exception:
                        if stored is not None:
                            try:
                                get_community_media_storage().delete(stored.storage_key)
                            except Exception:
                                pass
                        raise
                else:
                    message = send_message(g.user, conversation_id, request.form)
                audit("message", "conversation", str(message["conversation_id"]))
                if intent_row is not None:
                    complete_uploaded_intent(intent_id)
                flash("Message sent.", "success")
                return redirect(url_for("milestone7.messages_page", conversation_id=message["conversation_id"]))
            if action == "share_video":
                message = share_video_message(g.user, int(request.form.get("conversation_id")), request.form)
                audit("share", "video_message", str(message["id"]))
                flash("Video shared.", "success")
                return redirect(url_for("milestone7.messages_page", conversation_id=message["conversation_id"]))
            if action == "share_report":
                message = share_report_message(g.user, int(request.form.get("conversation_id")), request.form)
                audit("share", "report_message", str(message["id"]))
                flash("Medical report shared with consent.", "success")
                return redirect(url_for("milestone7.messages_page", conversation_id=message["conversation_id"]))
            if action == "revoke_permission":
                conversation_id = int(request.form.get("conversation_id") or 0)
                permission = revoke_communication_permission(
                    g.user,
                    int(request.form.get("permission_id") or 0),
                )
                audit("revoke", "communication_permission", str(permission["id"]))
                flash("Communication permission revoked.", "success")
                return redirect(
                    url_for(
                        "milestone7.messages_page",
                        conversation_id=conversation_id or None,
                    )
                )
            if action in {"block_contact", "unblock_contact"}:
                conversation_id = int(request.form.get("conversation_id"))
                conversation = get_conversation(g.user, conversation_id)
                other = next(
                    (
                        participant for participant in conversation.get("participants", [])
                        if int(participant.get("id") or 0) != int(g.user["id"])
                    ),
                    None,
                )
                if not other:
                    raise LookupError("Conversation contact not found.")
                if action == "block_contact":
                    block_user(g.user, int(other["id"]))
                    audit("block", "user", str(other["id"]))
                    flash("Account blocked. New private messages, calls and record sharing are now unavailable between these accounts.", "success")
                else:
                    unblock_user(g.user, int(other["id"]))
                    audit("unblock", "user", str(other["id"]))
                    flash("Account unblocked. Normal communication rules apply again.", "success")
                return redirect(url_for("milestone7.messages_page", conversation_id=conversation_id))
        except (ValueError, LookupError, PermissionError) as error:
            if intent_row is not None:
                if not message_persisted:
                    get_db().rollback()
                    fail_uploaded_intent(intent_id, intent_row)
            flash(str(error), "error")
        except Exception:
            if intent_row is not None:
                if not message_persisted:
                    get_db().rollback()
                    fail_uploaded_intent(intent_id, intent_row)
            try:
                get_db().rollback()
            except Exception:
                pass
            current_app.logger.exception("Unexpected ZENDOC Connect message action failure.")
            flash("ZENDOC Connect could not complete that action. Your existing messages were not deleted; please try again.", "error")
        return redirect(url_for("milestone7.messages_page"))

    try:
        conversations = list_conversations(g.user)
    except Exception:
        current_app.logger.exception("ZENDOC Connect conversation list failed.")
        conversations = []
        flash("Some conversations could not be loaded. ZENDOC kept the rest of the app available.", "error")
    selected = None
    messages = []
    selected_id = request.args.get("conversation_id")
    try:
        if selected_id:
            selected = get_conversation(g.user, int(selected_id))
            messages = list_messages(g.user, selected["id"])
        elif conversations:
            selected = conversations[0]
            messages = list_messages(g.user, selected["id"])
    except (TypeError, ValueError, LookupError, PermissionError):
        selected = None
        messages = []
        flash("That conversation is unavailable or you no longer have access to it.", "error")
    except Exception:
        current_app.logger.exception("ZENDOC Connect conversation load failed.")
        selected = None
        messages = []
        flash("The selected conversation could not be loaded. Other ZENDOC features remain available.", "error")

    try:
        contacts = discover_contacts(g.user, request.args.get("q", ""))
    except Exception:
        current_app.logger.exception("ZENDOC Connect contact discovery failed.")
        contacts = []
    try:
        incoming_calls = list_incoming_calls(g.user)
    except Exception:
        current_app.logger.exception("ZENDOC Connect incoming-call lookup failed.")
        incoming_calls = []
    try:
        unread_total = unread_count(g.user)
    except Exception:
        current_app.logger.exception("ZENDOC Connect unread-count lookup failed.")
        unread_total = 0
    try:
        blocked_ids = blocked_user_ids(g.user)
    except Exception:
        current_app.logger.exception("ZENDOC Connect block-list lookup failed.")
        blocked_ids = set()

    communication_permissions = []
    if selected:
        other = next(
            (
                participant for participant in selected.get("participants", [])
                if int(participant.get("id") or 0) != int(g.user["id"])
            ),
            None,
        )
        if other:
            try:
                communication_permissions = list_communication_permissions(
                    g.user,
                    related_user_id=int(other["id"]),
                )
            except Exception:
                current_app.logger.exception("ZENDOC Connect permission list failed.")
                communication_permissions = []

    return render_template(
        "messages.html",
        conversations=conversations,
        selected=selected,
        messages=messages,
        contacts=contacts,
        unread_total=unread_total,
        incoming_calls=incoming_calls,
        q=request.args.get("q", ""),
        blocked_ids=blocked_ids,
        communication_permissions=communication_permissions,
    )


@bp.get("/messages/media/<int:attachment_id>")
@login_required
def message_media_file(attachment_id):
    try:
        media = get_message_media_access(g.user, attachment_id)
        return get_community_media_storage().response(
            media["storage_key"],
            mime_type=media["mime_type"],
            download_name=media["title"],
        )
    except (LookupError, PermissionError, ValueError, RuntimeError):
        abort(404)


@bp.get("/messages/<int:conversation_id>/live")
@login_required
def messages_live_fragment(conversation_id):
    try:
        selected = get_conversation(g.user, conversation_id)
        messages = list_messages(g.user, conversation_id)
    except (LookupError, PermissionError):
        abort(404)
    response = render_template(
        "components/_message_bubbles.html",
        selected=selected,
        messages=messages,
    )
    try:
        live_unread_count = unread_count(g.user)
    except Exception:
        current_app.logger.exception(
            "ZENDOC Connect live unread-count lookup failed after messages loaded."
        )
        live_unread_count = 0
    return response, 200, {
        "Cache-Control": "no-store",
        "X-ZENDOC-Unread-Count": str(live_unread_count),
    }


@bp.get("/videos")
@login_required
def videos_page():
    q = request.args.get("q", "beginner mobility")
    category = request.args.get("category", "fitness")
    try:
        video_data = find_educational_video(g.user, q, category=category, max_results=6)
    except ValueError:
        video_data = {"available": False, "results": [], "reason": "Search for an exercise, health topic, or platform guide.", "guidance": build_video_guidance(q, category), "category": category}
    recent = get_db().execute(
        """
        SELECT query, category, provider, available, result_count, created_at
        FROM video_search_history
        WHERE user_id=?
        ORDER BY created_at DESC LIMIT 8
        """,
        (g.user["id"],),
    ).fetchall()
    return render_template(
        "videos.html",
        video_data=video_data,
        guidance=video_data.get("guidance") or build_video_guidance(q, category),
        categories=VIDEO_CATEGORIES,
        selected_category=video_data.get("category", category),
        q=q,
        recent_searches=[dict(row) for row in recent],
    )


@bp.route("/telehealth", methods=("GET", "POST"))
@login_required
def telehealth_page():
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "request_consultation":
                consultation = request_consultation(g.user, request.form)
                audit("request", "consultation", str(consultation["id"]))
                flash("Consultation request sent. The doctor must accept before chat, voice, or video controls are available.", "success")
            elif action == "update_status":
                consultation = update_consultation_status(g.user, int(request.form.get("consultation_id")), request.form.get("status"), request.form.get("scheduled_for"))
                audit("update", "consultation", str(consultation["id"]))
                flash("Consultation status updated.", "success")
            elif action == "send_message":
                message = send_consultation_message(g.user, int(request.form.get("consultation_id")), request.form)
                audit("message", "consultation", str(message["consultation_id"]))
                flash("Message sent securely.", "success")
        except (ValueError, LookupError, PermissionError) as error:
            flash(str(error), "error")
        return redirect(url_for("milestone7.telehealth_page"))
    doctors = []
    if g.user["role"] == "patient":
        doctors = get_db().execute(
            """
            SELECT u.id,u.name,p.organization,p.specialty
            FROM users u
            JOIN provider_profiles p ON p.user_id=u.id
            WHERE u.active=1 AND u.role IN ('doctor','hospital') AND p.verification_status='verified'
            ORDER BY COALESCE(p.organization,u.name),p.specialty
            """
        ).fetchall()
    return render_template(
        "telehealth.html",
        consultations=list_consultations(g.user),
        doctors=doctors,
        telehealth_status=get_telehealth_provider().status(),
    )


@bp.get("/telehealth/<int:consultation_id>")
@login_required
def telehealth_detail_page(consultation_id):
    try:
        consultation = get_consultation(g.user, consultation_id)
        messages = list_consultation_messages(g.user, consultation_id)
    except (LookupError, PermissionError) as error:
        flash(str(error), "error")
        return redirect(url_for("milestone7.telehealth_page"))
    conversation = None
    if consultation["status"] in {"accepted", "scheduled"} and g.user["role"] != "admin":
        try:
            conversation = ensure_consultation_conversation(g.user, consultation_id)
        except (ValueError, LookupError, PermissionError):
            conversation = get_consultation_conversation(g.user, consultation_id)
    return render_template(
        "telehealth_detail.html",
        consultation=consultation,
        messages=messages,
        conversation=conversation,
        telehealth_status=get_telehealth_provider().status(),
    )


@bp.route("/fitness/pose-coach", methods=("GET", "POST"))
@login_required
@role_required("patient")
def pose_coach_page():
    if request.method == "POST":
        try:
            session = save_pose_session(g.user, request.form)
            audit("create", "fitness_pose_session", str(session["id"]))
            return jsonify({"pose_session": session}), 201
        except (ValueError, LookupError, PermissionError) as error:
            return _api_error(error)
    return render_template("pose_coach.html", exercises=POSE_EXERCISES, sessions=list_pose_sessions(g.user))


@bp.get("/operations")
@login_required
@role_required("admin", "doctor", "hospital", "pharmacy")
def operations_page():
    return render_template("human_operations.html", tasks=list_staff_tasks(g.user))


@bp.post("/api/v1/agent/message")
def api_agent_message():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        result = respond_with_core_agent(user, data.get("message", ""))
        audit("agent_command", "agent_run", str(result["run_id"]), actor=user)
        return jsonify(result)
    except (ValueError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/admin/agent-command-center")
def api_admin_agent_command_center():
    user, error = require_api_user()
    if error:
        return error
    try:
        assert_owner(user)
    except PermissionError:
        abort(403)
    return jsonify(admin_command_center_data())


@bp.put("/api/v1/doctor/availability")
def api_set_doctor_availability():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        availability = set_doctor_availability(user, data)
        audit("update", "doctor_availability", str(availability["doctor_id"]), actor=user)
        return jsonify({"doctor_availability": availability})
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/doctor/<int:doctor_id>/availability")
def api_get_doctor_availability(doctor_id):
    user, error = require_api_user()
    if error:
        return error
    try:
        return jsonify({"doctor_availability": get_doctor_availability(doctor_id)})
    except (LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/contacts")
def api_contacts():
    user, error = require_api_user()
    if error:
        return error
    try:
        return jsonify({"contacts": discover_contacts(user, request.args.get("q", ""))})
    except (ValueError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/conversations")
def api_list_conversations():
    user, error = require_api_user()
    if error:
        return error
    return jsonify({"conversations": list_conversations(user)})


@bp.post("/api/v1/conversations")
def api_start_conversation():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        conversation = start_conversation(user, data)
        audit("start", "conversation", str(conversation["id"]), actor=user)
        return jsonify({"conversation": conversation}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/conversations/<int:conversation_id>")
def api_get_conversation(conversation_id):
    user, error = require_api_user()
    if error:
        return error
    try:
        return jsonify({"conversation": get_conversation(user, conversation_id)})
    except (LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/conversations/<int:conversation_id>/messages")
def api_list_messages(conversation_id):
    user, error = require_api_user()
    if error:
        return error
    try:
        return jsonify({"messages": list_messages(user, conversation_id)})
    except (LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/conversations/<int:conversation_id>/messages")
def api_send_message(conversation_id):
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        message = send_message(user, conversation_id, data)
        audit("message", "conversation", str(conversation_id), actor=user)
        return jsonify({"message": message}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/conversations/<int:conversation_id>/read")
def api_mark_conversation_read(conversation_id):
    user, error = require_api_user()
    if error:
        return error
    try:
        return jsonify(mark_read(user, conversation_id))
    except (LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/conversations/<int:conversation_id>/share-video")
def api_share_video(conversation_id):
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        message = share_video_message(user, conversation_id, data)
        audit("share", "video_message", str(message["id"]), actor=user)
        return jsonify({"message": message}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/conversations/<int:conversation_id>/share-report")
def api_share_report(conversation_id):
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        message = share_report_message(user, conversation_id, data)
        audit("share", "report_message", str(message["id"]), actor=user)
        return jsonify({"message": message}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/communication-permissions")
def api_list_communication_permissions():
    user, error = require_api_user()
    if error:
        return error
    related = request.args.get("related_user_id")
    try:
        related_id = int(related) if related not in (None, "") else None
        permissions = list_communication_permissions(user, related_user_id=related_id)
        return jsonify({"communication_permissions": permissions})
    except (TypeError, ValueError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/communication-permissions/<int:permission_id>/revoke")
def api_revoke_communication_permission(permission_id):
    user, error = require_api_user()
    if error:
        return error
    try:
        permission = revoke_communication_permission(user, permission_id)
        audit("revoke", "communication_permission", str(permission_id), actor=user)
        return jsonify({"communication_permission": permission})
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/communication-permissions")
def api_create_communication_permission():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        permission = create_communication_permission(user, data)
        audit("create", "communication_permission", str(permission["id"]), actor=user)
        return jsonify({"communication_permission": permission}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/messages/unread-count")
def api_unread_count():
    user, error = require_api_user()
    if error:
        return error
    return jsonify({"unread_count": unread_count(user)})


@bp.get("/api/v1/consultations")
def api_list_consultations():
    user, error = require_api_user()
    if error:
        return error
    return jsonify({"consultations": list_consultations(user)})


@bp.post("/api/v1/consultations")
def api_request_consultation():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        consultation = request_consultation(user, data)
        audit("request", "consultation", str(consultation["id"]), actor=user)
        return jsonify({"consultation": consultation}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/consultations/<int:consultation_id>/status")
def api_update_consultation(consultation_id):
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        consultation = update_consultation_status(user, consultation_id, data.get("status"), data.get("scheduled_for"))
        audit("update", "consultation", str(consultation_id), actor=user)
        return jsonify({"consultation": consultation})
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/consultations/<int:consultation_id>/messages")
def api_list_consultation_messages(consultation_id):
    user, error = require_api_user()
    if error:
        return error
    try:
        return jsonify({"messages": list_consultation_messages(user, consultation_id)})
    except (LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/consultations/<int:consultation_id>/messages")
def api_send_consultation_message(consultation_id):
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        message = send_consultation_message(user, consultation_id, data)
        audit("message", "consultation", str(consultation_id), actor=user)
        return jsonify({"message": message}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/fitness/pose-sessions")
def api_save_pose_session():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        session = save_pose_session(user, data)
        audit("create", "fitness_pose_session", str(session["id"]), actor=user)
        return jsonify({"pose_session": session}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/video-intelligence/search")
def api_video_intelligence_search():
    user, error = require_api_user()
    if error:
        return error
    try:
        result = find_educational_video(user, request.args.get("q", ""), category=request.args.get("category", "fitness"))
        audit("search", "video_intelligence", result["category"], actor=user)
        return jsonify(result)
    except (ValueError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/videos/guidance")
def api_video_guidance():
    user, error = require_api_user()
    if error:
        return error
    return jsonify({"guidance": build_video_guidance(request.args.get("q", ""), request.args.get("category", "fitness"))})


@bp.post("/api/v1/staff-profiles")
def api_upsert_staff_profile():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        profile = upsert_staff_profile(user, data)
        audit("upsert", "staff_profile", str(profile["user_id"]), actor=user)
        return jsonify({"staff_profile": profile})
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.get("/api/v1/staff-tasks")
def api_list_staff_tasks():
    user, error = require_api_user()
    if error:
        return error
    return jsonify({"staff_tasks": list_staff_tasks(user)})


@bp.post("/api/v1/staff-tasks")
def api_create_staff_task():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        task = create_staff_task(user, data)
        audit("create", "staff_task", str(task["id"]), actor=user)
        return jsonify({"staff_task": task}), 201
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)


@bp.post("/api/v1/staff-tasks/<int:task_id>/status")
def api_update_staff_task(task_id):
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        task = update_staff_task(user, task_id, data.get("status"), data.get("message"))
        audit("update", "staff_task", str(task_id), actor=user)
        return jsonify({"staff_task": task})
    except (ValueError, LookupError, PermissionError) as error:
        return _api_error(error)
