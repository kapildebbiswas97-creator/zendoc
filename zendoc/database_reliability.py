"""Database reliability, readiness, backup, and migration audit helpers."""
from __future__ import annotations

import os
import time
import shutil
from pathlib import Path

from flask import current_app

from .db import get_db, now_iso
from .persistence_attestation import persistence_attestation
from .places_provider import places_configuration_status


REQUIRED_MIGRATIONS = (
    "post_submission_provider_tenancy_v1",
    "post_submission_provider_resource_tenancy_v1",
    "post_submission_concurrency_v1",
    "post_submission_request_fingerprints_v1",
    "post_submission_observability_v1",
)

REQUIRED_TABLES = (
    "users",
    "appointments",
    "provider_profiles",
    "prescriptions",
    "diagnostic_bookings",
    "medicine_orders",
    "consultation_requests",
    "provider_organizations",
    "organization_memberships",
    "appointment_slot_claims",
    "request_observations",
    "integration_health_checks",
    "api_rate_limit_buckets",
    "business_api_clients",
    "institution_pilot_usage_snapshots",
    "institution_pilot_milestones",
    "business_api_keys",
    "business_api_usage",
    "partner_booking_handoffs",
    "partner_slot_holds",
    "partner_api_audit_events",
    "geography_nodes",
    "geography_relationships",
    "geography_import_regions",
    "care_journeys",
    "care_actions",
    "referrals",
    "referral_events",
)


def _dialect(db=None):
    db = db or get_db()
    return getattr(db, "dialect", "sqlite")


def database_probe():
    db = get_db()
    started = time.perf_counter()
    row = db.execute("SELECT 1 AS ok").fetchone()
    latency_ms = int((time.perf_counter() - started) * 1000)
    if not row or int(row["ok"]) != 1:
        raise RuntimeError("Database probe failed.")
    return {"ok": True, "latency_ms": max(0, latency_ms)}


def migration_status():
    db = get_db()
    try:
        rows = db.execute("SELECT version, applied_at FROM schema_migrations").fetchall()
    except Exception:
        return {
            "ready": False,
            "missing_migrations": list(REQUIRED_MIGRATIONS),
            "applied_count": 0,
        }
    versions = {str(row["version"]) for row in rows}
    missing = [version for version in REQUIRED_MIGRATIONS if version not in versions]
    return {
        "ready": not missing,
        "missing_migrations": missing,
        "applied_count": len(versions),
    }


