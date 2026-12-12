import os
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request, url_for

from .config import load_config, validate_startup_config
from .copilot import copilot_context
from .corporate.routes import bp as corporate_bp
from .corporate.schema import ensure_corporate_schema
from .ai_chat_routes import bp as ai_chat_bp
from .call_signaling import ensure_call_schema
from .call_routes import bp as calls_bp
from .care_action_ledger import ensure_care_action_ledger_schema
from .care_continuity_routes import bp as care_continuity_bp
from .business_routes import bp as business_bp
from .care_os_routes import bp as care_os_bp
from .carefin_cases import ensure_carefin_case_schema
from .carefin_routes import bp as carefin_bp
from .care_journey_routes import bp as care_journey_bp
from .careloop_integration import finish_careloop_request
from .continental_coverage import install_continental_coverage
from .continental_medical_authorities import install_continental_medical_authorities
from .dataset_snapshot_routes import bp as dataset_snapshot_ingestion_bp
from .db import close_db, get_db, init_db
from .connected_care_routes import bp as connected_care_bp
from .document_extraction_routes import bp as document_extraction_bp
from .device_ingestion import bp as device_ingestion_bp, ensure_device_ingestion_schema
from .edgecare_routes import bp as edgecare_bp
from .email_verification import ensure_email_verification_schema
from .ecosystem_routes import bp as ecosystem_bp
from .family_routes import bp as family_bp
from .fitness_routes import bp as fitness_bp
from .geography_routes import bp as geography_graph_bp
from .global_data_routes import bp as global_data_bp
from .global_data_schema import ensure_global_data_schema
from .global_medical_authorities import install_global_medical_authorities
from .global_registry_install import install_global_public_sources
from .health_access import ensure_consent_schema
from .health_hub_routes import bp as health_hub_bp
from .identity_verification import ensure_identity_verification_schema
from .identity_verification_routes import bp as identity_verification_bp
from .integration_routes import bp as integration_readiness_bp
from .interoperability_routes import bp as interoperability_bp
from .health_shop import ensure_health_shop_schema
from .health_shop_routes import bp as health_shop_bp
from .health_social import ensure_health_social_schema
from .health_social_routes import bp as health_social_bp
from .hospital_bed_routes import bp as hospital_bed_bp
from .hospital_bed_board import ensure_hospital_bed_schema
from .health_routes import bp as health_memory_bp
from .india_care_rail import bp as india_care_rail_bp
from .knowledge_routes import bp as medical_knowledge_bp
from .language_routes import bp as language_bp
from .medical_knowledge_documents import ensure_medical_knowledge_document_schema
from .medical_knowledge_registry import MEDICAL_KNOWLEDGE_SOURCES
from .medical_rag_ingestion import ensure_medical_rag_schema
from .milestone7_routes import bp as milestone7_bp
from .mental_wellness import ensure_mental_wellness_schema
from .mental_wellness_routes import bp as mental_wellness_bp
from .milestone8_routes import bp as milestone8_bp
from .milestone82_routes import bp as milestone82_bp
from .nutrition_routes import bp as nutrition_intelligence_bp
from .neo_analytics_routes import bp as neo_analytics_bp
from .operational_fulfilment import (
    bp as operational_fulfilment_bp,
    ensure_operational_fulfilment_schema,
    finish_operational_careloop_request,
)
from .operational_fulfilment_release import bp as operational_fulfilment_release_bp
from .operational_fulfilment_ui import bp as operational_fulfilment_ui_bp
from .organization_routes import bp as provider_organizations_bp
from .organization_health_routes import bp as organization_health_bp
from .organization_health_service import ensure_organization_health_schema
from .personal_baseline_routes import bp as personal_health_baseline_bp
from .pilot_operations import ensure_pilot_operations_schema
from .pilot_operations_routes import bp as pilot_operations_bp
from .policy_acceptance import ensure_policy_acceptance_schema
from .payments import ensure_payment_schema
from .payment_routes import bp as payments_bp
from .pharmacy_order_routes import bp as pharmacy_order_ops_bp
from .preventive_care import ensure_preventive_care_schema
from .preventive_care_routes import bp as preventive_care_bp
from .public_ingestion_routes import bp as public_ingestion_bp
from .provider_onboarding_routes import bp as provider_onboarding_bp
from .provider_service import PROVIDER_ROLES, get_provider_profile_for_user
from .provider_invitation import ensure_provider_invitation_schema
from .public_launch_routes import bp as public_launch_bp
from .release_health_routes import bp as release_health_bp
from .referral_routes import bp as referrals_bp
from .workforce_incident_routes import bp as workforce_incidents_bp
from .local_controller_routes import bp as local_controller_bp
from .referral_service import ensure_referral_schema
from .release_state import release_state
from .showcase_routes import bp as showcase_bp
from .specialist_agent_routes import bp as specialist_agents_bp
from .system_intelligence_routes import bp as system_intelligence_bp
from .universal_search_routes import bp as universal_search_bp
from .database_reliability import readiness_report
from .observability import finish_request_observation, start_request_observation
from .routes import bp
from .transport_partner import bp as transport_partner_bp, ensure_transport_partner_schema
from .network_site_routes import bp as network_sites_bp
from .payer_financial_routes import bp as payer_financial_bp
from .population_health_routes import bp as population_health_bp
from .security_headers import apply_security_headers


