from __future__ import annotations

import json
import pytest

from zendoc.care_graph import get_patient_care_graph
from zendoc.care_journey_store import create_persisted_journey, get_persisted_journey
from zendoc.db import get_db, now_iso
from zendoc.diagnostic_service import book_diagnostic_test
from zendoc.fulfilment_optimizer import optimize_prescription_fulfilment
from zendoc.inventory_service import update_inventory_observation
from zendoc.operational_fulfilment import update_diagnostic_booking_status
from zendoc.operational_fulfilment_release import link_diagnostic_report
from zendoc.prescription_service import create_prescription
from zendoc.telehealth import request_consultation
from tests.test_milestone1 import csrf, login_web, make_app, register_web
from tests.test_milestone7 import api_token


def _user(app, email: str) -> dict:
    with app.app_context():
        row = get_db().execute(
            "SELECT * FROM users WHERE email_normalized=?",
            (email.lower(),),
        ).fetchone()
        assert row is not None
        return dict(row)


def _verify_provider(app, user_id: int, provider_type: str = "doctor", org: str = "Verified Clinic"):
    with app.app_context():
        db = get_db()
        now = now_iso()
        existing = db.execute(
            "SELECT id FROM provider_profiles WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if existing:
            db.execute(
                "UPDATE provider_profiles SET provider_type=?, verification_status='verified', updated_at=? WHERE user_id=?",
                (provider_type, now, user_id),
            )
            profile_id = existing["id"]
        else:
            profile_id = db.execute(
                """
                INSERT INTO provider_profiles
                (user_id, provider_type, specialty, organization, city, verification_status, created_at, updated_at)
                VALUES (?, ?, 'General', ?, 'Delhi', 'verified', ?, ?)
                """,
                (user_id, provider_type, org, now, now),
            ).lastrowid
        db.commit()
        return int(profile_id)


def test_appointment_status_transitions_write_deduplicated_timeline_events(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    register_web(client, "patient", "b1-appt-patient@example.com", "B1 Patient")
    register_web(client, "doctor", "b1-appt-doctor@example.com", "B1 Doctor")
    patient = _user(app, "b1-appt-patient@example.com")
    doctor = _user(app, "b1-appt-doctor@example.com")
    _verify_provider(app, doctor["id"], "doctor", "B1 Clinic")

    with app.app_context():
        db = get_db()
        appt_id = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'B1 Doctor', '2026-12-28T10:00', 'Checkup', 'requested', ?, ?)
            """,
            (patient["id"], doctor["id"], now_iso(), now_iso()),
        ).lastrowid
        appt_cancel_id = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'B1 Doctor', '2026-12-29T10:00', 'Cancel test', 'requested', ?, ?)
            """,
            (patient["id"], doctor["id"], now_iso(), now_iso()),
        ).lastrowid
        db.commit()

    login_web(client, "doctor", "b1-appt-doctor@example.com")
    token = csrf(client.get("/appointments").data.decode())

    res_conf = client.post(
        f"/appointments/{appt_id}/status",
        data={"csrf_token": token, "status": "confirmed"},
        follow_redirects=False,
    )
    assert res_conf.status_code in {302, 303}

    res_comp = client.post(
        f"/appointments/{appt_id}/status",
        data={"csrf_token": token, "status": "completed"},
        follow_redirects=False,
    )
    assert res_comp.status_code in {302, 303}

    res_canc = client.post(
        f"/appointments/{appt_cancel_id}/status",
        data={"csrf_token": token, "status": "cancelled"},
        follow_redirects=False,
    )
    assert res_canc.status_code in {302, 303}

    with app.app_context():
        db = get_db()
        for expected_type, aid in [
            ("appointment_confirmed", appt_id),
            ("appointment_completed", appt_id),
            ("appointment_cancelled", appt_cancel_id),
        ]:
            rows = db.execute(
                """
                SELECT * FROM health_timeline_events
                WHERE patient_id=? AND event_type=? AND source_ref=?
                """,
                (patient["id"], expected_type, f"appointment:{aid}:{expected_type.split('_', 1)[1]}"),
            ).fetchall()
            assert len(rows) == 1, f"Expected single deduplicated event for {expected_type}, got {len(rows)}"


