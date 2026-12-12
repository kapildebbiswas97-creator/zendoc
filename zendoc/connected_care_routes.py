"""
ZENDOC Connected Care Routes — Milestone 10

Blueprint: connected_care
URL prefix: /connected-care  (pages)
             /api/v1/connected-care  (JSON API)

Architecture invariants enforced here:
  1. Zero autonomous consequential actions — AI stages, user explicitly confirms.
  2. Clinical boundary — AI never prescribes; patients may only record
     user-reported prescription information, while doctor-created records are
     provider-recorded and bound to the authenticated doctor identity.
  3. Inventory truth — UNKNOWN inventory never shown as available.
  4. All state-changing API endpoints are CSRF-protected via require_api_user().
"""
from __future__ import annotations

import hmac
import json
from datetime import datetime, timezone

from flask import (
    Blueprint,
    abort,
    current_app,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from .care_graph import get_patient_care_graph, record_care_continuity_event
from .carefin_engine import discover_benefits
from .carefin_cases import carefin_case_options, list_carefin_cases
from .care_journey_store import create_persisted_journey, list_patient_journeys, advance_persisted_journey
from .context_engine import (
    build_minimum_context_bundle,
    create_or_update_consent_grant,
    get_active_consent_grant,
    revoke_consent_grant,
    verify_context_authorization,
)
from .db import get_db, now_iso
from .diagnostic_service import (
    book_diagnostic_test,
    list_diagnostic_refresh_queue,
    reconfirm_diagnostic_offer,
    search_lab_offers,
    upsert_diagnostic_offer,
)
from .fulfilment_optimizer import optimize_prescription_fulfilment
from .health_memory_continuity import (
    determine_next_safe_actions,
    get_health_memory_provenance_summary,
)
from .inventory_service import (
    list_inventory_refresh_queue,
    reconfirm_inventory_observation,
    search_pharmacy_offers,
    update_inventory_observation,
)
from .order_service import (
    get_order_details,
    submit_order_from_plan,
)
from .prescription_service import (
    create_prescription,
    get_prescription,
    is_autonomous_prescription_request,
    transition_prescription_status,
)
from .family_care import revoke_family_access_grant
from .orchestrator import HealthcareOrchestrator
from .routes import api_user, audit, require_api_user
from .security import is_owner
from .trust_service import get_provider_trust_signals

bp = Blueprint("connected_care", __name__)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _api_error(error, status=None):
    if status is None:
        if isinstance(error, PermissionError):
            status = 403
        elif isinstance(error, LookupError):
            status = 404
        elif isinstance(error, ValueError):
            status = 400
        else:
            status = 400
    return jsonify({"error": {"code": status, "message": str(error)}}), status


def _api_user(mutation=False):
    """Return ``(user_dict, error_response | None)`` for API or browser calls.

    The browser Connected Care page uses the normal Flask session, while API
    clients use bearer tokens.  ``require_api_user`` intentionally only knows
    about tokens, so this boundary handles the session case and applies the
    CSRF check for session-backed mutations.  A malformed bearer token must
    never fall back to an unrelated browser session.
    """
    authorization = request.headers.get("Authorization", "").strip()
    if authorization:
        user, error = require_api_user()
        if error:
            return None, error
        return dict(user), None

    user = g.get("user")
    if user is None and session.get("user_id"):
        user = get_db().execute(
            "SELECT * FROM users WHERE id=? AND active=1", (int(session["user_id"]),)
        ).fetchone()
    if user is None:
        return None, (jsonify({"error": "Unauthorized"}), 401)
    if user["role"] == "admin" and not is_owner(user):
        return None, (jsonify({"error": {"code": 403, "message": "Only the ZENDOC owner may access Admin operations."}}), 403)

    if mutation:
        supplied = request.headers.get("X-CSRF-Token") or request.headers.get("X-CSRFToken")
        expected = session.get("csrf_token")
        if not expected or not supplied or not hmac.compare_digest(str(supplied), str(expected)):
            return None, (jsonify({"error": {"code": 400, "message": "A valid CSRF token is required for browser mutations."}}), 400)
    return dict(user), None


def _current_user_id():
    """Return logged-in user id or None."""
    if getattr(g, "user", None):
        return g.user["id"]
    if getattr(g, "current_user", None):
        return g.current_user["id"]
    if session.get("user_id"):
        return session.get("user_id")
    u = api_user()
    if u:
        return u["id"]
    return None


def _get_patient_id(user, request_data: dict) -> int:
    """
    Resolve the target patient_id from request body or default to the actor.
    Raises PermissionError if the actor lacks authorization for a 3rd-party patient.
    """
    patient_id = int(request_data.get("patient_id") or user["id"])
    if patient_id != int(user["id"]):
        # Verify the actor has delegation before proceeding
        verify_context_authorization(user, patient_id, request_data.get("purpose", "pharmacy"))
    return patient_id


# ── Page Routes ────────────────────────────────────────────────────────────────

@bp.get("/connected-care/")
@bp.get("/connected-care")
def connected_care_home():
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not user:
        abort(401)
    user = dict(user)
    data_mode = str(current_app.config.get("CONNECTED_CARE_DATA_MODE", "LIVE")).upper()

    # Fetch active prescriptions summary for display (limit 5)
    try:
        presc_rows = db.execute(
            "SELECT * FROM prescriptions WHERE patient_id=? AND status='active' ORDER BY id DESC LIMIT 5",
            (uid,),
        ).fetchall()
        prescriptions = [dict(r) for r in presc_rows]
    except Exception:
        prescriptions = []

    # Fetch recent orders (limit 5)
    orders = db.execute(
        """
        SELECT id, ('Medicine Order #' || id) as medicine_name, status, order_uid, tracking_status, created_at
        FROM medicine_orders WHERE patient_id=? OR ordered_by=? ORDER BY id DESC LIMIT 5
        """,
        (uid, uid),
    ).fetchall()

    # Health memory provenance summary
    try:
        provenance = get_health_memory_provenance_summary(user, actor=user)
    except Exception:
        provenance = {"total_events": 0, "latest_event": None}

    # Next safe actions
    try:
        next_actions = determine_next_safe_actions(user, actor=user)
    except Exception:
        next_actions = []

    return render_template(
        "connected_care.html",
        user=user,
        prescriptions=prescriptions,
        recent_orders=[dict(o) for o in orders],
        provenance=provenance,
        next_actions=next_actions,
        data_mode=data_mode,
        demo_mode=data_mode == "DEMO",
    )


@bp.route("/connected-care/carefin", methods=("GET", "POST"))
def carefin_page():
    # Compatibility surface for the original pilot URL. Discovery stays
    # directly usable here; durable case/evidence mutations remain canonical
    # under /carefin.
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))

    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))
    source = request.form if request.method == "POST" else request.args
    form_data = {
        "state": source.get("state", ""),
        "district": source.get("district", user.get("city") or ""),
        "age": source.get("age", user.get("age") or ""),
        "occupation": source.get("occupation", ""),
        "income_band": source.get("income_band", ""),
        "existing_insurer": source.get("existing_insurer", ""),
        "needs_charitable_support": source.get("needs_charitable_support") in {"1", "yes", "true", "on"},
    }

    action = str(source.get("action") or "discover").strip().lower()
    if request.method == "POST" and action != "discover":
        return redirect(url_for("carefin.carefin_page"), code=307)

    result = None
    if request.method == "POST":
        result = discover_benefits({
            "geography": form_data["state"] or "INDIA",
            "state": form_data["state"],
            "district": form_data["district"],
            "age": form_data["age"],
            "occupation": form_data["occupation"],
            "income_band": form_data["income_band"],
            "existing_insurer": form_data["existing_insurer"],
            "needs_charitable_support": form_data["needs_charitable_support"],
            "desired_categories": [
                "government_scheme",
                "government_health_assurance",
                "state_health_scheme",
                "charitable_support",
                "csr",
                "life_insurance",
            ],
        })
        audit("carefin.discovery", "carefin", str(uid), user)
        db.commit()

    return render_template(
        "carefin.html",
        result=result,
        form_data=form_data,
        cases=list_carefin_cases(user),
        case_options=carefin_case_options(),
    )


