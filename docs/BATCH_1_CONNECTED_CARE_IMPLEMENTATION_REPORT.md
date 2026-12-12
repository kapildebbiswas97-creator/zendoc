# ZENDOC ∞ — Batch 1: Connected Care Implementation Report

**Date:** 2026-11-25  
**Repository:** `work/zendoc-source`  
**Branch:** `codex/vercel-native-flask`  
**Base Commit:** `a6ffb1c` (`Fail closed on missing production database`)  
**Status:** Batch 1 Implementation Complete • Focused Suites Verified • Full Regression Suite Running

---

## 1. Baseline Preserved

All pre-existing uncommitted OpenCode migration and security changes (16 modified tracked files and 10 untracked items, including the Vercel Blob atomic one-use signer lock and direct-upload cleanup lease hardening) were preserved untouched in scope and behavior. No deployments, production configuration changes, credential changes, or destructive database migrations were performed.

---

## 2. Phase 1 Reconnaissance Findings (Verified Code Inspection)

Inspecting the actual codebase revealed important details beyond initial assumptions:

1. **Appointment Lifecycle (`zendoc/routes.py`, `zendoc/appointment_continuity.py`, `zendoc/specialist_agent_routes.py`):**
   - `specialist_agent_routes.reconcile_provider_appointment_outcome` (`after_app_request`) already invokes `sync_provider_appointment_status()`, which writes `appointment_confirmed` / `appointment_cancelled` / `appointment_completed` into `health_timeline_events` with canonical `source` (`PROVIDER_RECORDED` / `OWNER_RECORDED`) and `source_ref` (`appointment:<id>:<status>`).
   - `health_timeline.EVENTS_SQL` already unions `appointments` directly for `'appointment'` entries.
   - **Real Gap Found:** If `main.appointment_status()` ran in a context without `specialist_agents` reconciliation (or if reconciliation failed), `appointment_status()` itself did not write the timeline event. Adding it directly *without* matching the canonical `(source, source_ref)` deduplication key would duplicate timeline entries.

2. **Diagnostic Orders & Report Links (`zendoc/diagnostic_service.py`, `zendoc/operational_fulfilment_release.py`, `zendoc/care_graph.py`):**
   - `book_diagnostic_test()` and `link_diagnostic_report()` already emit `DIAGNOSTIC_REQUESTED` and `DIAGNOSTIC_REPORT_LINKED` timeline events via `record_care_continuity_event()`.
   - **Real Gap Found:** `diagnostic_bookings` had no relational link (`appointment_id` or `consultation_id`) back to the appointment or consultation that initiated the diagnostic request, and `care_graph.get_patient_care_graph()` had no edges connecting appointments/consultations to diagnostic bookings.

3. **Appointment → Care Journey Continuity (`zendoc/connected_care_routes.py`, `templates/appointments.html`):**
   - `care_journey.py` requires sequential transitions: `NEW -> CONTEXT_READY -> PROVIDER_SEARCH -> WAITING_USER_SELECTION -> APPOINTMENT_STAGED`.
   - **Real Gap Found:** Booking an appointment offered no API endpoint to stage an existing care journey with an appointment, and `appointments.html` offered no post-booking UI trigger to start a Care Journey from the booked appointment.

4. **Pharmacy Order Safety (`zendoc/connected_care_routes.py`, `zendoc/prescription_intelligence.py`):**
   - `prescription_intelligence.check_medication_safety()` and `patient_health_profiles.allergies` existed, but `POST /api/v1/connected-care/orders/confirm` did not cross-reference the patient's declared allergies before calling `submit_order_from_plan()`.

5. **Appointment → Consultation Continuity (`zendoc/telehealth.py`):**
   - `consultation_requests.appointment_id` existed, but `request_consultation()` neither validated patient/provider ownership of a supplied `appointment_id` nor auto-linked an active staged Care Journey appointment or confirmed appointment when `appointment_id` was omitted.

---

## 3. Changes Implemented

### GAP-1: Deduplicated Appointment Status Timeline Recording
- **File:** `zendoc/routes.py` (`appointment_status`)
- Added idempotent timeline event creation for `confirmed`, `cancelled`, and `completed` transitions using the canonical `(source, source_ref)` convention (`PROVIDER_RECORDED` / `OWNER_RECORDED`, `appointment:<id>:<status>`) shared with `appointment_continuity._timeline_event()` so timeline entries are guaranteed present without creating duplicates.

### GAP-2: Diagnostic → Appointment / Consultation Relational Linking & Care Graph Edges
- **Files:** `zendoc/db.py`, `zendoc/diagnostic_service.py`, `zendoc/connected_care_routes.py`, `zendoc/care_graph.py`
- Added additive, idempotent schema migration `connected_care_diagnostic_links_v1` adding nullable `appointment_id` and `consultation_id` columns and indexes on `diagnostic_bookings`.
- Updated `book_diagnostic_test()` and `POST /api/v1/connected-care/diagnostics/book` to accept optional `appointment_id` and `consultation_id`, enforce patient ownership (`PermissionError` / `LookupError` on cross-patient or missing references), inherit `appointment_id` from a linked consultation if omitted, persist links, and attach metadata to `DIAGNOSTIC_REQUESTED` continuity events.
- Updated `get_patient_care_graph()` to emit `LINKED_DIAGNOSTIC` (`appointment:<id> -> diagnostic_booking:<id>`) and `ORDERED_IN_CONSULTATION` (`consultation:<id> -> diagnostic_booking:<id>`) edges.