def test_appointment_status_invalid_transition_and_csrf_rejected(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    register_web(client, "patient", "b1-csrf-p@example.com", "Patient")
    register_web(client, "doctor", "b1-csrf-d@example.com", "Doctor")
    patient = _user(app, "b1-csrf-p@example.com")
    doctor = _user(app, "b1-csrf-d@example.com")
    _verify_provider(app, doctor["id"], "doctor")

    with app.app_context():
        db = get_db()
        appt_id = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'Doctor', '2026-12-28T11:00', 'Check', 'completed', ?, ?)
            """,
            (patient["id"], doctor["id"], now_iso(), now_iso()),
        ).lastrowid
        db.commit()

    login_web(client, "doctor", "b1-csrf-d@example.com")
    # Missing CSRF token -> rejected (400/403)
    res_no_csrf = client.post(f"/appointments/{appt_id}/status", data={"status": "cancelled"})
    assert res_no_csrf.status_code in {400, 403}

    token = csrf(client.get("/appointments").data.decode())
    # Invalid completed -> confirmed -> 409
    res_invalid = client.post(
        f"/appointments/{appt_id}/status",
        data={"csrf_token": token, "status": "confirmed"},
    )
    assert res_invalid.status_code == 409


def test_diagnostic_booking_links_appointment_and_consultation_truthfully(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    api_token(client, "b1-diag-p@example.com")
    register_web(client, "patient", "b1-diag-other@example.com", "Other Patient")
    register_web(client, "doctor", "b1-diag-doc@example.com", "Diag Doc")
    register_web(client, "hospital", "b1-diag-lab@example.com", "Diag Lab")

    patient = _user(app, "b1-diag-p@example.com")
    other = _user(app, "b1-diag-other@example.com")
    doc = _user(app, "b1-diag-doc@example.com")
    lab = _user(app, "b1-diag-lab@example.com")
    _verify_provider(app, doc["id"], "doctor", "Doc Clinic")
    _verify_provider(app, lab["id"], "diagnostic_centre", "Diag Lab")

    with app.app_context():
        db = get_db()
        now = now_iso()
        appt_id = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'Diag Doc', '2026-12-28T09:00', 'Lab order', 'confirmed', ?, ?)
            """,
            (patient["id"], doc["id"], now, now),
        ).lastrowid
        other_appt_id = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'Diag Doc', '2026-12-28T09:30', 'Other', 'confirmed', ?, ?)
            """,
            (other["id"], doc["id"], now, now),
        ).lastrowid
        test_id = db.execute(
            """
            INSERT INTO diagnostic_catalog
            (code, name, category, fasting_required, sample_type, tat_hours, standard_price_inr, created_at)
            VALUES ('B1-CBC', 'Complete Blood Count', 'hematology', 0, 'blood', 12, 350, ?)
            """,
            (now,),
        ).lastrowid
        db.execute(
            """
            INSERT INTO diagnostic_offers
            (lab_id, test_id, price_inr, home_collection_available, home_collection_fee_inr, verified, data_mode, observed_at, created_at)
            VALUES (?, ?, 350, 1, 50, 1, 'LIVE', ?, ?)
            """,
            (lab["id"], test_id, now, now),
        )
        db.commit()

        consult = request_consultation(
            patient,
            {"doctor_id": doc["id"], "consultation_type": "chat", "reason": "Follow up labs"},
        )
        assert consult["appointment_id"] == appt_id

        # Cross-patient appointment linking must be blocked
        with pytest.raises(PermissionError):
            book_diagnostic_test(
                actor=patient,
                patient_id=patient["id"],
                test_id=test_id,
                lab_id=lab["id"],
                scheduled_date="2026-12-29",
                address="12 MG Road, Delhi",
                user_confirmed=True,
                appointment_id=other_appt_id,
            )

        booking = book_diagnostic_test(
            actor=patient,
            patient_id=patient["id"],
            test_id=test_id,
            lab_id=lab["id"],
            scheduled_date="2026-12-29",
            address="12 MG Road, Delhi",
            user_confirmed=True,
            consultation_id=consult["id"],
        )
        assert booking["status"] == "requested"
        assert booking["consultation_id"] == consult["id"]
        assert booking["appointment_id"] == appt_id

        row = db.execute("SELECT * FROM diagnostic_bookings WHERE id=?", (booking["id"],)).fetchone()
        assert row["appointment_id"] == appt_id
        assert row["consultation_id"] == consult["id"]

        # Only one DIAGNOSTIC_REQUESTED timeline event (no duplicate diagnostic_accepted)
        ev_rows = db.execute(
            "SELECT event_type FROM health_timeline_events WHERE patient_id=? AND source_ref=?",
            (patient["id"], f"diagnostic:{booking['id']}"),
        ).fetchall()
        assert [r["event_type"] for r in ev_rows] == ["DIAGNOSTIC_REQUESTED"]

        # Care Graph shows edges from appointment and consultation to diagnostic booking
        graph = get_patient_care_graph(patient["id"], actor=patient)
        relations = {(e["from"], e["to"], e["relation"]) for e in graph["edges"]}
        assert (f"appointment:{appt_id}", f"diagnostic_booking:{booking['id']}", "LINKED_DIAGNOSTIC") in relations
        assert (f"consultation:{consult['id']}", f"diagnostic_booking:{booking['id']}", "ORDERED_IN_CONSULTATION") in relations

        # Complete booking and link report -> single DIAGNOSTIC_REPORT_LINKED event
        update_diagnostic_booking_status(lab, booking["id"], "accepted")
        update_diagnostic_booking_status(lab, booking["id"], "completed")
        rec_id = db.execute(
            """
            INSERT INTO medical_records
            (owner_id, uploaded_by, title, category, original_filename, stored_filename, mime_type, file_size, created_at)
            VALUES (?, ?, 'CBC Report', 'lab_report', 'cbc.pdf', 'b1-cbc-stored.pdf', 'application/pdf', 1024, ?)
            """,
            (patient["id"], lab["id"], now_iso()),
        ).lastrowid
        db.commit()
        link_diagnostic_report(lab, booking["id"], rec_id)
        linked_evs = db.execute(
            "SELECT * FROM health_timeline_events WHERE patient_id=? AND event_type='DIAGNOSTIC_REPORT_LINKED'",
            (patient["id"],),
        ).fetchall()
        assert len(linked_evs) == 1


def test_link_appointment_to_journey_and_browser_from_appointment(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    token_p = api_token(client, "b1-jrn-p@example.com")
    register_web(client, "patient", "b1-jrn-other@example.com", "Other")
    token_other = api_token(client, "b1-jrn-other@example.com")
    register_web(client, "doctor", "b1-jrn-doc@example.com", "Journey Doc")

    patient = _user(app, "b1-jrn-p@example.com")
    other = _user(app, "b1-jrn-other@example.com")
    doc = _user(app, "b1-jrn-doc@example.com")
    _verify_provider(app, doc["id"], "doctor")

    with app.app_context():
        db = get_db()
        appt_id = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'Journey Doc', '2026-12-30T14:00', 'Consult', 'requested', ?, ?)
            """,
            (patient["id"], doc["id"], now_iso(), now_iso()),
        ).lastrowid
        other_appt_id = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'Journey Doc', '2026-12-30T15:00', 'Other', 'requested', ?, ?)
            """,
            (other["id"], doc["id"], now_iso(), now_iso()),
        ).lastrowid
        db.commit()
        journey = create_persisted_journey(patient, patient_id=patient["id"], provenance={"goal": "checkup"})

    headers_p = {"Authorization": f"Bearer {token_p}"}
    headers_other = {"Authorization": f"Bearer {token_other}"}

    # Cross-user cannot link someone else's journey
    res_cross_j = client.post(
        f"/api/v1/connected-care/journey/{journey['id']}/link-appointment",
        json={"appointment_id": appt_id},
        headers=headers_other,
    )
    assert res_cross_j.status_code == 403

    # Patient cannot link someone else's appointment to their own journey
    res_cross_a = client.post(
        f"/api/v1/connected-care/journey/{journey['id']}/link-appointment",
        json={"appointment_id": other_appt_id},
        headers=headers_p,
    )
    assert res_cross_a.status_code == 403

    # Valid link advances NEW -> APPOINTMENT_STAGED
    res_ok = client.post(
        f"/api/v1/connected-care/journey/{journey['id']}/link-appointment",
        json={"appointment_id": appt_id},
        headers=headers_p,
    )
    assert res_ok.status_code == 200
    data = res_ok.get_json()
    assert data["journey_state"] == "APPOINTMENT_STAGED"
    assert data["appointment_id"] == appt_id

    # Idempotent replay
    res_replay = client.post(
        f"/api/v1/connected-care/journey/{journey['id']}/link-appointment",
        json={"appointment_id": appt_id},
        headers=headers_p,
    )
    assert res_replay.status_code == 200
    assert res_replay.get_json()["journey_state"] == "APPOINTMENT_STAGED"

    # Browser flow: confirmation banner includes Start Care Journey button and creates journey
    login_web(client, "patient", "b1-jrn-p@example.com")
    appt_page = client.get("/appointments?requested=1")
    html = appt_page.data.decode()
    assert "Start Care Journey" in html
    form_csrf = csrf(html)
    res_browser = client.post(
        "/connected-care/journey/from-appointment",
        data={"csrf_token": form_csrf, "appointment_id": str(appt_id)},
        follow_redirects=False,
    )
    assert res_browser.status_code in {302, 303}
    with app.app_context():
        rows = get_db().execute(
            "SELECT * FROM care_journeys WHERE patient_id=? ORDER BY id DESC",
            (patient["id"],),
        ).fetchall()
        assert len(rows) >= 2
        latest = get_persisted_journey(rows[0]["id"], patient)
        assert latest["state"] == "APPOINTMENT_STAGED"
        assert latest["provenance"]["appointment_id"] == appt_id


def test_allergy_check_blocks_medicine_order_and_allows_explicit_override(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    token_p = api_token(client, "b1-allergy-p@example.com")
    register_web(client, "patient", "b1-allergy-other@example.com", "Other Patient")
    token_other = api_token(client, "b1-allergy-other@example.com")
    register_web(client, "pharmacy", "b1-allergy-pharm@example.com", "Allergy Pharm")

    patient = _user(app, "b1-allergy-p@example.com")
    pharm = _user(app, "b1-allergy-pharm@example.com")
    _verify_provider(app, pharm["id"], "pharmacy", "Allergy Pharm")

    with app.app_context():
        db = get_db()
        now = now_iso()
        db.execute(
            "UPDATE provider_profiles SET city='Delhi', latitude=28.63, longitude=77.21, delivery_available=1, delivery_radius_km=10.0, delivery_fee_base_inr=30.0 WHERE user_id=?",
            (pharm["id"],),
        )
        # Seed Amoxicillin SKU (matches penicillin allergy family)
        sku_id = db.execute(
            """
            INSERT INTO medication_skus
            (sku_code, name, generic_name, form, strength, pack_size, pack_unit, mrp_inr, rx_required, category, created_at)
            VALUES ('AMOX500', 'Amoxicillin 500 mg', 'Amoxicillin', 'capsule', '500 mg', 10, 'capsules', 90.0, 1, 'Antibiotic', ?)
            """,
            (now,),
        ).lastrowid
        # Record penicillin allergy in patient health profile
        db.execute(
            """
            INSERT INTO patient_health_profiles (patient_id, allergies, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (patient["id"], json.dumps(["Penicillin"]), now, now),
        )
        db.commit()

        update_inventory_observation(pharm["id"], sku_id, 20, 85.0, stock_status="CONFIRMED")
        rx = create_prescription(patient["id"], "Dr. Allergy Test", [{"medicine_name": "Amoxicillin 500 mg", "sku_id": sku_id}])
        plan = optimize_prescription_fulfilment(rx["id"])
        plan_id = plan["plan_id"]
        assert plan_id is not None

    headers_p = {"Authorization": f"Bearer {token_p}"}
    headers_other = {"Authorization": f"Bearer {token_other}"}

    # Cross-user must get 403 without disclosing allergy status
    res_cross = client.post(
        "/api/v1/connected-care/orders/confirm",
        json={"plan_id": plan_id, "user_confirmed": True, "delivery_address": "10 Main St"},
        headers=headers_other,
    )
    assert res_cross.status_code == 403

    # Patient without override gets 409 allergy conflict warning
    res_blocked = client.post(
        "/api/v1/connected-care/orders/confirm",
        json={"plan_id": plan_id, "user_confirmed": True, "delivery_address": "10 Main St"},
        headers=headers_p,
    )
    assert res_blocked.status_code == 409
    blocked_json = res_blocked.get_json()
    assert blocked_json["allergy_conflict"] is True
    assert blocked_json["requires_override"] is True
    assert "penicillin" in blocked_json["warning"].lower()

    # Patient WITH explicit override_allergy_warning=True succeeds
    res_override = client.post(
        "/api/v1/connected-care/orders/confirm",
        json={
            "plan_id": plan_id,
            "user_confirmed": True,
            "delivery_address": "10 Main St",
            "override_allergy_warning": True,
        },
        headers=headers_p,
    )
    assert res_override.status_code == 200
    assert res_override.get_json()["order"]["status"].lower() in {"submitted", "confirmed"}


