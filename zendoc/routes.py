import hashlib
import hmac
import os
import time
from datetime import datetime, timedelta, timezone

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from .ai import MODEL_VERSION, assistant_answer, doctor_prediction, mental_health_support
from .auth import ACCOUNT_EXISTS_MESSAGE, INVALID_CREDENTIALS_MESSAGE, email_exists, user_by_normalized_email, validate_email
from .db import ROLES, get_db, is_integrity_error, now_iso
from .email_delivery import email_delivery_status, send_transactional_email
from .email_verification import (
    email_verification_status,
    issue_email_verification_token,
    resolve_email_verification_token,
    verify_email_token,
)
from .health_analytics import METRIC_TYPES, create_measurement, get_health_trend
from .health_timeline import add_timeline_event
from .healthcare_finder import HealthcareFinder, normalize_query
from .intelligence import ZendocIntelligence
from .provider_operations import provider_operational_metrics
from .provider_network import (
    create_provider_prospect,
    list_provider_prospects,
    provider_network_metrics,
    update_provider_prospect,
)
from .beta_invitation import (
    create_beta_invitation,
    list_beta_invitations,
    redeem_beta_invitation,
    resolve_beta_invitation,
    revoke_beta_invitation,
)
from .provider_invitation import (
    accept_provider_invitation,
    create_provider_invitation,
    list_provider_invitations,
    resolve_provider_invitation,
)
from .provider_onboarding import (
    EVIDENCE_TYPES,
    list_provider_evidence,
    provider_onboarding_status,
    review_provider_evidence,
    set_provider_verification_status,
    submit_provider_evidence,
)
from .provider_service import (
    PROVIDER_ROLES,
    SPECIALTIES,
    VERIFICATION_STATES,
    available_slots,
    book_provider_slot,
    create_schedule,
    get_provider_profile_for_user,
    get_public_provider_profile,
    require_verified_provider,
    search_registered_providers,
    upsert_provider_profile,
)
from .report_intelligence import REPORT_TYPES, store_report_upload, store_report_upload_from_blob
from .record_storage import get_record_storage
from .direct_uploads import (
    cleanup_expired_upload_intents,
    complete_uploaded_intent,
    consume_uploaded_intent,
    create_upload_intent,
    fail_uploaded_intent,
)
from .organization_service import assert_resource_tenant
from .database_reliability import backup_readiness, readiness_report
from .data_freshness import ingestion_freshness_report
from .data_refresh import (
    create_data_refresh_task,
    data_refresh_operations,
    update_data_refresh_task,
)
from .security import csrf_token, hash_token, is_owner, load_user_and_check_csrf, login_required, new_token, owner_required, role_required, start_user_session
from .startup_analytics import care_journey_conversion, india_coverage_quality, provider_onboarding_funnel, record_finder_search, record_product_activity, retention_metrics, startup_metrics, submit_finder_feedback, user_activation_funnel
from .startup_finance import create_financial_entry, create_financial_snapshot, financial_kpis, list_financial_entries
from .investor_dashboard import investor_traction_snapshot
from .founder_readiness import founder_readiness_snapshot
from .business_api import (
    BusinessApiRateLimitError,
    authenticate_business_api_key,
    business_api_integration_status,
    business_api_metrics,
    business_api_self_usage,
    create_business_api_client,
    issue_business_api_key,
    list_business_api_clients,
    revoke_business_api_key,
    update_business_api_client,
)
from .policy_acceptance import record_registration_policy_acceptance
from .partner_audit import list_partner_audit_events, partner_audit_metrics
from .partner_handoffs import create_partner_booking_handoff, get_partner_booking_handoff, list_all_partner_booking_handoffs, list_partner_booking_handoffs, list_provider_booking_handoffs, owner_update_partner_booking_handoff, partner_operations_metrics, provider_update_partner_booking_handoff
from .institution_pilots import (
    create_institution_pilot,
    create_pilot_milestone,
    institution_pilot_metrics,
    list_institution_pilots,
    pilot_execution_summary,
    record_pilot_usage_snapshot,
    update_institution_pilot,
    update_pilot_milestone,
)
from .public_data_ingestion import search_public_healthcare_entities
from .public_entity_claims import (
    list_my_public_entity_claims,
    list_public_entity_claims,
    review_public_entity_claim,
    submit_public_entity_claim,
)


bp = Blueprint("main", __name__)
ALLOWED_UPLOADS = {"pdf", "png", "jpg", "jpeg", "txt", "doc", "docx"}
ALLOWED_MIME_PREFIXES = ("application/pdf", "image/", "text/plain")
RATE_BUCKETS = {}  # test/development fallback only