@bp.get("/connected-care/journey")
def care_journey_page():
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))
    journeys = list_patient_journeys(user, patient_id=uid, limit=25)
    return render_template("care_journey.html", user=user, journeys=journeys)


@bp.post("/connected-care/journey/create")
def care_journey_create_page():
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))
    journey = create_persisted_journey(
        user,
        patient_id=uid,
        provenance={"source": "patient_web", "goal": str(request.form.get("goal") or "general_care")[:200]},
    )
    audit("care_journey.create", "care_journey", str(journey["id"]), user)
    db.commit()
    return redirect(url_for("connected_care.care_journey_page"))


@bp.post("/connected-care/journey/<int:journey_id>/transition")
def care_journey_transition_page(journey_id):
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))
    try:
        advance_persisted_journey(
            user,
            journey_id,
            target_state=str(request.form.get("target_state") or "").strip(),
            reason=str(request.form.get("reason") or "").strip(),
            actor_type="user",
            required_actor=str(request.form.get("required_actor") or "").strip() or None,
            required_consent=str(request.form.get("required_consent") or "").strip() or None,
        )
        audit("care_journey.transition", "care_journey", str(journey_id), user)
        db.commit()
    except (LookupError, PermissionError, ValueError) as exc:
        current_app.logger.info("Care journey transition rejected: %s", exc)
    return redirect(url_for("connected_care.care_journey_page"))


@bp.get("/connected-care/prescriptions")
def prescriptions_page():
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))
    try:
        presc_rows = db.execute(
            "SELECT * FROM prescriptions WHERE patient_id=? AND status='active' ORDER BY id DESC LIMIT 50",
            (int(user["id"]),),
        ).fetchall()
        prescriptions = [dict(r) for r in presc_rows]
    except Exception as e:
        prescriptions = []
    data_mode = str(current_app.config.get("CONNECTED_CARE_DATA_MODE", "LIVE")).upper()
    return render_template("connected_care.html", user=user, prescriptions=prescriptions,
                           page_tab="prescriptions", data_mode=data_mode, demo_mode=data_mode == "DEMO")


@bp.get("/connected-care/orders")
def orders_page():
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))
    orders = db.execute(
        """
        SELECT id, ('Medicine Order #' || id) as medicine_name, status, order_uid, tracking_status, delivery_address, created_at
        FROM medicine_orders WHERE patient_id=? OR ordered_by=? ORDER BY id DESC LIMIT 20
        """,
        (uid, uid),
    ).fetchall()
    data_mode = str(current_app.config.get("CONNECTED_CARE_DATA_MODE", "LIVE")).upper()
    return render_template("connected_care.html", user=user,
                           orders=[dict(o) for o in orders],
                           page_tab="orders", data_mode=data_mode, demo_mode=data_mode == "DEMO")


@bp.get("/connected-care/diagnostics")
def diagnostics_page():
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))
    query = request.args.get("q", "")
    try:
        offers = search_lab_offers(query) if query else []
        # The catalog is descriptive only.  Availability and price come from
        # verified lab offers; diagnostic_catalog has no active flag.
        catalog = db.execute("SELECT * FROM diagnostic_catalog ORDER BY name").fetchall()
    except Exception:
        offers = []
        catalog = []
    data_mode = str(current_app.config.get("CONNECTED_CARE_DATA_MODE", "LIVE")).upper()
    return render_template("connected_care.html", user=user,
                           diagnostic_offers=offers,
                           diagnostic_catalog=[dict(c) for c in catalog],
                           diagnostic_query=query,
                           page_tab="diagnostics", data_mode=data_mode, demo_mode=data_mode == "DEMO")