def schema_status():
    db = get_db()
    if _dialect(db) == "postgresql":
        rows = db.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema=current_schema()
            """
        ).fetchall()
        tables = {row["table_name"] for row in rows}
    else:
        rows = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        tables = {row["name"] for row in rows}
    missing = [table for table in REQUIRED_TABLES if table not in tables]
    return {"ready": not missing, "missing_tables": missing}


def sqlite_integrity_status():
    db = get_db()
    if _dialect(db) != "sqlite":
        return {
            "supported": False,
            "status": "INTEGRATION_REQUIRED",
            "detail": "Use managed PostgreSQL health/backup tooling in production.",
        }
    row = db.execute("PRAGMA quick_check").fetchone()
    value = str(row[0] if not hasattr(row, "keys") else row["quick_check"]).strip().lower()
    return {
        "supported": True,
        "status": "ok" if value == "ok" else "failed",
        "detail": value,
    }


def postgis_status():
    """Report PostGIS capability without claiming spatial acceleration.

    ZENDOC's current schema stores latitude/longitude as scalar columns and
    does not create geometry or GiST indexes. This check therefore reports
    extension presence separately from spatial-index acceleration.
    """
    db = get_db()
    if _dialect(db) != "postgresql":
        return {
            "status": "POSTGIS_NOT_CONFIGURED",
            "available": False,
            "spatial_index_acceleration": False,
            "detail": "PostGIS is only relevant to the PostgreSQL production path.",
        }

    try:
        row = db.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname='postgis') AS available"
        ).fetchone()
        if hasattr(row, "keys"):
            available = bool(row["available"])
        else:
            available = bool(row[0])
    except Exception:
        available = False

    return {
        "status": "POSTGIS_AVAILABLE" if available else "POSTGIS_NOT_CONFIGURED",
        "available": available,
        "spatial_index_acceleration": False,
        "detail": (
            "PostGIS extension is present; ZENDOC spatial geometry/GiST indexes are not configured."
            if available
            else "PostGIS extension is not available on the active PostgreSQL connection."
        ),
    }


def postgres_rls_status():
    """Verify RLS/FORCE and policies on the active PostgreSQL schema.

    Internal migration ledgers are excluded because they are operator metadata,
    not user-accessible application tables. Table ownership and runtime role
    bypass are checked separately.
    """
    db = get_db()
    if _dialect(db) != "postgresql":
        return {"supported": False, "enforced": False, "detail": "RLS verification requires PostgreSQL."}
    rows = db.execute(
        """SELECT c.relname AS table_name, c.relrowsecurity AS rls_enabled,
                  c.relforcerowsecurity AS rls_forced,
                  COALESCE(p.policy_count, 0) AS policy_count
           FROM pg_class c
           JOIN pg_namespace n ON n.oid=c.relnamespace
           LEFT JOIN (
             SELECT schemaname, tablename, COUNT(*) AS policy_count
             FROM pg_policies GROUP BY schemaname, tablename
           ) p ON p.schemaname=n.nspname AND p.tablename=c.relname
           WHERE c.relkind IN ('r','p') AND n.nspname=current_schema()
             AND c.relname NOT IN ('schema_migrations','zendoc_schema_migrations')
           ORDER BY c.relname"""
    ).fetchall()
    role = db.execute(
        """SELECT r.rolname, r.rolsuper, r.rolbypassrls
           FROM pg_roles r WHERE r.rolname=current_user"""
    ).fetchone()
    owned = db.execute(
        """SELECT COUNT(*) AS owned_count FROM pg_class c
           JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname=current_schema() AND c.relkind IN ('r','p') AND c.relowner=(
             SELECT oid FROM pg_roles WHERE rolname=current_user
           )"""
    ).fetchone()
    bridge = db.execute(
        """SELECT to_regprocedure('zendoc_private.current_actor_id()') AS actor_id_fn,
                  to_regprocedure('zendoc_private.current_actor_role()') AS actor_role_fn,
                  to_regprocedure('zendoc_private.resolve_api_token(text,text)') AS api_token_fn,
                  to_regprocedure('zendoc_private.bind_actor_assertion(bytea,bytea)') AS assertion_fn,
                  (SELECT p.prosrc FROM pg_proc p
                   WHERE p.oid=to_regprocedure('zendoc_private.current_actor_id()')) AS actor_id_source,
                  (SELECT p.prosrc FROM pg_proc p
                   WHERE p.oid=to_regprocedure('zendoc_private.current_actor_role()')) AS actor_role_source,
                  (SELECT p.prosrc FROM pg_proc p
                   WHERE p.oid=to_regprocedure('zendoc_private.bind_actor_assertion(bytea,bytea)')) AS assertion_source,
                  (SELECT p.prosecdef FROM pg_proc p
                   WHERE p.oid=to_regprocedure('zendoc_private.bind_actor_assertion(bytea,bytea)')) AS assertion_security_definer,
                  (SELECT owner.rolname FROM pg_proc p JOIN pg_roles owner ON owner.oid=p.proowner
                   WHERE p.oid=to_regprocedure('zendoc_private.bind_actor_assertion(bytea,bytea)')) AS assertion_owner,
                  has_table_privilege('zendoc_runtime','zendoc_private.actor_signing_keys','SELECT') AS runtime_reads_keys,
                  has_table_privilege('zendoc_runtime','zendoc_private.actor_context','SELECT') AS runtime_reads_context,
                  has_table_privilege('zendoc_runtime','zendoc_private.actor_context','UPDATE') AS runtime_updates_context"""
    ).fetchone()
    missing = [
        str(row["table_name"])
        for row in rows
        if not bool(row["rls_enabled"]) or not bool(row["rls_forced"]) or int(row["policy_count"] or 0) < 1
    ]
    bypasses = bool(role and (role["rolsuper"] or role["rolbypassrls"]))
    owns_tables = bool(owned and int(owned["owned_count"] or 0) > 0)
    missing_bridge = [
        name for name in ("actor_id_fn", "actor_role_fn", "api_token_fn")
        if not bridge or not bridge[name]
    ]
    identity_requirements = _trusted_identity_boundary_requirements(
        dict(bridge) if bridge else {},
        runtime_role=str(role["rolname"]) if role else None,
    )
    verified = (
        bool(rows) and not missing and not bypasses and not owns_tables
        and not missing_bridge and not identity_requirements
    )
    return {
        "supported": True,
        "enforced": verified,
        "table_count": len(rows),
        "missing_rls_or_force_or_policy": missing,
        "runtime_role": str(role["rolname"]) if role else None,
        "runtime_role_bypasses_rls": bypasses,
        "runtime_role_owns_tables": owns_tables,
        "missing_identity_bridge_functions": missing_bridge,
        "trusted_identity_boundary": not identity_requirements,
        "missing_trusted_identity_requirements": identity_requirements,
    }


def _trusted_identity_boundary_requirements(bridge: dict, *, runtime_role: str | None) -> list[str]:
    """Fail closed unless RLS identity comes from a verified private assertion.

    Mutable per-session GUC values are not an actor identity. The installed
    migration must provide a SECURITY DEFINER HMAC verifier that binds a
    nonce-bearing assertion to backend PID and transaction ID, while the RLS
    helpers read the resulting private context. This catalog contract is an
    additional readiness gate; it does not replace real tenant-isolation tests.
    """
    missing = []
    actor_id_source = str(bridge.get("actor_id_source") or "").lower()
    actor_role_source = str(bridge.get("actor_role_source") or "").lower()
    assertion_source = str(bridge.get("assertion_source") or "").lower()
    if not bridge.get("assertion_fn"):
        missing.append("signed_assertion_verifier")
    if not bridge.get("assertion_security_definer"):
        missing.append("verifier_security_definer")
    owner = str(bridge.get("assertion_owner") or "")
    if not owner or (runtime_role and owner == runtime_role):
        missing.append("verifier_owned_by_separate_role")
    for name, source in (("actor_id", actor_id_source), ("actor_role", actor_role_source)):
        if "current_setting(" in source or "zendoc.user_id" in source or "zendoc.role" in source:
            missing.append(f"{name}_does_not_trust_mutable_guc")
        if "actor_context" not in source:
            missing.append(f"{name}_reads_private_actor_context")
    for marker in ("hmac(", "pg_backend_pid", "txid_current", "nonce", "expires_at"):
        if marker not in assertion_source:
            missing.append(f"verifier_checks_{marker.rstrip('(')}")
    if str(bridge.get("assertion_owner") or "") != "zendoc_identity_owner":
        missing.append("verifier_owned_by_identity_owner")
    if bridge.get("runtime_reads_keys") or bridge.get("runtime_reads_context") or bridge.get("runtime_updates_context"):
        missing.append("runtime_cannot_access_private_identity_state")
    return missing


def deployment_identity():
    """Return non-secret deployment metadata when provided by the hosting platform.

    Render metadata remains auto-detected. Self-managed deployments such as OCI
    must opt in explicitly with ZENDOC_DEPLOYMENT_PLATFORM so a copied
    environment cannot accidentally claim a platform it is not running on.
    """
    explicit_platform = str(os.environ.get("ZENDOC_DEPLOYMENT_PLATFORM") or "").strip().lower()
    is_render = any(
        os.environ.get(key)
        for key in ("RENDER", "RENDER_SERVICE_ID", "RENDER_SERVICE_NAME", "RENDER_EXTERNAL_HOSTNAME")
    )
    platform = explicit_platform or ("render" if is_render else "unknown")
    commit = (
        os.environ.get("ZENDOC_GIT_COMMIT")
        or os.environ.get("RENDER_GIT_COMMIT")
        or os.environ.get("GIT_COMMIT")
        or os.environ.get("SOURCE_VERSION")
        or ""
    ).strip()
    service = (
        os.environ.get("ZENDOC_SERVICE_NAME")
        or os.environ.get("RENDER_SERVICE_NAME")
        or os.environ.get("SERVICE_NAME")
        or "zendoc"
    ).strip()
    hostname = (
        os.environ.get("ZENDOC_EXTERNAL_HOSTNAME")
        or os.environ.get("RENDER_EXTERNAL_HOSTNAME")
        or ""
    ).strip()
    service_id = (
        os.environ.get("ZENDOC_SERVICE_ID")
        or os.environ.get("RENDER_SERVICE_ID")
        or ""
    ).strip()
    return {
        "platform": platform,
        "service_name": service,
        "service_id": service_id or None,
        "external_hostname": hostname or None,
        "git_commit": commit or None,
        "git_commit_short": commit[:12] if commit else None,
    }


def readiness_report():
    report = {
        "status": "ready",
        "service": "zendoc",
        "time": now_iso(),
        "database_engine": current_app.config.get("DATABASE_ENGINE", "sqlite"),
        "database_durability": current_app.config.get("DATABASE_DURABILITY"),
        "persistence_verified": False,
        "persistence_verification_source": "not_verified",
        "deployment": deployment_identity(),
        "healthcare_finder": places_configuration_status(),
    }
    try:
        probe = database_probe()
        report["database"] = "reachable"
        report["database_latency_ms"] = probe["latency_ms"]
    except Exception:
        report["database"] = "unreachable"
        report["status"] = "not_ready"
        return report

    # Keep optional capability probes inside the reachable-database path so a
    # connection failure still produces the normal not_ready response rather
    # than raising while the report is being assembled.
    report["postgis"] = postgis_status()

    migration = migration_status()
    schema = schema_status()
    report["migrations"] = migration
    report["schema"] = schema
    if not migration["ready"] or not schema["ready"]:
        report["status"] = "not_ready"

    if report["database_engine"] == "sqlite":
        integrity = sqlite_integrity_status()
        report["integrity"] = integrity
        if integrity.get("status") != "ok":
            report["status"] = "not_ready"

    if current_app.config.get("POSTGRES_RLS_ENFORCED"):
        rls = postgres_rls_status()
        report["rls"] = rls
        if not rls.get("enforced"):
            report["status"] = "not_ready"

    if (
        current_app.config.get("ZENDOC_ENV") == "production"
        and current_app.config.get("DATABASE_DURABILITY") == "integration_required"
    ):
        report["status"] = "not_ready"
        report["durability_warning"] = "Production database durability is not verified."

    attestation = persistence_attestation(
        environment=current_app.config.get("ZENDOC_ENV", "development"),
        engine=report["database_engine"],
        durability=report.get("database_durability"),
        explicit_verified=bool(current_app.config.get("PERSISTENCE_VERIFIED")),
        require_durable_database=bool(current_app.config.get("REQUIRE_DURABLE_DATABASE")),
        database_reachable=report.get("database") == "reachable",
        migrations_ready=bool(migration.get("ready")) and not migration.get("missing_migrations"),
        schema_ready=bool(schema.get("ready")) and not schema.get("missing_tables"),
    )
    report["persistence_verified"] = bool(attestation["verified"])
    report["persistence_verification_source"] = attestation["source"]
    return report


def create_sqlite_backup(destination_dir=None):
    """Create a consistent SQLite snapshot. PostgreSQL backups are external."""
    db = get_db()
    if _dialect(db) != "sqlite":
        return {
            "status": "INTEGRATION_REQUIRED",
            "engine": "postgresql",
            "detail": "Configure managed backups or pg_dump outside the web process.",
        }

    database_path = Path(str(current_app.config["DATABASE"]))
    if str(database_path) == ":memory:":
        raise RuntimeError("In-memory test databases cannot be backed up.")

    backup_root = Path(destination_dir or current_app.config.get("DATABASE_BACKUP_DIR") or database_path.parent / "backups")
    backup_root.mkdir(parents=True, exist_ok=True)
    timestamp = now_iso().replace(":", "").replace("+", "_")
    target = backup_root / f"zendoc-{timestamp}.db"

    import sqlite3
    destination = sqlite3.connect(target)
    try:
        db.backup(destination)
        destination.execute("PRAGMA quick_check")
        destination.commit()
    finally:
        destination.close()

    return {
        "status": "created",
        "engine": "sqlite",
        "path": str(target),
        "size_bytes": target.stat().st_size,
        "created_at": now_iso(),
    }


def backup_readiness():
    engine = current_app.config.get("DATABASE_ENGINE")
    if engine == "postgresql":
        return {
            "status": "INTEGRATION_REQUIRED",
            "engine": "postgresql",
            "detail": "Use managed automated backups/PITR or secured pg_dump; ZENDOC does not fake backup success.",
        }
    path = Path(str(current_app.config.get("DATABASE") or ""))
    return {
        "status": "READY" if path.exists() else "NOT_READY",
        "engine": "sqlite",
        "database_path_exists": path.exists(),
        "backup_directory": str(Path(current_app.config.get("DATABASE_BACKUP_DIR") or path.parent / "backups")),
    }