### GAP-3 & GAP-4: Care Journey Appointment Staging Bridge (API & Browser UI)
- **Files:** `zendoc/connected_care_routes.py`, `templates/appointments.html`
- Added `POST /api/v1/connected-care/journey/<int:journey_id>/link-appointment` (`api_link_appointment_to_journey`): validates actor authorization on both the journey and the appointment, walks `NEW` / `WAITING_INFORMATION` -> `CONTEXT_READY` -> `PROVIDER_SEARCH` -> `WAITING_USER_SELECTION` -> `APPOINTMENT_STAGED` according to `care_journey.py` transition rules, supports idempotent replay, and records audit entries.
- Added `POST /connected-care/journey/from-appointment` (`care_journey_from_appointment`): CSRF-protected, patient-only form endpoint that creates a journey from an owned appointment and advances it to `APPOINTMENT_STAGED`.
- Updated `templates/appointments.html` confirmation banner and patient appointment cards with a **Start Care Journey** action (CSRF-protected).

### GAP-5: Allergy Cross-Reference Guard Before Medicine Order Confirmation
- **File:** `zendoc/connected_care_routes.py` (`_check_plan_allergy_conflicts`, `api_confirm_order`)
- Authorizes the actor via `verify_context_authorization()` *before* inspecting `patient_health_profiles.allergies` (failing closed with `403` on cross-user access without leaking allergy data).
- Checks staged `fulfilment_plan_items` (SKU `name`, `generic_name`, `search_keywords`) against both `prescription_intelligence.check_medication_safety()` allergy families (e.g., penicillin, sulfa, NSAID) and direct ingredient/salt matches (e.g., cetirizine).
- Returns `409 Conflict` with `{"warning": ..., "allergy_conflict": true, "requires_override": true, "conflicts": [...]}` unless `override_allergy_warning: true` is explicitly passed; audits any confirmed allergy override (`connected_care.order.allergy_override`).

### GAP-6: Consultation Auto-Linking & Ownership Validation
- **File:** `zendoc/telehealth.py` (`_resolve_consultation_appointment_id`, `request_consultation`)
- Validates any explicitly supplied `appointment_id` (requires existence, patient ownership, and matching `doctor_id`).
- When `appointment_id` is omitted, checks active patient Care Journeys (`APPOINTMENT_STAGED`, `WAITING_PROVIDER`, `WAITING_VISIT`) and then confirmed appointments for `(patient_id, doctor_id)` to auto-link an eligible appointment into `consultation_requests.appointment_id` and its deduplication fingerprint.

---

## 4. Tests Added & Verification Status

### New Test Suite (`tests/test_batch1_connected_care_v1.py`) — **8/8 Passed**
1. `test_appointment_status_transitions_write_deduplicated_timeline_events`
2. `test_appointment_status_invalid_transition_and_csrf_rejected`
3. `test_diagnostic_booking_links_appointment_and_consultation_truthfully`
4. `test_link_appointment_to_journey_and_browser_from_appointment`
5. `test_allergy_check_blocks_medicine_order_and_allows_explicit_override`
6. `test_request_consultation_validates_explicit_and_rejects_wrong_provider_appointment`
7. `test_request_consultation_auto_links_staged_care_journey_appointment`
8. `test_allergy_check_direct_ingredient_match`

### Verification Runs Observed After Final Edit
- `python -m pytest tests/test_batch1_connected_care_v1.py -v` → **8 passed**
- Focused Connected Care & Workflow Suite (`test_batch1_connected_care_v1.py`, `test_milestone10_connected_care.py`, `test_milestone11_orchestration.py`, `test_workflow_state_integrity_v1.py`, `test_agent_os_provider_outcome_continuity_v1.py`, `test_care_chain_v1.py`, `test_telehealth_truth_v1.py`, `test_provider_resource_tenancy_v1.py`) → **80 passed in 125.20s**
- `node --check api/blob-upload.js static/direct_uploads.js` → **clean**
- `node --test tests/node/blob-upload.test.cjs` → **8 passed**
- `python -m compileall -q zendoc tests` → **clean**
- `git diff --check` → **clean** (existing LF/CRLF warning on `vercel.json` only)
- Full Python regression suite (`python -m pytest -q`) → **Running in background (`task-702`)**

---

## 5. Safety Boundaries & Remaining Work

- **No autonomous clinical actions:** Allergy warnings block submission and require explicit user override (`override_allergy_warning=true`); AI still cannot prescribe or diagnose.
- **No fake availability or external LIS/pharmacy claims:** All diagnostic and pharmacy bookings retain truthful `requested` / pending-acknowledgement semantics.
- **Next Batch Candidates (P2):**
  - ABDM M1/M2/M3 sandbox consent-artifact connector harness (`P2-1`)
  - Jan Aushadhi & PMJAY in-line eligibility/generic prompts (`P2-2`)
  - Low-bandwidth / offline-ready PWA resilience (`P2-3`)
