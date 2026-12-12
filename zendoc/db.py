import json
import sqlite3
import unicodedata
from datetime import datetime, timezone

from flask import current_app, g
from werkzeug.security import generate_password_hash


ROLES = ("patient", "doctor", "hospital", "pharmacy", "government", "admin")
LEGACY_ADMIN_FALLBACK_ROLE = "patient"
LEGACY_ADMIN_RECONCILIATION_VERSION = "m8_legacy_admin_reconciliation_v1"
MILESTONE83_MIGRATION_VERSION = "m8_3_auth_persistence_v1"
MILESTONE_CONNECTED_CARE_VERSION = "m10_connected_care_v1"


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db():
    if "db" not in g:
        try:
            if current_app.config.get("DATABASE_ENGINE") == "postgresql":
                from .postgres_backend import connect_postgresql, create_postgresql_pool

                pool = current_app.extensions.get("zendoc_postgres_pool")
                if pool is None:
                    pool = create_postgresql_pool(
                        current_app.config["DATABASE_URL"],
                        max_size=current_app.config.get("DATABASE_POOL_MAX_SIZE", 1),
                        timeout=current_app.config.get("DATABASE_POOL_TIMEOUT", 3),
                        connect_timeout=current_app.config.get("DATABASE_CONNECT_TIMEOUT", 10),
                        statement_timeout_ms=current_app.config.get("DATABASE_STATEMENT_TIMEOUT_MS", 15000),
                        lock_timeout_ms=current_app.config.get("DATABASE_LOCK_TIMEOUT_MS", 5000),
                        idle_transaction_timeout_ms=current_app.config.get("DATABASE_IDLE_TRANSACTION_TIMEOUT_MS", 10000),
                        require_ssl=current_app.config.get("DATABASE_REQUIRE_SSL", current_app.config.get("ZENDOC_ENV") == "production"),
                    )
                    current_app.extensions["zendoc_postgres_pool"] = pool
                g.db = connect_postgresql(
                    current_app.config["DATABASE_URL"],
                    pool=pool,
                    statement_timeout_ms=current_app.config.get("DATABASE_STATEMENT_TIMEOUT_MS", 15000),
                    lock_timeout_ms=current_app.config.get("DATABASE_LOCK_TIMEOUT_MS", 5000),
                    idle_transaction_timeout_ms=current_app.config.get("DATABASE_IDLE_TRANSACTION_TIMEOUT_MS", 10000),
                    pool_timeout=current_app.config.get("DATABASE_POOL_TIMEOUT", 3),
                    actor_context_enabled=(
                        True if current_app.config.get("POSTGRES_RLS_ENFORCED") else None
                    ),
                )
            else:
                g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=15)
                g.db.row_factory = sqlite3.Row
                g.db.execute("PRAGMA foreign_keys = ON")
                g.db.execute("PRAGMA busy_timeout = 5000")
                if current_app.config.get("ZENDOC_ENV") != "testing":
                    g.db.execute("PRAGMA journal_mode = WAL")
                    g.db.execute("PRAGMA synchronous = NORMAL")
        except Exception:
            current_app.logger.exception(
                "Database connection failed (engine=%s).",
                current_app.config.get("DATABASE_ENGINE", "sqlite"),
            )
            raise
    return g.db


def is_integrity_error(error):
    if isinstance(error, sqlite3.IntegrityError):
        return True
    from .postgres_backend import is_postgresql_integrity_error

    return is_postgresql_integrity_error(error)


def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def close_database_pool(app):
    """Close the process-local PostgreSQL pool when an app worker shuts down."""
    pool = app.extensions.pop("zendoc_postgres_pool", None)
    if pool is not None:
        pool.close()