APPOINTMENT_TRANSITIONS = {
    "requested": {"confirmed", "cancelled"},
    "confirmed": {"completed", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}


@bp.before_app_request
def before_request():
    auth_response = load_user_and_check_csrf()
    if auth_response is not None:
        return auth_response
    check_rate_limit()

    # In strict public release, invited provider accounts may sign in to finish
    # onboarding, but they cannot use operational provider surfaces until their
    # provider profile is owner-verified.
    if (
        current_app.config.get("PUBLIC_RELEASE_REQUIRED")
        and g.get("user") is not None
        and g.user["role"] in PROVIDER_ROLES
    ):
        profile = get_provider_profile_for_user(g.user["id"])
        verified = bool(profile and str(profile["verification_status"]) == "verified")
        if not verified:
            endpoint = str(request.endpoint or "")
            allowed_endpoints = {
                "main.provider_profile",
                "main.provider_evidence_submit_web",
                "main.provider_schedule",
                "main.provider_public_entity_claim_submit_web",
                "main.finder",
                "main.provider_detail",
                "main.profile",
                "main.notifications",
                "main.logout",
            }
            if (
                endpoint
                and endpoint not in allowed_endpoints
                and not endpoint.startswith("provider_onboarding.")
                and not endpoint.startswith("public_launch.")
                and endpoint != "static"
            ):
                if request.path.startswith("/api/"):
                    return jsonify({
                        "error": {
                            "code": 403,
                            "message": (
                                "Provider verification is required before using operational provider capabilities."
                            ),
                        }
                    }), 403
                flash(
                    "Complete provider verification before using operational provider capabilities.",
                    "warning",
                )
                return redirect(url_for("main.provider_profile"))


def future_iso(minutes):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _verification_url(token):
    base_url = str(current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or request.url_root.rstrip("/")
    return f"{base_url}{url_for('main.verify_email', token=token)}"


def _send_verification_email(user, token):
    delivery = email_delivery_status()
    if not delivery.get("transactional_email"):
        raise RuntimeError("Transactional email delivery is not configured.")
    link = _verification_url(token)
    return send_transactional_email(
        user["email"],
        "Verify your ZENDOC email address",
        (
            "Verify the email address for your ZENDOC account.\n\n"
            f"Open this link to verify your email: {link}\n\n"
            "The link expires in 24 hours. If you did not create or request this account, ignore this message."
        ),
    )


@bp.app_errorhandler(400)
def bad_request(error):
    return render_error(error, 400, "Bad request")


@bp.app_errorhandler(401)
def unauthorized(error):
    return render_error(error, 401, "Unauthorized")


@bp.app_errorhandler(403)
def forbidden(error):
    return render_error(error, 403, "Forbidden")


@bp.app_errorhandler(404)
def not_found(error):
    return render_error(error, 404, "Not found")


@bp.app_errorhandler(429)
def too_many_requests(error):
    return render_error(error, 429, "Too many requests")


@bp.app_errorhandler(500)
def server_error(error):
    current_app.logger.exception("Unhandled server error: %s", error)
    return render_error(error, 500, "Internal server error")


def render_error(error, status, message):
    if request.path.startswith("/api/"):
        return jsonify({"error": {"code": status, "message": message}}), status
    return render_template("error.html", status=status, message=message), status


def check_rate_limit():
    path = str(request.path or "")
    sensitive_web_post = request.method == "POST" and (
        path == "/login"
        or path.startswith("/login/")
        or path.startswith("/register/")
        or path in {
            "/forgot-password",
            "/reset-password",
            "/resend-verification",
            "/verify-email",
            "/provider-invitation/accept",
            "/account-deletion",
            "/account-deletion/confirm",
        }
    )
    sensitive_api = path.startswith("/api/v1/auth/") or path == "/api/v1/account"
    is_api = path.startswith("/api/")

    if sensitive_web_post or sensitive_api:
        limit = int(current_app.config.get("AUTH_RATE_LIMIT_PER_MINUTE", 20))
        scope = "auth"
    elif is_api:
        limit = int(current_app.config.get("RATE_LIMIT_PER_MINUTE", 120))
        scope = "api"
    else:
        return

    if request.headers.get("X-Zendoc-Gateway-Verified") == "1":
        remote = request.headers.get("X-Vercel-Forwarded-For") or request.headers.get("X-Forwarded-For")
    else:
        remote = request.remote_addr or "unknown"
    remote = str(remote or "unknown").split(",", 1)[0].strip()
    client_hash = hashlib.sha256(remote.encode("utf-8")).hexdigest()[:32]
    bucket_key = f"{client_hash}:{scope}:{path}"
    window = int(time.time()) // 60

    # Keep isolated test apps independent from one another while preserving
    # deterministic throttling inside each app instance.
    if current_app.config.get("TESTING"):
        test_scope = str(current_app.config.get("DATABASE") or id(current_app._get_current_object()))
        test_bucket_key = f"{test_scope}:{bucket_key}"
        bucket = RATE_BUCKETS.get(test_bucket_key)
        if not bucket or bucket["window"] != window:
            RATE_BUCKETS[test_bucket_key] = {"window": window, "count": 1}
            return
        bucket["count"] += 1
        if bucket["count"] > limit:
            abort(429)
        return

    db = get_db()
    now = now_iso()
    try:
        row = db.execute(
            "SELECT count FROM api_rate_limit_buckets WHERE bucket_key=? AND window_id=?",
            (bucket_key, window),
        ).fetchone()
        if row:
            db.execute(
                "UPDATE api_rate_limit_buckets SET count=count+1, updated_at=? WHERE bucket_key=? AND window_id=?",
                (now, bucket_key, window),
            )
        else:
            try:
                db.execute(
                    "INSERT INTO api_rate_limit_buckets (bucket_key,window_id,count,updated_at) VALUES (?,?,1,?)",
                    (bucket_key, window, now),
                )
            except Exception as error:
                if not is_integrity_error(error):
                    raise
                db.rollback()
                db.execute(
                    "UPDATE api_rate_limit_buckets SET count=count+1, updated_at=? WHERE bucket_key=? AND window_id=?",
                    (now, bucket_key, window),
                )
        db.commit()
        current = db.execute(
            "SELECT count FROM api_rate_limit_buckets WHERE bucket_key=? AND window_id=?",
            (bucket_key, window),
        ).fetchone()
        if current and int(current["count"]) > limit:
            abort(429)

        if window % 10 == 0:
            db.execute("DELETE FROM api_rate_limit_buckets WHERE window_id<?", (window - 120,))
            db.commit()
    except Exception:
        db.rollback()
        raise


@bp.app_context_processor
def globals_for_templates():
    user = g.get("user")
    provider_verification_status = None
    provider_operational_access = True
    if user is not None and user["role"] in PROVIDER_ROLES:
        profile = get_provider_profile_for_user(user["id"])
        provider_verification_status = (
            str(profile["verification_status"]) if profile else "profile_required"
        )
        provider_operational_access = (
            not current_app.config.get("PUBLIC_RELEASE_REQUIRED")
            or provider_verification_status == "verified"
        )
    return {
        "csrf_token": csrf_token(),
        "current_user": user,
        "roles": ROLES,
        "specialties": SPECIALTIES,
        "provider_verification_status": provider_verification_status,
        "provider_operational_access": provider_operational_access,
    }


def normalize_role(role):
    role = (role or "").lower()
    if role not in ROLES:
        abort(404)
    return role


def degraded_finder_result(query, message=None):
    warning = str(
        message
        or "Healthcare search is temporarily limited. ZENDOC stayed available instead of returning an internal-server error."
    ).strip()
    return {
        "query": dict(query or {}),
        "registered_providers": [],
        "official_public_directory": [],
        "claimed_public_directory_links": [],
        "external_places": {
            "available": False,
            "results": [],
            "message": "External healthcare discovery is temporarily unavailable.",
            "source": "degraded",
        },
        "results": [],
        "source_tiers": {
            "zendoc_verified": 0,
            "official_public_directory_not_zendoc_verified": 0,
            "approved_public_listings_merged_into_verified": 0,
            "external_unverified": 0,
        },
        "search_status": "degraded",
        "warnings": [warning],
        "message": warning,
    }


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_UPLOADS


def allowed_mimetype(mimetype):
    return not mimetype or mimetype in ALLOWED_MIME_PREFIXES or any(mimetype.startswith(prefix) for prefix in ALLOWED_MIME_PREFIXES)


def require_form_fields(*fields):
    missing = [field for field in fields if not request.form.get(field, "").strip()]
    if missing:
        flash(f"Missing required fields: {', '.join(missing)}.", "error")
        return False
    return True


def require_json_fields(data, *fields):
    missing = [field for field in fields if not str(data.get(field, "")).strip()]
    if missing:
        return jsonify({"error": {"code": 400, "message": f"Missing required fields: {', '.join(missing)}"}}), 400
    return None


def create_notification(user_id, title, message):
    from .notification_providers import deliver_notification
    return deliver_notification(user_id, title, message, channel="in_app")


def get_or_create_conversation(user_id, conversation_id=None, title=None):
    db = get_db()
    if conversation_id:
        row = db.execute(
            "SELECT * FROM ai_conversations WHERE id=? AND user_id=?",
            (conversation_id, user_id),
        ).fetchone()
        if row:
            return row
    now = now_iso()
    cursor = db.execute(
        "INSERT INTO ai_conversations (user_id,title,created_at,updated_at) VALUES (?,?,?,?)",
        (user_id, title or "ZENDOC conversation", now, now),
    )
    db.commit()
    return db.execute("SELECT * FROM ai_conversations WHERE id=?", (cursor.lastrowid,)).fetchone()


def log_ai_interaction(user_id, feature, input_text, result, latency_ms=None, conversation_id=None):
    if isinstance(result, dict):
        intent = result.get("intent", feature)
        output_text = result.get("message") or result.get("summary", "")
        risk_level = result.get("urgency") or result.get("risk_level", "low")
        provider = result.get("provider", "legacy")
        emergency = result.get("emergency", False)
        success = result.get("success", True)
    else:
        intent = getattr(result, "intent", feature)
        output_text = getattr(result, "message", "")
        risk_level = getattr(result, "urgency", "low")
        provider = getattr(result, "provider", "structured")
        emergency = getattr(result, "emergency", False)
        success = getattr(result, "success", True)
    get_db().execute(
        """
        INSERT INTO ai_interactions
        (user_id,conversation_id,feature,intent,input_text,output_text,risk_level,model_version,provider,emergency,success,latency_ms,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            user_id,
            conversation_id,
            feature,
            intent,
            input_text[:500],
            output_text,
            risk_level,
            MODEL_VERSION,
            provider,
            1 if emergency else 0,
            1 if success else 0,
            latency_ms,
            now_iso(),
        ),
    )


def audit(action, entity_type, entity_id=None, actor=None):
    audit_actor = actor or g.get("user")
    actor_id = audit_actor["id"] if audit_actor else None
    get_db().execute(
        "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, created_at) VALUES (?, ?, ?, ?, ?)",
        (actor_id, action, entity_type, entity_id, now_iso()),
    )


def stats_for(user):
    db = get_db()
    if user["role"] == "admin":
        if not is_owner(user):
            raise PermissionError("Only the configured ZENDOC owner may view global platform statistics.")

        from .demo_truth import synthetic_demo_provider_profile_ids, synthetic_demo_user_ids

        demo_user_ids = synthetic_demo_user_ids(db)
        demo_profile_ids = synthetic_demo_provider_profile_ids(db)
        user_rows = db.execute("SELECT id FROM users").fetchall()
        appointment_rows = db.execute(
            "SELECT patient_id,provider_id FROM appointments"
        ).fetchall()
        record_rows = db.execute("SELECT owner_id FROM medical_records").fetchall()
        provider_rows = db.execute("SELECT id FROM provider_profiles").fetchall()

        return {
            "Users": sum(1 for row in user_rows if int(row["id"]) not in demo_user_ids),
            "Appointments": sum(
                1
                for row in appointment_rows
                if int(row["patient_id"]) not in demo_user_ids
                and (row["provider_id"] is None or int(row["provider_id"]) not in demo_user_ids)
            ),
            "Records": sum(
                1 for row in record_rows
                if int(row["owner_id"]) not in demo_user_ids
            ),
            "Providers": sum(
                1 for row in provider_rows
                if int(row["id"]) not in demo_profile_ids
            ),
        }
    return {
        "Appointments": db.execute(
            "SELECT COUNT(*) c FROM appointments WHERE patient_id=? OR provider_id=?",
            (user["id"], user["id"]),
        ).fetchone()["c"],
        "Records": db.execute("SELECT COUNT(*) c FROM medical_records WHERE owner_id=?", (user["id"],)).fetchone()["c"],
        "Unread": db.execute(
            "SELECT COUNT(*) c FROM notifications WHERE user_id=? AND is_read=0",
            (user["id"],),
        ).fetchone()["c"],
        "AI Uses": db.execute("SELECT COUNT(*) c FROM ai_interactions WHERE user_id=?", (user["id"],)).fetchone()["c"],
    }


@bp.get("/")
def home():
    return render_template("index.html")


@bp.route("/register/<role>", methods=("GET", "POST"))
def register(role):
    role = normalize_role(role)
    if role == "admin":
        abort(403)
    if current_app.config.get("PUBLIC_RELEASE_REQUIRED") and role != "patient":
        abort(403)
    if request.method == "POST":
        if not require_form_fields("name", "email", "password"):
            return render_template("register.html", role=role), 400
        terms_accepted = bool(request.form.get("accept_terms"))
        privacy_accepted = bool(request.form.get("accept_privacy"))
        if terms_accepted != privacy_accepted or (
            current_app.config.get("PUBLIC_RELEASE_REQUIRED")
            and not (terms_accepted and privacy_accepted)
        ):
            flash("You must accept both the Privacy Policy and Terms of Service to create a public ZENDOC account.", "error")
            return render_template("register.html", role=role), 400
        password = request.form.get("password", "")
        try:
            email = validate_email(request.form.get("email", ""))
        except ValueError as error:
            flash(str(error), "error")
            return render_template("register.html", role=role), 400
        if email_exists(email):
            flash(ACCOUNT_EXISTS_MESSAGE, "error")
            return render_template("register.html", role=role), 409
        if len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
            return render_template("register.html", role=role), 400

        invitation_code = request.form.get("invitation_code", "").strip()
        if current_app.config.get("BETA_INVITATION_REQUIRED") and not invitation_code:
            flash("A valid beta invitation code is required to create an account.", "error")
            return render_template("register.html", role=role), 403
        if invitation_code:
            try:
                resolve_beta_invitation(invitation_code, expected_email=email, expected_role=role)
            except ValueError as exc:
                flash(str(exc), "error")
                return render_template("register.html", role=role), 403

        try:
            now = now_iso()
            cursor = get_db().execute(
                """
                INSERT INTO users
                (name,email,email_normalized,password_hash,role,phone,age,gender,city,emergency_contact,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    request.form.get("name", "").strip(),
                    email,
                    email,
                    generate_password_hash(password),
                    role,
                    request.form.get("phone", "").strip(),
                    request.form.get("age") or None,
                    request.form.get("gender", "").strip(),
                    request.form.get("city", "").strip(),
                    request.form.get("emergency_contact", "").strip(),
                    now,
                    now,
                ),
            )
            created_user = get_db().execute("SELECT * FROM users WHERE id=?", (int(cursor.lastrowid),)).fetchone()
            if invitation_code:
                redeem_beta_invitation(invitation_code, created_user["id"], email=email, role=role)
            if terms_accepted and privacy_accepted:
                record_registration_policy_acceptance(created_user["id"], source="web_registration")
            verification_token = None
            if current_app.config.get("PUBLIC_RELEASE_REQUIRED"):
                verification_token = issue_email_verification_token(created_user)
            record_product_activity(created_user, event_type="account_registered")
            get_db().commit()
            if verification_token:
                try:
                    _send_verification_email(created_user, verification_token)
                except Exception:
                    current_app.logger.exception(
                        "Registration email verification delivery failed for user_id=%s",
                        created_user["id"],
                    )
                flash(
                    "Registration complete. Verify your email address before signing in. "
                    "If the message does not arrive, use Resend verification.",
                    "success",
                )
            else:
                flash("Registration complete. Please log in.", "success")
            return redirect(url_for("main.login", role=role))
        except Exception as error:
            if not is_integrity_error(error):
                raise
            get_db().rollback()
            flash(ACCOUNT_EXISTS_MESSAGE, "error")
            return render_template("register.html", role=role), 409
    return render_template("register.html", role=role)


@bp.route("/login", defaults={"role": None}, methods=("GET", "POST"))
@bp.route("/login/<role>", methods=("GET", "POST"))
def login(role=None):
    display_role = normalize_role(role) if role else "patient"
    if request.method == "POST":
        if not require_form_fields("email", "password"):
            return render_template("login.html", role=display_role), 400
        try:
            email = validate_email(request.form.get("email", ""))
        except ValueError:
            email = ""
        user = user_by_normalized_email(email) if email else None
        if user and user["role"] == "admin" and not is_owner(user):
            user = None
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            if (
                current_app.config.get("PUBLIC_RELEASE_REQUIRED")
                and user["role"] != "admin"
                and not email_verification_status(user).get("verified")
            ):
                flash(
                    "Email verification is required before public ZENDOC access. "
                    "Use Resend verification if you need a new link.",
                    "warning",
                )
                return render_template("login.html", role=display_role), 403
            start_user_session(user, remember=bool(request.form.get("remember_me")))
            record_product_activity(user, event_type="session_login")
            audit("login", "user", str(user["id"]))
            get_db().commit()
            if (
                current_app.config.get("PUBLIC_RELEASE_REQUIRED")
                and user["role"] in PROVIDER_ROLES
            ):
                provider_profile_row = get_provider_profile_for_user(user["id"])
                if not provider_profile_row or str(provider_profile_row["verification_status"]) != "verified":
                    flash(
                        "Complete provider profile and verification before operational access.",
                        "warning",
                    )
                    return redirect(url_for("main.provider_profile"))
            return redirect(url_for("main.dashboard"))
        flash(INVALID_CREDENTIALS_MESSAGE, "error")
    return render_template("login.html", role=display_role)


@bp.route("/verify-email", methods=("GET", "POST"))
def verify_email():
    token = str(request.values.get("token") or "").strip()
    try:
        token_row = resolve_email_verification_token(token)
    except PermissionError:
        flash("This email-verification link is invalid or expired. Request a new verification message.", "error")
        return redirect(url_for("main.resend_verification"))

    if request.method == "POST":
        verify_email_token(token)
        flash("Email verified successfully. You can now sign in to ZENDOC.", "success")
        return redirect(url_for("main.login"))

    return render_template(
        "verify_email.html",
        token=token,
        email=token_row["email"],
    )


@bp.route("/resend-verification", methods=("GET", "POST"))
def resend_verification():
    if request.method == "POST":
        email = ""
        try:
            email = validate_email(request.form.get("email", ""))
        except ValueError:
            pass

        user = user_by_normalized_email(email) if email else None
        if (
            user
            and user["role"] != "admin"
            and not email_verification_status(user).get("verified")
            and email_delivery_status().get("transactional_email")
        ):
            token = issue_email_verification_token(user)
            get_db().commit()
            try:
                _send_verification_email(user, token)
            except Exception:
                current_app.logger.exception(
                    "Resend email verification delivery failed for user_id=%s",
                    user["id"],
                )

        # Existing/missing/already-verified/delivery-failure cases intentionally
        # use one response so this page cannot enumerate ZENDOC accounts.
        flash(
            "If the email belongs to an unverified ZENDOC account, a new verification message has been requested.",
            "success",
        )
        return redirect(url_for("main.login"))
    return render_template("resend_verification.html")


@bp.post("/api/v1/auth/verify-email")
def api_verify_email():
    data = request.get_json(silent=True) or {}
    token = str(data.get("token") or "").strip()
    if not token:
        return jsonify({"error": {"code": 400, "message": "token is required"}}), 400
    try:
        result = verify_email_token(token)
    except PermissionError as exc:
        return jsonify({"error": {"code": 400, "message": str(exc)}}), 400
    return jsonify(result), 200


@bp.post("/api/v1/auth/resend-verification")
def api_resend_verification():
    data = request.get_json(silent=True) or {}
    email = ""
    try:
        email = validate_email(data.get("email", ""))
    except ValueError:
        pass

    user = user_by_normalized_email(email) if email else None
    if (
        user
        and user["role"] != "admin"
        and not email_verification_status(user).get("verified")
        and email_delivery_status().get("transactional_email")
    ):
        token = issue_email_verification_token(user)
        get_db().commit()
        try:
            _send_verification_email(user, token)
        except Exception:
            current_app.logger.exception(
                "API resend email verification delivery failed for user_id=%s",
                user["id"],
            )

    return jsonify({
        "status": "accepted",
        "message": (
            "If the email belongs to an unverified ZENDOC account, "
            "a new verification message has been requested."
        ),
    }), 202


@bp.route("/forgot-password", methods=("GET", "POST"))
def forgot_password():
    if request.method == "POST":
        email = ""
        try:
            email = validate_email(request.form.get("email", ""))
        except ValueError:
            pass
        user = user_by_normalized_email(email) if email else None
        delivery = email_delivery_status()

        if delivery.get("transactional_email"):
            if user:
                token = new_token()
                get_db().execute(
                    "UPDATE api_tokens SET revoked_at=? WHERE user_id=? AND token_type='password_reset' AND revoked_at IS NULL",
                    (now_iso(), user["id"]),
                )
                get_db().execute(
                    "INSERT INTO api_tokens (user_id, token_hash, token_type, expires_at, created_at) VALUES (?, ?, 'password_reset', ?, ?)",
                    (user["id"], hash_token(token), future_iso(30), now_iso()),
                )
                base_url = str(current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or request.url_root.rstrip("/")
                reset_link = f"{base_url}{url_for('main.reset_password', token=token)}"
                try:
                    send_transactional_email(
                        user["email"],
                        "Reset your ZENDOC password",
                        (
                            "A password reset was requested for your ZENDOC account.\n\n"
                            f"Open this link to set a new password: {reset_link}\n\n"
                            "The link expires in 30 minutes. If you did not request this, ignore this email."
                        ),
                    )
                    get_db().commit()
                except Exception:
                    get_db().rollback()
                    current_app.logger.exception("Password-reset email delivery failed.")
            # Keep the same response for existing and non-existing accounts,
            # including provider-delivery failures, to prevent account enumeration.
            flash("If the account exists, password-reset instructions have been sent.", "success")
            return redirect(url_for("main.login"))

        if current_app.config.get("PASSWORD_RECOVERY_MODE") == "local_demo":
            if user:
                token = new_token()
                get_db().execute(
                    "INSERT INTO api_tokens (user_id, token_hash, token_type, expires_at, created_at) VALUES (?, ?, 'password_reset', ?, ?)",
                    (user["id"], hash_token(token), future_iso(30), now_iso()),
                )
                get_db().commit()
                flash("Local beta recovery token generated. It expires in 30 minutes; email delivery is not connected.", "success")
                return redirect(url_for("main.reset_password", token=token))
            flash("If the account exists, instructions have been generated.", "success")
            return render_template("forgot_password.html")

        flash(
            "Password recovery delivery is not configured on this deployment.",
            "warning",
        )
        return render_template("forgot_password.html"), 503
    return render_template("forgot_password.html")


@bp.route("/reset-password", methods=("GET", "POST"))
def reset_password():
    token = request.args.get("token") or request.form.get("token", "")
    if request.method == "POST":
        password = request.form.get("password", "")
        if len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
            return render_template("reset_password.html", token=token), 400
        token_digest = hash_token(token)
        tok_row = get_db().execute(
            """
            SELECT * FROM api_tokens
            WHERE token_hash=? AND token_type='password_reset' AND revoked_at IS NULL
              AND expires_at IS NOT NULL AND expires_at>?
            """,
            (token_digest, now_iso()),
        ).fetchone()
        if not tok_row:
            flash("Invalid or expired password reset token.", "error")
            return render_template("reset_password.html", token=token), 400
        user_id = tok_row["user_id"]
        # Increment session_version to invalidate all existing browser sessions
        get_db().execute(
            "UPDATE users SET password_hash=?, session_version=session_version+1, updated_at=? WHERE id=?",
            (generate_password_hash(password), now_iso(), user_id)
        )
        get_db().execute("UPDATE api_tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now_iso(), user_id))
        get_db().commit()
        flash("Password reset successful. Please log in with your new password.", "success")
        return redirect(url_for("main.login", role="patient"))
    return render_template("reset_password.html", token=token)


@bp.route("/logout", methods=("GET", "POST"))
def logout():
    if request.method == "GET" and not current_app.config.get("ALLOW_LEGACY_GET_LOGOUT", False):
        abort(405)
    session.clear()
    flash("Logged out.", "success")
    return redirect(url_for("main.home"))


@bp.get("/dashboard")
@login_required
def dashboard():
    db = get_db()
    now_value = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
    rows = db.execute(
        """
        SELECT a.*, p.name patient_name
        FROM appointments a JOIN users p ON p.id=a.patient_id
        WHERE a.patient_id=? OR a.provider_id=? OR ?=1
        ORDER BY
          CASE WHEN a.scheduled_for>=? AND a.status NOT IN ('completed','cancelled') THEN 0 ELSE 1 END,
          CASE WHEN a.scheduled_for>=? THEN a.scheduled_for END ASC,
          a.created_at DESC
        LIMIT 6
        """,
        (g.user["id"], g.user["id"], 1 if is_owner(g.user) else 0, now_value, now_value),
    ).fetchall()
    next_appointment = next(
        (
            item
            for item in rows
            if item["scheduled_for"] >= now_value and item["status"] not in {"completed", "cancelled"}
        ),
        None,
    )
    notifications = db.execute(
        "SELECT * FROM notifications WHERE user_id=? AND is_read=0 ORDER BY created_at DESC LIMIT 3",
        (g.user["id"],),
    ).fetchall()
    health_activity = []
    if g.user["role"] == "patient":
        recent_records = db.execute(
            "SELECT id,title,category,created_at FROM medical_records WHERE owner_id=? ORDER BY created_at DESC LIMIT 3",
            (g.user["id"],),
        ).fetchall()
        recent_metrics = db.execute(
            "SELECT metric_type,metric_value,unit,recorded_at FROM health_metrics WHERE user_id=? ORDER BY recorded_at DESC LIMIT 3",
            (g.user["id"],),
        ).fetchall()
        health_activity.extend(
            {
                "kind": "Report",
                "title": item["title"],
                "detail": item["category"],
                "when": item["created_at"],
                "url": url_for("health_memory.report_detail_page", record_id=item["id"]),
            }
            for item in recent_records
        )
        health_activity.extend(
            {
                "kind": "Vital",
                "title": item["metric_type"].replace("_", " ").title(),
                "detail": f"{item['metric_value']} {item['unit'] or ''}".strip(),
                "when": item["recorded_at"],
                "url": url_for("main.health"),
            }
            for item in recent_metrics
        )
        health_activity.sort(key=lambda item: item["when"] or "", reverse=True)
        health_activity = health_activity[:4]
    return render_template(
        "dashboard.html",
        stats=stats_for(g.user),
        appointments=rows,
        next_appointment=next_appointment,
        recent_notifications=notifications,
        health_activity=health_activity,
    )


@bp.get("/admin/dashboard-preview/<role>")
@owner_required
def admin_dashboard_preview(role):
    preview_role = normalize_role(role)
    if preview_role not in {"patient", "doctor", "hospital", "pharmacy"}:
        abort(404)

    preview_user = {
        "id": g.user["id"],
        "name": f"QA Preview · {preview_role.title()}",
        "email": g.user["email"],
        "role": preview_role,
        "active": 1,
        "verified": 1,
    }
    preview_stats = {
        "Appointments": 0,
        "Records": 0,
        "Unread": 0,
        "AI Uses": 0,
    }
    common_links = [
        ("All appointments", url_for("main.appointments")),
        ("All medical records", url_for("main.records")),
        ("Find Care", url_for("main.finder")),
        ("ZENDOC AI", url_for("main.ai_center")),
        ("Notifications", url_for("main.notifications")),
    ]
    role_links = {
        "patient": common_links + [
            ("Health vitals", url_for("main.health")),
            ("Admin dashboard", url_for("main.admin")),
        ],
        "doctor": common_links + [
            ("Provider network", url_for("main.startup_provider_network")),
            ("Admin dashboard", url_for("main.admin")),
        ],
        "hospital": common_links + [
            ("Provider network", url_for("main.startup_provider_network")),
            ("B2B operations", url_for("main.startup_b2b_operations")),
            ("Admin dashboard", url_for("main.admin")),
        ],
        "pharmacy": common_links + [
            ("Provider network", url_for("main.startup_provider_network")),
            ("B2B operations", url_for("main.startup_b2b_operations")),
            ("Admin dashboard", url_for("main.admin")),
        ],
    }
    audit("preview_dashboard", "role_dashboard", preview_role)
    get_db().commit()
    return render_template(
        "dashboard.html",
        preview_user=preview_user,
        stats=preview_stats,
        appointments=[],
        next_appointment=None,
        recent_notifications=[],
        health_activity=[],
        preview_mode=True,
        preview_role=preview_role,
        preview_links=role_links[preview_role],
    )


@bp.route("/profile", methods=("GET", "POST"))
@login_required
def profile():
    if request.method == "POST":
        get_db().execute(
            """
            UPDATE users SET name=?, phone=?, age=?, gender=?, city=?, emergency_contact=?, updated_at=? WHERE id=?
            """,
            (
                request.form.get("name", "").strip(),
                request.form.get("phone", "").strip(),
                request.form.get("age") or None,
                request.form.get("gender", "").strip(),
                request.form.get("city", "").strip(),
                request.form.get("emergency_contact", "").strip(),
                now_iso(),
                g.user["id"],
            ),
        )
        record_product_activity(g.user, event_type="profile_updated")
        audit("update", "profile", str(g.user["id"]))
        get_db().commit()
        flash("Profile updated.", "success")
        return redirect(url_for("main.profile"))
    return render_template("profile.html")


@bp.route("/appointments", methods=("GET", "POST"))
@login_required
def appointments():
    db = get_db()
    if request.method == "POST":
        if g.user["role"] != "patient":
            abort(403)
        provider_profile_id = request.form.get("provider_profile_id") or None
        provider_profile = None
        if provider_profile_id:
            try:
                book_provider_slot(g.user, int(provider_profile_id), request.form.get("scheduled_for"), request.form.get("reason", "").strip())
                create_notification(g.user["id"], "Appointment requested", "Your connected appointment request was saved.")
                record_product_activity(g.user, event_type="appointment_requested")
                audit("create", "connected_appointment")
                db.commit()
                flash("Appointment requested. The provider can now review it.", "success")
                return redirect(url_for("main.appointments", requested="1"))
            except (ValueError, PermissionError) as error:
                flash(str(error), "error")
                return redirect(url_for("main.appointments"))
        provider_email = request.form.get("provider_email", "").strip().lower()
        # Only connect a manual request to an active provider-role account. The
        # free-text path remains available for providers outside ZENDOC, but an
        # arbitrary patient/admin email must never gain access to a patient's appointment.
        provider = db.execute(
            """
            SELECT u.id,u.name
            FROM users u
            WHERE u.email_normalized=? AND u.active=1
              AND u.role IN ('doctor','hospital','pharmacy')
            """,
            (provider_email,),
        ).fetchone() if provider_email else None
        provider_id = provider["id"] if provider else None
        provider_name = provider["name"] if provider else request.form.get("provider_name", "Provider").strip()
        db.execute(
            """
            INSERT INTO appointments
            (patient_id,provider_id,provider_name,scheduled_for,reason,status,created_at,updated_at)
            VALUES (?,?,?,?,?,'requested',?,?)
            """,
            (
                g.user["id"],
                provider_id,
                provider_name,
                request.form.get("scheduled_for"),
                request.form.get("reason", "").strip(),
                now_iso(),
                now_iso(),
            ),
        )
        create_notification(g.user["id"], "Appointment requested", "Your appointment request was saved.")
        record_product_activity(g.user, event_type="appointment_requested")
        audit("create", "appointment")
        db.commit()
        flash("Appointment saved.", "success")
        return redirect(url_for("main.appointments", requested="1"))
    rows = db.execute(
        """
        SELECT a.*, p.name patient_name
        FROM appointments a JOIN users p ON p.id=a.patient_id
        WHERE a.patient_id=? OR a.provider_id=? OR ?=1
        ORDER BY a.scheduled_for DESC
        """,
        (g.user["id"], g.user["id"], 1 if is_owner(g.user) else 0),
    ).fetchall()
    providers = db.execute(
        """
        SELECT p.*, u.name FROM provider_profiles p
        JOIN users u ON u.id=p.user_id
        WHERE p.verification_status='verified'
        ORDER BY p.specialty, p.organization
        """
    ).fetchall()
    confirmation = None
    if request.args.get("requested") and g.user["role"] == "patient":
        confirmation = db.execute(
            """
            SELECT a.*, p.name patient_name
            FROM appointments a JOIN users p ON p.id=a.patient_id
            WHERE a.patient_id=?
            ORDER BY a.created_at DESC LIMIT 1
            """,
            (g.user["id"],),
        ).fetchone()
    return render_template("appointments.html", appointments=rows, providers=providers, confirmation=confirmation)


@bp.post("/appointments/<int:appointment_id>/status")
@role_required("doctor", "hospital", "admin")
def appointment_status(appointment_id):
    status = request.form.get("status", "requested")
    if status not in APPOINTMENT_TRANSITIONS:
        abort(400)
    row = get_db().execute(
        "SELECT patient_id, provider_id, provider_name, status, organization_id, organization_location_id FROM appointments WHERE id=?",
        (appointment_id,),
    ).fetchone()
    if not row:
        abort(404)
    if g.user["role"] == "admin":
        if not is_owner(g.user):
            abort(403)
    elif row["provider_id"] != g.user["id"]:
        abort(403)
    else:
        try:
            require_verified_provider(g.user, allowed_roles={"doctor", "hospital"})
            assert_resource_tenant(g.user, dict(row))
        except PermissionError:
            abort(403)

    current_status = str(row["status"] or "requested").strip().lower()
    if status == current_status:
        flash("Appointment status is already up to date.", "info")
        return redirect(url_for("main.appointments"))
    if status not in APPOINTMENT_TRANSITIONS.get(current_status, set()):
        abort(409)
    updated = get_db().execute(
        "UPDATE appointments SET status=?, updated_at=? WHERE id=? AND status=?",
        (status, now_iso(), appointment_id, current_status),
    )
    if updated.rowcount != 1:
        get_db().rollback()
        abort(409)
    if status == "cancelled":
        get_db().execute(
            "DELETE FROM appointment_slot_claims WHERE appointment_id=?",
            (appointment_id,),
        )
    create_notification(row["patient_id"], "Appointment updated", f"Appointment status changed to {status}.")
    audit("update_status", "appointment", str(appointment_id))
    get_db().commit()
    # GAP-1: Ensure canonical timeline event for appointment status transitions
    # using the same source/source_ref convention as appointment_continuity._timeline_event
    # so downstream post-commit reconciliation never creates duplicate timeline rows.
    _APPT_TIMELINE_TYPES = {
        "confirmed": ("appointment_confirmed", "Appointment confirmed"),
        "cancelled": ("appointment_cancelled", "Appointment cancelled"),
        "completed": ("appointment_completed", "Appointment completed"),
    }
    if status in _APPT_TIMELINE_TYPES:
        try:
            ev_type, ev_title = _APPT_TIMELINE_TYPES[status]
            ev_source = "OWNER_RECORDED" if g.user["role"] == "admin" else "PROVIDER_RECORDED"
            ev_ref = f"appointment:{appointment_id}:{status}"
            existing_ev = get_db().execute(
                """
                SELECT id FROM health_timeline_events
                WHERE patient_id=? AND event_type=? AND source=? AND source_ref=?
                LIMIT 1
                """,
                (row["patient_id"], ev_type, ev_source, ev_ref),
            ).fetchone()
            if not existing_ev:
                add_timeline_event(
                    patient_id=row["patient_id"],
                    event_type=ev_type,
                    title=ev_title,
                    summary=f"Appointment #{appointment_id} status changed to {status} by an authorized care operator.",
                    provider_name=row["provider_name"],
                    source=ev_source,
                    source_ref=ev_ref,
                    created_by=g.user["id"],
                )
        except Exception:  # noqa: BLE001 — best-effort, never surface to user
            current_app.logger.warning(
                "appointment_status: failed to write timeline event for appointment %s -> %s",
                appointment_id,
                status,
            )
    flash("Appointment status updated.", "success")
    return redirect(url_for("main.appointments"))


@bp.route("/records", methods=("GET", "POST"))
@login_required
def records():
    db = get_db()
    if request.method == "POST":
        intent_id = str(request.form.get("upload_intent_id") or "").strip()
        if intent_id and current_app.config.get("DIRECT_UPLOADS_ENABLED"):
            intent_row = None
            try:
                intent_row, _verified = consume_uploaded_intent(intent_id, g.user["id"], "medical_record")
                target_id = int(intent_row["target_id"] or g.user["id"])
                if target_id != int(g.user["id"]):
                    from .health_access import authorize_patient

                    target_id = authorize_patient(g.user, target_id, "reports")
                record_id = store_report_upload_from_blob(
                    intent_row["pathname"], intent_row["original_filename"], intent_row["mime_type"],
                    intent_row["expected_size_bytes"], target_id, g.user["id"], request.form,
                )
                create_notification(target_id, "Record uploaded", "A medical record was added.")
                audit("upload", "medical_record", str(record_id))
                complete_uploaded_intent(intent_id)
                flash("Record uploaded.", "success")
                return redirect(url_for("main.records"))
            except Exception as error:
                db.rollback()
                if intent_row is not None:
                    fail_uploaded_intent(intent_id, intent_row)
                current_app.logger.warning("direct_upload_finalize_failed purpose=medical_record error_type=%s", type(error).__name__)
                flash(str(error) if isinstance(error, (ValueError, PermissionError, RuntimeError)) else "The report could not be saved. Please try again.", "error")
                return redirect(url_for("main.records"))
        upload = request.files.get("record_file")
        if not require_form_fields("title", "category"):
            return redirect(url_for("main.records"))
        try:
            record_id = store_report_upload(upload, g.user["id"], g.user["id"], request.form)
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("main.records"))
        create_notification(g.user["id"], "Record uploaded", "A medical record was added.")
        audit("upload", "medical_record", str(record_id))
        db.commit()
        flash("Record uploaded.", "success")
        return redirect(url_for("main.records"))
    rows = db.execute(
        """
        SELECT mr.*, rm.report_uid, rm.report_type, rm.document_date, rm.extraction_status
        FROM medical_records mr LEFT JOIN report_metadata rm ON rm.record_id=mr.id
        WHERE mr.owner_id=? OR ?=1 ORDER BY mr.created_at DESC
        """,
        (g.user["id"], 1 if is_owner(g.user) else 0),
    ).fetchall()
    return render_template("records.html", records=rows, report_types=REPORT_TYPES)


@bp.get("/records/<int:record_id>/download")
@login_required
def download_record(record_id):
    record = get_db().execute("SELECT * FROM medical_records WHERE id=?", (record_id,)).fetchone()
    if not record:
        abort(404)
    if g.user["role"] != "admin" and record["owner_id"] != g.user["id"]:
        abort(403)
    audit("download", "medical_record", str(record_id))
    get_db().commit()
    return get_record_storage().response(record["stored_filename"], record["original_filename"])


@bp.route("/health", methods=("GET", "POST"))
@login_required
def health():
    if request.method == "POST":
        if not require_form_fields("metric_type", "metric_value"):
            return render_template(
                "health.html", metrics=[], metric_types=METRIC_TYPES, trend=None, selected_metric="weight"
            ), 400
        try:
            if g.user["role"] == "patient":
                create_measurement(g.user, request.form)
            else:
                get_db().execute(
                    "INSERT INTO health_metrics (user_id,metric_type,metric_value,unit,recorded_at,source) VALUES (?,?,?,?,?,'manual')",
                    (
                        g.user["id"], request.form.get("metric_type", "").strip(),
                        request.form.get("metric_value", "").strip(), request.form.get("unit", "").strip(), now_iso(),
                    ),
                )
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("main.health"))
        audit("create", "health_metric")
        get_db().commit()
        flash("Health metric saved.", "success")
        return redirect(url_for("main.health"))
    rows = get_db().execute(
        "SELECT * FROM health_metrics WHERE user_id=? ORDER BY recorded_at DESC LIMIT 50",
        (g.user["id"],),
    ).fetchall()
    trend = None
    if g.user["role"] == "patient":
        selected_metric = request.args.get("metric", "weight")
        try:
            trend = get_health_trend(g.user, selected_metric, period=request.args.get("period", "90d"))
        except ValueError:
            selected_metric = "weight"
            trend = get_health_trend(g.user, selected_metric, period="90d")
    return render_template("health.html", metrics=rows, metric_types=METRIC_TYPES, trend=trend, selected_metric=selected_metric if g.user["role"] == "patient" else None)


@bp.route("/ai", methods=("GET", "POST"))
@login_required
def ai_center():
    result = None
    intelligence_result = None
    if request.method == "POST":
        feature = request.form.get("feature")
        if feature == "zendoc_ai":
            input_text = request.form.get("message", "")
            if not input_text.strip():
                flash("Please enter a message for ZENDOC AI.", "error")
                return redirect(url_for("main.ai_center"))
            conversation = get_or_create_conversation(
                g.user["id"],
                request.form.get("conversation_id") or None,
                title=input_text[:60],
            )
            intelligence_result, latency_ms = ZendocIntelligence().respond(input_text, user=g.user, conversation=conversation)
            get_db().execute(
                "UPDATE ai_conversations SET last_intent=?, updated_at=? WHERE id=? AND user_id=?",
                (intelligence_result.intent, now_iso(), conversation["id"], g.user["id"]),
            )
            log_ai_interaction(g.user["id"], "zendoc_ai", input_text, intelligence_result, latency_ms, conversation["id"])
            audit("use", "ai", "zendoc_ai")
            get_db().commit()
        elif feature == "doctor":
            input_text = request.form.get("symptoms", "")
            result = doctor_prediction(input_text)
        elif feature == "assistant":
            input_text = request.form.get("message", "")
            result = {"summary": assistant_answer(input_text), "risk_level": "low", "next_steps": "Continue in ZENDOC."}
        elif feature == "mental_health":
            input_text = f"{request.form.get('age_group')} stress={request.form.get('stress_level')} {request.form.get('context')}"
            result = mental_health_support(
                request.form.get("age_group", "adult"),
                request.form.get("context", ""),
                request.form.get("stress_level", 0),
            )
        else:
            abort(400)
        if result is not None:
            log_ai_interaction(g.user["id"], feature, input_text, result)
            audit("use", "ai", feature)
            get_db().commit()
    history = get_db().execute(
        "SELECT * FROM ai_interactions WHERE user_id=? ORDER BY created_at DESC LIMIT 12",
        (g.user["id"],),
    ).fetchall()
    conversations = get_db().execute(
        "SELECT * FROM ai_conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 10",
        (g.user["id"],),
    ).fetchall()
    return render_template("ai.html", result=result, intelligence_result=intelligence_result, history=history, conversations=conversations)


@bp.get("/notifications")
@login_required
def notifications():
    rows = get_db().execute(
        "SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 50",
        (g.user["id"],),
    ).fetchall()
    get_db().execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (g.user["id"],))
    get_db().commit()
    return render_template("notifications.html", notifications=rows)


@bp.get("/find-care")
@bp.get("/nearby-care")
@login_required
def finder_alias():
    """Keep older/shared Find Care links from becoming launch-time 404s."""
    args = request.args.to_dict(flat=True)
    if str(args.get("q") or "").strip():
        return redirect(url_for("universal_search.search_home", **args))
    return redirect(url_for("main.finder", **args))


@bp.route("/finder", methods=("GET", "POST"))
@login_required
def finder():
    result = None
    query = normalize_query(
        request.values.get("category"),
        request.values.get("specialty"),
        request.values.get("location"),
        request.values.get("latitude"),
        request.values.get("longitude"),
        request.values.get("radius_km", 10),
    )
    search_event_id = None
    if request.method == "POST" or request.args:
        try:
            result = HealthcareFinder().search(query)
        except Exception:
            current_app.logger.exception(
                "Healthcare Finder failed; returning a degraded search result instead of HTTP 500."
            )
            result = degraded_finder_result(
                query,
                "Healthcare search is temporarily limited. Retry in a moment or enter a different city, area, or PIN code.",
            )

        # Search analytics and audit evidence are best-effort. A telemetry
        # write problem must never turn valid healthcare results into a 500.
        try:
            search_event_id = record_finder_search(
                g.user,
                category=query["category"],
                location=query["location"],
                result_count=len(result.get("results") or []),
                source_tiers=result.get("source_tiers") or {},
            )
            audit("search", "healthcare_finder", query["category"])
            get_db().commit()
        except Exception:
            current_app.logger.exception(
                "Finder analytics/audit persistence failed after search results were produced."
            )
            try:
                get_db().rollback()
            except Exception:
                current_app.logger.exception("Finder analytics rollback also failed.")
            search_event_id = None

    return render_template("finder.html", result=result, query=query, search_event_id=search_event_id)


@bp.post("/finder/external-opd")
@login_required
def record_external_opd_appointment():
    if g.user["role"] != "patient":
        abort(403)
    provider_name = " ".join(str(request.form.get("provider_name") or "").strip().split())[:160]
    reason = " ".join(str(request.form.get("reason") or "").strip().split())[:300]
    scheduled_for_raw = str(request.form.get("scheduled_for") or "").strip()
    reference = " ".join(str(request.form.get("reference") or "").strip().split())[:120]
    source = str(request.form.get("source") or "external").strip().upper()[:40]
    if not provider_name or not reason or not scheduled_for_raw:
        flash("Hospital, OPD date/time and purpose are required before saving.", "error")
        return redirect(url_for("main.finder"))
    try:
        scheduled = datetime.fromisoformat(scheduled_for_raw)
    except ValueError:
        flash("Enter a valid OPD date and time.", "error")
        return redirect(url_for("main.finder"))

    summary_parts = [
        f"Patient-reported {source} government OPD booking",
        f"Purpose: {reason}",
        "ZENDOC has not independently verified this external appointment.",
    ]
    if reference:
        summary_parts.append(f"Reference saved by patient: {reference}")
    event_id = add_timeline_event(
        int(g.user["id"]),
        "appointment",
        f"Government OPD appointment · {provider_name}",
        event_at=scheduled.isoformat(timespec="minutes"),
        summary=" · ".join(summary_parts),
        provider_name=provider_name,
        source="USER_REPORTED",
        source_ref=f"{source}:{reference}" if reference else source,
        created_by=int(g.user["id"]),
    )
    audit("record_external_opd", "health_timeline_event", str(event_id))
    get_db().commit()
    flash("Government OPD appointment saved to Health Memory as patient-reported.", "success")
    return redirect(url_for("health_memory.timeline_page"))


@bp.post("/finder/feedback")
@login_required
def finder_feedback():
    try:
        submit_finder_feedback(
            g.user,
            analytics_event_id=int(request.form.get("analytics_event_id")),
            helpful=request.form.get("helpful") == "yes",
            reason_code=request.form.get("reason_code"),
        )
        flash("Thanks — your feedback will help improve ZENDOC search quality.", "success")
    except (TypeError, ValueError, LookupError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.finder"))


@bp.post("/provider/public-entity-claims")
@login_required
def provider_public_entity_claim_submit_web():
    try:
        submit_public_entity_claim(
            g.user,
            public_entity_id=int(request.form.get("public_entity_id")),
            claimant_note=request.form.get("claimant_note"),
        )
        flash("Listing claim submitted for owner review.", "success")
    except (TypeError, ValueError, LookupError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.finder"))


@bp.get("/providers/<int:profile_id>")
@login_required
def provider_detail(profile_id):
    profile = get_public_provider_profile(profile_id)
    if not profile:
        abort(404)

    selected_date = (request.args.get("date") or "").strip()
    slots = available_slots(profile_id, selected_date) if selected_date else []
    if not selected_date:
        today = datetime.now(timezone.utc).date()
        for day_offset in range(0, 15):
            candidate = (today + timedelta(days=day_offset)).isoformat()
            candidate_slots = available_slots(profile_id, candidate)
            if candidate_slots:
                selected_date = candidate
                slots = candidate_slots
                break
        if not selected_date:
            selected_date = (today + timedelta(days=1)).isoformat()

    schedules = get_db().execute(
        """
        SELECT weekday, start_time, end_time, slot_minutes
        FROM provider_schedules
        WHERE provider_profile_id=? AND active=1
        ORDER BY weekday, start_time
        """,
        (profile_id,),
    ).fetchall()
    if g.user["role"] == "patient":
        record_product_activity(g.user, event_type="provider_view")
        get_db().commit()
    return render_template(
        "provider_detail.html",
        profile=profile,
        schedules=schedules,
        selected_date=selected_date,
        slots=slots,
    )


@bp.route("/provider/profile", methods=("GET", "POST"))
@login_required
def provider_profile():
    if g.user["role"] not in PROVIDER_ROLES:
        abort(403)
    if request.method == "POST":
        try:
            upsert_provider_profile(g.user, request.form)
            audit("upsert", "provider_profile", str(g.user["id"]))
            get_db().commit()
            flash("Provider profile saved for admin verification.", "success")
            return redirect(url_for("main.provider_profile"))
        except (ValueError, PermissionError) as error:
            flash(str(error), "error")
    profile_row = get_provider_profile_for_user(g.user["id"])
    schedules = []
    onboarding = None
    evidence = []
    listing_claims = []
    partner_handoffs = []
    provider_operations = None
    operational_access = (
        not current_app.config.get("PUBLIC_RELEASE_REQUIRED")
        or bool(profile_row and str(profile_row["verification_status"]) == "verified")
    )
    if profile_row:
        onboarding = provider_onboarding_status(profile_row["id"])
        evidence = list_provider_evidence(profile_row["id"])
        listing_claims = list_my_public_entity_claims(g.user)
        schedules = get_db().execute(
            "SELECT * FROM provider_schedules WHERE provider_profile_id=? ORDER BY weekday,start_time",
            (profile_row["id"],),
        ).fetchall()
        if operational_access:
            partner_handoffs = list_provider_booking_handoffs(g.user)
            provider_operations = provider_operational_metrics(g.user)
    return render_template(
        "provider_profile.html",
        profile=profile_row,
        schedules=schedules,
        onboarding=onboarding,
        evidence=evidence,
        evidence_types=sorted(EVIDENCE_TYPES),
        listing_claims=listing_claims,
        partner_handoffs=partner_handoffs,
        provider_operations=provider_operations,
        provider_operational_access=operational_access,
    )


@bp.post("/provider/evidence")
@login_required
def provider_evidence_submit_web():
    if g.user["role"] not in PROVIDER_ROLES:
        abort(403)
    try:
        submit_provider_evidence(
            g.user,
            evidence_type=request.form.get("evidence_type"),
            identifier=request.form.get("identifier"),
            source_name=request.form.get("source_name"),
            source_url=request.form.get("source_url"),
            notes=request.form.get("notes"),
        )
        audit("provider_evidence_submit", "provider_profile", str(g.user["id"]))
        get_db().commit()
        flash("Verification evidence submitted for owner review.", "success")
    except (LookupError, ValueError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.provider_profile"))


@bp.post("/provider/booking-handoffs/<int:handoff_id>")
@login_required
def provider_booking_handoff_review_web(handoff_id):
    if g.user["role"] not in PROVIDER_ROLES:
        abort(403)
    try:
        provider_update_partner_booking_handoff(
            g.user,
            handoff_id,
            status=request.form.get("status"),
            status_note=request.form.get("status_note"),
        )
        flash("Partner booking handoff updated.", "success")
    except (LookupError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.provider_profile"))


@bp.post("/provider/schedules")
@login_required
def provider_schedule():
    if g.user["role"] not in PROVIDER_ROLES:
        abort(403)
    try:
        create_schedule(g.user, request.form)
        audit("create", "provider_schedule", str(g.user["id"]))
        get_db().commit()
        flash("Schedule saved.", "success")
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.provider_profile"))


@bp.get("/admin/startup/provider-network")
@owner_required
def startup_provider_network():
    return render_template(
        "provider_network.html",
        metrics=provider_network_metrics(g.user),
        pilots=list_institution_pilots(g.user, limit=200),
        prospects=list_provider_prospects(
            g.user,
            status=request.args.get("status"),
            provider_type=request.args.get("provider_type"),
            limit=request.args.get("limit", 200),
        ),
    )


@bp.post("/admin/startup/provider-network")
@owner_required
def startup_provider_prospect_create_web():
    try:
        create_provider_prospect(g.user, request.form)
        flash("Provider prospect added.", "success")
    except (TypeError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_provider_network"))


@bp.post("/admin/startup/provider-network/<int:prospect_id>")
@owner_required
def startup_provider_prospect_update_web(prospect_id):
    try:
        update_provider_prospect(g.user, prospect_id, request.form)
        flash("Provider prospect updated.", "success")
    except (LookupError, TypeError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_provider_network"))


@bp.get("/admin/startup/data-freshness")
@owner_required
def startup_data_freshness():
    report = ingestion_freshness_report(
        g.user,
        recent_batch_limit=request.args.get("limit", 50),
    )
    operations = data_refresh_operations(g.user)
    return render_template("data_freshness.html", report=report, operations=operations)


@bp.post("/admin/startup/data-refresh")
@owner_required
def startup_data_refresh_create_web():
    try:
        create_data_refresh_task(
            g.user,
            source_id=request.form.get("source_id"),
            ingestion_type=request.form.get("ingestion_type"),
            owner_note=request.form.get("owner_note"),
        )
        flash("Data refresh task queued.", "success")
    except (LookupError, TypeError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_data_freshness"))


@bp.post("/admin/startup/data-refresh/<int:task_id>")
@owner_required
def startup_data_refresh_update_web(task_id):
    try:
        update_data_refresh_task(
            g.user,
            task_id,
            status=request.form.get("status"),
            linked_batch_id=request.form.get("linked_batch_id") or None,
            owner_note=request.form.get("owner_note"),
            blocked_reason=request.form.get("blocked_reason"),
        )
        flash("Data refresh task updated.", "success")
    except (LookupError, TypeError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_data_freshness"))


@bp.get("/admin/startup/b2b-operations")
@owner_required
def startup_b2b_operations():
    return render_template(
        "b2b_operations.html",
        business_metrics=business_api_metrics(g.user),
        business_clients=list_business_api_clients(g.user),
        handoff_metrics=partner_operations_metrics(g.user),
        handoffs=list_all_partner_booking_handoffs(g.user, limit=200),
        audit_metrics=partner_audit_metrics(g.user, days=request.args.get("days", 30)),
        audit_events=list_partner_audit_events(g.user, limit=200),
    )


@bp.get("/admin/startup")
@owner_required
def startup_command_center():
    days = request.args.get("days", 30)
    metrics = startup_metrics(g.user, days=days)
    activation_funnel = user_activation_funnel(g.user, days=days)
    coverage = india_coverage_quality(g.user)
    retention = retention_metrics(g.user)
    care_funnel = care_journey_conversion(g.user, days=days)
    provider_funnel = provider_onboarding_funnel(g.user, days=request.args.get("provider_days", 90))
    pilot_metrics = institution_pilot_metrics(g.user)
    pilots = list_institution_pilots(g.user, status=request.args.get("pilot_status"), limit=100)
    business_metrics = business_api_metrics(g.user)
    business_clients = list_business_api_clients(g.user)
    booking_handoffs = list_all_partner_booking_handoffs(g.user, limit=200)
    finance = financial_kpis(g.user, month=request.args.get("finance_month"))
    finance_entries = list_financial_entries(g.user, limit=100)
    investor_snapshot = investor_traction_snapshot(
        g.user,
        days=int(days),
        finance_month=request.args.get("finance_month"),
    )
    claims = list_public_entity_claims(g.user, status=request.args.get("claim_status"), limit=50)
    return render_template(
        "startup_command_center.html",
        metrics=metrics,
        activation_funnel=activation_funnel,
        coverage=coverage,
        retention=retention,
        care_funnel=care_funnel,
        provider_funnel=provider_funnel,
        pilot_metrics=pilot_metrics,
        pilots=pilots,
        business_metrics=business_metrics,
        business_clients=business_clients,
        booking_handoffs=booking_handoffs,
        finance=finance,
        finance_entries=finance_entries,
        investor_snapshot=investor_snapshot,
        claims=claims,
    )


@bp.get("/admin/founder-readiness")
@owner_required
def founder_readiness_page():
    """Owner-only pre-call view for demo, pilot and fundraising evidence gates."""
    raw = str(request.args.get("runtime", "1") or "1").strip().lower()
    check_runtime = raw not in {"0", "false", "no", "off"}
    return render_template(
        "founder_readiness.html",
        snapshot=founder_readiness_snapshot(
            g.user,
            check_runtime=check_runtime,
            days=request.args.get("days", 30),
            finance_month=request.args.get("finance_month"),
        ),
    )


@bp.get("/admin/startup/investor-snapshot.json")
@owner_required
def startup_investor_snapshot_export():
    """Export aggregated fundraising evidence without patient clinical content."""
    days = request.args.get("days", 30)
    try:
        days_int = max(1, min(int(days), 365))
    except (TypeError, ValueError):
        days_int = 30
    snapshot = investor_traction_snapshot(
        g.user,
        days=days_int,
        finance_month=request.args.get("finance_month"),
    )
    return jsonify({
        "schema_version": "2026.1",
        "generated_at": now_iso(),
        "scope": "aggregated_owner_investor_evidence",
        "contains_patient_clinical_content": False,
        "snapshot": snapshot,
    })


@bp.post("/admin/startup/booking-handoffs/<int:handoff_id>")
@owner_required
def startup_booking_handoff_review_web(handoff_id):
    try:
        owner_update_partner_booking_handoff(
            g.user,
            handoff_id,
            status=request.form.get("status"),
            status_note=request.form.get("status_note"),
        )
        flash("Partner booking handoff updated.", "success")
    except (LookupError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/startup/business-api-clients")
@owner_required
def startup_business_client_create_web():
    try:
        client = create_business_api_client(
            g.user,
            {
                "name": request.form.get("name"),
                "client_type": request.form.get("client_type"),
                "pilot_id": request.form.get("pilot_id"),
                "allowed_scopes": request.form.getlist("allowed_scopes"),
                "rate_limit_per_minute": request.form.get("rate_limit_per_minute", 60),
            },
        )
        flash(f"Business API client created: {client['name']}.", "success")
    except (TypeError, ValueError, LookupError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/startup/business-api-clients/<int:client_id>")
@owner_required
def startup_business_client_update_web(client_id):
    try:
        update_business_api_client(
            g.user,
            client_id,
            {
                "status": request.form.get("status"),
                "pilot_id": request.form.get("pilot_id"),
                "allowed_scopes": request.form.getlist("allowed_scopes"),
                "rate_limit_per_minute": request.form.get("rate_limit_per_minute", 60),
            },
        )
        flash("Business API client updated.", "success")
    except (TypeError, ValueError, LookupError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/startup/business-api-clients/<int:client_id>/keys")
@owner_required
def startup_business_key_issue_web(client_id):
    try:
        key = issue_business_api_key(
            g.user,
            client_id,
            expires_in_days=request.form.get("expires_in_days", 90),
        )
        client = next((item for item in list_business_api_clients(g.user) if int(item["id"]) == int(client_id)), None)
        return render_template("business_api_key_issued.html", key=key, client=client)
    except (TypeError, ValueError, LookupError, PermissionError) as error:
        flash(str(error), "error")
        return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/startup/business-api-keys/<int:key_id>/revoke")
@owner_required
def startup_business_key_revoke_web(key_id):
    try:
        revoke_business_api_key(g.user, key_id)
        flash("Business API key revoked.", "success")
    except (LookupError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/startup/finance/entries")
@owner_required
def startup_finance_entry_create_web():
    try:
        create_financial_entry(g.user, request.form)
        flash("Financial entry recorded.", "success")
    except (TypeError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/startup/finance/snapshot")
@owner_required
def startup_finance_snapshot_web():
    try:
        create_financial_snapshot(g.user, request.form)
        flash("Cash snapshot recorded.", "success")
    except (TypeError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.get("/admin/startup/pilots/<int:pilot_id>")
@owner_required
def startup_pilot_execution(pilot_id):
    try:
        execution = pilot_execution_summary(g.user, pilot_id)
    except LookupError:
        abort(404)
    return render_template("pilot_execution.html", execution=execution)


@bp.post("/admin/startup/pilots/<int:pilot_id>/milestones")
@owner_required
def startup_pilot_milestone_create_web(pilot_id):
    try:
        create_pilot_milestone(g.user, pilot_id, request.form)
        flash("Pilot milestone added.", "success")
    except (LookupError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_pilot_execution", pilot_id=pilot_id))


@bp.post("/admin/startup/pilot-milestones/<int:milestone_id>")
@owner_required
def startup_pilot_milestone_update_web(milestone_id):
    pilot_id = request.form.get("pilot_id")
    try:
        update_pilot_milestone(g.user, milestone_id, request.form)
        flash("Pilot milestone updated.", "success")
    except (LookupError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    if pilot_id:
        return redirect(url_for("main.startup_pilot_execution", pilot_id=int(pilot_id)))
    return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/startup/pilots/<int:pilot_id>/usage")
@owner_required
def startup_pilot_usage_create_web(pilot_id):
    try:
        record_pilot_usage_snapshot(g.user, pilot_id, request.form)
        flash("Observed pilot usage recorded.", "success")
    except (LookupError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_pilot_execution", pilot_id=pilot_id))


@bp.post("/admin/startup/pilots")
@owner_required
def startup_pilot_create_web():
    try:
        create_institution_pilot(g.user, request.form)
        flash("Institution pilot added.", "success")
    except (TypeError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/startup/pilots/<int:pilot_id>")
@owner_required
def startup_pilot_update_web(pilot_id):
    try:
        update_institution_pilot(g.user, pilot_id, request.form)
        flash("Institution pilot updated.", "success")
    except (LookupError, TypeError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.post("/admin/public-entity-claims/<int:claim_id>/review")
@owner_required
def public_entity_claim_review_web(claim_id):
    try:
        review_public_entity_claim(
            g.user,
            claim_id,
            status=request.form.get("status"),
            review_note=request.form.get("review_note"),
        )
        flash("Public listing claim review updated.", "success")
    except (LookupError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.startup_command_center"))


@bp.get("/admin")
@owner_required
def admin():
    db = get_db()
    users = db.execute("SELECT id,name,email,role,verified,active,created_at FROM users ORDER BY created_at DESC").fetchall()
    providers = db.execute(
        """
        SELECT p.*, u.name, u.email, u.role FROM provider_profiles p
        JOIN users u ON u.id=p.user_id
        ORDER BY p.updated_at DESC
        """
    ).fetchall()
    audits = db.execute("SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT 25").fetchall()
    provider_evidence = db.execute(
        """
        SELECT e.*, p.organization, p.provider_type, u.name provider_name, u.email provider_email
        FROM provider_verification_evidence e
        JOIN provider_profiles p ON p.id=e.provider_profile_id
        JOIN users u ON u.id=p.user_id
        ORDER BY CASE e.status WHEN 'pending' THEN 0 ELSE 1 END, e.created_at DESC
        LIMIT 50
        """
    ).fetchall()
    return render_template(
        "admin.html",
        stats=stats_for(g.user),
        users=users,
        providers=providers,
        audits=audits,
        provider_evidence=provider_evidence,
        provider_invitations=list_provider_invitations(),
        beta_invitations=list_beta_invitations(),
    )


@bp.post("/admin/provider-invitations")
@owner_required
def create_provider_invitation_web():
    try:
        token, invitation = create_provider_invitation(
            g.user,
            email=request.form.get("email"),
            role=request.form.get("role"),
            invited_name=request.form.get("name"),
        )
        base_url = str(current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or request.url_root.rstrip("/")
        link = f"{base_url}{url_for('main.accept_provider_invitation_web')}?token={token}"
        delivery = email_delivery_status()
        if not delivery.get("transactional_email"):
            flash(
                "Invitation created, but transactional email is not configured. "
                "Do not treat the account as onboarded until the invitation is delivered and accepted.",
                "warning",
            )
        else:
            try:
                send_transactional_email(
                    invitation["email"],
                    "You are invited to join ZENDOC",
                    (
                        "The ZENDOC owner invited this email to create a controlled ZENDOC account.\n\n"
                        f"Role: {invitation['role']}\n"
                        f"Accept the invitation: {link}\n\n"
                        "The invitation expires in 72 hours. Accepting the invitation verifies control "
                        "of this email only. Provider roles still require separate professional/provider verification; "
                        "institutional roles do not receive provider or admin privileges."
                    ),
                )
                flash("Controlled account invitation sent.", "success")
            except Exception:
                current_app.logger.exception(
                    "Provider invitation delivery failed for invitation_id=%s",
                    invitation["id"],
                )
                flash(
                    "Invitation was created but email delivery failed. Retry after fixing SMTP.",
                    "warning",
                )
        audit("create", "provider_invitation", str(invitation["id"]))
        get_db().commit()
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("main.admin"))


@bp.post("/admin/beta-invitations")
@owner_required
def create_beta_invitation_web():
    try:
        raw_token, invitation = create_beta_invitation(
            g.user,
            email=request.form.get("email"),
            role=request.form.get("role", "patient"),
            expires_in_days=int(request.form.get("expires_days") or 7),
            notes=request.form.get("notes"),
        )
        base_url = str(current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or request.url_root.rstrip("/")
        link = f"{base_url}{url_for('main.register', role=invitation['role'])}?code={raw_token}"
        flash(
            f"Beta invitation created for {invitation.get('email') or 'any email'} (code: {raw_token}). Registration link: {link}",
            "success",
        )
    except Exception as exc:
        flash(f"Failed to create beta invitation: {exc}", "error")
    return redirect(url_for("main.admin"))


@bp.post("/admin/beta-invitations/<int:invitation_id>/revoke")
@owner_required
def revoke_beta_invitation_web(invitation_id):
    try:
        revoke_beta_invitation(g.user, invitation_id)
        flash("Beta invitation revoked.", "success")
    except Exception as exc:
        flash(f"Failed to revoke beta invitation: {exc}", "error")
    return redirect(url_for("main.admin"))


@bp.get("/api/v1/admin/beta-invitations")
def api_admin_beta_invitations_list():
    user, error = require_api_user()
    if error:
        return error
    if not is_owner(user):
        return jsonify({"error": {"code": 403, "message": "Owner access required."}}), 403
    return jsonify({"invitations": list_beta_invitations(limit=request.args.get("limit", 100))})


@bp.post("/api/v1/admin/beta-invitations")
def api_admin_beta_invitation_create():
    user, error = require_api_user()
    if error:
        return error
    if not is_owner(user):
        return jsonify({"error": {"code": 403, "message": "Owner access required."}}), 403
    data = request.get_json(silent=True) or {}
    try:
        raw_token, invitation = create_beta_invitation(
            user,
            email=data.get("email"),
            role=data.get("role", "patient"),
            expires_in_days=data.get("expires_in_days", 7),
            notes=data.get("notes"),
        )
        base_url = str(current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or request.url_root.rstrip("/")
        link = f"{base_url}{url_for('main.register', role=invitation['role'])}?code={raw_token}"
        return jsonify({
            "status": "created",
            "token": raw_token,
            "registration_link": link,
            "invitation": invitation,
        }), 201
    except ValueError as exc:
        return jsonify({"error": {"code": 400, "message": str(exc)}}), 400


@bp.post("/api/v1/admin/beta-invitations/<int:invitation_id>/revoke")
def api_admin_beta_invitation_revoke(invitation_id):
    user, error = require_api_user()
    if error:
        return error
    if not is_owner(user):
        return jsonify({"error": {"code": 403, "message": "Owner access required."}}), 403
    try:
        invitation = revoke_beta_invitation(user, invitation_id)
        return jsonify({"status": "revoked", "invitation": invitation})
    except LookupError as exc:
        return jsonify({"error": {"code": 404, "message": str(exc)}}), 404
    except ValueError as exc:
        return jsonify({"error": {"code": 400, "message": str(exc)}}), 400


@bp.route("/provider-invitation/accept", methods=("GET", "POST"))
def accept_provider_invitation_web():
    token = str(request.values.get("token") or "").strip()
    try:
        invitation = resolve_provider_invitation(token)
    except PermissionError as exc:
        return render_template(
            "provider_invitation_accept.html",
            invitation=None,
            token="",
            error=str(exc),
        ), 400

    if request.method == "POST":
        try:
            result = accept_provider_invitation(
                token,
                name=request.form.get("name"),
                password=request.form.get("password"),
                accept_privacy=bool(request.form.get("accept_privacy")),
                accept_terms=bool(request.form.get("accept_terms")),
            )
        except (PermissionError, ValueError) as exc:
            return render_template(
                "provider_invitation_accept.html",
                invitation=invitation,
                token=token,
                error=str(exc),
            ), 400
        flash(
            (
                "Account created. Sign in and complete your provider profile and verification evidence. "
                "The account is not a verified provider yet."
                if result["user"]["role"] in {"doctor", "hospital", "pharmacy"}
                else "Institution account created. Sign in to the controlled government workspace."
            ),
            "success",
        )
        return redirect(url_for("main.login", role=result["user"]["role"]))

    return render_template(
        "provider_invitation_accept.html",
        invitation=invitation,
        token=token,
        error=None,
    )


@bp.post("/admin/users/<int:user_id>/verify")
@owner_required
def verify_user(user_id):
    get_db().execute("UPDATE users SET verified=1, updated_at=? WHERE id=?", (now_iso(), user_id))
    audit("verify", "user", str(user_id))
    get_db().commit()
    flash("User verified.", "success")
    return redirect(url_for("main.admin"))


@bp.post("/admin/provider-evidence/<int:evidence_id>/review")
@owner_required
def provider_evidence_review_web(evidence_id):
    status = str(request.form.get("status") or "").strip().lower()
    notes = str(request.form.get("notes") or "").strip()
    try:
        review_provider_evidence(g.user, evidence_id, status=status, notes=notes)
        audit("provider_evidence_review", "provider_verification_evidence", f"{evidence_id}:{status}")
        get_db().commit()
        flash("Provider evidence review updated.", "success")
    except (LookupError, ValueError, PermissionError) as error:
        flash(str(error), "error")
    return redirect(url_for("main.admin"))


@bp.post("/admin/providers/<int:profile_id>/status")
@owner_required
def provider_verification_status(profile_id):
    status = request.form.get("verification_status", "pending")
    if status not in VERIFICATION_STATES:
        abort(400)
    try:
        set_provider_verification_status(
            g.user,
            profile_id,
            status=status,
            notes=request.form.get("notes"),
        )
        audit("provider_verification", "provider_profile", f"{profile_id}:{status}")
        get_db().commit()
        flash("Provider verification status updated.", "success")
    except (LookupError, ValueError, PermissionError) as error:
        get_db().rollback()
        flash(str(error), "error")
    return redirect(url_for("main.admin"))


def _api_token_row(token, token_type):
    digest = hash_token(str(token or ""))
    db = get_db()
    if (
        getattr(db, "dialect", "sqlite") == "postgresql"
        and current_app.config.get("POSTGRES_RLS_ENFORCED")
    ):
        # The migration-installed SECURITY DEFINER lookup returns only the
        # matching principal id/role. The full token row is then read under that
        # principal's transaction-local RLS context.
        principal = db.resolve_api_token(digest, token_type)
        if not principal:
            return None
        db.set_request_identity(principal["user_id"], principal["role"])
    row = get_db().execute(
        """
        SELECT u.*, t.id AS token_id, t.expires_at AS token_expires_at,
               t.token_type AS authenticated_token_type
        FROM api_tokens t
        JOIN users u ON u.id=t.user_id
        WHERE t.token_hash=? AND t.token_type=? AND t.revoked_at IS NULL AND u.active=1
        """,
        (digest, token_type),
    ).fetchone()
    if row:
        return row

    # Legacy plaintext-token migration remains available outside strict public
    # release mode. Public release never accepts indefinite plaintext legacy tokens.
    if current_app.config.get("PUBLIC_RELEASE_REQUIRED"):
        return None
    legacy = get_db().execute(
        """
        SELECT u.*, t.id AS token_id, t.expires_at AS token_expires_at,
               t.token_type AS authenticated_token_type
        FROM api_tokens t
        JOIN users u ON u.id=t.user_id
        WHERE t.token=? AND t.token_type=? AND t.revoked_at IS NULL AND u.active=1
        """,
        (token, token_type),
    ).fetchone()
    if legacy:
        get_db().execute(
            "UPDATE api_tokens SET token_hash=? WHERE id=? AND token_hash IS NULL",
            (digest, legacy["token_id"]),
        )
        get_db().commit()
    return legacy


def _token_is_current(row):
    if not row:
        return False
    expires_at = row["token_expires_at"] if "token_expires_at" in row.keys() else None
    if not expires_at:
        return not current_app.config.get("PUBLIC_RELEASE_REQUIRED")
    return str(expires_at) > now_iso()


def api_user():
    auth = request.headers.get("Authorization", "")
    token = auth.removeprefix("Bearer ").strip()
    if not token:
        return None
    row = _api_token_row(token, "access")
    return row if _token_is_current(row) else None


def require_api_user():
    user = api_user()
    if not user:
        return None, (jsonify({"error": "Unauthorized"}), 401)
    if user["role"] == "admin" and not is_owner(user):
        return None, (jsonify({"error": {"code": 403, "message": "Only the ZENDOC owner may access Admin operations."}}), 403)

    if (
        current_app.config.get("PUBLIC_RELEASE_REQUIRED")
        and user["role"] in PROVIDER_ROLES
    ):
        profile = get_provider_profile_for_user(user["id"])
        verified = bool(profile and str(profile["verification_status"]) == "verified")
        if not verified:
            allowed_paths = {
                "/api/v1/provider/onboarding",
                "/api/v1/provider/evidence",
                "/api/v1/account/export",
                "/api/v1/account",
                "/api/v1/auth/logout",
            }
            path = str(request.path or "")
            if path not in allowed_paths and not path.startswith("/api/v1/provider/public-entity-claims"):
                return None, (
                    jsonify({
                        "error": {
                            "code": 403,
                            "message": (
                                "Provider verification is required before using operational provider capabilities."
                            ),
                        }
                    }),
                    403,
                )

    g.observability_actor = user
    return user, None


@bp.post("/api/v1/upload-intents")
def create_direct_upload_intent_route():
    """Create an owner-bound, short-lived upload authorization ticket."""
    if not current_app.config.get("DIRECT_UPLOADS_ENABLED"):
        return jsonify({"error": {"code": 503, "message": "Direct uploads are not enabled."}}), 503
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    elif not isinstance(data, dict):
        return jsonify({"error": {"code": 400, "message": "A JSON object is required."}}), 400
    api_request = bool(request.headers.get("Authorization"))
    if api_request:
        user, error = require_api_user()
        if error:
            return error
    else:
        user = g.user
        if user is None:
            return jsonify({"error": {"code": 401, "message": "Authentication required."}}), 401
        supplied_csrf = str(data.get("csrf_token") or "")
        expected_csrf = str(session.get("csrf_token") or "")
        if not supplied_csrf or not expected_csrf or not hmac.compare_digest(
            supplied_csrf.encode("utf-8"), expected_csrf.encode("utf-8")
        ):
            abort(400, "Invalid form token")

    purpose = str(data.get("purpose") or "").strip().lower()
    if api_request and purpose != "medical_record":
        return jsonify({"error": {"code": 403, "message": "API uploads are limited to authorized medical reports."}}), 403
    target_id = int(user["id"])
    conversation_id = None
    try:
        if purpose == "medical_record" and api_request:
            from .health_access import authorize_patient

            target_id = authorize_patient(user, data.get("patient_id"), "reports")
        elif purpose == "message_media":
            conversation_id = int(data.get("conversation_id") or 0)
            from .connect import get_conversation

            get_conversation(user, conversation_id)
        if current_app.config.get("STORAGE_PROVIDER") != "vercel_blob":
            raise RuntimeError("Direct uploads require the private Vercel Blob storage provider.")
        intent = create_upload_intent(
            user["id"], purpose, data.get("filename"), data.get("mime_type"), data.get("size_bytes"),
            target_id=target_id if purpose == "medical_record" else None,
            conversation_id=conversation_id,
        )
        audit("authorize", "direct_upload", purpose, actor=user)
        get_db().commit()
        response = jsonify(intent)
        response.headers["Cache-Control"] = "no-store"
        return response, 201
    except PermissionError as error:
        return jsonify({"error": {"code": 403, "message": str(error)}}), 403
    except LookupError as error:
        return jsonify({"error": {"code": 404, "message": str(error)}}), 404
    except (TypeError, ValueError, RuntimeError) as error:
        return jsonify({"error": {"code": 400, "message": str(error)}}), 400


@bp.get("/internal/cron/direct-upload-cleanup")
def direct_upload_cleanup_cron():
    """Bounded cleanup sweep; Vercel sends CRON_SECRET as a bearer token."""
    secret = str(os.environ.get("CRON_SECRET") or "")
    authorization = str(request.headers.get("Authorization") or "")
    if not secret:
        return jsonify({"error": "Cleanup authentication is not configured."}), 503
    if not hmac.compare_digest(authorization, f"Bearer {secret}"):
        return jsonify({"error": "Unauthorized."}), 401
    return jsonify({"status": "ok", "processed": cleanup_expired_upload_intents(limit=100)})


@bp.post("/api/v1/provider/public-entity-claims")
def api_provider_public_entity_claim_submit():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    try:
        claim = submit_public_entity_claim(
            user,
            public_entity_id=int(data.get("public_entity_id")),
            claimant_note=data.get("claimant_note"),
        )
        return jsonify({"claim": claim}), 201
    except (TypeError, ValueError) as exc:
        return jsonify({"error": {"code": 400, "message": str(exc)}}), 400
    except LookupError as exc:
        return jsonify({"error": {"code": 404, "message": str(exc)}}), 404
    except PermissionError as exc:
        return jsonify({"error": {"code": 403, "message": str(exc)}}), 403


@bp.get("/api/v1/provider/public-entity-claims")
def api_provider_public_entity_claims_list():
    user, error = require_api_user()
    if error:
        return error
    return jsonify({"claims": list_my_public_entity_claims(user)})


@bp.get("/api/v1/admin/public-entity-claims")
def api_admin_public_entity_claims_list():
    user, error = require_api_user()
    if error:
        return error
    if not is_owner(user):
        return jsonify({"error": {"code": 403, "message": "Owner access required."}}), 403
    try:
        claims = list_public_entity_claims(
            user,
            status=request.args.get("status"),
            limit=request.args.get("limit", 100),
        )
        return jsonify({"claims": claims})
    except (TypeError, ValueError) as exc:
        return jsonify({"error": {"code": 400, "message": str(exc)}}), 400


@bp.post("/api/v1/admin/public-entity-claims/<int:claim_id>/review")
def api_admin_public_entity_claim_review(claim_id):
    user, error = require_api_user()
    if error:
        return error
    if not is_owner(user):
        return jsonify({"error": {"code": 403, "message": "Owner access required."}}), 403
    data = request.get_json(silent=True) or {}
    try:
        claim = review_public_entity_claim(
            user,
            claim_id,
            status=data.get("status"),
            review_note=data.get("review_note"),
        )
        return jsonify({"claim": claim})
    except LookupError as exc:
        return jsonify({"error": {"code": 404, "message": str(exc)}}), 404
    except (TypeError, ValueError) as exc:
        return jsonify({"error": {"code": 400, "message": str(exc)}}), 400


@bp.get("/api/v1/business/public-directory")
def api_business_public_directory():
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            required_scope="public_directory.read",
            endpoint="/api/v1/business/public-directory",
            method="GET",
        )
        category = request.args.get("category")
        specialty = request.args.get("specialty")
        location = request.args.get("location")
        try:
            limit = int(request.args.get("limit", 25))
        except (TypeError, ValueError):
            limit = 25
        records = search_public_healthcare_entities(
            category=category,
            specialty=specialty,
            location=location,
            limit=limit,
        )
        safe_records = [
            {
                "id": item.get("id"),
                "source_id": item.get("source_id"),
                "source_record_id": item.get("source_record_id"),
                "category": item.get("category"),
                "name": item.get("name"),
                "specialty": item.get("specialty"),
                "address": item.get("address"),
                "city": item.get("city"),
                "district": item.get("district"),
                "state": item.get("state"),
                "postal_code": item.get("postal_code"),
                "latitude": item.get("latitude"),
                "longitude": item.get("longitude"),
                "public_phone": item.get("public_phone"),
                "public_email": item.get("public_email"),
                "website": item.get("website"),
                "source_trust": item.get("source_trust"),
                "verification_status": item.get("verification_status"),
                "bookable_in_zendoc": item.get("bookable_in_zendoc"),
                "freshness_at": item.get("freshness_at"),
                "source_disclaimer": item.get("source_disclaimer"),
            }
            for item in records
        ]
        return jsonify({
            "client_uid": identity["client_uid"],
            "count": len(safe_records),
            "results": safe_records,
            "patient_data_access": False,
            "truth_notice": (
                "Public-directory records only. Directory presence does not prove live availability, "
                "booking connectivity, stock, beds, or ZENDOC verification."
            ),
        })
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/providers")
def api_business_provider_search():
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            required_scope="provider_profile.read",
            endpoint="/api/v1/business/providers",
            method="GET",
        )
        category = request.args.get("category")
        specialty = request.args.get("specialty")
        location = request.args.get("location")
        results = search_registered_providers(
            category=category,
            specialty=specialty,
            location=location,
        )
        safe = [
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "provider_name": item.get("provider_name"),
                "category": item.get("category"),
                "specialty": item.get("specialty"),
                "address": item.get("address"),
                "city": item.get("city"),
                "state": item.get("state"),
                "postal_code": item.get("postal_code"),
                "latitude": item.get("latitude"),
                "longitude": item.get("longitude"),
                "phone": item.get("phone"),
                "verification_status": item.get("verification_status"),
                "source": item.get("source"),
            }
            for item in results
        ]
        return jsonify({
            "client_uid": identity["client_uid"],
            "count": len(safe),
            "results": safe,
            "patient_data_access": False,
            "truth_notice": "Verified ZENDOC provider profiles only. No patient or clinical data is exposed.",
        })
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.post("/api/v1/business/booking-handoffs")
def api_business_booking_handoff_create():
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            required_scope="booking_handoff.write",
            endpoint="/api/v1/business/booking-handoffs",
            method="POST",
        )
        data = request.get_json(silent=True) or {}
        handoff = create_partner_booking_handoff(
            identity,
            provider_profile_id=int(data.get("provider_profile_id")),
            partner_reference=data.get("partner_reference"),
            requested_for=data.get("requested_for"),
            contact_reference=data.get("contact_reference"),
        )
        return jsonify({"handoff": handoff}), 202
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except LookupError as exc:
        return jsonify({"error": {"code": 404, "message": str(exc)}}), 404
    except (TypeError, ValueError) as exc:
        return jsonify({"error": {"code": 400, "message": str(exc)}}), 400
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/booking-handoffs")
def api_business_booking_handoffs_list():
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            required_scope="booking_handoff.write",
            endpoint="/api/v1/business/booking-handoffs",
            method="GET",
        )
        return jsonify({"handoffs": list_partner_booking_handoffs(identity, limit=request.args.get("limit", 100))})
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except (TypeError, ValueError) as exc:
        return jsonify({"error": {"code": 400, "message": str(exc)}}), 400
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/booking-handoffs/<int:handoff_id>")
def api_business_booking_handoff_get(handoff_id):
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            required_scope="booking_handoff.write",
            endpoint=f"/api/v1/business/booking-handoffs/{handoff_id}",
            method="GET",
        )
        return jsonify({"handoff": get_partner_booking_handoff(identity, handoff_id)})
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except LookupError as exc:
        return jsonify({"error": {"code": 404, "message": str(exc)}}), 404
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/integration-status")
def api_business_integration_status():
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            endpoint="/api/v1/business/integration-status",
            method="GET",
        )
        return jsonify({"integration": business_api_integration_status(identity)})
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/usage")
def api_business_usage():
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            endpoint="/api/v1/business/usage",
            method="GET",
        )
        try:
            days = int(request.args.get("days", 30))
        except (TypeError, ValueError):
            days = 30
        return jsonify({"usage": business_api_self_usage(identity, days=days)})
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/providers/<int:profile_id>")
def api_business_provider_profile(profile_id):
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            required_scope="provider_profile.read",
            endpoint=f"/api/v1/business/providers/{profile_id}",
            method="GET",
        )
        profile = get_public_provider_profile(profile_id)
        if not profile:
            return jsonify({"error": {"code": 404, "message": "Verified public provider not found."}}), 404
        return jsonify({
            "client_uid": identity["client_uid"],
            "provider": {
                "id": profile["id"],
                "provider_type": profile["provider_type"],
                "provider_name": profile["provider_name"],
                "organization": profile["organization"],
                "specialty": profile["specialty"],
                "qualifications": profile["qualifications"],
                "city": profile["city"],
                "state": profile["state"],
                "postal_code": profile["postal_code"],
                "public_phone": profile["public_phone"],
                "verification_status": profile["verification_status"],
            },
            "patient_data_access": False,
            "truth_notice": "Verified public provider profile only. No patient or clinical data is exposed.",
        })
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/pilot")
def api_business_linked_pilot():
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            required_scope="pilot_metrics.read",
            endpoint="/api/v1/business/pilot",
            method="GET",
        )
        if identity["pilot_id"] is None:
            return jsonify({"error": {"code": 404, "message": "No institution pilot is linked to this API client."}}), 404
        pilot = get_db().execute(
            """
            SELECT id,pilot_uid,organization_name,organization_type,state,district,status,commercial_status,
                   start_date,end_date,target_users,target_provider_seats,success_metrics_json,next_action,
                   next_action_due,updated_at
            FROM institution_pilots
            WHERE id=?
            """,
            (int(identity["pilot_id"]),),
        ).fetchone()
        if not pilot:
            return jsonify({"error": {"code": 404, "message": "Linked institution pilot not found."}}), 404
        import json as _json
        result = dict(pilot)
        try:
            result["success_metrics"] = _json.loads(result.pop("success_metrics_json") or "[]")
        except (TypeError, ValueError):
            result["success_metrics"] = []
        return jsonify({
            "client_uid": identity["client_uid"],
            "pilot": result,
            "patient_data_access": False,
            "truth_notice": (
                "This API client can read only the institution pilot explicitly linked to its own client record. "
                "It cannot enumerate or access other organizations' pilots."
            ),
        })
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/providers/<int:profile_id>/availability")
def api_business_provider_availability(profile_id):
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            required_scope="provider_availability.read",
            endpoint=f"/api/v1/business/providers/{profile_id}/availability",
            method="GET",
        )
        profile = get_public_provider_profile(profile_id)
        if not profile:
            return jsonify({"error": {"code": 404, "message": "Verified public provider not found."}}), 404
        date_text = str(request.args.get("date") or "").strip()
        if not date_text:
            return jsonify({"error": {"code": 400, "message": "date is required in YYYY-MM-DD format."}}), 400
        slots = available_slots(profile_id, date_text)
        return jsonify({
            "client_uid": identity["client_uid"],
            "provider": {
                "id": profile["id"],
                "provider_type": profile["provider_type"],
                "provider_name": profile["provider_name"],
                "organization": profile["organization"],
                "specialty": profile["specialty"],
                "city": profile["city"],
                "state": profile["state"],
                "postal_code": profile["postal_code"],
                "public_phone": profile["public_phone"],
                "verification_status": profile["verification_status"],
            },
            "date": date_text,
            "available_slots": slots,
            "patient_data_access": False,
            "truth_notice": (
                "Slots are derived from ZENDOC-connected provider schedules and current ZENDOC bookings. "
                "This does not expose patient identity or clinical information."
            ),
        })
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/business/ping")
def api_business_ping():
    raw_key = request.headers.get("X-ZENDOC-Partner-Key", "")
    try:
        identity = authenticate_business_api_key(
            raw_key,
            endpoint="/api/v1/business/ping",
            method="GET",
        )
        return jsonify({
            "status": "ok",
            "client": {
                "client_uid": identity["client_uid"],
                "client_name": identity["client_name"],
                "client_type": identity["client_type"],
                "scopes": identity["scopes"],
            },
            "patient_data_access": False,
            "truth_notice": "This endpoint proves partner authentication only. It exposes no patient or clinical data.",
        })
    except BusinessApiRateLimitError as exc:
        return jsonify({"error": {"code": 429, "message": str(exc)}}), 429
    except PermissionError as exc:
        return jsonify({"error": {"code": 401, "message": str(exc)}}), 401


@bp.get("/api/v1/health")
def api_health():
    # Liveness only: process is alive. Do not imply database readiness here.
    return jsonify({"status": "ok", "service": "zendoc", "time": now_iso(), "check": "liveness"})


@bp.get("/api/v1/ready")
def api_ready():
    report = readiness_report()
    return jsonify(report), (200 if report.get("status") == "ready" else 503)


@bp.get("/api/v1/readiness")
def api_readiness_alias():
    report = readiness_report()
    return jsonify(report), (200 if report.get("status") == "ready" else 503)


@bp.post("/api/v1/auth/register")
def api_register():
    data = request.get_json(silent=True) or {}
    validation_error = require_json_fields(data, "name", "email", "password", "role")
    if validation_error:
        return validation_error
    role = normalize_role(data.get("role", "patient"))
    if role == "admin":
        return jsonify({"error": "Admin registration is disabled"}), 403
    if current_app.config.get("PUBLIC_RELEASE_REQUIRED") and role != "patient":
        return jsonify({
            "error": {
                "code": 403,
                "message": (
                    "Public self-registration is patient-only. "
                    "Provider and institutional accounts require controlled onboarding and verification."
                ),
            }
        }), 403
    terms_accepted = data.get("accept_terms") is True
    privacy_accepted = data.get("accept_privacy") is True
    if terms_accepted != privacy_accepted or (
        current_app.config.get("PUBLIC_RELEASE_REQUIRED")
        and not (terms_accepted and privacy_accepted)
    ):
        return jsonify({
            "error": {
                "code": 400,
                "message": "accept_terms and accept_privacy must both be true for public registration.",
            }
        }), 400
    try:
        email = validate_email(data.get("email", ""))
    except ValueError as error:
        return jsonify({"error": {"code": 400, "message": str(error)}}), 400
    if email_exists(email):
        return jsonify({"error": {"code": 409, "message": ACCOUNT_EXISTS_MESSAGE}}), 409
    if len(data.get("password", "")) < 8:
        return jsonify({"error": "Password must be at least 8 characters"}), 400

    invitation_code = str(data.get("invitation_code") or "").strip()
    if current_app.config.get("BETA_INVITATION_REQUIRED") and not invitation_code:
        return jsonify({
            "error": {
                "code": 403,
                "message": "A valid beta invitation code is required for registration.",
            }
        }), 403
    if invitation_code:
        try:
            resolve_beta_invitation(invitation_code, expected_email=email, expected_role=role)
        except ValueError as exc:
            return jsonify({"error": {"code": 403, "message": str(exc)}}), 403

    try:
        now = now_iso()
        cursor = get_db().execute(
            """
            INSERT INTO users (name,email,email_normalized,password_hash,role,phone,age,city,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                data.get("name", "").strip(),
                email,
                email,
                generate_password_hash(data.get("password")),
                role,
                data.get("phone"),
                data.get("age"),
                data.get("city"),
                now,
                now,
            ),
        )
        created_user = get_db().execute("SELECT * FROM users WHERE id=?", (int(cursor.lastrowid),)).fetchone()
        if invitation_code:
            redeem_beta_invitation(invitation_code, created_user["id"], email=email, role=role)
        if terms_accepted and privacy_accepted:
            record_registration_policy_acceptance(created_user["id"], source="api_registration")
        verification_token = None
        if current_app.config.get("PUBLIC_RELEASE_REQUIRED"):
            verification_token = issue_email_verification_token(created_user)
        record_product_activity(created_user, event_type="account_registered")
        get_db().commit()
        if verification_token:
            try:
                _send_verification_email(created_user, verification_token)
            except Exception:
                current_app.logger.exception(
                    "API registration email verification delivery failed for user_id=%s",
                    created_user["id"],
                )
        return jsonify({
            "status": "created",
            "email_verification_required": bool(verification_token),
            "message": (
                "Account created. Verify the email address before login."
                if verification_token
                else "Account created."
            ),
        }), 201
    except Exception as error:
        if not is_integrity_error(error):
            raise
        get_db().rollback()
        return jsonify({"error": {"code": 409, "message": ACCOUNT_EXISTS_MESSAGE}}), 409


@bp.post("/api/v1/auth/login")
def api_login():
    data = request.get_json(silent=True) or {}
    # Role is derived from the persisted account. Accepting a legacy role
    # field keeps older clients compatible, but it must never constrain or
    # elevate authentication based on client input.
    validation_error = require_json_fields(data, "email", "password")
    if validation_error:
        return validation_error
    try:
        email = validate_email(data.get("email", ""))
    except ValueError:
        email = ""
    user = user_by_normalized_email(email) if email else None
    if user and user["role"] == "admin" and not is_owner(user):
        user = None
    if not user or not check_password_hash(user["password_hash"], data.get("password", "")):
        return jsonify({"error": INVALID_CREDENTIALS_MESSAGE}), 401
    if (
        current_app.config.get("PUBLIC_RELEASE_REQUIRED")
        and user["role"] != "admin"
        and not email_verification_status(user).get("verified")
    ):
        return jsonify({
            "error": {
                "code": 403,
                "message": "Email verification is required before public ZENDOC access.",
                "reason": "email_verification_required",
            }
        }), 403
    access_token = new_token()
    refresh_token = new_token()
    access_expires_at = future_iso(
        int(current_app.config.get("API_ACCESS_TOKEN_MINUTES", 60))
    )
    refresh_expires_at = future_iso(
        int(current_app.config.get("API_REFRESH_TOKEN_DAYS", 30)) * 24 * 60
    )
    now = now_iso()
    get_db().execute(
        """
        INSERT INTO api_tokens
        (user_id,token_hash,token_type,expires_at,created_at)
        VALUES (?,?,'access',?,?)
        """,
        (user["id"], hash_token(access_token), access_expires_at, now),
    )
    get_db().execute(
        """
        INSERT INTO api_tokens
        (user_id,token_hash,token_type,expires_at,created_at)
        VALUES (?,?,'refresh',?,?)
        """,
        (user["id"], hash_token(refresh_token), refresh_expires_at, now),
    )
    record_product_activity(user, event_type="session_login")
    get_db().commit()

    provider_verification_status = None
    provider_operational_access = True
    if user["role"] in PROVIDER_ROLES:
        provider_profile_row = get_provider_profile_for_user(user["id"])
        provider_verification_status = (
            str(provider_profile_row["verification_status"])
            if provider_profile_row
            else "profile_required"
        )
        provider_operational_access = (
            not current_app.config.get("PUBLIC_RELEASE_REQUIRED")
            or provider_verification_status == "verified"
        )

    return jsonify({
        "token": access_token,
        "access_token": access_token,
        "access_token_expires_at": access_expires_at,
        "refresh_token": refresh_token,
        "refresh_token_expires_at": refresh_expires_at,
        "provider_verification_status": provider_verification_status,
        "provider_operational_access": provider_operational_access,
        "next_action": (
            "complete_provider_verification"
            if user["role"] in PROVIDER_ROLES and not provider_operational_access
            else "dashboard"
        ),
        "user": {"id": user["id"], "name": user["name"], "role": user["role"]},
    })


@bp.post("/api/v1/auth/logout")
def api_logout():
    user, error = require_api_user()
    if error:
        return error
    auth = request.headers.get("Authorization", "")
    access_token = auth.removeprefix("Bearer ").strip()
    data = request.get_json(silent=True) or {}
    refresh_token = str(data.get("refresh_token") or "").strip()
    now = now_iso()
    get_db().execute(
        "UPDATE api_tokens SET revoked_at=? WHERE token_hash=? AND user_id=?",
        (now, hash_token(access_token), user["id"]),
    )
    if refresh_token:
        get_db().execute(
            """
            UPDATE api_tokens SET revoked_at=?
            WHERE token_hash=? AND token_type='refresh' AND user_id=? AND revoked_at IS NULL
            """,
            (now, hash_token(refresh_token), user["id"]),
        )
    get_db().commit()
    return jsonify({"status": "revoked"})


@bp.post("/api/v1/auth/refresh")
def api_refresh_token():
    data = request.get_json(silent=True) or {}
    refresh_token = str(data.get("refresh_token") or "").strip()
    if not refresh_token:
        return jsonify({"error": {"code": 400, "message": "refresh_token is required"}}), 400

    row = _api_token_row(refresh_token, "refresh")
    if not _token_is_current(row):
        return jsonify({"error": {"code": 401, "message": "Refresh token is invalid or expired."}}), 401

    now = now_iso()
    # Rotation revokes the token that was just presented.
    get_db().execute(
        "UPDATE api_tokens SET revoked_at=? WHERE id=?",
        (now, row["token_id"]),
    )

    new_access_token = new_token()
    new_refresh_token = new_token()
    access_expires_at = future_iso(
        int(current_app.config.get("API_ACCESS_TOKEN_MINUTES", 60))
    )
    refresh_expires_at = future_iso(
        int(current_app.config.get("API_REFRESH_TOKEN_DAYS", 30)) * 24 * 60
    )
    get_db().execute(
        """
        INSERT INTO api_tokens
        (user_id,token_hash,token_type,expires_at,created_at)
        VALUES (?,?,'access',?,?)
        """,
        (row["id"], hash_token(new_access_token), access_expires_at, now),
    )
    get_db().execute(
        """
        INSERT INTO api_tokens
        (user_id,token_hash,token_type,expires_at,created_at)
        VALUES (?,?,'refresh',?,?)
        """,
        (row["id"], hash_token(new_refresh_token), refresh_expires_at, now),
    )
    get_db().commit()
    return jsonify({
        "token": new_access_token,
        "access_token": new_access_token,
        "access_token_expires_at": access_expires_at,
        "refresh_token": new_refresh_token,
        "refresh_token_expires_at": refresh_expires_at,
    })


@bp.post("/api/v1/auth/forgot-password")
def api_forgot_password():
    data = request.get_json(silent=True) or {}
    try:
        email = validate_email(data.get("email", ""))
    except ValueError:
        return jsonify({"error": "Email is required"}), 400

    user = user_by_normalized_email(email)
    delivery = email_delivery_status()
    if delivery.get("transactional_email"):
        if user:
            token = new_token()
            get_db().execute(
                "UPDATE api_tokens SET revoked_at=? WHERE user_id=? AND token_type='password_reset' AND revoked_at IS NULL",
                (now_iso(), user["id"]),
            )
            get_db().execute(
                "INSERT INTO api_tokens (user_id, token_hash, token_type, expires_at, created_at) VALUES (?, ?, 'password_reset', ?, ?)",
                (user["id"], hash_token(token), future_iso(30), now_iso()),
            )
            base_url = str(current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or request.url_root.rstrip("/")
            reset_link = f"{base_url}{url_for('main.reset_password', token=token)}"
            try:
                send_transactional_email(
                    user["email"],
                    "Reset your ZENDOC password",
                    (
                        "A password reset was requested for your ZENDOC account.\n\n"
                        f"Open this link to set a new password: {reset_link}\n\n"
                        "The link expires in 30 minutes. If you did not request this, ignore this email."
                    ),
                )
                get_db().commit()
            except Exception:
                get_db().rollback()
                current_app.logger.exception("API password-reset email delivery failed.")
        # Existing, missing, and provider-delivery-failure cases intentionally
        # use the same public response to prevent account enumeration.
        return jsonify({
            "status": "accepted",
            "message": "If the account exists, password-reset instructions have been sent.",
        }), 202

    if current_app.config.get("PASSWORD_RECOVERY_MODE") == "local_demo":
        if user:
            token = new_token()
            get_db().execute(
                "INSERT INTO api_tokens (user_id, token_hash, token_type, expires_at, created_at) VALUES (?, ?, 'password_reset', ?, ?)",
                (user["id"], hash_token(token), future_iso(30), now_iso()),
            )
            get_db().commit()
            return jsonify({
                "status": "local_demo_token_generated",
                "reset_token": token,
                "message": "Local beta token generated; email delivery is not integrated.",
            })
        return jsonify({
            "status": "local_demo_token_generated",
            "message": "If the account exists, the local beta recovery request was processed.",
        })

    return jsonify({
        "status": "integration_required",
        "message": "Password recovery delivery is not configured.",
    }), 503


@bp.post("/api/v1/auth/reset-password")
def api_reset_password():
    data = request.get_json(silent=True) or {}
    token = data.get("reset_token", "").strip()
    password = data.get("password", "").strip()
    if not token or not password:
        return jsonify({"error": "reset_token and password are required"}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters"}), 400
    token_digest = hash_token(token)
    tok_row = get_db().execute(
        """
        SELECT * FROM api_tokens
        WHERE token_hash=? AND token_type='password_reset' AND revoked_at IS NULL
          AND expires_at IS NOT NULL AND expires_at>?
        """,
        (token_digest, now_iso()),
    ).fetchone()
    if not tok_row:
        return jsonify({"error": "Invalid or expired reset token"}), 400
    user_id = tok_row["user_id"]
    # Increment session_version to invalidate all existing browser sessions
    get_db().execute(
        "UPDATE users SET password_hash=?, session_version=session_version+1, updated_at=? WHERE id=?",
        (generate_password_hash(password), now_iso(), user_id)
    )
    get_db().execute("UPDATE api_tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now_iso(), user_id))
    get_db().commit()
    return jsonify({"status": "password_reset_success"})


@bp.get("/api/v1/dashboard")
def api_dashboard():
    user, error = require_api_user()
    if error:
        return error
    return jsonify({"stats": stats_for(user)})


@bp.get("/api/v1/appointments")
def api_appointments():
    user, error = require_api_user()
    if error:
        return error
    rows = get_db().execute(
        "SELECT * FROM appointments WHERE patient_id=? OR provider_id=? OR ?=1 ORDER BY scheduled_for DESC",
        (user["id"], user["id"], 1 if is_owner(user) else 0),
    ).fetchall()
    return jsonify({"appointments": [dict(row) for row in rows]})


@bp.post("/api/v1/appointments")
def api_create_appointment():
    user, error = require_api_user()
    if error:
        return error
    if user["role"] != "patient":
        return jsonify({"error": {"code": 403, "message": "Only patient accounts may create appointments."}}), 403
    data = request.get_json(silent=True) or {}
    if data.get("provider_profile_id"):
        validation_error = require_json_fields(data, "provider_profile_id", "scheduled_for", "reason")
        if validation_error:
            return validation_error
        try:
            book_provider_slot(user, int(data["provider_profile_id"]), data["scheduled_for"], data["reason"])
            record_product_activity(user, event_type="appointment_requested")
            get_db().commit()
            return jsonify({"status": "created"}), 201
        except PermissionError as error:
            return jsonify({"error": {"code": 403, "message": str(error)}}), 403
        except ValueError as error:
            return jsonify({"error": {"code": 400, "message": str(error)}}), 400
    validation_error = require_json_fields(data, "provider_name", "scheduled_for", "reason")
    if validation_error:
        return validation_error
    get_db().execute(
        """
        INSERT INTO appointments (patient_id,provider_name,scheduled_for,reason,status,created_at,updated_at)
        VALUES (?,?,?,?, 'requested', ?, ?)
        """,
        (user["id"], data.get("provider_name", "Provider"), data.get("scheduled_for"), data.get("reason", ""), now_iso(), now_iso()),
    )
    record_product_activity(user, event_type="appointment_requested")
    get_db().commit()
    return jsonify({"status": "created"}), 201


@bp.get("/api/v1/healthcare/search")
def api_healthcare_search():
    user, error = require_api_user()
    if error:
        return error
    query = normalize_query(
        request.args.get("category"),
        request.args.get("specialty"),
        request.args.get("location"),
        request.args.get("latitude"),
        request.args.get("longitude"),
        request.args.get("radius_km", 10),
    )
    try:
        result = HealthcareFinder().search(query)
    except Exception:
        current_app.logger.exception(
            "Healthcare search API failed; returning degraded search JSON instead of HTTP 500."
        )
        result = degraded_finder_result(
            query,
            "Healthcare search is temporarily limited. Retry shortly or use a different city, area, or PIN code.",
        )

    # Search telemetry is useful but non-critical. API/mobile clients should
    # still receive the healthcare result if analytics persistence has a fault.
    try:
        record_finder_search(
            user,
            category=query["category"],
            location=query["location"],
            result_count=len(result.get("results") or []),
            source_tiers=result.get("source_tiers") or {},
        )
        get_db().commit()
    except Exception:
        current_app.logger.exception(
            "Healthcare search API analytics failed after results were produced."
        )
        try:
            get_db().rollback()
        except Exception:
            current_app.logger.exception("Healthcare search API analytics rollback failed.")
    return jsonify(result)


@bp.get("/api/v1/providers")
def api_providers():
    user, error = require_api_user()
    if error:
        return error
    query = normalize_query(
        request.args.get("category", "doctor"),
        request.args.get("specialty"),
        request.args.get("location"),
        request.args.get("latitude"),
        request.args.get("longitude"),
        request.args.get("radius_km", 10),
    )
    try:
        result = HealthcareFinder().search(query)
    except Exception:
        current_app.logger.exception(
            "Provider discovery API failed; returning degraded search JSON instead of HTTP 500."
        )
        result = degraded_finder_result(
            query,
            "Provider discovery is temporarily limited. Retry shortly or use a different location.",
        )
    return jsonify(result)


@bp.get("/api/v1/providers/<int:profile_id>/slots")
def api_provider_slots(profile_id):
    user, error = require_api_user()
    if error:
        return error
    profile = get_public_provider_profile(profile_id)
    if not profile:
        return jsonify({"error": {"code": 404, "message": "Verified provider profile not found"}}), 404
    date_text = request.args.get("date", "")
    if user["role"] == "patient":
        record_product_activity(user, event_type="provider_view")
        get_db().commit()
    return jsonify({"provider_profile_id": profile_id, "date": date_text, "slots": available_slots(profile_id, date_text)})


@bp.post("/api/v1/provider/profile")
def api_provider_profile():
    user, error = require_api_user()
    if error:
        return error
    if user["role"] not in PROVIDER_ROLES:
        return jsonify({"error": {"code": 403, "message": "Only provider roles can manage provider profiles"}}), 403
    data = request.get_json(silent=True) or {}
    try:
        upsert_provider_profile(user, data)
        get_db().commit()
        return jsonify({"status": "saved", "verification_status": "pending"})
    except (ValueError, PermissionError) as error:
        return jsonify({"error": {"code": 400, "message": str(error)}}), 400


@bp.post("/api/v1/provider/schedules")
def api_provider_schedule():
    user, error = require_api_user()
    if error:
        return error
    if user["role"] not in PROVIDER_ROLES:
        return jsonify({"error": {"code": 403, "message": "Only provider roles can manage schedules"}}), 403
    data = request.get_json(silent=True) or {}
    try:
        create_schedule(user, data)
        get_db().commit()
        return jsonify({"status": "created"}), 201
    except (ValueError, PermissionError) as error:
        return jsonify({"error": {"code": 400, "message": str(error)}}), 400


@bp.post("/api/v1/ai/doctor")
def api_ai_doctor():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    result = doctor_prediction(data.get("symptoms", ""))
    log_ai_interaction(user["id"], "doctor", data.get("symptoms", ""), result)
    get_db().commit()
    return jsonify({**result, "model_version": MODEL_VERSION})


@bp.post("/api/v1/ai/assistant")
def api_ai_assistant():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    return jsonify({"answer": assistant_answer(data.get("message", ""))})


@bp.post("/api/v1/ai/mental-health")
def api_ai_mental_health():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    return jsonify(mental_health_support(data.get("age_group", "adult"), data.get("context", ""), data.get("stress_level", 0)))


@bp.post("/api/v1/ai/message")
def api_ai_message():
    user, error = require_api_user()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": {"code": 400, "message": "Message is required"}}), 400
    conversation = get_or_create_conversation(user["id"], data.get("conversation_id"), title=message[:60])
    result, latency_ms = ZendocIntelligence().respond(message, user=user, conversation=conversation)
    get_db().execute(
        "UPDATE ai_conversations SET last_intent=?, updated_at=? WHERE id=? AND user_id=?",
        (result.intent, now_iso(), conversation["id"], user["id"]),
    )
    log_ai_interaction(user["id"], "zendoc_ai", message, result, latency_ms, conversation["id"])
    get_db().commit()
    return jsonify(result.to_dict())