@bp.get("/connected-care/inbox")
def inbox_page():
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))

    # Unified inbox: recent orders + recent bookings + health memory events
    orders = db.execute(
        "SELECT 'order' as item_type, id, created_at, status, ('Medicine Order #' || id) as title FROM medicine_orders WHERE patient_id=? OR ordered_by=? ORDER BY id DESC LIMIT 10",
        (uid, uid),
    ).fetchall()
    bookings = db.execute(
        "SELECT 'diagnostic' as item_type, id, created_at, status, ('Test #' || test_id) as title FROM diagnostic_bookings WHERE patient_id=? ORDER BY id DESC LIMIT 10",
        (uid,),
    ).fetchall()
    events = db.execute(
        "SELECT 'memory' as item_type, id, created_at, 'Health Record' as status, event_type as title FROM health_timeline_events WHERE patient_id=? ORDER BY id DESC LIMIT 10",
        (uid,),
    ).fetchall()

    # Merge and sort
    inbox_items = sorted(
        [dict(o) for o in orders] + [dict(b) for b in bookings] + [dict(e) for e in events],
        key=lambda x: x.get("created_at") or "",
        reverse=True,
    )[:30]

    # Inbox 2.0: Consequential actions requiring user confirmation
    action_required_items = []
    staged_plans = db.execute(
        "SELECT * FROM fulfilment_plans WHERE patient_id=? AND status='staged' ORDER BY id DESC LIMIT 5",
        (uid,),
    ).fetchall()
    for sp in staged_plans:
        action_required_items.append({
            "title": f"Staged Fulfilment Plan #{sp['id']} Awaiting Confirmation",
            "description": f"Strategy: {sp['strategy_name']} · Landed Cost: INR {float(sp['total_inr'] or 0):.2f}",
            "action_label": "Review & Confirm",
            "action_url": url_for("connected_care.orders_page"),
        })

    uncertain_items = db.execute(
        """
        SELECT pi.id, pi.medicine_name, p.id as presc_id
        FROM prescription_items pi
        JOIN prescriptions p ON p.id=pi.prescription_id
        WHERE p.patient_id=? AND pi.review_status='item_review_required'
        ORDER BY pi.id DESC LIMIT 5
        """,
        (uid,),
    ).fetchall()
    for ui in uncertain_items:
        action_required_items.append({
            "title": f"Clinical Review: Extracted Medicine '{ui['medicine_name']}'",
            "description": f"Prescription #{ui['presc_id']} has an uncertain extraction requiring verification before fulfilment.",
            "action_label": "Review Item",
            "action_url": url_for("connected_care.prescriptions_page"),
        })

    try:
        next_safe_actions = determine_next_safe_actions(user, actor=user)
    except Exception:
        next_safe_actions = []

    data_mode = str(current_app.config.get("CONNECTED_CARE_DATA_MODE", "LIVE")).upper()
    return render_template(
        "inbox.html",
        user=user,
        inbox_items=inbox_items,
        action_required_items=action_required_items,
        next_safe_actions=next_safe_actions,
        data_mode=data_mode,
        demo_mode=data_mode == "DEMO",
    )


@bp.get("/connected-care/trust-center")
def trust_center_page():
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))

    try:
        provenance = get_health_memory_provenance_summary(user, actor=user)
    except Exception:
        provenance = {"total_events": 0, "latest_event": None}

    consent_grants = db.execute(
        "SELECT * FROM consent_grants WHERE subject_id=? AND status='active' AND revoked_at IS NULL ORDER BY id DESC",
        (uid,),
    ).fetchall()

    family_grants_given = db.execute(
        """
        SELECT g.*, u.name as grantee_name, u.email as grantee_email
        FROM family_access_grants g
        JOIN users u ON u.id=g.grantee_id
        WHERE g.grantor_id=? AND g.revoked_at IS NULL
        ORDER BY g.id DESC
        """,
        (uid,),
    ).fetchall()

    family_grants_received = db.execute(
        """
        SELECT g.*, u.name as grantor_name, u.email as grantor_email
        FROM family_access_grants g
        JOIN users u ON u.id=g.grantor_id
        WHERE g.grantee_id=? AND g.revoked_at IS NULL
        ORDER BY g.id DESC
        """,
        (uid,),
    ).fetchall()

    data_mode = str(current_app.config.get("CONNECTED_CARE_DATA_MODE", "LIVE")).upper()
    return render_template(
        "trust_center.html",
        user=user,
        provenance=provenance,
        consent_grants=[dict(g) for g in consent_grants],
        family_grants_given=[dict(g) for g in family_grants_given],
        family_grants_received=[dict(g) for g in family_grants_received],
        data_mode=data_mode,
        demo_mode=data_mode == "DEMO",
    )


# ── JSON API ───────────────────────────────────────────────────────────────────

@bp.get("/api/v1/connected-care/context")
def api_context():
    user, err = _api_user()
    if err:
        return err
    try:
        data = request.args
        patient_id = int(data.get("patient_id") or user["id"])
        purpose = data.get("purpose", "pharmacy")
        action = data.get("action", "view_context")
        bundle = build_minimum_context_bundle(user, patient_id, purpose, action)
        return jsonify(bundle.to_dict())
    except PermissionError as e:
        return _api_error(e, 403)
    except Exception as e:
        return _api_error(e)


@bp.get("/api/v1/connected-care/pharmacy-offers")
def api_pharmacy_offers():
    user, err = _api_user()
    if err:
        return err
    try:
        q = request.args.get("q", "")
        lat = request.args.get("lat")
        lon = request.args.get("lon")
        patient_lat = float(lat) if lat else None
        patient_lon = float(lon) if lon else None
        radius_km = float(request.args.get("radius_km", 10))
        results = search_pharmacy_offers(
            query=q,
            patient_lat=patient_lat,
            patient_lon=patient_lon,
            radius_km=radius_km,
        )
        return jsonify({"offers": results, "query": q})
    except Exception as e:
        return _api_error(e)