BASE_DIR = Path(__file__).resolve().parent.parent


def _normalize_hosted_environment():
    """Fail toward production security on hosted runtimes unless explicitly scoped."""
    if os.environ.get("ZENDOC_ENV"):
        return
    if any(
        os.environ.get(key)
        for key in (
            "RENDER",
            "RENDER_SERVICE_ID",
            "RENDER_SERVICE_NAME",
            "RENDER_EXTERNAL_HOSTNAME",
            "VERCEL",
        )
    ):
        os.environ["ZENDOC_ENV"] = "production"


def create_app(test_config=None):
    _normalize_hosted_environment()

    install_continental_coverage()
    install_global_public_sources()
    install_global_medical_authorities(MEDICAL_KNOWLEDGE_SOURCES)
    install_continental_medical_authorities(MEDICAL_KNOWLEDGE_SOURCES)

    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
    )
    app.config.from_mapping(load_config(BASE_DIR, test_config))

    # Unit/integration tests must remain deterministic and offline. Production
    # and normal development keep OSM POI augmentation enabled by default.
    if app.config.get("TESTING"):
        os.environ["ZENDOC_OSM_POI_ENABLED"] = "false"

    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    if app.config.get("DATABASE_ENGINE") == "sqlite" and app.config["DATABASE"] != ":memory:":
        Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    app.before_request(start_request_observation)

    @app.context_processor
    def inject_zendoc_copilot():
        user = getattr(g, "user", None)
        role = None
        if user is not None:
            try:
                role = user["role"]
            except (KeyError, TypeError):
                role = getattr(user, "role", None)

        # Pending/rejected/suspended providers stay quarantined from
        # operational Copilot shortcuts when strict public release is enabled.
        if (
            user is not None
            and role in PROVIDER_ROLES
            and app.config.get("PUBLIC_RELEASE_REQUIRED")
        ):
            profile = get_provider_profile_for_user(user["id"])
            if not profile or str(profile["verification_status"]) != "verified":
                return {"zendoc_copilot": None}

        return {
            "zendoc_copilot": copilot_context(request.endpoint, role),
        }

    @app.context_processor
    def inject_release_state():
        return {"zendoc_release": release_state()}

    app.register_blueprint(ai_chat_bp)
    app.register_blueprint(calls_bp)
    app.register_blueprint(corporate_bp)
    app.register_blueprint(bp)
    app.register_blueprint(transport_partner_bp)
    app.register_blueprint(release_health_bp)
    app.register_blueprint(referrals_bp)
    app.register_blueprint(workforce_incidents_bp)
    app.register_blueprint(local_controller_bp)
    app.register_blueprint(health_memory_bp)
    app.register_blueprint(care_continuity_bp)
    app.register_blueprint(business_bp)
    app.register_blueprint(medical_knowledge_bp)
    app.register_blueprint(personal_health_baseline_bp)
    app.register_blueprint(preventive_care_bp)
    app.register_blueprint(document_extraction_bp)
    app.register_blueprint(device_ingestion_bp)
    app.register_blueprint(fitness_bp)
    app.register_blueprint(family_bp)
    app.register_blueprint(ecosystem_bp)
    app.register_blueprint(health_hub_bp)
    app.register_blueprint(identity_verification_bp)
    app.register_blueprint(integration_readiness_bp)
    app.register_blueprint(interoperability_bp)
    app.register_blueprint(health_shop_bp)
    app.register_blueprint(health_social_bp)
    app.register_blueprint(mental_wellness_bp)
    app.register_blueprint(payments_bp)
    app.register_blueprint(pharmacy_order_ops_bp)
    app.register_blueprint(operational_fulfilment_bp)
    app.register_blueprint(operational_fulfilment_release_bp)
    app.register_blueprint(operational_fulfilment_ui_bp)
    app.register_blueprint(milestone7_bp)
    app.register_blueprint(milestone8_bp)
    app.register_blueprint(edgecare_bp)
    app.register_blueprint(milestone82_bp)
    app.register_blueprint(connected_care_bp)
    app.register_blueprint(care_os_bp)
    app.register_blueprint(india_care_rail_bp)
    app.register_blueprint(universal_search_bp)
    app.register_blueprint(carefin_bp)
    app.register_blueprint(care_journey_bp)
    app.register_blueprint(nutrition_intelligence_bp)
    app.register_blueprint(neo_analytics_bp)
    app.register_blueprint(provider_organizations_bp)
    app.register_blueprint(organization_health_bp)
    app.register_blueprint(hospital_bed_bp)
    app.register_blueprint(language_bp)
    app.register_blueprint(geography_graph_bp)
    app.register_blueprint(public_ingestion_bp)
    app.register_blueprint(dataset_snapshot_ingestion_bp)
    app.register_blueprint(provider_onboarding_bp)
    app.register_blueprint(pilot_operations_bp)
    app.register_blueprint(public_launch_bp)
    app.register_blueprint(global_data_bp)
    app.register_blueprint(showcase_bp)
    app.register_blueprint(specialist_agents_bp)
    app.register_blueprint(system_intelligence_bp)
    app.register_blueprint(network_sites_bp)
    app.register_blueprint(payer_financial_bp)
    app.register_blueprint(population_health_bp)

    @app.errorhandler(PermissionError)
    def zendoc_permission_error(_error):
        if request.path.startswith("/api/"):
            return jsonify({
                "error": {
                    "code": 403,
                    "message": "You do not have permission to use this ZENDOC capability.",
                }
            }), 403
        return render_template(
            "error.html",
            status=403,
            message="This capability is not available for your current account role.",
            recovery_message="Use your role-specific workspace or return to your dashboard.",
            retry_path=url_for("main.dashboard") if g.get("user") is not None else url_for("main.login"),
        ), 403

    @app.errorhandler(404)
    def zendoc_not_found(_error):
        if request.path.startswith("/api/"):
            return jsonify({
                "error": {
                    "code": 404,
                    "message": "The requested ZENDOC API route was not found.",
                }
            }), 404
        return render_template(
            "404.html",
            missing_path=request.path,
        ), 404

    @app.errorhandler(500)
    def zendoc_internal_error(_error):
        if request.path.startswith("/api/"):
            return jsonify({
                "error": {
                    "code": 500,
                    "message": "ZENDOC could not complete this request. Please try again.",
                }
            }), 500
        return render_template(
            "error.html",
            status=500,
            message="Service temporarily unavailable.",
            recovery_message="Try again, use another supported path, or report this problem if it continues.",
            retry_path=request.path,
        ), 500

    @app.errorhandler(502)
    def zendoc_upstream_error(_error):
        if request.path.startswith("/api/"):
            return jsonify({
                "error": {
                    "code": 502,
                    "message": "An upstream service is temporarily unavailable. ZENDOC did not confirm the external action.",
                }
            }), 502
        return render_template(
            "error.html",
            status=502,
            message="A connected service is temporarily unavailable.",
            recovery_message="Try again or use stored/official ZENDOC results where available.",
            retry_path=request.path,
        ), 502

    app.after_request(finish_operational_careloop_request)
    app.after_request(finish_careloop_request)
    app.after_request(finish_request_observation)
    app.after_request(apply_security_headers)
    app.teardown_appcontext(close_db)
    validate_startup_config(app)
    with app.app_context():
        try:
            # Production PostgreSQL schema changes are operator-managed and
            # versioned. Never run legacy startup DDL/migration helpers against
            # a real database connection.
            externally_managed_postgres = (
                app.config.get("DATABASE_ENGINE") == "postgresql"
                and not app.config.get("TESTING")
            )
            if not externally_managed_postgres:
                init_db()
                ensure_corporate_schema()
                ensure_global_data_schema()
                ensure_call_schema()
                ensure_carefin_case_schema()
                ensure_consent_schema()
                ensure_email_verification_schema()
                ensure_device_ingestion_schema()
                ensure_transport_partner_schema()
                ensure_medical_knowledge_document_schema()
                ensure_medical_rag_schema()
                ensure_provider_invitation_schema()
                ensure_pilot_operations_schema()
                ensure_preventive_care_schema()
                ensure_policy_acceptance_schema()
                ensure_mental_wellness_schema()
                ensure_health_shop_schema()
                ensure_identity_verification_schema()
                ensure_health_social_schema()
                ensure_payment_schema()
                ensure_organization_health_schema()
                ensure_hospital_bed_schema()
                ensure_care_action_ledger_schema()
                ensure_referral_schema()
                ensure_operational_fulfilment_schema()
                get_db().commit()
            report = readiness_report()
            if report.get("status") != "ready":
                raise RuntimeError(f"Database readiness check failed: {report}")
        except Exception:
            try:
                get_db().rollback()
            except Exception:
                pass
            app.logger.exception("ZENDOC database initialization/readiness failed.")
            raise

    return app