def test_request_consultation_validates_explicit_and_rejects_wrong_provider_appointment(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    register_web(client, "patient", "b1-con-p@example.com", "Con Patient")
    register_web(client, "doctor", "b1-con-d1@example.com", "Con Doc 1")
    register_web(client, "doctor", "b1-con-d2@example.com", "Con Doc 2")

    patient = _user(app, "b1-con-p@example.com")
    d1 = _user(app, "b1-con-d1@example.com")
    d2 = _user(app, "b1-con-d2@example.com")
    _verify_provider(app, d1["id"], "doctor")
    _verify_provider(app, d2["id"], "doctor")

    with app.app_context():
        db = get_db()
        appt_d1 = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'Con Doc 1', '2026-12-30T11:00', 'D1 visit', 'requested', ?, ?)
            """,
            (patient["id"], d1["id"], now_iso(), now_iso()),
        ).lastrowid
        db.commit()

        with pytest.raises(ValueError, match="different provider"):
            request_consultation(
                patient,
                {
                    "doctor_id": d2["id"],
                    "consultation_type": "chat",
                    "reason": "Cross provider",
                    "appointment_id": appt_d1,
                },
            )


def test_request_consultation_auto_links_staged_care_journey_appointment(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    token_p = api_token(client, "b1-autojrn-p@example.com")
    register_web(client, "doctor", "b1-autojrn-d@example.com", "AutoJrn Doc")

    patient = _user(app, "b1-autojrn-p@example.com")
    doc = _user(app, "b1-autojrn-d@example.com")
    _verify_provider(app, doc["id"], "doctor")

    with app.app_context():
        db = get_db()
        # Requested (not yet confirmed) appointment linked to an active staged Care Journey
        appt_id = db.execute(
            """
            INSERT INTO appointments
            (patient_id, provider_id, provider_name, scheduled_for, reason, status, created_at, updated_at)
            VALUES (?, ?, 'AutoJrn Doc', '2026-12-31T10:00', 'Initial', 'requested', ?, ?)
            """,
            (patient["id"], doc["id"], now_iso(), now_iso()),
        ).lastrowid
        db.commit()
        journey = create_persisted_journey(patient, patient_id=patient["id"], provenance={"goal": "visit"})

    res = client.post(
        f"/api/v1/connected-care/journey/{journey['id']}/link-appointment",
        json={"appointment_id": appt_id},
        headers={"Authorization": f"Bearer {token_p}"},
    )
    assert res.status_code == 200
    assert res.get_json()["journey_state"] == "APPOINTMENT_STAGED"

    with app.app_context():
        consult = request_consultation(
            patient,
            {
                "doctor_id": doc["id"],
                "consultation_type": "chat",
                "reason": "Pre-visit clarification",
            },
        )
        assert consult["appointment_id"] == appt_id


def test_allergy_check_direct_ingredient_match(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    token_p = api_token(client, "b1-salt-p@example.com")
    register_web(client, "pharmacy", "b1-salt-pharm@example.com", "Salt Pharm")

    patient = _user(app, "b1-salt-p@example.com")
    pharm = _user(app, "b1-salt-pharm@example.com")
    _verify_provider(app, pharm["id"], "pharmacy", "Salt Pharm")

    with app.app_context():
        db = get_db()
        now = now_iso()
        db.execute(
            "UPDATE provider_profiles SET city='Delhi', latitude=28.63, longitude=77.21, delivery_available=1, delivery_radius_km=10.0, delivery_fee_base_inr=30.0 WHERE user_id=?",
            (pharm["id"],),
        )
        sku_id = db.execute(
            """
            INSERT INTO medication_skus
            (sku_code, name, generic_name, form, strength, pack_size, pack_unit, mrp_inr, rx_required, category, created_at)
            VALUES ('CET10-TEST', 'Zyrtec Test 10 mg', 'Cetirizine Dihydrochloride', 'tablet', '10 mg', 10, 'tablets', 45.0, 0, 'Antihistamine', ?)
            """,
            (now,),
        ).lastrowid
        db.execute(
            """
            INSERT INTO patient_health_profiles (patient_id, allergies, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (patient["id"], json.dumps(["Cetirizine"]), now, now),
        )
        db.commit()

        update_inventory_observation(pharm["id"], sku_id, 15, 42.0, stock_status="CONFIRMED")
        rx = create_prescription(patient["id"], "Dr. Salt", [{"medicine_name": "Zyrtec Test 10 mg", "sku_id": sku_id}])
        plan = optimize_prescription_fulfilment(rx["id"])
        plan_id = plan["plan_id"]
        assert plan_id is not None

    res = client.post(
        "/api/v1/connected-care/orders/confirm",
        json={"plan_id": plan_id, "user_confirmed": True, "delivery_address": "5 Residency Rd"},
        headers={"Authorization": f"Bearer {token_p}"},
    )
    assert res.status_code == 409
    body = res.get_json()
    assert body["allergy_conflict"] is True
    assert body["requires_override"] is True
    assert "cetirizine" in body["warning"].lower()