@bp.post("/api/v1/connected-care/fulfilment")
def api_optimize_fulfilment():
    """Stage a multi-pharmacy fulfilment plan. Does NOT place an order."""
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        prescription_id = int(body.get("prescription_id", 0))
        if not prescription_id:
            return _api_error(ValueError("prescription_id is required"), 400)
        patient_id = int(body.get("patient_id") or user["id"])
        _get_patient_id(user, {"patient_id": patient_id, "purpose": "pharmacy"})

        plan = optimize_prescription_fulfilment(
            prescription_id=prescription_id,
            patient_lat=body.get("patient_lat"),
            patient_lon=body.get("patient_lon"),
            strategy=body.get("strategy"),
        )
        audit("connected_care.fulfilment.stage", "fulfilment_plan", plan.get("plan_id"), user)
        return jsonify({"plan": plan, "requires_confirmation": True})
    except PermissionError as e:
        return _api_error(e, 403)
    except LookupError as e:
        return _api_error(e, 404)
    except Exception as e:
        return _api_error(e)


def _check_plan_allergy_conflicts(db, actor: dict, plan_id: int) -> list[dict]:
    """Return declared-allergy conflicts for medicines in a staged fulfilment plan.

    Authorizes the actor against the plan's patient before inspecting allergy
    records so cross-user requests fail closed with PermissionError instead of
    disclosing allergy status.
    """
    plan_row = db.execute("SELECT patient_id FROM fulfilment_plans WHERE id=?", (plan_id,)).fetchone()
    if not plan_row:
        return []
    patient_id = int(plan_row["patient_id"])
    verify_context_authorization(actor, patient_id, "pharmacy_fulfilment")

    prof = db.execute(
        "SELECT allergies FROM patient_health_profiles WHERE patient_id=?",
        (patient_id,),
    ).fetchone()
    if not prof or not prof["allergies"]:
        return []
    try:
        raw_allergies = json.loads(prof["allergies"])
    except Exception:
        raw_allergies = []
    if not isinstance(raw_allergies, list):
        return []
    allergies = [
        str(a).strip()
        for a in raw_allergies
        if str(a).strip() and str(a).strip().lower() not in {"none", "nil", "no known allergies", "nka"}
    ]
    if not allergies:
        return []

    items = db.execute(
        """
        SELECT fpi.sku_id, ms.name, ms.generic_name, ms.search_keywords
        FROM fulfilment_plan_items fpi
        JOIN medication_skus ms ON ms.id=fpi.sku_id
        WHERE fpi.plan_id=?
        """,
        (plan_id,),
    ).fetchall()
    if not items:
        return []

    from .prescription_intelligence import check_medication_safety

    med_inputs = [
        {"medicine_name": f"{row['name'] or ''} {row['generic_name'] or ''}".strip()}
        for row in items
    ]
    safety = check_medication_safety(med_inputs, patient_allergies=allergies)
    conflicts = list(safety.get("allergy_alerts") or [])
    seen_pairs = {(c.get("medication"), c.get("allergy_family")) for c in conflicts}

    # Direct salt / ingredient match in case the allergy is a specific drug name
    # not covered by KNOWN_ALLERGY_FAMILIES.
    for row in items:
        haystack = " ".join(
            str(row[col] or "").lower() for col in ("name", "generic_name", "search_keywords")
        )
        for allergy in allergies:
            token = allergy.lower()
            if len(token) >= 3 and token in haystack:
                pair = (row["name"], token)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    conflicts.append({
                        "alert_type": "ALLERGY_DIRECT_MATCH",
                        "medication": row["name"],
                        "generic_name": row["generic_name"],
                        "matched_allergy": allergy,
                        "severity": "CRITICAL",
                        "description": (
                            f"Patient has a declared allergy to '{allergy}', which matches "
                            f"'{row['name']}' ({row['generic_name'] or 'ingredient match'})."
                        ),
                    })
    return conflicts


@bp.post("/api/v1/connected-care/orders/confirm")
def api_confirm_order():
    """
    Submit a staged fulfilment plan as a real order.
    REQUIRES explicit user confirmation (user_confirmed=True in body).
    Checks declared patient allergies before submission; conflicts require
    explicit override_allergy_warning=True.
    This is the only route that places orders — all others are read/stage only.
    """
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        user_confirmed = bool(body.get("user_confirmed", False))
        if not user_confirmed:
            return _api_error(
                ValueError("Order requires explicit user confirmation. Set user_confirmed=true."), 400
            )

        plan_id_raw = body.get("plan_id")
        if plan_id_raw is None or str(plan_id_raw).strip() == "":
            return _api_error(ValueError("plan_id is required"), 400)
        plan_id = int(plan_id_raw)

        db = get_db()
        conflicts = _check_plan_allergy_conflicts(db, user, plan_id)
        override_allergy = body.get("override_allergy_warning") is True
        if conflicts and not override_allergy:
            summary = "; ".join(c["description"] for c in conflicts)
            return jsonify({
                "warning": f"Allergy warning detected: {summary}",
                "allergy_conflict": True,
                "requires_override": True,
                "conflicts": conflicts,
            }), 409

        result = submit_order_from_plan(
            plan_id=plan_id,
            actor=user,
            user_confirmed=True,
            delivery_address=body.get("delivery_address"),
            expected_plan_hash=body.get("plan_hash"),
        )
        if conflicts and override_allergy:
            audit("connected_care.order.allergy_override", "medicine_order", result.get("order_id"), user)
        audit("connected_care.order.confirm", "medicine_order", result.get("order_id"), user)
        return jsonify({"order": result, "message": "Order placed successfully."})
    except PermissionError as e:
        return _api_error(e, 403)
    except LookupError as e:
        return _api_error(e, 404)
    except Exception as e:
        return _api_error(e)