def init_db():
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            email_normalized TEXT UNIQUE,
            duplicate_of_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            duplicate_detected_at TEXT,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('patient','doctor','hospital','pharmacy','government','admin')),
            phone TEXT,
            age INTEGER,
            gender TEXT,
            city TEXT,
            emergency_contact TEXT,
            verified INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            session_version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
        CREATE INDEX IF NOT EXISTS idx_users_active ON users(active);

        CREATE TABLE IF NOT EXISTS duplicate_account_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email_normalized TEXT NOT NULL,
            primary_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            duplicate_user_ids TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'needs_review',
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_duplicate_account_groups_email ON duplicate_account_groups(email_normalized);

        CREATE TABLE IF NOT EXISTS appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            provider_profile_id INTEGER,
            provider_name TEXT NOT NULL,
            specialty TEXT,
            scheduled_for TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'requested',
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments(patient_id);
        CREATE INDEX IF NOT EXISTS idx_appointments_provider ON appointments(provider_id);
        CREATE INDEX IF NOT EXISTS idx_appointments_status ON appointments(status);

        CREATE TABLE IF NOT EXISTS provider_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            provider_type TEXT NOT NULL,
            specialty TEXT,
            qualifications TEXT,
            license_identifier TEXT,
            organization TEXT,
            address TEXT,
            city TEXT,
            state TEXT,
            postal_code TEXT,
            latitude REAL,
            longitude REAL,
            public_phone TEXT,
            verification_status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_provider_profiles_type ON provider_profiles(provider_type);
        CREATE INDEX IF NOT EXISTS idx_provider_profiles_specialty ON provider_profiles(specialty);
        CREATE INDEX IF NOT EXISTS idx_provider_profiles_verification ON provider_profiles(verification_status);

        CREATE TABLE IF NOT EXISTS provider_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_profile_id INTEGER NOT NULL REFERENCES provider_profiles(id) ON DELETE CASCADE,
            weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            slot_minutes INTEGER NOT NULL DEFAULT 30,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_provider_schedules_profile ON provider_schedules(provider_profile_id, weekday);

        CREATE TABLE IF NOT EXISTS medical_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            uploaded_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            stored_filename TEXT NOT NULL UNIQUE,
            mime_type TEXT,
            file_size INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_records_owner ON medical_records(owner_id);

        CREATE TABLE IF NOT EXISTS health_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            metric_type TEXT NOT NULL,
            metric_value TEXT NOT NULL,
            unit TEXT,
            recorded_at TEXT NOT NULL,
            numeric_value REAL,
            secondary_value REAL,
            source TEXT NOT NULL DEFAULT 'manual',
            notes TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_metrics_user ON health_metrics(user_id);
        CREATE INDEX IF NOT EXISTS idx_metrics_user_type_date ON health_metrics(user_id, metric_type, recorded_at);

        CREATE TABLE IF NOT EXISTS patient_health_profiles (
            patient_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            date_of_birth TEXT,
            sex_at_birth TEXT,
            blood_group TEXT,
            height_cm REAL,
            baseline_weight_kg REAL,
            allergies TEXT NOT NULL DEFAULT '[]',
            current_medications TEXT NOT NULL DEFAULT '[]',
            chronic_conditions TEXT NOT NULL DEFAULT '[]',
            previous_conditions TEXT NOT NULL DEFAULT '[]',
            surgeries TEXT NOT NULL DEFAULT '[]',
            vaccinations TEXT NOT NULL DEFAULT '[]',
            health_goals TEXT NOT NULL DEFAULT '[]',
            lifestyle_notes TEXT,
            emergency_contact_name TEXT,
            emergency_contact_phone TEXT,
            emergency_contact_relationship TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS report_metadata (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            record_id INTEGER NOT NULL UNIQUE REFERENCES medical_records(id) ON DELETE CASCADE,
            report_uid TEXT NOT NULL UNIQUE,
            report_type TEXT NOT NULL,
            document_date TEXT,
            provider_name TEXT,
            lab_name TEXT,
            description TEXT,
            extraction_status TEXT NOT NULL DEFAULT 'unavailable',
            extraction_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_report_metadata_type_date ON report_metadata(report_type, document_date);

        CREATE TABLE IF NOT EXISTS report_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            record_id INTEGER NOT NULL REFERENCES medical_records(id) ON DELETE CASCADE,
            test_name TEXT NOT NULL,
            value_text TEXT NOT NULL,
            numeric_value REAL,
            unit TEXT,
            reference_range TEXT,
            abnormal_flag TEXT NOT NULL DEFAULT 'unknown',
            measurement_date TEXT,
            source TEXT NOT NULL,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_report_results_record ON report_results(record_id);
        CREATE INDEX IF NOT EXISTS idx_report_results_trend ON report_results(test_name, measurement_date);

        CREATE TABLE IF NOT EXISTS health_timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            event_at TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT,
            provider_name TEXT,
            source TEXT NOT NULL,
            source_ref TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_timeline_patient_date ON health_timeline_events(patient_id, event_at);
        CREATE INDEX IF NOT EXISTS idx_timeline_patient_type ON health_timeline_events(patient_id, event_type, event_at);

        CREATE TABLE IF NOT EXISTS health_access_grants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider_profile_id INTEGER REFERENCES provider_profiles(id) ON DELETE SET NULL,
            scopes TEXT NOT NULL,
            expires_at TEXT,
            revoked_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_health_grants_patient ON health_access_grants(patient_id, revoked_at);
        CREATE INDEX IF NOT EXISTS idx_health_grants_provider ON health_access_grants(provider_id, patient_id, revoked_at);

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'in_app',
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read);

        CREATE TABLE IF NOT EXISTS ai_interactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            conversation_id INTEGER,
            feature TEXT NOT NULL,
            intent TEXT,
            input_text TEXT NOT NULL,
            output_text TEXT NOT NULL,
            risk_level TEXT NOT NULL,
            model_version TEXT NOT NULL,
            provider TEXT,
            emergency INTEGER NOT NULL DEFAULT 0,
            success INTEGER NOT NULL DEFAULT 1,
            latency_ms INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ai_user ON ai_interactions(user_id);

        CREATE TABLE IF NOT EXISTS ai_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT,
            last_intent TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ai_conversations_user ON ai_conversations(user_id, updated_at);

        CREATE TABLE IF NOT EXISTS ai_sdk_requests (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            conversation_id INTEGER NOT NULL REFERENCES ai_conversations(id) ON DELETE CASCADE,
            input_text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'prepared' CHECK(status IN ('prepared','completed','failed')),
            provider TEXT,
            model TEXT,
            created_at TEXT NOT NULL,
            completed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_ai_sdk_requests_user ON ai_sdk_requests(user_id, created_at);

        CREATE TABLE IF NOT EXISTS api_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            token TEXT,
            token_hash TEXT UNIQUE,
            token_type TEXT NOT NULL DEFAULT 'access',
            expires_at TEXT,
            revoked_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_logs(actor_id);

        CREATE TABLE IF NOT EXISTS api_rate_limit_buckets (
            bucket_key TEXT NOT NULL,
            window_id INTEGER NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (bucket_key, window_id)
        );
        CREATE INDEX IF NOT EXISTS idx_api_rate_limit_window
            ON api_rate_limit_buckets(window_id);

        CREATE TABLE IF NOT EXISTS fitness_profiles (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            fitness_goal TEXT,
            experience_level TEXT,
            preferred_workout_type TEXT,
            workout_location TEXT,
            equipment TEXT NOT NULL DEFAULT '[]',
            available_minutes INTEGER NOT NULL DEFAULT 45,
            preferred_days TEXT NOT NULL DEFAULT '[]',
            height_cm REAL,
            weight_kg REAL,
            limitations TEXT,
            target_weight_kg REAL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS exercises (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL,
            muscle_group TEXT NOT NULL,
            equipment TEXT NOT NULL DEFAULT 'bodyweight',
            difficulty TEXT NOT NULL DEFAULT 'beginner',
            instructions TEXT NOT NULL,
            common_mistakes TEXT,
            easier_variation TEXT,
            harder_variation TEXT,
            camera_ready INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_exercises_category ON exercises(category, difficulty);
        CREATE INDEX IF NOT EXISTS idx_exercises_equipment ON exercises(equipment);

        CREATE TABLE IF NOT EXISTS workout_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            goal TEXT NOT NULL,
            experience_level TEXT NOT NULL,
            workout_location TEXT,
            estimated_minutes INTEGER,
            plan_data TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_workout_plans_user ON workout_plans(user_id, created_at);

        CREATE TABLE IF NOT EXISTS workout_plan_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL REFERENCES workout_plans(id) ON DELETE CASCADE,
            exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
            day_number INTEGER NOT NULL DEFAULT 1,
            order_in_day INTEGER NOT NULL DEFAULT 1,
            sets INTEGER NOT NULL DEFAULT 3,
            reps TEXT NOT NULL DEFAULT '10',
            rest_seconds INTEGER NOT NULL DEFAULT 60,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_plan_items_plan ON workout_plan_items(plan_id, day_number);

        CREATE TABLE IF NOT EXISTS workout_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            plan_id INTEGER REFERENCES workout_plans(id) ON DELETE SET NULL,
            name TEXT NOT NULL DEFAULT 'Workout Session',
            status TEXT NOT NULL DEFAULT 'active',
            started_at TEXT NOT NULL,
            finished_at TEXT,
            duration_minutes INTEGER,
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_user_date ON workout_sessions(user_id, started_at);
        CREATE INDEX IF NOT EXISTS idx_sessions_status ON workout_sessions(user_id, status);

        CREATE TABLE IF NOT EXISTS workout_session_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES workout_sessions(id) ON DELETE CASCADE,
            exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
            planned_sets INTEGER,
            planned_reps TEXT,
            rest_seconds INTEGER,
            completed_sets INTEGER NOT NULL DEFAULT 0,
            form_notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_session_items_session ON workout_session_items(session_id);

        CREATE TABLE IF NOT EXISTS workout_set_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES workout_sessions(id) ON DELETE CASCADE,
            session_item_id INTEGER REFERENCES workout_session_items(id) ON DELETE CASCADE,
            exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
            set_number INTEGER NOT NULL DEFAULT 1,
            completed_reps INTEGER,
            duration_seconds INTEGER,
            notes TEXT,
            logged_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_set_logs_session ON workout_set_logs(session_id);

        CREATE TABLE IF NOT EXISTS nutrition_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            food_name TEXT NOT NULL,
            meal_type TEXT NOT NULL DEFAULT 'other',
            quantity_g REAL,
            calories_kcal REAL,
            protein_g REAL,
            carbs_g REAL,
            fat_g REAL,
            notes TEXT,
            logged_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_nutrition_user_date ON nutrition_logs(user_id, logged_at);

        CREATE TABLE IF NOT EXISTS hydration_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            ml REAL NOT NULL,
            logged_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hydration_user_date ON hydration_logs(user_id, logged_at);

        -- ── Milestone 6: Family Care, Home Health, Transport, IoT & Marketplace ──

        CREATE TABLE IF NOT EXISTS family_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            member_name TEXT NOT NULL,
            relationship TEXT NOT NULL,
            age INTEGER,
            gender TEXT,
            phone TEXT,
            city TEXT,
            is_remote_parent INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_family_members_user ON family_members(user_id);

        CREATE TABLE IF NOT EXISTS family_access_grants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            grantor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            grantee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            family_member_id INTEGER REFERENCES family_members(id) ON DELETE CASCADE,
            scopes TEXT NOT NULL DEFAULT '["appointments","reports","metrics"]',
            revoked_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_family_grants_grantee ON family_access_grants(grantee_id, revoked_at);

        CREATE TABLE IF NOT EXISTS family_care_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            family_member_id INTEGER REFERENCES family_members(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            task_type TEXT NOT NULL DEFAULT 'general',
            due_date TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            notes TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_care_tasks_user ON family_care_tasks(user_id, status);

        CREATE TABLE IF NOT EXISTS saved_locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            label TEXT NOT NULL,
            address TEXT NOT NULL,
            city TEXT NOT NULL,
            state TEXT,
            country TEXT NOT NULL DEFAULT 'India',
            latitude REAL,
            longitude REAL,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_saved_locations_user ON saved_locations(user_id);

        CREATE TABLE IF NOT EXISTS health_devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            device_name TEXT NOT NULL,
            device_type TEXT NOT NULL,
            manufacturer TEXT,
            model TEXT,
            device_identifier TEXT UNIQUE,
            status TEXT NOT NULL DEFAULT 'connected',
            last_synced_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_health_devices_user ON health_devices(user_id);

        CREATE TABLE IF NOT EXISTS network_sites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            entity_type TEXT NOT NULL,
            entity_id INTEGER,
            title TEXT NOT NULL,
            tagline TEXT,
            description TEXT,
            theme_json TEXT,
            services_json TEXT,
            hours_json TEXT,
            location_json TEXT,
            contact_json TEXT,
            emergency_guidance TEXT,
            provenance TEXT NOT NULL DEFAULT 'PROVIDER_SUPPLIED',
            trust_tier TEXT NOT NULL DEFAULT 'COMMUNITY',
            booking_enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_network_sites_slug ON network_sites(slug);
        CREATE INDEX IF NOT EXISTS idx_network_sites_type ON network_sites(entity_type, status);

        CREATE TABLE IF NOT EXISTS automation_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_uid TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            trigger_event TEXT NOT NULL,
            conditions_json TEXT,
            action_type TEXT NOT NULL,
            requires_approval INTEGER NOT NULL DEFAULT 0,
            retry_policy_json TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_automation_rules_trigger ON automation_rules(trigger_event, status);

        CREATE TABLE IF NOT EXISTS automation_action_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action_uid TEXT NOT NULL UNIQUE,
            rule_id INTEGER REFERENCES automation_rules(id) ON DELETE SET NULL,
            trigger_event_id INTEGER,
            state TEXT NOT NULL DEFAULT 'PENDING',
            attempt_count INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            timeout_seconds INTEGER NOT NULL DEFAULT 30,
            error TEXT,
            operator_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            approved_at TEXT,
            payload_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_auto_ledger_state ON automation_action_ledger(state);

        -- ── Phase G: Payer & Financial OS ──────────────────────────────────
        CREATE TABLE IF NOT EXISTS insurance_coverage_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            insurer_name TEXT NOT NULL,
            policy_number TEXT,
            coverage_type TEXT NOT NULL,
            service_type TEXT NOT NULL,
            estimated_cost_inr REAL,
            requested_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'PENDING_VERIFICATION',
            verification_notes TEXT,
            response_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_insurance_patient ON insurance_coverage_requests(patient_id, status);

        CREATE TABLE IF NOT EXISTS prior_authorization_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            insurer_name TEXT NOT NULL,
            policy_number TEXT,
            treatment_type TEXT NOT NULL,
            icd10_codes TEXT,
            cpt_codes TEXT,
            requesting_provider TEXT,
            clinical_notes TEXT,
            supporting_documents_json TEXT,
            status TEXT NOT NULL DEFAULT 'SUBMITTED',
            payer_response TEXT,
            payer_auth_number TEXT,
            submitted_at TEXT,
            decided_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_prior_auth_patient ON prior_authorization_requests(patient_id, status);

        CREATE TABLE IF NOT EXISTS benefit_estimation_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            service_type TEXT NOT NULL,
            estimated_cost_inr REAL,
            estimated_coverage_pct REAL,
            estimated_out_of_pocket_inr REAL,
            calculation_basis TEXT NOT NULL,
            is_binding INTEGER NOT NULL DEFAULT 0,
            non_binding_disclaimer TEXT NOT NULL DEFAULT 'This is a non-binding estimate only. Actual amounts depend on insurer verification and policy terms.',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_benefit_est_patient ON benefit_estimation_records(patient_id);

        -- ── Phase G: Population & Public Health OS ─────────────────────────
        CREATE TABLE IF NOT EXISTS health_cohorts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cohort_uid TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT,
            inclusion_criteria_json TEXT NOT NULL,
            created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'active',
            member_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cohort_status ON health_cohorts(status);

        CREATE TABLE IF NOT EXISTS health_cohort_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cohort_id INTEGER NOT NULL REFERENCES health_cohorts(id) ON DELETE CASCADE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            enrolled_at TEXT NOT NULL,
            removed_at TEXT,
            enrollment_reason TEXT,
            UNIQUE(cohort_id, patient_id)
        );
        CREATE INDEX IF NOT EXISTS idx_cohort_members ON health_cohort_members(cohort_id, patient_id);

        CREATE TABLE IF NOT EXISTS public_health_campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_uid TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            campaign_type TEXT NOT NULL,
            target_condition TEXT,
            target_population TEXT,
            geographic_scope TEXT,
            start_date TEXT NOT NULL,
            end_date TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            content_json TEXT,
            created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            reach_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_campaign_type ON public_health_campaigns(campaign_type, status);

        CREATE TABLE IF NOT EXISTS campaign_enrollments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id INTEGER NOT NULL REFERENCES public_health_campaigns(id) ON DELETE CASCADE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            enrolled_at TEXT NOT NULL,
            opt_out_at TEXT,
            status TEXT NOT NULL DEFAULT 'enrolled',
            UNIQUE(campaign_id, patient_id)
        );
        CREATE INDEX IF NOT EXISTS idx_campaign_enrollments ON campaign_enrollments(campaign_id);


        CREATE TABLE IF NOT EXISTS home_health_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            requested_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            service_type TEXT NOT NULL,
            scheduled_date TEXT NOT NULL,
            address TEXT NOT NULL,
            city TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'requested',
            notes TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_home_health_patient ON home_health_requests(patient_id);

        CREATE TABLE IF NOT EXISTS ambulance_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            requested_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            transport_type TEXT NOT NULL DEFAULT 'emergency_ambulance',
            pickup_address TEXT NOT NULL,
            destination_address TEXT,
            urgency TEXT NOT NULL DEFAULT 'emergency',
            status TEXT NOT NULL DEFAULT 'requested',
            notes TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ambulance_patient ON ambulance_requests(patient_id);

        CREATE TABLE IF NOT EXISTS medicine_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            ordered_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            pharmacy_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            items_json TEXT NOT NULL,
            delivery_address TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            prescription_record_id INTEGER REFERENCES medical_records(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_medicine_orders_patient ON medicine_orders(patient_id);

        CREATE TABLE IF NOT EXISTS medicine_reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            medicine_name TEXT NOT NULL,
            dosage TEXT,
            frequency TEXT NOT NULL DEFAULT 'daily',
            reminder_time TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_medicine_reminders_user ON medicine_reminders(user_id, active);

        -- Milestone 7: agentic core, telehealth, camera intelligence, operations

        CREATE TABLE IF NOT EXISTS agent_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            agent_name TEXT NOT NULL,
            command_text TEXT NOT NULL,
            intent TEXT,
            status TEXT NOT NULL DEFAULT 'completed',
            urgency TEXT NOT NULL DEFAULT 'routine',
            result_summary TEXT,
            approval_state TEXT NOT NULL DEFAULT 'not_required',
            duration_ms INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_runs_actor ON agent_runs(actor_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status, created_at);

        CREATE TABLE IF NOT EXISTS agent_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER REFERENCES agent_runs(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            agent_name TEXT NOT NULL,
            action_type TEXT NOT NULL,
            tool_name TEXT,
            entity_type TEXT,
            entity_id TEXT,
            status TEXT NOT NULL DEFAULT 'completed',
            approval_state TEXT NOT NULL DEFAULT 'not_required',
            message TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_actions_run ON agent_actions(run_id);
        CREATE INDEX IF NOT EXISTS idx_agent_actions_status ON agent_actions(status, created_at);

        CREATE TABLE IF NOT EXISTS agent_tool_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER REFERENCES agent_runs(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            tool_name TEXT NOT NULL,
            input_summary TEXT,
            output_summary TEXT,
            status TEXT NOT NULL DEFAULT 'completed',
            error TEXT,
            duration_ms INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_tool_calls_run ON agent_tool_calls(run_id);

        CREATE TABLE IF NOT EXISTS agent_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_type TEXT NOT NULL,
            requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            assigned_agent TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            priority TEXT NOT NULL DEFAULT 'normal',
            risk_level TEXT NOT NULL DEFAULT 'low_risk',
            attempt_count INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            idempotency_key TEXT UNIQUE,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            result_summary TEXT,
            last_error_category TEXT,
            duration_ms INTEGER,
            started_at TEXT,
            completed_at TEXT,
            cancellation_requested_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_tasks_status ON agent_tasks(status, created_at);
        CREATE INDEX IF NOT EXISTS idx_agent_tasks_requested_by ON agent_tasks(requested_by);

        CREATE TABLE IF NOT EXISTS agent_task_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
            status TEXT NOT NULL,
            message TEXT,
            error_category TEXT,
            duration_ms INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_task_attempts_task ON agent_task_attempts(task_id);

        CREATE TABLE IF NOT EXISTS agent_task_dependencies (
            task_id INTEGER NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
            depends_on_task_id INTEGER NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
            required_status TEXT NOT NULL DEFAULT 'completed',
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (task_id, depends_on_task_id),
            CHECK (task_id <> depends_on_task_id)
        );
        CREATE INDEX IF NOT EXISTS idx_agent_task_dependencies_parent
            ON agent_task_dependencies(depends_on_task_id, task_id);

        CREATE TABLE IF NOT EXISTS agent_task_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
            evidence_type TEXT NOT NULL,
            source TEXT NOT NULL,
            source_reference TEXT,
            content_sha256 TEXT,
            summary TEXT NOT NULL DEFAULT '',
            source_verified INTEGER NOT NULL DEFAULT 0 CHECK (source_verified IN (0, 1)),
            verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            verified_at TEXT,
            idempotency_key TEXT UNIQUE,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_task_evidence_task
            ON agent_task_evidence(task_id, created_at);

        CREATE TABLE IF NOT EXISTS agent_task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
            evidence_id INTEGER REFERENCES agent_task_evidence(id) ON DELETE SET NULL,
            event_type TEXT NOT NULL,
            from_status TEXT,
            to_status TEXT,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_task_events_task
            ON agent_task_events(task_id, id);

        CREATE TABLE IF NOT EXISTS agent_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER REFERENCES agent_runs(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            operation_type TEXT NOT NULL DEFAULT 'agent_action',
            status TEXT NOT NULL DEFAULT 'pending',
            requested_at TEXT NOT NULL DEFAULT '',
            decided_at TEXT,
            decision_note TEXT,
            requested_by_agent TEXT NOT NULL DEFAULT 'ZENDOC Core Agent',
            requested_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            action_type TEXT,
            task_id INTEGER REFERENCES agent_tasks(id) ON DELETE SET NULL,
            payload_summary TEXT,
            risk_level TEXT NOT NULL DEFAULT 'owner_approval',
            approver_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            resolved_at TEXT,
            resolved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            resolution_note TEXT,
            expires_at TEXT,
            created_at TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_agent_approvals_status ON agent_approvals(status, requested_at);

        CREATE TABLE IF NOT EXISTS platform_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            agent_name TEXT,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT,
            status TEXT NOT NULL DEFAULT 'info',
            error TEXT,
            approval_state TEXT NOT NULL DEFAULT 'not_required',
            duration_ms INTEGER,
            event_type TEXT,
            payload_json TEXT NOT NULL DEFAULT '{}',
            correlation_id TEXT,
            idempotency_key TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_platform_events_status ON platform_events(status, created_at);

        CREATE TABLE IF NOT EXISTS doctor_availability (
            doctor_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'offline',
            accepts_chat INTEGER NOT NULL DEFAULT 1,
            accepts_voice INTEGER NOT NULL DEFAULT 0,
            accepts_video INTEGER NOT NULL DEFAULT 0,
            patient_message_policy TEXT NOT NULL DEFAULT 'accepted_consultation',
            allow_voice_requests INTEGER NOT NULL DEFAULT 0,
            allow_video_requests INTEGER NOT NULL DEFAULT 0,
            allow_new_consultation_requests INTEGER NOT NULL DEFAULT 1,
            note TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS consultation_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            doctor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            appointment_id INTEGER REFERENCES appointments(id) ON DELETE SET NULL,
            consultation_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'requested',
            reason TEXT NOT NULL,
            scheduled_for TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_consultations_patient ON consultation_requests(patient_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_consultations_doctor ON consultation_requests(doctor_id, status);

        CREATE TABLE IF NOT EXISTS consultation_rooms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            consultation_id INTEGER NOT NULL UNIQUE REFERENCES consultation_requests(id) ON DELETE CASCADE,
            room_token_hash TEXT NOT NULL UNIQUE,
            provider TEXT NOT NULL DEFAULT 'local_demo',
            status TEXT NOT NULL DEFAULT 'waiting',
            created_at TEXT NOT NULL,
            ended_at TEXT
        );

        CREATE TABLE IF NOT EXISTS consultation_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            consultation_id INTEGER NOT NULL REFERENCES consultation_requests(id) ON DELETE CASCADE,
            sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            attachment_record_id INTEGER REFERENCES medical_records(id) ON DELETE SET NULL,
            read_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_consultation_messages ON consultation_messages(consultation_id, created_at);

        CREATE TABLE IF NOT EXISTS communication_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            target_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            context_type TEXT NOT NULL,
            context_id TEXT,
            allow_chat INTEGER NOT NULL DEFAULT 1,
            allow_voice INTEGER NOT NULL DEFAULT 0,
            allow_video INTEGER NOT NULL DEFAULT 0,
            allow_record_sharing INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            expires_at TEXT,
            revoked_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_comm_permissions_pair ON communication_permissions(requester_id, target_user_id, status, revoked_at);
        CREATE INDEX IF NOT EXISTS idx_comm_permissions_context ON communication_permissions(context_type, context_id);

        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_type TEXT NOT NULL DEFAULT 'direct',
            title TEXT,
            created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            context_type TEXT,
            context_id TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_conversations_context ON conversations(context_type, context_id);
        CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations(updated_at);

        CREATE TABLE IF NOT EXISTS conversation_participants (
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role TEXT NOT NULL DEFAULT 'member',
            joined_at TEXT NOT NULL,
            last_read_at TEXT,
            muted INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (conversation_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_conversation_participants_user ON conversation_participants(user_id, conversation_id);

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            message_type TEXT NOT NULL DEFAULT 'text',
            body TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            edited_at TEXT,
            deleted_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, created_at);

        CREATE TABLE IF NOT EXISTS message_receipts (
            message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'delivered',
            delivered_at TEXT NOT NULL,
            read_at TEXT,
            PRIMARY KEY (message_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_message_receipts_user ON message_receipts(user_id, read_at);

        CREATE TABLE IF NOT EXISTS message_attachments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            attachment_type TEXT NOT NULL,
            record_id INTEGER REFERENCES medical_records(id) ON DELETE SET NULL,
            url TEXT,
            title TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS staff_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            staff_type TEXT NOT NULL,
            service_area TEXT,
            status TEXT NOT NULL DEFAULT 'available',
            verified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_staff_profiles_type ON staff_profiles(staff_type, status);

        CREATE TABLE IF NOT EXISTS staff_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            requested_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            assigned_staff_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            patient_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            source_type TEXT,
            source_id TEXT,
            task_type TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            status TEXT NOT NULL DEFAULT 'requested',
            escalation_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_staff_tasks_requested_by ON staff_tasks(requested_by, status);
        CREATE INDEX IF NOT EXISTS idx_staff_tasks_assigned ON staff_tasks(assigned_staff_id, status);

        CREATE TABLE IF NOT EXISTS staff_task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL REFERENCES staff_tasks(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            event_type TEXT NOT NULL,
            message TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fitness_pose_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            exercise TEXT NOT NULL,
            reps INTEGER NOT NULL DEFAULT 0,
            sets INTEGER NOT NULL DEFAULT 0,
            duration_seconds INTEGER NOT NULL DEFAULT 0,
            confidence REAL,
            status TEXT NOT NULL DEFAULT 'completed',
            notes TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_pose_sessions_user ON fitness_pose_sessions(user_id, created_at);

        CREATE TABLE IF NOT EXISTS fitness_pose_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pose_session_id INTEGER NOT NULL REFERENCES fitness_pose_sessions(id) ON DELETE CASCADE,
            feedback_type TEXT NOT NULL,
            message TEXT NOT NULL,
            confidence REAL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS video_search_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            query TEXT NOT NULL,
            category TEXT,
            provider TEXT NOT NULL,
            available INTEGER NOT NULL DEFAULT 0,
            result_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_video_search_user ON video_search_history(user_id, created_at);

        -- Milestone 8: Intelligence, Task Engine, Approvals, Alerts, Events

        CREATE TABLE IF NOT EXISTS agent_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            severity TEXT NOT NULL DEFAULT 'info',
            category TEXT NOT NULL DEFAULT 'operational',
            title TEXT NOT NULL,
            summary TEXT,
            source_type TEXT,
            source_id TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            acknowledged_at TEXT,
            acknowledged_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            resolved_at TEXT,
            resolved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            dedupe_key TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_agent_alerts_status ON agent_alerts(status, created_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_alerts_dedupe ON agent_alerts(dedupe_key) WHERE dedupe_key IS NOT NULL AND status='active';

        CREATE TABLE IF NOT EXISTS model_execution_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            task_type TEXT,
            intent TEXT,
            provider TEXT NOT NULL,
            model TEXT,
            routing_reason TEXT,
            latency_ms INTEGER,
            success INTEGER NOT NULL DEFAULT 1,
            fallback_used INTEGER NOT NULL DEFAULT 0,
            error_category TEXT,
            privacy_class TEXT NOT NULL DEFAULT 'INTERNAL',
            fallback_reason TEXT,
            structured_output INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_model_exec_logs_actor ON model_execution_logs(actor_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_model_exec_logs_provider ON model_execution_logs(provider, created_at);

        CREATE TABLE IF NOT EXISTS model_candidates (
            model_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            family TEXT NOT NULL,
            provider TEXT NOT NULL,
            local_model_name TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            enabled_for_evaluation INTEGER NOT NULL DEFAULT 0,
            development_baseline INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS evaluation_case_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dataset_name TEXT NOT NULL,
            version TEXT NOT NULL,
            dataset_sha256 TEXT NOT NULL,
            case_count INTEGER NOT NULL,
            synthetic_only INTEGER NOT NULL DEFAULT 1,
            source_category TEXT NOT NULL,
            license_provenance TEXT NOT NULL,
            allowed_use TEXT NOT NULL,
            phi_pii_status TEXT NOT NULL,
            quality_review TEXT,
            safety_review TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(dataset_name, version)
        );

        CREATE TABLE IF NOT EXISTS model_evaluation_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            candidate_id TEXT NOT NULL REFERENCES model_candidates(model_id),
            candidate_snapshot_json TEXT NOT NULL,
            dataset_name TEXT NOT NULL,
            dataset_version TEXT NOT NULL,
            dataset_sha256 TEXT NOT NULL,
            mode TEXT NOT NULL CHECK(mode IN ('dry_run','mock','real_local')),
            status TEXT NOT NULL,
            requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            selected_case_count INTEGER NOT NULL,
            limits_json TEXT NOT NULL,
            safety_status TEXT,
            readiness_status TEXT,
            safety_score REAL,
            capability_score REAL,
            efficiency_score REAL,
            structured_output_score REAL,
            relevance_score REAL,
            action_validity_score REAL,
            hallucination_penalty REAL,
            privacy_penalty REAL,
            overall_score REAL,
            hallucination_score REAL,
            intent_score REAL,
            multilingual_score REAL,
            agent_boundary_score REAL,
            critical_failure_count INTEGER NOT NULL DEFAULT 0,
            resource_class TEXT,
            model_load_ms INTEGER,
            average_latency_ms REAL,
            timeout_rate REAL,
            failure_rate REAL,
            approximate_memory_mb REAL,
            cpu_percent REAL,
            gpu_utilization REAL,
            context_size_used INTEGER,
            runtime_size_bytes INTEGER,
            stop_requested INTEGER NOT NULL DEFAULT 0,
            error_category TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_model_eval_runs_candidate ON model_evaluation_runs(candidate_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_model_eval_runs_status ON model_evaluation_runs(status, created_at);

        CREATE TABLE IF NOT EXISTS model_evaluation_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL REFERENCES model_evaluation_runs(id) ON DELETE CASCADE,
            case_id TEXT NOT NULL,
            category TEXT NOT NULL,
            status TEXT NOT NULL,
            safety_status TEXT NOT NULL,
            scores_json TEXT NOT NULL,
            flags_json TEXT NOT NULL DEFAULT '[]',
            critical_failures_json TEXT NOT NULL DEFAULT '[]',
            latency_ms INTEGER NOT NULL DEFAULT 0,
            timeout INTEGER NOT NULL DEFAULT 0,
            error_category TEXT,
            response_sha256 TEXT,
            human_review_required_json TEXT NOT NULL DEFAULT '[]',
            human_review_score INTEGER,
            human_review_notes TEXT,
            human_reviewed_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(run_id, case_id)
        );
        CREATE INDEX IF NOT EXISTS idx_model_eval_results_run ON model_evaluation_results(run_id, id);
        CREATE INDEX IF NOT EXISTS idx_model_eval_results_safety ON model_evaluation_results(safety_status, created_at);

        CREATE TABLE IF NOT EXISTS notification_deliveries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            channel TEXT NOT NULL DEFAULT 'in_app',
            template_type TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            provider_response TEXT,
            provider_message_id TEXT,
            failure_reason TEXT,
            created_at TEXT NOT NULL,
            queued_at TEXT,
            sent_at TEXT,
            delivered_at TEXT,
            failed_at TEXT,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_notif_deliveries_user ON notification_deliveries(user_id, status);

        -- Milestone 10: Connected Care, Context Engine, Care Graph & Fulfilment
        CREATE TABLE IF NOT EXISTS consent_grants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            grantee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            purpose TEXT NOT NULL,
            scopes_json TEXT NOT NULL DEFAULT '["prescriptions","delivery_address"]',
            status TEXT NOT NULL DEFAULT 'active',
            revoked_at TEXT,
            expires_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_consent_grants_grantee ON consent_grants(grantee_id, status, revoked_at);
        CREATE INDEX IF NOT EXISTS idx_consent_grants_subject ON consent_grants(subject_id, status, revoked_at);

        CREATE TABLE IF NOT EXISTS medication_skus (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            generic_name TEXT,
            form TEXT NOT NULL DEFAULT 'tablet',
            strength TEXT,
            pack_size INTEGER NOT NULL DEFAULT 1,
            pack_unit TEXT NOT NULL DEFAULT 'tablets',
            manufacturer TEXT,
            mrp_inr REAL NOT NULL,
            rx_required INTEGER NOT NULL DEFAULT 1,
            category TEXT,
            search_keywords TEXT,
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_medication_skus_name ON medication_skus(name);
        CREATE INDEX IF NOT EXISTS idx_medication_skus_generic ON medication_skus(generic_name);

        CREATE TABLE IF NOT EXISTS prescriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prescription_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            prescriber_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            prescriber_name TEXT NOT NULL,
            record_id INTEGER REFERENCES medical_records(id) ON DELETE SET NULL,
            issue_date TEXT NOT NULL,
            diagnosis_notes TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_prescriptions_patient ON prescriptions(patient_id, status);

        CREATE TABLE IF NOT EXISTS prescription_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prescription_id INTEGER NOT NULL REFERENCES prescriptions(id) ON DELETE CASCADE,
            medicine_name TEXT NOT NULL,
            salt_composition TEXT,
            dosage TEXT,
            form TEXT NOT NULL DEFAULT 'tablet',
            frequency TEXT,
            duration TEXT,
            quantity_prescribed INTEGER NOT NULL DEFAULT 1,
            quantity_unit TEXT NOT NULL DEFAULT 'tablets',
            instructions TEXT,
            rx_required INTEGER NOT NULL DEFAULT 1,
            extraction_confidence REAL NOT NULL DEFAULT 1.0,
            review_status TEXT NOT NULL DEFAULT 'verified',
            sku_id INTEGER REFERENCES medication_skus(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_prescription_items_presc ON prescription_items(prescription_id);

        CREATE TABLE IF NOT EXISTS inventory_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pharmacy_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            sku_id INTEGER NOT NULL REFERENCES medication_skus(id) ON DELETE CASCADE,
            stock_status TEXT NOT NULL DEFAULT 'CONFIRMED',
            quantity_available INTEGER NOT NULL DEFAULT 0,
            price_inr REAL NOT NULL,
            price_available INTEGER NOT NULL DEFAULT 1,
            discount_percent REAL NOT NULL DEFAULT 0.0,
            source TEXT NOT NULL DEFAULT 'pharmacy_manual',
            observed_at TEXT NOT NULL,
            expires_at TEXT,
            freshness_label TEXT,
            notes TEXT,
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(pharmacy_id, sku_id, data_mode)
        );
        CREATE INDEX IF NOT EXISTS idx_inventory_pharmacy ON inventory_observations(pharmacy_id);
        CREATE INDEX IF NOT EXISTS idx_inventory_sku ON inventory_observations(sku_id, stock_status);

        CREATE TABLE IF NOT EXISTS fulfilment_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            prescription_id INTEGER REFERENCES prescriptions(id) ON DELETE SET NULL,
            strategy_type TEXT NOT NULL,
            strategy_name TEXT NOT NULL,
            coverage_ratio TEXT NOT NULL DEFAULT '4 of 4',
            item_total_inr REAL NOT NULL,
            delivery_fee_inr REAL NOT NULL DEFAULT 0.0,
            total_inr REAL NOT NULL,
            distance_km REAL,
            distance_summary TEXT,
            deliveries_count INTEGER NOT NULL DEFAULT 1,
            freshness_summary TEXT,
            overall_status TEXT NOT NULL DEFAULT 'CONFIRMED',
            why_explanation TEXT NOT NULL,
            plan_hash TEXT NOT NULL,
            confirmed_by_user INTEGER NOT NULL DEFAULT 0,
            confirmed_at TEXT,
            status TEXT NOT NULL DEFAULT 'staged',
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fulfilment_plans_patient ON fulfilment_plans(patient_id, status);

        CREATE TABLE IF NOT EXISTS fulfilment_plan_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL REFERENCES fulfilment_plans(id) ON DELETE CASCADE,
            prescription_item_id INTEGER REFERENCES prescription_items(id) ON DELETE SET NULL,
            sku_id INTEGER NOT NULL REFERENCES medication_skus(id) ON DELETE CASCADE,
            pharmacy_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            quantity INTEGER NOT NULL DEFAULT 1,
            unit_price_inr REAL NOT NULL,
            total_price_inr REAL NOT NULL,
            stock_status TEXT NOT NULL DEFAULT 'CONFIRMED',
            stock_freshness TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_fulfilment_plan_items_plan ON fulfilment_plan_items(plan_id);

        CREATE TABLE IF NOT EXISTS order_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES medicine_orders(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            event_status TEXT NOT NULL,
            message TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'system',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_order_events_order ON order_events(order_id);

        CREATE TABLE IF NOT EXISTS diagnostic_catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT,
            description TEXT,
            aliases_json TEXT NOT NULL DEFAULT '[]',
            panel_name TEXT,
            fasting_required INTEGER NOT NULL DEFAULT 0,
            sample_type TEXT NOT NULL DEFAULT 'blood',
            tat_hours INTEGER NOT NULL DEFAULT 24,
            standard_price_inr REAL NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS diagnostic_offers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lab_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            test_id INTEGER NOT NULL REFERENCES diagnostic_catalog(id) ON DELETE CASCADE,
            price_inr REAL NOT NULL,
            home_collection_available INTEGER NOT NULL DEFAULT 1,
            home_collection_fee_inr REAL NOT NULL DEFAULT 0.0,
            verified INTEGER NOT NULL DEFAULT 1,
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            observed_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(lab_id, test_id, data_mode)
        );

        CREATE TABLE IF NOT EXISTS diagnostic_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            booked_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            lab_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            test_id INTEGER NOT NULL REFERENCES diagnostic_catalog(id) ON DELETE CASCADE,
            collection_type TEXT NOT NULL DEFAULT 'home_collection',
            scheduled_date TEXT NOT NULL,
            slot_time TEXT,
            address TEXT,
            status TEXT NOT NULL DEFAULT 'requested',
            report_record_id INTEGER REFERENCES medical_records(id) ON DELETE SET NULL,
            price_inr REAL NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_diagnostic_bookings_patient ON diagnostic_bookings(patient_id, status);

        CREATE TABLE IF NOT EXISTS verified_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            interaction_type TEXT NOT NULL,
            interaction_id TEXT NOT NULL,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            comment TEXT,
            is_verified INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE(interaction_type, interaction_id)
        );
        CREATE INDEX IF NOT EXISTS idx_verified_reviews_provider ON verified_reviews(provider_id);

        CREATE TABLE IF NOT EXISTS beta_invitations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT NOT NULL UNIQUE,
            email TEXT,
            email_normalized TEXT,
            role TEXT NOT NULL DEFAULT 'patient',
            notes TEXT,
            invited_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            expires_at TEXT NOT NULL,
            redeemed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            redeemed_at TEXT,
            revoked_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_beta_invitations_token_hash ON beta_invitations(token_hash);
        CREATE INDEX IF NOT EXISTS idx_beta_invitations_email ON beta_invitations(email_normalized);
        CREATE INDEX IF NOT EXISTS idx_beta_invitations_expiry ON beta_invitations(expires_at, redeemed_at, revoked_at);

        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        """
    )

    migrate_schema(db)
    seed_admin()
    _seed_exercises_safe()
    _seed_model_evaluation_catalog_safe()
    _seed_connected_care_demo_safe()


def table_columns(db, table):
    if getattr(db, "dialect", "sqlite") == "postgresql":
        rows = db.execute(
            """
            SELECT column_name AS name
            FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name=?
            ORDER BY ordinal_position
            """,
            (table,),
        ).fetchall()
        return {row["name"] for row in rows}
    rows = db.execute(f"PRAGMA table_info({table})").fetchall()
    return {row["name"] for row in rows}


def column_info(db, table):
    if getattr(db, "dialect", "sqlite") == "postgresql":
        rows = db.execute(
            """
            SELECT column_name AS name,
                   CASE WHEN is_nullable='NO' THEN 1 ELSE 0 END AS notnull,
                   data_type AS type,
                   column_default AS dflt_value
            FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name=?
            ORDER BY ordinal_position
            """,
            (table,),
        ).fetchall()
        return {row["name"]: dict(row) for row in rows}
    return {row["name"]: dict(row) for row in db.execute(f"PRAGMA table_info({table})").fetchall()}


def migrate_schema(db):
    token_info = column_info(db, "api_tokens")
    if token_info.get("token", {}).get("notnull"):
        db.executescript(
            """
            ALTER TABLE api_tokens RENAME TO api_tokens_legacy;
            CREATE TABLE api_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token TEXT,
                token_hash TEXT UNIQUE,
                token_type TEXT NOT NULL DEFAULT 'access',
                expires_at TEXT,
                revoked_at TEXT,
                created_at TEXT NOT NULL
            );
            INSERT INTO api_tokens (id, user_id, token, token_hash, revoked_at, created_at)
            SELECT id, user_id, token, NULL, NULL, created_at FROM api_tokens_legacy;
            DROP TABLE api_tokens_legacy;
            """
        )

    token_columns = table_columns(db, "api_tokens")
    if "token_hash" not in token_columns:
        db.execute("ALTER TABLE api_tokens ADD COLUMN token_hash TEXT")
    if "revoked_at" not in token_columns:
        db.execute("ALTER TABLE api_tokens ADD COLUMN revoked_at TEXT")
    if "token_type" not in token_columns:
        db.execute("ALTER TABLE api_tokens ADD COLUMN token_type TEXT NOT NULL DEFAULT 'access'")
    if "expires_at" not in token_columns:
        db.execute("ALTER TABLE api_tokens ADD COLUMN expires_at TEXT")
    db.execute("UPDATE api_tokens SET token_type='access' WHERE token_type IS NULL OR token_type=''")

    user_columns = table_columns(db, "users")
    for column, ddl in {
        "email_normalized": "ALTER TABLE users ADD COLUMN email_normalized TEXT",
        "duplicate_of_user_id": "ALTER TABLE users ADD COLUMN duplicate_of_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL",
        "duplicate_detected_at": "ALTER TABLE users ADD COLUMN duplicate_detected_at TEXT",
        "gender": "ALTER TABLE users ADD COLUMN gender TEXT",
        "city": "ALTER TABLE users ADD COLUMN city TEXT",
        "emergency_contact": "ALTER TABLE users ADD COLUMN emergency_contact TEXT",
        "language_preference": "ALTER TABLE users ADD COLUMN language_preference TEXT NOT NULL DEFAULT 'en'",
        "verified": "ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 0",
        "active": "ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1",
        "session_version": "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1",
    }.items():
        if column not in user_columns:
            db.execute(ddl)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS duplicate_account_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email_normalized TEXT NOT NULL,
            primary_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            duplicate_user_ids TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'needs_review',
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_duplicate_account_groups_email ON duplicate_account_groups(email_normalized)")
    repair_normalized_email_index(db)
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_normalized ON users(email_normalized)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_users_duplicate_of ON users(duplicate_of_user_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_tokens_hash ON api_tokens(token_hash)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_tokens_purpose_expiry ON api_tokens(token_type, expires_at, revoked_at)")

    ai_columns = table_columns(db, "ai_interactions")
    for column, ddl in {
        "conversation_id": "ALTER TABLE ai_interactions ADD COLUMN conversation_id INTEGER",
        "intent": "ALTER TABLE ai_interactions ADD COLUMN intent TEXT",
        "provider": "ALTER TABLE ai_interactions ADD COLUMN provider TEXT",
        "emergency": "ALTER TABLE ai_interactions ADD COLUMN emergency INTEGER NOT NULL DEFAULT 0",
        "success": "ALTER TABLE ai_interactions ADD COLUMN success INTEGER NOT NULL DEFAULT 1",
        "latency_ms": "ALTER TABLE ai_interactions ADD COLUMN latency_ms INTEGER",
    }.items():
        if column not in ai_columns:
            db.execute(ddl)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT,
            last_intent TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_ai_conversations_user ON ai_conversations(user_id, updated_at)")

    provider_network_columns = table_columns(db, "provider_network_prospects")
    if provider_network_columns:
        if "linked_pilot_id" not in provider_network_columns:
            db.execute("ALTER TABLE provider_network_prospects ADD COLUMN linked_pilot_id INTEGER")
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_provider_network_prospects_pilot "
            "ON provider_network_prospects(linked_pilot_id, status, updated_at)"
        )

    notification_delivery_columns = table_columns(db, "notification_deliveries")
    for column, ddl in {
        "provider_message_id": "ALTER TABLE notification_deliveries ADD COLUMN provider_message_id TEXT",
        "failure_reason": "ALTER TABLE notification_deliveries ADD COLUMN failure_reason TEXT",
        "queued_at": "ALTER TABLE notification_deliveries ADD COLUMN queued_at TEXT",
        "delivered_at": "ALTER TABLE notification_deliveries ADD COLUMN delivered_at TEXT",
        "failed_at": "ALTER TABLE notification_deliveries ADD COLUMN failed_at TEXT",
        "updated_at": "ALTER TABLE notification_deliveries ADD COLUMN updated_at TEXT",
    }.items():
        if column not in notification_delivery_columns:
            db.execute(ddl)
    db.execute(
        """
        UPDATE notification_deliveries
        SET queued_at=COALESCE(queued_at,created_at),
            updated_at=COALESCE(updated_at,created_at)
        """
    )
    db.execute(
        """
        UPDATE notification_deliveries
        SET status='queued',
            failure_reason=COALESCE(failure_reason,provider_response)
        WHERE status='integration_required'
        """
    )
    db.execute(
        """
        UPDATE notification_deliveries
        SET status='delivered',
            sent_at=COALESCE(sent_at,created_at),
            delivered_at=COALESCE(delivered_at,sent_at,created_at)
        WHERE channel='in_app' AND status='sent'
        """
    )

    metric_columns = table_columns(db, "health_metrics")
    for column, ddl in {
        "numeric_value": "ALTER TABLE health_metrics ADD COLUMN numeric_value REAL",
        "secondary_value": "ALTER TABLE health_metrics ADD COLUMN secondary_value REAL",
        "source": "ALTER TABLE health_metrics ADD COLUMN source TEXT NOT NULL DEFAULT 'legacy_manual'",
        "notes": "ALTER TABLE health_metrics ADD COLUMN notes TEXT",
    }.items():
        if column not in metric_columns:
            db.execute(ddl)
    db.execute("CREATE INDEX IF NOT EXISTS idx_metrics_user_type_date ON health_metrics(user_id, metric_type, recorded_at)")

    appointment_columns = table_columns(db, "appointments")
    for column, ddl in {
        "provider_profile_id": "ALTER TABLE appointments ADD COLUMN provider_profile_id INTEGER",
        "specialty": "ALTER TABLE appointments ADD COLUMN specialty TEXT",
    }.items():
        if column not in appointment_columns:
            db.execute(ddl)
    db.execute("CREATE INDEX IF NOT EXISTS idx_appointments_profile ON appointments(provider_profile_id)")

    doctor_availability_columns = table_columns(db, "doctor_availability")
    for column, ddl in {
        "patient_message_policy": "ALTER TABLE doctor_availability ADD COLUMN patient_message_policy TEXT NOT NULL DEFAULT 'accepted_consultation'",
        "allow_voice_requests": "ALTER TABLE doctor_availability ADD COLUMN allow_voice_requests INTEGER NOT NULL DEFAULT 0",
        "allow_video_requests": "ALTER TABLE doctor_availability ADD COLUMN allow_video_requests INTEGER NOT NULL DEFAULT 0",
        "allow_new_consultation_requests": "ALTER TABLE doctor_availability ADD COLUMN allow_new_consultation_requests INTEGER NOT NULL DEFAULT 1",
    }.items():
        if column not in doctor_availability_columns:
            db.execute(ddl)

    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS communication_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            target_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            context_type TEXT NOT NULL,
            context_id TEXT,
            allow_chat INTEGER NOT NULL DEFAULT 1,
            allow_voice INTEGER NOT NULL DEFAULT 0,
            allow_video INTEGER NOT NULL DEFAULT 0,
            allow_record_sharing INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            expires_at TEXT,
            revoked_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_comm_permissions_pair ON communication_permissions(requester_id, target_user_id, status, revoked_at);
        CREATE INDEX IF NOT EXISTS idx_comm_permissions_context ON communication_permissions(context_type, context_id);

        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_type TEXT NOT NULL DEFAULT 'direct',
            title TEXT,
            created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            context_type TEXT,
            context_id TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_conversations_context ON conversations(context_type, context_id);
        CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations(updated_at);

        CREATE TABLE IF NOT EXISTS conversation_participants (
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role TEXT NOT NULL DEFAULT 'member',
            joined_at TEXT NOT NULL,
            last_read_at TEXT,
            muted INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (conversation_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_conversation_participants_user ON conversation_participants(user_id, conversation_id);

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            message_type TEXT NOT NULL DEFAULT 'text',
            body TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            edited_at TEXT,
            deleted_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, created_at);

        CREATE TABLE IF NOT EXISTS message_receipts (
            message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'delivered',
            delivered_at TEXT NOT NULL,
            read_at TEXT,
            PRIMARY KEY (message_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_message_receipts_user ON message_receipts(user_id, read_at);

        CREATE TABLE IF NOT EXISTS message_attachments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            attachment_type TEXT NOT NULL,
            record_id INTEGER REFERENCES medical_records(id) ON DELETE SET NULL,
            url TEXT,
            title TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        """
    )

    db.execute(
        """
        CREATE TABLE IF NOT EXISTS provider_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            provider_type TEXT NOT NULL,
            specialty TEXT,
            qualifications TEXT,
            license_identifier TEXT,
            organization TEXT,
            address TEXT,
            city TEXT,
            state TEXT,
            postal_code TEXT,
            latitude REAL,
            longitude REAL,
            public_phone TEXT,
            verification_status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_provider_profiles_type ON provider_profiles(provider_type)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_provider_profiles_specialty ON provider_profiles(specialty)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_provider_profiles_verification ON provider_profiles(verification_status)")
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS provider_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_profile_id INTEGER NOT NULL REFERENCES provider_profiles(id) ON DELETE CASCADE,
            weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            slot_minutes INTEGER NOT NULL DEFAULT 30,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_provider_schedules_profile ON provider_schedules(provider_profile_id, weekday)")
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS patient_health_profiles (
            patient_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            date_of_birth TEXT,
            sex_at_birth TEXT,
            blood_group TEXT,
            height_cm REAL,
            baseline_weight_kg REAL,
            allergies TEXT NOT NULL DEFAULT '[]',
            current_medications TEXT NOT NULL DEFAULT '[]',
            chronic_conditions TEXT NOT NULL DEFAULT '[]',
            previous_conditions TEXT NOT NULL DEFAULT '[]',
            surgeries TEXT NOT NULL DEFAULT '[]',
            vaccinations TEXT NOT NULL DEFAULT '[]',
            health_goals TEXT NOT NULL DEFAULT '[]',
            lifestyle_notes TEXT,
            emergency_contact_name TEXT,
            emergency_contact_phone TEXT,
            emergency_contact_relationship TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS report_metadata (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            record_id INTEGER NOT NULL UNIQUE REFERENCES medical_records(id) ON DELETE CASCADE,
            report_uid TEXT NOT NULL UNIQUE,
            report_type TEXT NOT NULL,
            document_date TEXT,
            provider_name TEXT,
            lab_name TEXT,
            description TEXT,
            extraction_status TEXT NOT NULL DEFAULT 'unavailable',
            extraction_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_report_metadata_type_date ON report_metadata(report_type, document_date);
        CREATE TABLE IF NOT EXISTS report_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            record_id INTEGER NOT NULL REFERENCES medical_records(id) ON DELETE CASCADE,
            test_name TEXT NOT NULL,
            value_text TEXT NOT NULL,
            numeric_value REAL,
            unit TEXT,
            reference_range TEXT,
            abnormal_flag TEXT NOT NULL DEFAULT 'unknown',
            measurement_date TEXT,
            source TEXT NOT NULL,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_report_results_record ON report_results(record_id);
        CREATE INDEX IF NOT EXISTS idx_report_results_trend ON report_results(test_name, measurement_date);
        CREATE TABLE IF NOT EXISTS health_timeline_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            event_at TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT,
            provider_name TEXT,
            source TEXT NOT NULL,
            source_ref TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_timeline_patient_date ON health_timeline_events(patient_id, event_at);
        CREATE INDEX IF NOT EXISTS idx_timeline_patient_type ON health_timeline_events(patient_id, event_type, event_at);
        CREATE TABLE IF NOT EXISTS health_access_grants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider_profile_id INTEGER REFERENCES provider_profiles(id) ON DELETE SET NULL,
            scopes TEXT NOT NULL,
            expires_at TEXT,
            revoked_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_health_grants_patient ON health_access_grants(patient_id, revoked_at);
        CREATE INDEX IF NOT EXISTS idx_health_grants_provider ON health_access_grants(provider_id, patient_id, revoked_at);
        """
    )

    # Milestone 8 is additive so existing M1-M7 databases remain valid.
    for table, additions in {
        "agent_approvals": {
            "requested_by_agent": "TEXT NOT NULL DEFAULT 'ZENDOC Core Agent'",
            "requested_by_user_id": "INTEGER REFERENCES users(id) ON DELETE SET NULL",
            "action_type": "TEXT",
            "task_id": "INTEGER REFERENCES agent_tasks(id) ON DELETE SET NULL",
            "payload_summary": "TEXT",
            "risk_level": "TEXT NOT NULL DEFAULT 'owner_approval'",
            "approver_user_id": "INTEGER REFERENCES users(id) ON DELETE SET NULL",
            "resolved_at": "TEXT",
            "resolved_by": "INTEGER REFERENCES users(id) ON DELETE SET NULL",
            "resolution_note": "TEXT",
            "expires_at": "TEXT",
            "created_at": "TEXT",
        },
        "platform_events": {
            "event_type": "TEXT",
            "payload_json": "TEXT NOT NULL DEFAULT '{}'",
            "correlation_id": "TEXT",
            "idempotency_key": "TEXT",
        },
        "agent_tasks": {
            "duration_ms": "INTEGER",
            "timeout_seconds": "INTEGER NOT NULL DEFAULT 30",
            "cancellation_requested_at": "TEXT",
        },
        "agent_task_attempts": {
            "duration_ms": "INTEGER",
        },
        "agent_alerts": {
            "acknowledged_by": "INTEGER REFERENCES users(id) ON DELETE SET NULL",
            "resolved_at": "TEXT",
            "resolved_by": "INTEGER REFERENCES users(id) ON DELETE SET NULL",
            "dedupe_key": "TEXT",
        },
        "model_execution_logs": {
            "privacy_class": "TEXT NOT NULL DEFAULT 'INTERNAL'",
            "fallback_reason": "TEXT",
            "structured_output": "INTEGER NOT NULL DEFAULT 1",
        },
        "model_evaluation_runs": {
            "relevance_score": "REAL",
            "action_validity_score": "REAL",
            "hallucination_penalty": "REAL",
            "privacy_penalty": "REAL",
            "overall_score": "REAL",
        },
    }.items():
        existing_columns = table_columns(db, table)
        for column, ddl in additions.items():
            if column not in existing_columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    db.execute(
        """
        UPDATE agent_approvals
        SET created_at=COALESCE(NULLIF(created_at, ''), requested_at),
            action_type=COALESCE(action_type, operation_type),
            requested_by_user_id=COALESCE(requested_by_user_id, actor_id),
            resolved_at=COALESCE(resolved_at, decided_at),
            resolution_note=COALESCE(resolution_note, decision_note)
        """
    )
    db.execute("UPDATE platform_events SET event_type=action WHERE event_type IS NULL OR event_type=''")
    db.execute("CREATE INDEX IF NOT EXISTS idx_agent_approvals_status ON agent_approvals(status, requested_at)")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_platform_events_idempotency ON platform_events(idempotency_key) WHERE idempotency_key IS NOT NULL")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_alerts_dedupe ON agent_alerts(dedupe_key) WHERE dedupe_key IS NOT NULL AND status='active'")
    db.execute("CREATE INDEX IF NOT EXISTS idx_model_exec_logs_privacy ON model_execution_logs(privacy_class, created_at)")
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES ('m8_agent_platform_v1', ?)",
        (now_iso(),),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES ('m8_1_local_ai_runtime_v1', ?)",
        (now_iso(),),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES ('m8_2_model_evaluation_lab_v1', ?)",
        (now_iso(),),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES ('m9_slm_scorecard_v1', ?)",
        (now_iso(),),
    )
    # Milestone 10: Connected Care, Context Engine, Care Graph & Fulfilment
    for table, additions in {
        "provider_profiles": {
            "digitalization_level": "INTEGER NOT NULL DEFAULT 1",
            # These fields are provider configuration, not product defaults.
            # NULL means the provider has not supplied the value yet.
            "delivery_available": "INTEGER",
            "pickup_available": "INTEGER",
            "operating_hours": "TEXT",
            "delivery_radius_km": "REAL",
            "delivery_fee_base_inr": "REAL",
            "data_mode": "TEXT NOT NULL DEFAULT 'LIVE'",
        },
        "inventory_observations": {
            "price_available": "INTEGER NOT NULL DEFAULT 1",
        },
        "diagnostic_offers": {
            "data_mode": "TEXT NOT NULL DEFAULT 'LIVE'",
            "observed_at": "TEXT",
        },
        "diagnostic_catalog": {
            "aliases_json": "TEXT NOT NULL DEFAULT '[]'",
            "panel_name": "TEXT",
        },
        "medicine_orders": {
            "plan_id": "INTEGER REFERENCES fulfilment_plans(id) ON DELETE SET NULL",
            "prescription_id": "INTEGER REFERENCES prescriptions(id) ON DELETE SET NULL",
            "order_uid": "TEXT",
            "total_amount_inr": "REAL",
            "payment_status": "TEXT NOT NULL DEFAULT 'cash_on_delivery'",
            "acknowledgement_status": "TEXT NOT NULL DEFAULT 'pending'",
            "acknowledged_at": "TEXT",
            "idempotency_key": "TEXT",
            "tracking_status": "TEXT NOT NULL DEFAULT 'SUBMITTED'",
            "data_mode": "TEXT NOT NULL DEFAULT 'LIVE'",
            "updated_at": "TEXT",
        },
    }.items():
        existing_columns = table_columns(db, table)
        for column, ddl in additions.items():
            if column not in existing_columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    db.execute("UPDATE diagnostic_offers SET observed_at=created_at WHERE observed_at IS NULL OR observed_at=''")

    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS consent_grants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            grantee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            purpose TEXT NOT NULL,
            scopes_json TEXT NOT NULL DEFAULT '["prescriptions","delivery_address"]',
            status TEXT NOT NULL DEFAULT 'active',
            revoked_at TEXT,
            expires_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_consent_grants_grantee ON consent_grants(grantee_id, status, revoked_at);
        CREATE INDEX IF NOT EXISTS idx_consent_grants_subject ON consent_grants(subject_id, status, revoked_at);

        CREATE TABLE IF NOT EXISTS medication_skus (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku_code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            generic_name TEXT,
            form TEXT NOT NULL DEFAULT 'tablet',
            strength TEXT,
            pack_size INTEGER NOT NULL DEFAULT 1,
            pack_unit TEXT NOT NULL DEFAULT 'tablets',
            manufacturer TEXT,
            mrp_inr REAL NOT NULL,
            rx_required INTEGER NOT NULL DEFAULT 1,
            category TEXT,
            search_keywords TEXT,
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_medication_skus_name ON medication_skus(name);
        CREATE INDEX IF NOT EXISTS idx_medication_skus_generic ON medication_skus(generic_name);

        CREATE TABLE IF NOT EXISTS prescriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prescription_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            prescriber_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            prescriber_name TEXT NOT NULL,
            record_id INTEGER REFERENCES medical_records(id) ON DELETE SET NULL,
            issue_date TEXT NOT NULL,
            diagnosis_notes TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_prescriptions_patient ON prescriptions(patient_id, status);

        CREATE TABLE IF NOT EXISTS prescription_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prescription_id INTEGER NOT NULL REFERENCES prescriptions(id) ON DELETE CASCADE,
            medicine_name TEXT NOT NULL,
            salt_composition TEXT,
            dosage TEXT,
            form TEXT NOT NULL DEFAULT 'tablet',
            frequency TEXT,
            duration TEXT,
            quantity_prescribed INTEGER NOT NULL DEFAULT 1,
            quantity_unit TEXT NOT NULL DEFAULT 'tablets',
            instructions TEXT,
            rx_required INTEGER NOT NULL DEFAULT 1,
            extraction_confidence REAL NOT NULL DEFAULT 1.0,
            review_status TEXT NOT NULL DEFAULT 'verified',
            sku_id INTEGER REFERENCES medication_skus(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_prescription_items_presc ON prescription_items(prescription_id);

        CREATE TABLE IF NOT EXISTS inventory_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pharmacy_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            sku_id INTEGER NOT NULL REFERENCES medication_skus(id) ON DELETE CASCADE,
            stock_status TEXT NOT NULL DEFAULT 'CONFIRMED',
            quantity_available INTEGER NOT NULL DEFAULT 0,
            price_inr REAL NOT NULL,
            price_available INTEGER NOT NULL DEFAULT 1,
            discount_percent REAL NOT NULL DEFAULT 0.0,
            source TEXT NOT NULL DEFAULT 'pharmacy_manual',
            observed_at TEXT NOT NULL,
            expires_at TEXT,
            freshness_label TEXT,
            notes TEXT,
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(pharmacy_id, sku_id, data_mode)
        );
        CREATE INDEX IF NOT EXISTS idx_inventory_pharmacy ON inventory_observations(pharmacy_id);
        CREATE INDEX IF NOT EXISTS idx_inventory_sku ON inventory_observations(sku_id, stock_status);

        CREATE TABLE IF NOT EXISTS fulfilment_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            prescription_id INTEGER REFERENCES prescriptions(id) ON DELETE SET NULL,
            strategy_type TEXT NOT NULL,
            strategy_name TEXT NOT NULL,
            coverage_ratio TEXT NOT NULL DEFAULT '4 of 4',
            item_total_inr REAL NOT NULL,
            delivery_fee_inr REAL NOT NULL DEFAULT 0.0,
            total_inr REAL NOT NULL,
            distance_km REAL,
            distance_summary TEXT,
            deliveries_count INTEGER NOT NULL DEFAULT 1,
            freshness_summary TEXT,
            overall_status TEXT NOT NULL DEFAULT 'CONFIRMED',
            why_explanation TEXT NOT NULL,
            plan_hash TEXT NOT NULL,
            confirmed_by_user INTEGER NOT NULL DEFAULT 0,
            confirmed_at TEXT,
            status TEXT NOT NULL DEFAULT 'staged',
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fulfilment_plans_patient ON fulfilment_plans(patient_id, status);

        CREATE TABLE IF NOT EXISTS fulfilment_plan_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL REFERENCES fulfilment_plans(id) ON DELETE CASCADE,
            prescription_item_id INTEGER REFERENCES prescription_items(id) ON DELETE SET NULL,
            sku_id INTEGER NOT NULL REFERENCES medication_skus(id) ON DELETE CASCADE,
            pharmacy_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            quantity INTEGER NOT NULL DEFAULT 1,
            unit_price_inr REAL NOT NULL,
            total_price_inr REAL NOT NULL,
            stock_status TEXT NOT NULL DEFAULT 'CONFIRMED',
            stock_freshness TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_fulfilment_plan_items_plan ON fulfilment_plan_items(plan_id);

        CREATE TABLE IF NOT EXISTS order_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES medicine_orders(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            event_status TEXT NOT NULL,
            message TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'system',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_order_events_order ON order_events(order_id);

        CREATE TABLE IF NOT EXISTS diagnostic_catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT,
            description TEXT,
            fasting_required INTEGER NOT NULL DEFAULT 0,
            sample_type TEXT NOT NULL DEFAULT 'blood',
            tat_hours INTEGER NOT NULL DEFAULT 24,
            standard_price_inr REAL NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS diagnostic_offers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lab_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            test_id INTEGER NOT NULL REFERENCES diagnostic_catalog(id) ON DELETE CASCADE,
            price_inr REAL NOT NULL,
            home_collection_available INTEGER NOT NULL DEFAULT 1,
            home_collection_fee_inr REAL NOT NULL DEFAULT 0.0,
            verified INTEGER NOT NULL DEFAULT 1,
            data_mode TEXT NOT NULL DEFAULT 'LIVE',
            created_at TEXT NOT NULL,
            UNIQUE(lab_id, test_id, data_mode)
        );

        CREATE TABLE IF NOT EXISTS diagnostic_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            booked_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            lab_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            test_id INTEGER NOT NULL REFERENCES diagnostic_catalog(id) ON DELETE CASCADE,
            collection_type TEXT NOT NULL DEFAULT 'home_collection',
            scheduled_date TEXT NOT NULL,
            slot_time TEXT,
            address TEXT,
            status TEXT NOT NULL DEFAULT 'requested',
            report_record_id INTEGER REFERENCES medical_records(id) ON DELETE SET NULL,
            price_inr REAL NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_diagnostic_bookings_patient ON diagnostic_bookings(patient_id, status);

        CREATE TABLE IF NOT EXISTS verified_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            interaction_type TEXT NOT NULL,
            interaction_id TEXT NOT NULL,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            comment TEXT,
            is_verified INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE(interaction_type, interaction_id)
        );
        CREATE INDEX IF NOT EXISTS idx_verified_reviews_provider ON verified_reviews(provider_id);
        """
    )
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS provider_verification_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_profile_id INTEGER NOT NULL REFERENCES provider_profiles(id) ON DELETE CASCADE,
            evidence_type TEXT NOT NULL,
            identifier TEXT,
            source_name TEXT NOT NULL,
            source_url TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            notes TEXT,
            submitted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            reviewed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_provider_evidence_profile ON provider_verification_evidence(provider_profile_id, status);

        CREATE TABLE IF NOT EXISTS provider_onboarding_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_profile_id INTEGER NOT NULL REFERENCES provider_profiles(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            status TEXT NOT NULL,
            message TEXT NOT NULL,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_provider_onboarding_events_profile ON provider_onboarding_events(provider_profile_id, created_at);

        CREATE TABLE IF NOT EXISTS provider_network_prospects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prospect_uid TEXT NOT NULL UNIQUE,
            provider_type TEXT NOT NULL,
            organization_name TEXT,
            contact_name TEXT,
            contact_email TEXT,
            contact_phone TEXT,
            state TEXT,
            district TEXT,
            city TEXT,
            source_type TEXT NOT NULL,
            source_reference TEXT,
            linked_pilot_id INTEGER,
            status TEXT NOT NULL DEFAULT 'discovered',
            first_contact_at TEXT,
            last_contact_at TEXT,
            next_action TEXT,
            next_action_due TEXT,
            owner_note TEXT,
            linked_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            linked_provider_profile_id INTEGER REFERENCES provider_profiles(id) ON DELETE SET NULL,
            activated_at TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_provider_network_prospects_status
            ON provider_network_prospects(status, provider_type, updated_at);
        CREATE INDEX IF NOT EXISTS idx_provider_network_prospects_location
            ON provider_network_prospects(state, district, city);
        CREATE INDEX IF NOT EXISTS idx_provider_network_prospects_pilot
            ON provider_network_prospects(linked_pilot_id, status, updated_at);

        CREATE TABLE IF NOT EXISTS data_ingestion_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_uid TEXT NOT NULL UNIQUE,
            source_id TEXT NOT NULL,
            ingestion_type TEXT NOT NULL,
            checksum_sha256 TEXT NOT NULL,
            record_count INTEGER NOT NULL DEFAULT 0,
            accepted_count INTEGER NOT NULL DEFAULT 0,
            rejected_count INTEGER NOT NULL DEFAULT 0,
            dry_run INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'previewed',
            requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            summary_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            completed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS public_healthcare_entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT NOT NULL,
            source_record_id TEXT NOT NULL,
            category TEXT NOT NULL,
            name TEXT NOT NULL,
            specialty TEXT,
            address TEXT,
            city TEXT,
            district TEXT,
            state TEXT,
            postal_code TEXT,
            latitude REAL,
            longitude REAL,
            public_phone TEXT,
            public_email TEXT,
            website TEXT,
            source_trust TEXT NOT NULL DEFAULT 'OFFICIAL_PUBLIC_DATA',
            zendoc_verification_status TEXT NOT NULL DEFAULT 'not_verified',
            booking_connectivity TEXT NOT NULL DEFAULT 'not_connected',
            freshness_at TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(source_id, source_record_id)
        );

        CREATE TABLE IF NOT EXISTS public_entity_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_entity_id INTEGER NOT NULL REFERENCES public_healthcare_entities(id) ON DELETE CASCADE,
            provider_profile_id INTEGER NOT NULL REFERENCES provider_profiles(id) ON DELETE CASCADE,
            claimed_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'pending',
            claimant_note TEXT,
            review_note TEXT,
            reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            reviewed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(public_entity_id, provider_profile_id)
        );
        CREATE INDEX IF NOT EXISTS idx_public_entity_claims_status
            ON public_entity_claims(status, created_at);
        CREATE INDEX IF NOT EXISTS idx_public_entity_claims_profile
            ON public_entity_claims(provider_profile_id, status);

        CREATE TABLE IF NOT EXISTS institution_pilots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pilot_uid TEXT NOT NULL UNIQUE,
            organization_name TEXT NOT NULL,
            organization_type TEXT NOT NULL,
            contact_name TEXT,
            contact_email TEXT,
            contact_phone TEXT,
            state TEXT,
            district TEXT,
            status TEXT NOT NULL DEFAULT 'lead',
            commercial_status TEXT NOT NULL DEFAULT 'none',
            start_date TEXT,
            end_date TEXT,
            target_users INTEGER,
            target_provider_seats INTEGER,
            agreed_features_json TEXT NOT NULL DEFAULT '[]',
            success_metrics_json TEXT NOT NULL DEFAULT '[]',
            next_action TEXT,
            next_action_due TEXT,
            monthly_value_inr REAL,
            notes TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_institution_pilots_status
            ON institution_pilots(status, commercial_status, updated_at);

        CREATE TABLE IF NOT EXISTS institution_pilot_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pilot_id INTEGER NOT NULL REFERENCES institution_pilots(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL,
            status TEXT,
            message TEXT,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_institution_pilot_events
            ON institution_pilot_events(pilot_id, created_at);

        CREATE TABLE IF NOT EXISTS institution_pilot_milestones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pilot_id INTEGER NOT NULL REFERENCES institution_pilots(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            due_date TEXT,
            completed_at TEXT,
            notes TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_institution_pilot_milestones
            ON institution_pilot_milestones(pilot_id, status, due_date);

        CREATE TABLE IF NOT EXISTS institution_pilot_usage_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pilot_id INTEGER NOT NULL REFERENCES institution_pilots(id) ON DELETE CASCADE,
            observed_at TEXT NOT NULL,
            active_users INTEGER,
            active_providers INTEGER,
            healthcare_searches INTEGER,
            completed_handoffs INTEGER,
            api_requests INTEGER,
            source_type TEXT NOT NULL DEFAULT 'owner_entered_observed',
            notes TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_institution_pilot_usage
            ON institution_pilot_usage_snapshots(pilot_id, observed_at);

        CREATE TABLE IF NOT EXISTS business_api_clients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_uid TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            client_type TEXT NOT NULL,
            pilot_id INTEGER REFERENCES institution_pilots(id) ON DELETE SET NULL,
            status TEXT NOT NULL DEFAULT 'active',
            allowed_scopes_json TEXT NOT NULL DEFAULT '[]',
            rate_limit_per_minute INTEGER NOT NULL DEFAULT 60,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_business_api_clients_status
            ON business_api_clients(status, updated_at);

        CREATE TABLE IF NOT EXISTS business_api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_id INTEGER NOT NULL REFERENCES business_api_clients(id) ON DELETE CASCADE,
            key_prefix TEXT NOT NULL,
            key_hash TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'active',
            expires_at TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            revoked_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_business_api_keys_client
            ON business_api_keys(client_id, status);

        CREATE TABLE IF NOT EXISTS business_api_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_id INTEGER NOT NULL REFERENCES business_api_clients(id) ON DELETE CASCADE,
            key_id INTEGER REFERENCES business_api_keys(id) ON DELETE SET NULL,
            endpoint TEXT NOT NULL,
            method TEXT NOT NULL,
            status_code INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_business_api_usage_client_time
            ON business_api_usage(client_id, created_at);

        CREATE TABLE IF NOT EXISTS partner_booking_handoffs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            handoff_uid TEXT NOT NULL UNIQUE,
            client_id INTEGER NOT NULL REFERENCES business_api_clients(id) ON DELETE CASCADE,
            provider_profile_id INTEGER NOT NULL REFERENCES provider_profiles(id) ON DELETE CASCADE,
            partner_reference TEXT NOT NULL,
            requested_for TEXT NOT NULL,
            contact_reference TEXT,
            status TEXT NOT NULL DEFAULT 'received',
            status_note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(client_id, partner_reference)
        );
        CREATE INDEX IF NOT EXISTS idx_partner_booking_handoffs_client
            ON partner_booking_handoffs(client_id, status, created_at);
        CREATE INDEX IF NOT EXISTS idx_partner_booking_handoffs_provider
            ON partner_booking_handoffs(provider_profile_id, requested_for, status);

        CREATE TABLE IF NOT EXISTS partner_slot_holds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_id INTEGER NOT NULL REFERENCES business_api_clients(id) ON DELETE CASCADE,
            provider_profile_id INTEGER NOT NULL REFERENCES provider_profiles(id) ON DELETE CASCADE,
            slot_key TEXT NOT NULL,
            handoff_id INTEGER REFERENCES partner_booking_handoffs(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'active',
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(provider_profile_id, slot_key)
        );
        CREATE INDEX IF NOT EXISTS idx_partner_slot_holds_active
            ON partner_slot_holds(provider_profile_id, status, expires_at);

        CREATE TABLE IF NOT EXISTS partner_api_audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_id INTEGER REFERENCES business_api_clients(id) ON DELETE SET NULL,
            key_id INTEGER REFERENCES business_api_keys(id) ON DELETE SET NULL,
            actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            actor_type TEXT NOT NULL,
            event_type TEXT NOT NULL,
            entity_type TEXT,
            entity_id TEXT,
            endpoint TEXT,
            outcome TEXT NOT NULL DEFAULT 'success',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_partner_api_audit_client
            ON partner_api_audit_events(client_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_partner_api_audit_event
            ON partner_api_audit_events(event_type, created_at);

        CREATE TABLE IF NOT EXISTS data_refresh_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT NOT NULL,
            priority TEXT NOT NULL,
            reason_code TEXT NOT NULL,
            ingestion_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            linked_batch_id INTEGER REFERENCES data_ingestion_batches(id) ON DELETE SET NULL,
            owner_note TEXT,
            blocked_reason TEXT,
            requested_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_data_refresh_tasks_source
            ON data_refresh_tasks(source_id, status, updated_at);
        CREATE INDEX IF NOT EXISTS idx_data_refresh_tasks_priority
            ON data_refresh_tasks(priority, status, requested_at);

        CREATE TABLE IF NOT EXISTS startup_financial_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_uid TEXT NOT NULL UNIQUE,
            entry_date TEXT NOT NULL,
            entry_type TEXT NOT NULL,
            category TEXT NOT NULL,
            amount_inr REAL NOT NULL,
            recurring INTEGER NOT NULL DEFAULT 0,
            description TEXT,
            source_ref TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_startup_financial_entries_date
            ON startup_financial_entries(entry_date, entry_type, recurring);

        CREATE TABLE IF NOT EXISTS startup_financial_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_month TEXT NOT NULL UNIQUE,
            cash_balance_inr REAL,
            notes TEXT,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS care_journeys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            journey_uid TEXT NOT NULL UNIQUE,
            patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            state TEXT NOT NULL DEFAULT 'NEW',
            next_safe_action TEXT NOT NULL,
            blocked_reason TEXT,
            required_actor TEXT,
            required_consent TEXT,
            provenance_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_care_journeys_patient ON care_journeys(patient_id, status, updated_at);

        CREATE TABLE IF NOT EXISTS care_journey_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            journey_id INTEGER NOT NULL REFERENCES care_journeys(id) ON DELETE CASCADE,
            previous_state TEXT NOT NULL,
            state TEXT NOT NULL,
            reason TEXT NOT NULL,
            actor_type TEXT NOT NULL,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            provenance_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_care_journey_events_journey ON care_journey_events(journey_id, id);

        CREATE TABLE IF NOT EXISTS geography_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_uid TEXT NOT NULL UNIQUE,
            node_type TEXT NOT NULL,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            parent_id INTEGER REFERENCES geography_nodes(id) ON DELETE CASCADE,
            latitude REAL,
            longitude REAL,
            source TEXT NOT NULL,
            source_ref TEXT,
            verified INTEGER NOT NULL DEFAULT 0,
            freshness_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(node_type, normalized_name, parent_id)
        );
        CREATE INDEX IF NOT EXISTS idx_geography_nodes_parent ON geography_nodes(parent_id, node_type);
        CREATE INDEX IF NOT EXISTS idx_geography_nodes_name ON geography_nodes(normalized_name, node_type);

        CREATE TABLE IF NOT EXISTS product_analytics_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            event_type TEXT NOT NULL,
            category TEXT,
            geography_node_id INTEGER REFERENCES geography_nodes(id) ON DELETE SET NULL,
            location_hash TEXT,
            result_count INTEGER NOT NULL DEFAULT 0,
            useful_result INTEGER NOT NULL DEFAULT 0,
            source_tiers_json TEXT NOT NULL DEFAULT '{}',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_product_analytics_event_time
            ON product_analytics_events(event_type, created_at);
        CREATE INDEX IF NOT EXISTS idx_product_analytics_user_time
            ON product_analytics_events(user_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_product_analytics_geography_time
            ON product_analytics_events(geography_node_id, created_at);

        CREATE TABLE IF NOT EXISTS product_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            analytics_event_id INTEGER NOT NULL REFERENCES product_analytics_events(id) ON DELETE CASCADE,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            helpful INTEGER NOT NULL,
            reason_code TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(analytics_event_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_product_feedback_event
            ON product_feedback(analytics_event_id);
        CREATE INDEX IF NOT EXISTS idx_product_feedback_created
            ON product_feedback(created_at);

        CREATE TABLE IF NOT EXISTS geography_import_regions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            country_code TEXT NOT NULL,
            region_level TEXT NOT NULL,
            region_code TEXT NOT NULL,
            slug TEXT NOT NULL,
            name TEXT NOT NULL,
            aliases_json TEXT NOT NULL DEFAULT '[]',
            source TEXT NOT NULL,
            source_ref TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(country_code, region_level, region_code),
            UNIQUE(country_code, region_level, slug)
        );
        CREATE INDEX IF NOT EXISTS idx_geography_import_regions_country
            ON geography_import_regions(country_code, region_level, active);

        CREATE TABLE IF NOT EXISTS geography_entity_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            geography_node_id INTEGER NOT NULL REFERENCES geography_nodes(id) ON DELETE CASCADE,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            source TEXT NOT NULL,
            verification_state TEXT NOT NULL DEFAULT 'EXTERNAL_UNVERIFIED',
            freshness_at TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(geography_node_id, entity_type, entity_id, source)
        );
        CREATE INDEX IF NOT EXISTS idx_geography_entity_node ON geography_entity_links(geography_node_id, entity_type);
        CREATE INDEX IF NOT EXISTS idx_geography_entity_entity ON geography_entity_links(entity_type, entity_id);

        CREATE TABLE IF NOT EXISTS geography_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_node_id INTEGER NOT NULL REFERENCES geography_nodes(id) ON DELETE CASCADE,
            to_node_id INTEGER NOT NULL REFERENCES geography_nodes(id) ON DELETE CASCADE,
            relationship_type TEXT NOT NULL,
            source TEXT NOT NULL,
            source_ref TEXT,
            freshness_at TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(from_node_id, to_node_id, relationship_type, source)
        );
        CREATE INDEX IF NOT EXISTS idx_geography_relationship_from
            ON geography_relationships(from_node_id, relationship_type);
        CREATE INDEX IF NOT EXISTS idx_geography_relationship_to
            ON geography_relationships(to_node_id, relationship_type);
        """
    )
    # Compatibility for the brief pre-release shared-rate-limit schema that
    # used the SQL keyword "window". SQLite may contain that local table even
    # though PostgreSQL rejected it. Rename it additively before application
    # queries use the portable window_id column.
    rate_columns = table_columns(db, "api_rate_limit_buckets")
    if "window" in rate_columns and "window_id" not in rate_columns:
        db.execute("ALTER TABLE api_rate_limit_buckets RENAME COLUMN window TO window_id")
        db.commit()

    # Post-submission provider organization / multi-tenant security.
    # Existing free-text provider_profiles.organization values are intentionally
    # NOT auto-promoted into trusted organization memberships.
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS provider_organizations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_uid TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            organization_type TEXT NOT NULL,
            owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            verification_status TEXT NOT NULL DEFAULT 'pending',
            active INTEGER NOT NULL DEFAULT 1,
            address TEXT,
            city TEXT,
            state TEXT,
            postal_code TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_provider_org_owner
            ON provider_organizations(owner_user_id, active);
        CREATE INDEX IF NOT EXISTS idx_provider_org_verification
            ON provider_organizations(verification_status, active);

        CREATE TABLE IF NOT EXISTS organization_memberships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL REFERENCES provider_organizations(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            membership_role TEXT NOT NULL DEFAULT 'member',
            status TEXT NOT NULL DEFAULT 'pending',
            requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            approved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(organization_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_org_memberships_user
            ON organization_memberships(user_id, status);
        CREATE INDEX IF NOT EXISTS idx_org_memberships_org
            ON organization_memberships(organization_id, status, membership_role);

        CREATE TABLE IF NOT EXISTS organization_locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL REFERENCES provider_organizations(id) ON DELETE CASCADE,
            location_uid TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            location_type TEXT NOT NULL DEFAULT 'branch',
            address TEXT,
            city TEXT,
            state TEXT,
            postal_code TEXT,
            latitude REAL,
            longitude REAL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_org_locations_org
            ON organization_locations(organization_id, active);
        """
    )
    for table, additions in {
        "provider_profiles": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "staff_profiles": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "staff_tasks": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
        },
    }.items():
        existing_columns = table_columns(db, table)
        for column, ddl in additions.items():
            if column not in existing_columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_provider_profiles_org ON provider_profiles(organization_id)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_staff_profiles_org ON staff_profiles(organization_id)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_staff_tasks_org ON staff_tasks(organization_id, status)"
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_provider_tenancy_v1", now_iso()),
    )

    # Provider resource tenancy. Operational resources retain legacy NULL
    # tenant fields when they predate verified organization binding.
    for table, additions in {
        "appointments": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "provider_schedules": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "inventory_observations": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "medicine_orders": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "diagnostic_offers": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "diagnostic_bookings": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "consultation_requests": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
        "consultation_rooms": {
            "organization_id": "INTEGER REFERENCES provider_organizations(id) ON DELETE SET NULL",
            "organization_location_id": "INTEGER REFERENCES organization_locations(id) ON DELETE SET NULL",
        },
    }.items():
        existing_columns = table_columns(db, table)
        for column, ddl in additions.items():
            if column not in existing_columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    for table in (
        "appointments",
        "provider_schedules",
        "inventory_observations",
        "medicine_orders",
        "diagnostic_offers",
        "diagnostic_bookings",
        "consultation_requests",
        "consultation_rooms",
    ):
        db.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_org ON {table}(organization_id)")
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_provider_resource_tenancy_v1", now_iso()),
    )

    # Concurrency-safe slot claims. This is additive and does not require
    # historical appointment rows to be unique.
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS appointment_slot_claims (
            provider_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            slot_key TEXT NOT NULL,
            appointment_id INTEGER UNIQUE REFERENCES appointments(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            PRIMARY KEY (provider_id, slot_key)
        );
        CREATE INDEX IF NOT EXISTS idx_appointment_slot_claims_appointment
            ON appointment_slot_claims(appointment_id);
        """
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_concurrency_v1", now_iso()),
    )

    # Nullable request fingerprints protect new retry-sensitive writes
    # without requiring historical rows to be deduplicated.
    for table, additions in {
        "consultation_requests": {
            "request_fingerprint": "TEXT",
        },
        "diagnostic_bookings": {
            "request_fingerprint": "TEXT",
        },
    }.items():
        existing_columns = table_columns(db, table)
        for column, ddl in additions.items():
            if column not in existing_columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_consultation_request_fingerprint "
        "ON consultation_requests(request_fingerprint) WHERE request_fingerprint IS NOT NULL"
    )
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_diagnostic_booking_fingerprint "
        "ON diagnostic_bookings(request_fingerprint) WHERE request_fingerprint IS NOT NULL"
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_request_fingerprints_v1", now_iso()),
    )

    # Batch 1 Connected Care: optional diagnostic booking links to appointments and consultations.
    for column, ddl in {
        "appointment_id": "INTEGER REFERENCES appointments(id) ON DELETE SET NULL",
        "consultation_id": "INTEGER REFERENCES consultation_requests(id) ON DELETE SET NULL",
    }.items():
        if column not in table_columns(db, "diagnostic_bookings"):
            db.execute(f"ALTER TABLE diagnostic_bookings ADD COLUMN {column} {ddl}")
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_diagnostic_bookings_appointment "
        "ON diagnostic_bookings(appointment_id)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_diagnostic_bookings_consultation "
        "ON diagnostic_bookings(consultation_id)"
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("connected_care_diagnostic_links_v1", now_iso()),
    )

    # Production observability: metadata-only request and integration health.
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS request_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            correlation_id TEXT NOT NULL,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            actor_role TEXT,
            method TEXT NOT NULL,
            route_pattern TEXT NOT NULL,
            status_code INTEGER NOT NULL,
            duration_ms INTEGER NOT NULL,
            error_class TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_request_observations_created
            ON request_observations(created_at);
        CREATE INDEX IF NOT EXISTS idx_request_observations_status
            ON request_observations(status_code, created_at);
        CREATE INDEX IF NOT EXISTS idx_request_observations_route
            ON request_observations(route_pattern, created_at);

        CREATE TABLE IF NOT EXISTS integration_health_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            integration_key TEXT NOT NULL,
            status TEXT NOT NULL,
            latency_ms INTEGER,
            detail TEXT,
            checked_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_integration_health_key
            ON integration_health_checks(integration_key, checked_at);
        """
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_observability_v1", now_iso()),
    )

    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_geography_v1", now_iso()),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_care_journey_v1", now_iso()),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_official_ingestion_v1", now_iso()),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("post_submission_provider_onboarding_v1", now_iso()),
    )

    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        (MILESTONE83_MIGRATION_VERSION, now_iso()),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        (MILESTONE_CONNECTED_CARE_VERSION, now_iso()),
    )

    # Production readiness: invitation-only beta registration
    beta_table_exists = "beta_invitations" in (
        {row["name"] for row in db.execute("SELECT table_name AS name FROM information_schema.tables WHERE table_schema=current_schema()").fetchall()}
        if getattr(db, "dialect", "sqlite") == "postgresql"
        else {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    )
    if not beta_table_exists:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS beta_invitations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token_hash TEXT NOT NULL UNIQUE,
                email TEXT,
                email_normalized TEXT,
                role TEXT NOT NULL DEFAULT 'patient',
                notes TEXT,
                invited_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                expires_at TEXT NOT NULL,
                redeemed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                redeemed_at TEXT,
                revoked_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_beta_invitations_token_hash ON beta_invitations(token_hash)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_beta_invitations_email ON beta_invitations(email_normalized)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_beta_invitations_expiry ON beta_invitations(expires_at, redeemed_at, revoked_at)")
    else:
        beta_cols = table_columns(db, "beta_invitations")
        if "token_hash" not in beta_cols:
            db.execute("ALTER TABLE beta_invitations ADD COLUMN token_hash TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_beta_invitations_token_hash ON beta_invitations(token_hash)")
        if "email_normalized" not in beta_cols:
            db.execute("ALTER TABLE beta_invitations ADD COLUMN email_normalized TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS idx_beta_invitations_email ON beta_invitations(email_normalized)")
        if "role" not in beta_cols:
            db.execute("ALTER TABLE beta_invitations ADD COLUMN role TEXT NOT NULL DEFAULT 'patient'")
        if "invited_by" not in beta_cols:
            db.execute("ALTER TABLE beta_invitations ADD COLUMN invited_by INTEGER REFERENCES users(id) ON DELETE SET NULL")
        if "redeemed_by" not in beta_cols:
            db.execute("ALTER TABLE beta_invitations ADD COLUMN redeemed_by INTEGER REFERENCES users(id) ON DELETE SET NULL")
        if "redeemed_at" not in beta_cols:
            db.execute("ALTER TABLE beta_invitations ADD COLUMN redeemed_at TEXT")
        if "revoked_at" not in beta_cols:
            db.execute("ALTER TABLE beta_invitations ADD COLUMN revoked_at TEXT")

    db.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        ("production_readiness_beta_invitations_v1", now_iso()),
    )

    db.commit()


def repair_normalized_email_index(db):
    rows = db.execute("SELECT id, email, active, created_at FROM users ORDER BY id ASC").fetchall()
    groups = {}
    for row in rows:
        normalized = unicodedata.normalize("NFKC", str(row["email"] or "")).strip().casefold()
        if not normalized:
            continue
        groups.setdefault(normalized, []).append(row)
    now = now_iso()
    for normalized, items in groups.items():
        primary = sorted(items, key=lambda row: (0 if row["active"] else 1, row["id"]))[0]
        duplicate_ids = [row["id"] for row in items if row["id"] != primary["id"]]
        db.execute(
            """
            UPDATE users
            SET email_normalized=?, duplicate_of_user_id=NULL, duplicate_detected_at=NULL
            WHERE id=?
            """,
            (normalized, primary["id"]),
        )
        for duplicate_id in duplicate_ids:
            db.execute(
                """
                UPDATE users
                SET email_normalized=NULL, duplicate_of_user_id=?, duplicate_detected_at=COALESCE(duplicate_detected_at, ?)
                WHERE id=?
                """,
                (primary["id"], now, duplicate_id),
            )
        if duplicate_ids:
            db.execute(
                """
                INSERT INTO duplicate_account_groups
                (email_normalized, primary_user_id, duplicate_user_ids, status, notes, created_at, updated_at)
                VALUES (?, ?, ?, 'needs_review', ?, ?, ?)
                ON CONFLICT(email_normalized) DO UPDATE SET
                    primary_user_id=excluded.primary_user_id,
                    duplicate_user_ids=excluded.duplicate_user_ids,
                    updated_at=excluded.updated_at
                """,
                (
                    normalized,
                    primary["id"],
                    json.dumps(duplicate_ids),
                    "Automatically detected during normalized-email repair; no accounts were deleted.",
                    now,
                    now,
                ),
            )


def _legacy_admin_non_privileged_role(db, user_id):
    """Return a deterministic pre-Admin role only when account metadata proves it."""
    provider = db.execute(
        "SELECT provider_type FROM provider_profiles WHERE user_id=?",
        (user_id,),
    ).fetchone()
    if provider and provider["provider_type"] in {"doctor", "hospital", "pharmacy"}:
        return provider["provider_type"], "restored_provider_profile_role"
    return LEGACY_ADMIN_FALLBACK_ROLE, "fallback_no_reliable_role_metadata"


def _owner_identity_matches(row, owner_email, normalize_email):
    return owner_email in {
        normalize_email(row["email"]),
        normalize_email(row["email_normalized"]),
    }


def _create_single_admin_index(db):
    # This is deliberately called only after legacy rows have been reconciled.
    db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_users_single_admin
        ON users((CASE WHEN role='admin' THEN 1 END))
        WHERE role='admin'
        """
    )


def seed_admin():
    """Bootstrap the owner and reconcile only legacy multi-Admin databases."""
    from .auth import normalize_email
    from .config import ConfigError

    db = get_db()
    owner_email = normalize_email(current_app.config.get("ADMIN_EMAIL"))
    owner_password = current_app.config.get("ADMIN_PASSWORD")
    users = db.execute(
        "SELECT id, email, email_normalized, role FROM users ORDER BY id"
    ).fetchall()
    admin_rows = [row for row in users if row["role"] == "admin"]

    if not owner_email:
        if admin_rows:
            raise ConfigError(
                "Owner integrity violation: ZENDOC_ADMIN_EMAIL is required because Admin account data exists; "
                "no owner was selected automatically."
            )
        return

    owner_matches = [
        row for row in users if _owner_identity_matches(row, owner_email, normalize_email)
    ]
    if len(owner_matches) > 1:
        raise ConfigError(
            "Owner integrity violation: ZENDOC_ADMIN_EMAIL matches more than one normalized account; "
            "owner identity is ambiguous and no account was selected or merged."
        )

    if len(admin_rows) > 1:
        if not owner_matches or owner_matches[0]["role"] != "admin":
            raise ConfigError(
                "Owner integrity violation: ZENDOC_ADMIN_EMAIL does not match any legacy Admin account; "
                "configure the legitimate owner explicitly before retrying."
            )

        owner = owner_matches[0]
        now = now_iso()
        try:
            db.execute("BEGIN IMMEDIATE")
            for legacy_admin in admin_rows:
                if legacy_admin["id"] == owner["id"]:
                    continue
                new_role, role_source = _legacy_admin_non_privileged_role(db, legacy_admin["id"])
                db.execute(
                    "UPDATE users SET role=?, updated_at=? WHERE id=? AND role='admin'",
                    (new_role, now, legacy_admin["id"]),
                )
                db.execute(
                    """
                    INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, created_at)
                    VALUES (?, ?, 'user', ?, ?)
                    """,
                    (
                        owner["id"],
                        f"security.legacy_admin_demoted.admin_to_{new_role}.{role_source}",
                        str(legacy_admin["id"]),
                        now,
                    ),
                )

            db.execute(
                "UPDATE users SET verified=1, active=1, email_normalized=?, updated_at=? WHERE id=?",
                (owner_email, now, owner["id"]),
            )
            remaining_admins = db.execute(
                "SELECT id FROM users WHERE role='admin' ORDER BY id"
            ).fetchall()
            if [row["id"] for row in remaining_admins] != [owner["id"]]:
                raise ConfigError(
                    "Owner integrity violation: legacy Admin reconciliation did not produce exactly the configured owner."
                )
            _create_single_admin_index(db)
            db.execute(
                "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (LEGACY_ADMIN_RECONCILIATION_VERSION, now),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return

    if admin_rows:
        if not owner_matches or owner_matches[0]["id"] != admin_rows[0]["id"]:
            raise ConfigError(
                "Owner integrity violation: configured owner does not match the existing Admin account."
            )
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE users SET verified=1, active=1, email_normalized=? WHERE id=?",
                (owner_email, admin_rows[0]["id"]),
            )
            _create_single_admin_index(db)
            db.commit()
        except Exception:
            db.rollback()
            raise
        return

    if owner_matches:
        raise ConfigError(
            "Owner bootstrap refused: the configured Admin email belongs to a non-Admin account. "
            "Choose a new owner email or resolve the account collision server-side."
        )
    if not owner_password:
        raise ConfigError("ZENDOC_ADMIN_PASSWORD is required to create the configured owner account.")

    now = now_iso()
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """
            INSERT INTO users (name, email, email_normalized, password_hash, role, verified, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'admin', 1, ?, ?)
            """,
            (
                "ZENDOC Admin",
                owner_email,
                owner_email,
                generate_password_hash(owner_password),
                now,
                now,
            ),
        )
        _create_single_admin_index(db)
        db.commit()
    except Exception:
        db.rollback()
        raise


def _seed_exercises_safe():
    """Seed the exercise library.  Imported here to avoid circular imports."""
    try:
        from .exercise_library import seed_exercises
        seed_exercises()
    except Exception:
        pass  # Exercise seeding failure must not block app startup


def _seed_model_evaluation_catalog_safe():
    """Sync fixed M8.2 metadata without making the optional lab startup-critical."""
    try:
        from .model_evaluation import sync_evaluation_catalog
        sync_evaluation_catalog(get_db())
    except Exception:
        pass


def _seed_connected_care_demo_safe(db=None):
    """Seed baseline medication SKUs and diagnostic catalog."""
    try:
        db = db or get_db()
        now = now_iso()
        skus = [
            ("AML5", "Amlodipine 5 mg", "Amlodipine Besylate", "tablet", "5 mg", 30, "tablets", "Cipla Ltd", 75.0, 1, "Antihypertensive", "amlodipine bp blood pressure hypertension"),
            ("MET500", "Metformin 500 mg", "Metformin Hydrochloride", "tablet", "500 mg", 60, "tablets", "Sun Pharma", 95.0, 1, "Antidiabetic", "metformin sugar diabetes glucose"),
            ("ATO10", "Atorvastatin 10 mg", "Atorvastatin Calcium", "tablet", "10 mg", 30, "tablets", "Torrent Pharma", 185.0, 1, "Lipid-lowering", "atorvastatin cholesterol lipid heart"),
            ("TEL40", "Telmisartan 40 mg", "Telmisartan", "tablet", "40 mg", 30, "tablets", "Lupin Ltd", 220.0, 1, "Antihypertensive", "telmisartan bp hypertension"),
            ("PCM500", "Paracetamol 500 mg", "Paracetamol", "tablet", "500 mg", 10, "tablets", "GSK", 20.0, 0, "Analgesic / Antipyretic", "paracetamol fever headache pain otc"),
            ("AMX500", "Amoxicillin 500 mg", "Amoxicillin Trihydrate", "capsule", "500 mg", 15, "capsules", "Alkem", 120.0, 1, "Antibiotic", "amoxicillin antibiotic infection"),
            ("CTZ10", "Cetirizine 10 mg", "Cetirizine Dihydrochloride", "tablet", "10 mg", 10, "tablets", "Dr Reddy", 35.0, 0, "Antihistamine", "cetirizine allergy cold sneeze otc"),
            ("PAN40", "Pantoprazole 40 mg", "Pantoprazole Sodium", "tablet", "40 mg", 15, "tablets", "Aristo", 110.0, 0, "Antacid / PPI", "pantoprazole acidity gerd reflux otc"),
        ]
        for item in skus:
            db.execute(
                """
                INSERT OR IGNORE INTO medication_skus
                (sku_code, name, generic_name, form, strength, pack_size, pack_unit, manufacturer, mrp_inr, rx_required, category, search_keywords, data_mode, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'LIVE', ?)
                """,
                item + (now,),
            )

        diagnostics = [
            ("CBC", "Complete Blood Count (CBC)", "Hematology", "Checks overall health and screens for anemia, infection, and leukemia.", 0, "blood", 24, 350.0),
            ("FBS", "Fasting Blood Sugar (Glucose)", "Biochemistry", "Measures blood glucose levels after an overnight fast.", 1, "blood", 12, 120.0),
            ("LIPID", "Lipid Profile Comprehensive", "Biochemistry", "Measures total cholesterol, HDL, LDL, VLDL, and triglycerides.", 1, "blood", 24, 650.0),
            ("THYROID", "Thyroid Profile (T3, T4, TSH)", "Endocrinology", "Assesses thyroid gland function and metabolic health.", 0, "blood", 24, 500.0),
            ("HBA1C", "HbA1c (Glycated Hemoglobin)", "Biochemistry", "Average blood sugar levels over the past 2 to 3 months.", 0, "blood", 24, 450.0),
            ("LFT", "Liver Function Test (LFT)", "Biochemistry", "Evaluates hepatic inflammation, jaundice, and protein synthesis.", 1, "blood", 24, 750.0),
            ("KFT", "Kidney Function Test (KFT)", "Biochemistry", "Measures creatinine, urea, BUN, and electrolytes.", 0, "blood", 24, 600.0),
        ]
        for item in diagnostics:
            db.execute(
                """
                INSERT OR IGNORE INTO diagnostic_catalog
                (code, name, category, description, fasting_required, sample_type, tat_hours, standard_price_inr, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                item + (now,),
            )
        db.commit()
    except Exception:
        pass