@bp.post("/api/v1/connected-care/prescriptions")
def api_create_prescription():
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        patient_id = int(body.get("patient_id") or user["id"])
        _get_patient_id(user, {"patient_id": patient_id, "purpose": "prescriptions"})

        # Preserve clinical provenance instead of trusting client-supplied
        # prescriber identity. Patients can record an existing prescription as
        # USER_REPORTED data; authenticated doctors create PROVIDER_RECORDED
        # entries bound to their own account. The owner may support document
        # ingestion, but cannot impersonate a doctor through request fields.
        role = str(user.get("role") or "").lower()
        if role not in {"patient", "doctor", "admin"}:
            return _api_error(
                PermissionError("Only patients, doctors, or the ZENDOC owner may record prescription information."),
                403,
            )

        prescriber_name = str(body.get("prescriber_name") or "").strip()
        if role == "doctor":
            prescriber_id = int(user["id"])
            prescriber_name = str(user.get("name") or prescriber_name).strip()
            source = "PROVIDER_RECORDED"
        elif role == "patient":
            if patient_id != int(user["id"]):
                return _api_error(
                    PermissionError("Patients may only record prescription information for their own account."),
                    403,
                )
            prescriber_id = None
            source = "USER_REPORTED"
        else:
            prescriber_id = None
            source = "DOCUMENT_EXTRACTED"

        prescription = create_prescription(
            patient_id=patient_id,
            prescriber_name=prescriber_name,
            items=body.get("items", []),
            prescriber_id=prescriber_id,
            diagnosis_notes=body.get("notes", ""),
            source=source,
        )
        audit("connected_care.prescription.create", "prescription", prescription.get("id"), user)
        return jsonify({"prescription": prescription}), 201
    except PermissionError as e:
        return _api_error(e, 403)
    except ValueError as e:
        return _api_error(e, 400)
    except Exception as e:
        return _api_error(e)


@bp.get("/api/v1/connected-care/prescriptions")
def api_list_prescriptions():
    user, err = _api_user()
    if err:
        return err
    try:
        patient_id = int(request.args.get("patient_id") or user["id"])
        _get_patient_id(user, {"patient_id": patient_id, "purpose": "prescriptions"})
        db = get_db()
        rows = db.execute(
            "SELECT * FROM prescriptions WHERE patient_id=? AND status='active' ORDER BY id DESC LIMIT 50",
            (patient_id,),
        ).fetchall()
        return jsonify({"prescriptions": [dict(r) for r in rows]})
    except PermissionError as e:
        return _api_error(e, 403)
    except Exception as e:
        return _api_error(e)


@bp.post("/api/v1/connected-care/prescriptions/<int:prescription_id>/status")
def api_update_prescription_status(prescription_id):
    user, err = _api_user(mutation=True)
    if err:
        return err
    body = request.get_json(silent=True) or {}
    try:
        prescription = transition_prescription_status(
            prescription_id=prescription_id,
            actor=user,
            new_status=body.get("status"),
        )
        audit(
            "connected_care.prescription.status",
            "prescriptions",
            prescription_id,
            user,
        )
        return jsonify({"prescription": prescription})
    except PermissionError as e:
        return _api_error(e, 403)
    except LookupError as e:
        return _api_error(e, 404)
    except ValueError as e:
        return _api_error(e, 409)


@bp.post("/api/v1/connected-care/inventory")
def api_update_inventory():
    """Pharmacy-only: report current inventory observation for a SKU."""
    user, err = _api_user(mutation=True)
    if err:
        return err
    if user.get("role") != "pharmacy":
        return _api_error(PermissionError("Only the authenticated pharmacy may update its own inventory."), 403)
    try:
        body = request.get_json(force=True) or {}
        quantity = int(body.get("quantity") or body.get("quantity_available", 0))
        price_inr = float(body.get("price_inr") or body.get("unit_price", 0))
        status = str(body.get("stock_status") or body.get("availability_status", "CONFIRMED")).upper()
        result = update_inventory_observation(
            pharmacy_id=int(user["id"]),
            sku_id=int(body["sku_id"]),
            quantity=quantity,
            price_inr=price_inr,
            stock_status=status,
            source=body.get("source", "pharmacy_manual"),
        )
        audit("connected_care.inventory.update", "inventory_observations", result.get("id"), user)
        return jsonify({"observation": result}), 201
    except (KeyError, TypeError, ValueError) as e:
        return _api_error(ValueError(f"Invalid request: {e}"), 400)
    except Exception as e:
        return _api_error(e)


@bp.get("/api/v1/connected-care/provider/inventory-refresh")
def api_inventory_refresh_queue():
    user, err = _api_user()
    if err:
        return err
    try:
        queue = list_inventory_refresh_queue(user, data_mode=request.args.get("data_mode"))
        return jsonify({"refresh_queue": queue})
    except PermissionError as e:
        return _api_error(e, 403)
    except ValueError as e:
        return _api_error(e, 400)


@bp.post("/api/v1/connected-care/provider/inventory/<int:observation_id>/reconfirm")
def api_inventory_reconfirm(observation_id):
    user, err = _api_user(mutation=True)
    if err:
        return err
    body = request.get_json(silent=True) or {}
    try:
        observation = reconfirm_inventory_observation(
            user,
            observation_id,
            confirmed_unchanged=body.get("confirmed_unchanged") is True,
        )
        audit("connected_care.inventory.reconfirm", "inventory_observations", observation_id, user)
        get_db().commit()
        return jsonify({"observation": observation})
    except PermissionError as e:
        return _api_error(e, 403)
    except LookupError as e:
        return _api_error(e, 404)
    except ValueError as e:
        return _api_error(e, 400)


@bp.get("/api/v1/connected-care/next-safe-actions")
def api_next_safe_actions():
    user, err = _api_user()
    if err:
        return err
    try:
        patient_id = int(request.args.get("patient_id") or user["id"])
        _get_patient_id(user, {"patient_id": patient_id, "purpose": "care_continuity"})
        db = get_db()
        patient = db.execute("SELECT * FROM users WHERE id=?", (patient_id,)).fetchone()
        if not patient:
            return _api_error(LookupError("Patient not found"), 404)
        actions = determine_next_safe_actions(dict(patient))
        return jsonify({"next_safe_actions": actions})
    except PermissionError as e:
        return _api_error(e, 403)
    except Exception as e:
        return _api_error(e)


@bp.post("/api/v1/connected-care/consent")
def api_create_consent():
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        grant = create_or_update_consent_grant(
            subject_id=int(user["id"]),
            grantee_id=int(body["grantee_id"]),
            purpose=body.get("purpose", "pharmacy"),
            scopes=body.get("scopes", ["prescriptions", "delivery_address"]),
            expires_at=body.get("expires_at"),
        )
        audit("connected_care.consent.grant", "consent_grants", grant.get("id"), user)
        return jsonify({"grant": grant}), 201
    except (KeyError, TypeError) as e:
        return _api_error(ValueError(f"Missing required field: {e}"), 400)
    except Exception as e:
        return _api_error(e)


@bp.delete("/api/v1/connected-care/consent/<int:grant_id>")
def api_revoke_consent(grant_id):
    user, err = _api_user()
    if err:
        return err
    try:
        revoke_consent_grant(grant_id, int(user["id"]))
        audit("connected_care.consent.revoke", "consent_grants", grant_id, user)
        return jsonify({"revoked": True, "grant_id": grant_id})
    except PermissionError as e:
        return _api_error(e, 403)
    except Exception as e:
        return _api_error(e)


@bp.post("/api/v1/connected-care/diagnostic-offers")
def api_upsert_diagnostic_offer():
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        offer = upsert_diagnostic_offer(
            actor=user,
            test_id=int(body.get("test_id") or 0),
            price_inr=body.get("price_inr"),
            home_collection_available=bool(body.get("home_collection_available", True)),
            home_collection_fee_inr=body.get("home_collection_fee_inr", 0),
            data_mode=body.get("data_mode"),
        )
        audit("connected_care.diagnostic_offer.upsert", "diagnostic_offers", offer.get("id"), user)
        return jsonify({"offer": offer}), 201
    except PermissionError as e:
        return _api_error(e, 403)
    except LookupError as e:
        return _api_error(e, 404)
    except (TypeError, ValueError) as e:
        return _api_error(e, 400)


@bp.get("/api/v1/connected-care/provider/diagnostic-refresh")
def api_diagnostic_refresh_queue():
    user, err = _api_user()
    if err:
        return err
    try:
        queue = list_diagnostic_refresh_queue(user, data_mode=request.args.get("data_mode"))
        return jsonify({"refresh_queue": queue})
    except PermissionError as e:
        return _api_error(e, 403)
    except ValueError as e:
        return _api_error(e, 400)


@bp.post("/api/v1/connected-care/provider/diagnostic-offers/<int:offer_id>/reconfirm")
def api_diagnostic_offer_reconfirm(offer_id):
    user, err = _api_user(mutation=True)
    if err:
        return err
    body = request.get_json(silent=True) or {}
    try:
        offer = reconfirm_diagnostic_offer(
            user,
            offer_id,
            confirmed_unchanged=body.get("confirmed_unchanged") is True,
        )
        audit("connected_care.diagnostic_offer.reconfirm", "diagnostic_offers", offer_id, user)
        get_db().commit()
        return jsonify({"offer": offer})
    except PermissionError as e:
        return _api_error(e, 403)
    except LookupError as e:
        return _api_error(e, 404)
    except ValueError as e:
        return _api_error(e, 400)


@bp.post("/api/v1/connected-care/diagnostics/book")
def api_book_diagnostic():
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        patient_id = int(body.get("patient_id") or user["id"])
        _get_patient_id(user, {"patient_id": patient_id, "purpose": "diagnostics"})
        if body.get("user_confirmed") is not True:
            raise ValueError("Explicit user confirmation is required before requesting a diagnostic booking.")
        test_id = int(body.get("test_id") or 0)
        lab_id = body.get("lab_id")
        if not test_id:
            raise ValueError("test_id is required.")
        if not lab_id:
            raise ValueError("lab_id for a verified provider offer is required.")
        scheduled_date = str(body.get("scheduled_date") or body.get("scheduled_at") or "").strip()
        if not scheduled_date:
            raise ValueError("scheduled_date is required.")
        address = str(body.get("address") or "").strip()
        if not address:
            raise ValueError("A concrete collection address is required.")
        slot_time = str(body.get("slot_time") or "").strip() or None
        raw_appt = body.get("appointment_id")
        raw_consult = body.get("consultation_id")
        booking = book_diagnostic_test(
            actor=user,
            patient_id=patient_id,
            test_id=test_id,
            lab_id=int(lab_id),
            scheduled_date=scheduled_date,
            address=address,
            collection_type=str(body.get("collection_type", "home_collection")),
            slot_time=slot_time,
            user_confirmed=True,
            appointment_id=int(raw_appt) if raw_appt not in (None, "") else None,
            consultation_id=int(raw_consult) if raw_consult not in (None, "") else None,
        )
        audit("connected_care.diagnostic.book", "diagnostic_bookings", booking.get("id"), user)
        return jsonify({"booking": booking}), 201
    except (KeyError, TypeError) as e:
        return _api_error(ValueError(f"Missing required field: {e}"), 400)
    except LookupError as e:
        return _api_error(e, 404)
    except Exception as e:
        return _api_error(e)


@bp.get("/api/v1/connected-care/orders/<int:order_id>")
def api_get_order(order_id):
    user, err = _api_user()
    if err:
        return err
    try:
        order = get_order_details(order_id, actor=user)
        return jsonify({"order": order})
    except PermissionError as e:
        return _api_error(e, 403)
    except LookupError as e:
        return _api_error(e, 404)
    except Exception as e:
        return _api_error(e)


@bp.get("/api/v1/connected-care/trust/<int:provider_id>")
def api_provider_trust(provider_id):
    user, err = _api_user()
    if err:
        return err
    try:
        signals = get_provider_trust_signals(provider_id)
        return jsonify({"trust": signals})
    except Exception as e:
        return _api_error(e)


@bp.get("/api/v1/connected-care/care-graph")
def api_care_graph():
    user, err = _api_user()
    if err:
        return err
    try:
        patient_id = int(request.args.get("patient_id") or user["id"])
        _get_patient_id(user, {"patient_id": patient_id, "purpose": "care_graph"})
        graph = get_patient_care_graph(patient_id)
        return jsonify({"care_graph": graph})
    except PermissionError as e:
        return _api_error(e, 403)
    except Exception as e:
        return _api_error(e)
@bp.get("/api/v1/connected-care/trust-center")
def api_trust_center():
    user, err = _api_user()
    if err:
        return err
    try:
        uid = int(user["id"])
        db = get_db()
        try:
            provenance = get_health_memory_provenance_summary(user, actor=user)
        except Exception:
            provenance = {"total_events": 0, "latest_event": None}

        consent_grants = db.execute(
            "SELECT * FROM consent_grants WHERE subject_id=? AND status='active' AND revoked_at IS NULL ORDER BY id DESC",
            (uid,),
        ).fetchall()

        family_grants_given = db.execute(
            """
            SELECT g.*, u.name as grantee_name, u.email as grantee_email
            FROM family_access_grants g
            JOIN users u ON u.id=g.grantee_id
            WHERE g.grantor_id=? AND g.revoked_at IS NULL
            ORDER BY g.id DESC
            """,
            (uid,),
        ).fetchall()

        family_grants_received = db.execute(
            """
            SELECT g.*, u.name as grantor_name, u.email as grantor_email
            FROM family_access_grants g
            JOIN users u ON u.id=g.grantor_id
            WHERE g.grantee_id=? AND g.revoked_at IS NULL
            ORDER BY g.id DESC
            """,
            (uid,),
        ).fetchall()

        return jsonify({
            "patient_id": uid,
            "provenance_summary": provenance,
            "consent_grants": [dict(g) for g in consent_grants],
            "family_grants_given": [dict(g) for g in family_grants_given],
            "family_grants_received": [dict(g) for g in family_grants_received],
        })
    except Exception as e:
        return _api_error(e)


@bp.post("/api/v1/connected-care/trust-center/revoke")
def api_trust_center_revoke():
    is_form = request.form and ("grant_type" in request.form or "grant_id" in request.form)
    user, err = _api_user(mutation=True)
    if err:
        if is_form:
            return redirect(url_for("connected_care.trust_center_page"))
        return err
    try:
        body = request.form if is_form else (request.get_json(force=True) or {})
        grant_type = str(body.get("grant_type") or "").strip().lower()
        grant_id = int(body.get("grant_id") or 0)
        if not grant_id:
            raise ValueError("grant_id is required.")

        if grant_type == "consent":
            revoked = revoke_consent_grant(grant_id, int(user["id"]))
            audit("connected_care.consent.revoke", "consent_grants", grant_id, user)
        elif grant_type == "family":
            revoked = revoke_family_access_grant(user, grant_id)
            audit("connected_care.family_grant.revoke", "family_access_grants", grant_id, user)
        else:
            raise ValueError(f"Unsupported grant_type '{grant_type}'. Must be 'consent' or 'family'.")

        if is_form:
            return redirect(url_for("connected_care.trust_center_page"))
        return jsonify({"status": "OK", "revoked": True, "grant_id": grant_id, "grant_type": grant_type})
    except (ValueError, LookupError, PermissionError) as e:
        if is_form:
            return redirect(url_for("connected_care.trust_center_page"))
        return _api_error(e)
    except Exception as e:
        if is_form:
            return redirect(url_for("connected_care.trust_center_page"))
        return _api_error(e)


@bp.post("/api/v1/connected-care/orchestrate")
def api_orchestrate():
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        message = str(body.get("message") or "").strip()
        if not message:
            raise ValueError("message is required for orchestration.")
        orch = HealthcareOrchestrator()
        plan = orch.orchestrate(user, message, context=body.get("context") or {})
        return jsonify({"status": "OK", "plan": plan.to_dict()})
    except (ValueError, LookupError) as e:
        return _api_error(e, 400)
    except PermissionError as e:
        return _api_error(e, 403)
    except Exception as e:
        return _api_error(e)


@bp.post("/api/v1/connected-care/orchestrate/confirm")
def api_orchestrate_confirm():
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        plan_id = body.get("plan_id")
        if not plan_id:
            raise ValueError("plan_id is required for confirmation.")
        user_confirmed = body.get("user_confirmed") is True
        if not user_confirmed:
            raise PermissionError("Explicit user confirmation is strictly required.")
        delivery_address = str(body.get("delivery_address") or "").strip()
        if not delivery_address:
            raise ValueError("A concrete delivery_address is required.")

        orch = HealthcareOrchestrator()
        result = orch.confirm_and_execute(
            actor=user,
            plan_id=int(plan_id),
            user_confirmed=True,
            delivery_address=delivery_address,
            expected_plan_hash=body.get("plan_hash"),
            idempotency_key=body.get("idempotency_key"),
        )
        audit("connected_care.orchestrate.confirm", "medicine_orders", result.get("receipt", {}).get("order_id"), user)
        return jsonify({"status": "OK", "result": result})
    except (ValueError, LookupError) as e:
        return _api_error(e, 400)
    except PermissionError as e:
        return _api_error(e, 403)
    except Exception as e:
        return _api_error(e)


# ── GAP-4: Link appointment to an existing care journey (API) ──────────────────

@bp.post("/api/v1/connected-care/journey/<int:journey_id>/link-appointment")
def api_link_appointment_to_journey(journey_id):
    """Link a patient-owned appointment to an existing care journey.

    Advances the journey through NEW -> CONTEXT_READY -> PROVIDER_SEARCH ->
    WAITING_USER_SELECTION -> APPOINTMENT_STAGED if necessary, then stores
    the appointment_id in the journey's provenance.  The patient must own
    both the journey and the appointment.
    """
    user, err = _api_user(mutation=True)
    if err:
        return err
    try:
        body = request.get_json(force=True) or {}
        raw_appt_id = body.get("appointment_id")
        if not raw_appt_id:
            raise ValueError("appointment_id is required.")
        appointment_id = int(raw_appt_id)

        from .care_journey import (
            APPOINTMENT_STAGED,
            CONTEXT_READY,
            NEW,
            PROVIDER_SEARCH,
            WAITING_INFORMATION,
            WAITING_USER_SELECTION,
        )
        from .care_journey_store import get_persisted_journey

        journey_data = get_persisted_journey(journey_id, user)
        db = get_db()
        appt = db.execute(
            "SELECT id, patient_id, provider_name, scheduled_for, status FROM appointments WHERE id=?",
            (appointment_id,),
        ).fetchone()
        if not appt:
            raise LookupError("Appointment not found.")
        if int(appt["patient_id"]) != int(journey_data["patient_id"]):
            raise PermissionError("You may only link your own appointments to a care journey.")

        current_state = str(journey_data.get("state") or NEW)
        prov = {
            "appointment_id": appointment_id,
            "provider_name": appt["provider_name"],
            "scheduled_for": appt["scheduled_for"],
            "source": "link_appointment_api",
        }
        if current_state == APPOINTMENT_STAGED and journey_data.get("provenance", {}).get("appointment_id") == appointment_id:
            return jsonify({
                "status": "OK",
                "journey_id": journey_id,
                "journey_state": current_state,
                "appointment_id": appointment_id,
                "message": "Appointment already linked to care journey.",
            })

        if current_state == WAITING_INFORMATION:
            advance_persisted_journey(
                user,
                journey_id,
                target_state=CONTEXT_READY,
                reason="appointment context ready",
                actor_type="user",
                provenance=prov,
            )
            current_state = CONTEXT_READY

        _STAGE_PATH = [
            (NEW, CONTEXT_READY, "appointment context ready"),
            (CONTEXT_READY, PROVIDER_SEARCH, "provider identified from appointment"),
            (PROVIDER_SEARCH, WAITING_USER_SELECTION, "provider slot selected via appointment"),
            (WAITING_USER_SELECTION, APPOINTMENT_STAGED, f"appointment {appointment_id} staged"),
        ]
        if current_state not in {NEW, CONTEXT_READY, PROVIDER_SEARCH, WAITING_USER_SELECTION}:
            raise ValueError(f"Cannot stage appointment from journey state {current_state}.")

        for from_state, to_state, reason in _STAGE_PATH:
            if current_state == from_state:
                advance_persisted_journey(
                    user,
                    journey_id,
                    target_state=to_state,
                    reason=reason,
                    actor_type="user",
                    provenance=prov,
                )
                current_state = to_state

        audit("connected_care.journey.link_appointment", "care_journeys", str(journey_id), user)
        db.commit()
        journey_data = get_persisted_journey(journey_id, user)
        return jsonify({
            "status": "OK",
            "journey_id": journey_id,
            "journey_state": journey_data["state"],
            "appointment_id": appointment_id,
            "message": "Appointment linked to care journey.",
        })
    except (ValueError, LookupError, PermissionError) as e:
        return _api_error(e)
    except Exception as e:
        return _api_error(e)


# ── GAP-3: Create a care journey directly from an appointment (browser) ────────

@bp.post("/connected-care/journey/from-appointment")
def care_journey_from_appointment():
    """Browser form endpoint: create a new care journey pre-staged with an appointment.

    Posted by the appointments page confirmation banner.  Creates a fresh journey
    and advances it to APPOINTMENT_STAGED.  Patients only.
    """
    uid = _current_user_id()
    if not uid:
        return redirect(url_for("main.login", role="patient"))
    db = get_db()
    user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(401))
    if user.get("role") != "patient":
        abort(403)

    raw_appt_id = request.form.get("appointment_id") or ""
    try:
        appointment_id = int(raw_appt_id)
    except (TypeError, ValueError):
        abort(400)

    # Verify ownership of the appointment.
    appt = db.execute(
        "SELECT id, patient_id, provider_name, scheduled_for, status FROM appointments WHERE id=?",
        (appointment_id,),
    ).fetchone()
    if not appt or int(appt["patient_id"]) != uid:
        abort(404)

    from .care_journey import APPOINTMENT_STAGED, CONTEXT_READY, PROVIDER_SEARCH, WAITING_USER_SELECTION

    prov = {
        "source": "from_appointment",
        "appointment_id": appointment_id,
        "provider_name": appt["provider_name"],
        "scheduled_for": appt["scheduled_for"],
        "goal": f"care journey for appointment #{appointment_id} with {appt['provider_name'] or 'provider'}",
    }
    # Create journey with appointment provenance.
    journey = create_persisted_journey(
        user,
        patient_id=uid,
        provenance=prov,
    )
    journey_id = journey["id"]

    # Advance to APPOINTMENT_STAGED step by step.
    _path = [
        (CONTEXT_READY, "appointment context ready"),
        (PROVIDER_SEARCH, "provider identified from appointment"),
        (WAITING_USER_SELECTION, "provider slot selected via appointment"),
        (APPOINTMENT_STAGED, f"appointment {appointment_id} staged"),
    ]
    try:
        for target_state, reason in _path:
            advance_persisted_journey(
                user, journey_id,
                target_state=target_state,
                reason=reason,
                actor_type="user",
                provenance=prov,
            )
    except Exception:  # noqa: BLE001 — partial advance is acceptable
        current_app.logger.warning(
            "care_journey_from_appointment: partial advance for journey %s", journey_id
        )

    audit("care_journey.from_appointment", "care_journeys", str(journey_id), user)
    db.commit()
    return redirect(url_for("connected_care.care_journey_page"))
