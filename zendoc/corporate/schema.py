"""Additive database schema for the ZENDOC Corporate AI Office.

Every table is prefixed ``corporate_``. Nothing here duplicates the healthcare
schema or stores patient-identifiable clinical content. Seeding is one-time so a
founder revocation is never silently re-granted on a later application restart.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..db import get_db, now_iso
from .organization import AGENTS, DEPARTMENTS


BASE_DIR = Path(__file__).resolve().parents[2]
REGISTRY_SEED_KEY = "registry_seed_version"
REGISTRY_SEED_VERSION = "2026-12-corporate-recovery-1"
KNOWLEDGE_SEED_KEY = "knowledge_seed_version"
KNOWLEDGE_SEED_VERSION = "2026-12-knowledge-1"


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS corporate_agents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    department TEXT NOT NULL,
    agent_type TEXT NOT NULL DEFAULT 'specialist',
    mission TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    model_profile TEXT NOT NULL DEFAULT 'local_structured',
    output_contract TEXT NOT NULL DEFAULT '',
    tools_json TEXT NOT NULL DEFAULT '[]',
    permissions_json TEXT NOT NULL DEFAULT '[]',
    limits_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_agents_department
    ON corporate_agents(department, status);

CREATE TABLE IF NOT EXISTS corporate_objectives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    objective_uid TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'normal',
    deadline TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    requesting_human_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    ai_ceo_summary TEXT,
    memo_provider TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_objectives_status
    ON corporate_objectives(status, created_at);

CREATE TABLE IF NOT EXISTS corporate_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    objective_id INTEGER REFERENCES corporate_objectives(id) ON DELETE CASCADE,
    task_uid TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    department TEXT NOT NULL,
    assigned_agent TEXT NOT NULL,
    tool_key TEXT NOT NULL,
    sequence INTEGER NOT NULL DEFAULT 1,
    dependencies_json TEXT NOT NULL DEFAULT '[]',
    priority TEXT NOT NULL DEFAULT 'normal',
    deadline TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    risk_level TEXT NOT NULL DEFAULT 'draft',
    permission_required TEXT,
    approval_id INTEGER,
    idempotency_key TEXT UNIQUE,
    arguments_json TEXT NOT NULL DEFAULT '{}',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    output_summary TEXT,
    error_detail TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    lease_expires_at TEXT,
    retry_after_at TEXT,
    agent_task_id INTEGER REFERENCES agent_tasks(id) ON DELETE SET NULL,
    requested_by_agent TEXT NOT NULL DEFAULT 'AI_CEO',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_tasks_objective
    ON corporate_tasks(objective_id, sequence);
CREATE INDEX IF NOT EXISTS idx_corporate_tasks_status
    ON corporate_tasks(status, department, created_at);

CREATE TABLE IF NOT EXISTS corporate_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    approval_uid TEXT NOT NULL UNIQUE,
    task_id INTEGER REFERENCES corporate_tasks(id) ON DELETE SET NULL,
    agent_approval_id INTEGER REFERENCES agent_approvals(id) ON DELETE SET NULL,
    requesting_agent TEXT NOT NULL,
    department TEXT NOT NULL,
    requested_action TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    risk_class TEXT NOT NULL DEFAULT 'consequential',
    permission_required TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    decision_note TEXT,
    decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at TEXT,
    expires_at TEXT,
    execution_result TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_approvals_status
    ON corporate_approvals(status, created_at);

CREATE TABLE IF NOT EXISTS corporate_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_uid TEXT NOT NULL UNIQUE,
    subject_type TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    permission_key TEXT NOT NULL,
    scope_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active',
    granted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    granted_at TEXT NOT NULL,
    revoked_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    revoked_at TEXT,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_corporate_permissions_subject
    ON corporate_permissions(subject_type, subject_key, status);
CREATE INDEX IF NOT EXISTS idx_corporate_permissions_key
    ON corporate_permissions(permission_key, status);

CREATE TABLE IF NOT EXISTS corporate_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_uid TEXT NOT NULL UNIQUE,
    sender_type TEXT NOT NULL,
    sender_key TEXT NOT NULL,
    receiver_type TEXT NOT NULL,
    receiver_key TEXT NOT NULL,
    purpose TEXT NOT NULL,
    task_id INTEGER REFERENCES corporate_tasks(id) ON DELETE SET NULL,
    context TEXT,
    requested_action TEXT,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'recorded',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_messages_receiver
    ON corporate_messages(receiver_type, receiver_key, created_at);

CREATE TABLE IF NOT EXISTS corporate_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_uid TEXT NOT NULL UNIQUE,
    actor_type TEXT NOT NULL,
    actor_key TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_audit_created
    ON corporate_audit(created_at, id);
CREATE INDEX IF NOT EXISTS idx_corporate_audit_entity
    ON corporate_audit(entity_type, entity_id);

CREATE TABLE IF NOT EXISTS corporate_audit_chain (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id INTEGER NOT NULL UNIQUE REFERENCES corporate_audit(id) ON DELETE RESTRICT,
    sequence INTEGER NOT NULL UNIQUE,
    prev_hash TEXT NOT NULL,
    event_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_audit_chain_sequence
    ON corporate_audit_chain(sequence);

CREATE TABLE IF NOT EXISTS corporate_knowledge_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_uid TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    department TEXT NOT NULL DEFAULT 'company',
    classification TEXT NOT NULL DEFAULT 'INTERNAL',
    version INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL,
    content_excerpt TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_knowledge_department
    ON corporate_knowledge_documents(department, status);
CREATE INDEX IF NOT EXISTS idx_corporate_knowledge_classification
    ON corporate_knowledge_documents(classification, status);

CREATE TABLE IF NOT EXISTS corporate_content_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_uid TEXT NOT NULL UNIQUE,
    content_type TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    channel TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    created_by_agent TEXT NOT NULL,
    task_id INTEGER REFERENCES corporate_tasks(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_content_status
    ON corporate_content_assets(status, created_at);

CREATE TABLE IF NOT EXISTS corporate_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_uid TEXT NOT NULL UNIQUE,
    period TEXT NOT NULL,
    title TEXT NOT NULL,
    body_json TEXT NOT NULL DEFAULT '{}',
    created_by_agent TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corporate_reports_period
    ON corporate_reports(period, created_at);

CREATE TABLE IF NOT EXISTS corporate_system_state (
    state_key TEXT PRIMARY KEY,
    state_value TEXT NOT NULL,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL,
    note TEXT
);
"""


DEFAULT_STATE = {
    "global_execution": ("active", "All corporate AI execution is enabled."),
    "safe_mode": ("off", "Safe mode limits corporate agents to read-only analysis."),
    "provider_policy": (
        "free_only",
        "Paid inference is disabled by design. Only local or verified free providers may run.",
    ),
    "disabled_providers": ("[]", "Provider keys disabled by the founder."),
    "emergency_note": ("", "Reason for the most recent emergency control action."),
}

KNOWLEDGE_SOURCES = (
    ("README.md", "company", "ZENDOC product and platform overview"),
    ("ZENDOC_ARCHITECTURE.md", "product", "ZENDOC safety and system architecture"),
    ("docs/FEATURE_TRUTH_MATRIX.md", "product", "Capability truth boundaries"),
    ("docs/ROADMAP.md", "product", "Completed and planned roadmap"),
    ("docs/INVESTOR_READINESS.md", "company", "Investor evidence boundaries"),
    ("docs/STATUS_REPORT.md", "company", "Platform status report"),
    ("docs/STARTUP_BUSINESS_PLAN.md", "company", "Business plan context"),
    ("docs/AGENT_ARCHITECTURE.md", "technology", "Existing agent architecture"),
)


def _state_value(key: str, default: str = "") -> str:
    record = get_db().execute(
        "SELECT state_value FROM corporate_system_state WHERE state_key=?", (key,)
    ).fetchone()
    return str(dict(record)["state_value"]) if record else default


def _set_state_once(key: str, value: str, note: str) -> None:
    get_db().execute(
        """
        INSERT INTO corporate_system_state (state_key,state_value,updated_by,updated_at,note)
        VALUES (?,?,NULL,?,?)
        ON CONFLICT(state_key) DO UPDATE SET state_value=excluded.state_value,
            updated_at=excluded.updated_at, note=excluded.note
        """,
        (key, value, now_iso(), note),
    )


def _seed_state(db) -> None:
    now = now_iso()
    for key, (value, note) in DEFAULT_STATE.items():
        db.execute(
            """
            INSERT INTO corporate_system_state (state_key, state_value, updated_by, updated_at, note)
            SELECT ?,?,NULL,?,?
            WHERE NOT EXISTS (SELECT 1 FROM corporate_system_state WHERE state_key=?)
            """,
            (key, value, now, note, key),
        )


def _seed_registry(db) -> None:
    if _state_value(REGISTRY_SEED_KEY) == REGISTRY_SEED_VERSION:
        return
    now = now_iso()
    for agent in AGENTS.values():
        db.execute(
            """
            INSERT INTO corporate_agents
            (agent_key,name,department,agent_type,mission,instructions,model_profile,output_contract,
             tools_json,permissions_json,limits_json,status,created_at,updated_at)
            SELECT ?,?,?,?,?,?,?,?,?,?,?,?,?,?
            WHERE NOT EXISTS (SELECT 1 FROM corporate_agents WHERE agent_key=?)
            """,
            (
                agent.key,
                agent.name,
                agent.department,
                agent.agent_type,
                agent.mission,
                agent.instructions,
                agent.model_profile,
                agent.output_contract,
                json.dumps(list(agent.tools)),
                json.dumps(list(agent.permissions)),
                json.dumps(dict(agent.limits), sort_keys=True),
                agent.status,
                now,
                now,
                agent.key,
            ),
        )
    for agent in AGENTS.values():
        db.execute(
            """
            UPDATE corporate_agents
            SET name=?,department=?,agent_type=?,mission=?,instructions=?,model_profile=?,output_contract=?,
                tools_json=?,permissions_json=?,limits_json=?,updated_at=?
            WHERE agent_key=?
            """,
            (
                agent.name,
                agent.department,
                agent.agent_type,
                agent.mission,
                agent.instructions,
                agent.model_profile,
                agent.output_contract,
                json.dumps(list(agent.tools)),
                json.dumps(list(agent.permissions)),
                json.dumps(dict(agent.limits), sort_keys=True),
                now,
                agent.key,
            ),
        )
    current_keys = list(AGENTS)
    placeholders = ",".join("?" for _ in current_keys)
    db.execute(
        f"UPDATE corporate_agents SET status='retired',updated_at=? "
        f"WHERE agent_key NOT IN ({placeholders}) AND status IN ('active','paused')",
        (now, *current_keys),
    )
    for agent in AGENTS.values():
        for permission in agent.permissions:
            permission_uid = f"seed:{agent.key}:{permission}"
            db.execute(
                """
                INSERT INTO corporate_permissions
                (permission_uid,subject_type,subject_key,permission_key,scope_json,status,
                 granted_by,granted_at,revoked_by,revoked_at,note)
                SELECT ?,?,?,?,?,?,NULL,?,NULL,NULL,?
                WHERE NOT EXISTS (SELECT 1 FROM corporate_permissions WHERE permission_uid=?)
                """,
                (
                    permission_uid,
                    "agent",
                    agent.key,
                    permission,
                    json.dumps({"department": agent.department}, sort_keys=True),
                    "active",
                    now,
                    "Default grant from the reviewed corporate organization registry.",
                    permission_uid,
                ),
            )
    _set_state_once(
        REGISTRY_SEED_KEY,
        REGISTRY_SEED_VERSION,
        "One-time registry seed marker. Founder revocations are preserved across restarts.",
    )


def _insert_repository_documents() -> int:
    db = get_db()
    now = now_iso()
    inserted = 0
    for relative_path, department, title in KNOWLEDGE_SOURCES:
        path = BASE_DIR / relative_path
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        excerpt = " ".join(text.split())[:12000]
        if not excerpt:
            continue
        doc_uid = f"repo:{relative_path}"
        existing = db.execute(
            "SELECT id FROM corporate_knowledge_documents WHERE doc_uid=?", (doc_uid,)
        ).fetchone()
        if existing:
            db.execute(
                "UPDATE corporate_knowledge_documents SET content_excerpt=?,updated_at=? WHERE doc_uid=?",
                (excerpt, now, doc_uid),
            )
        else:
            db.execute(
                """
                INSERT INTO corporate_knowledge_documents
                (doc_uid,title,department,classification,version,source,content_excerpt,tags_json,status,created_at,updated_at)
                VALUES (?,?,?,?,1,?,?,?,?,?,?)
                """,
                (
                    doc_uid,
                    title,
                    department,
                    "INTERNAL",
                    relative_path,
                    excerpt,
                    json.dumps(["repository", department], sort_keys=True),
                    "active",
                    now,
                    now,
                ),
            )
            inserted += 1
    founder = db.execute(
        "SELECT id FROM corporate_knowledge_documents WHERE doc_uid='founder:company-identity'"
    ).fetchone()
    if not founder:
        db.execute(
            """
            INSERT INTO corporate_knowledge_documents
            (doc_uid,title,department,classification,version,source,content_excerpt,tags_json,status,created_at,updated_at)
            VALUES (?,?,?,?,1,?,?,?,?,?,?)
            """,
            (
                "founder:company-identity",
                "Founder-approved company identity",
                "company",
                "INTERNAL",
                "founder_input",
                (
                    "No founder-approved vision, mission, brand promise, pricing or market claim has been "
                    "recorded yet. The AI organization must not invent these facts. Add them through the "
                    "founder knowledge workflow before using them in external-facing material."
                ),
                json.dumps(["founder-input-required", "company"], sort_keys=True),
                "founder_input_required",
                now,
                now,
            ),
        )
        inserted += 1
    return inserted


def ensure_knowledge_seeded() -> int:
    """Seed allowlisted repository knowledge once, lazily, on first use."""
    if _state_value(KNOWLEDGE_SEED_KEY) == KNOWLEDGE_SEED_VERSION:
        return 0
    inserted = _insert_repository_documents()
    _set_state_once(
        KNOWLEDGE_SEED_KEY,
        KNOWLEDGE_SEED_VERSION,
        "One-time repository knowledge seed marker.",
    )
    return inserted


def refresh_repository_knowledge() -> dict:
    """Owner-triggered refresh of allowlisted repository documents."""
    now = now_iso()
    updated = 0
    for relative_path, department, title in KNOWLEDGE_SOURCES:
        path = BASE_DIR / relative_path
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        excerpt = " ".join(text.split())[:12000]
        if not excerpt:
            continue
        doc_uid = f"repo:{relative_path}"
        existing = get_db().execute(
            "SELECT id, version FROM corporate_knowledge_documents WHERE doc_uid=?", (doc_uid,)
        ).fetchone()
        if existing:
            record = dict(existing)
            get_db().execute(
                """
                UPDATE corporate_knowledge_documents
                SET title=?,department=?,content_excerpt=?,version=?,status='active',updated_at=?
                WHERE id=?
                """,
                (title, department, excerpt, int(record["version"]) + 1, now, int(record["id"])),
            )
        else:
            get_db().execute(
                """
                INSERT INTO corporate_knowledge_documents
                (doc_uid,title,department,classification,version,source,content_excerpt,tags_json,status,created_at,updated_at)
                VALUES (?,?,?,?,1,?,?,?,?,?,?)
                """,
                (
                    doc_uid,
                    title,
                    department,
                    "INTERNAL",
                    relative_path,
                    excerpt,
                    json.dumps(["repository", department], sort_keys=True),
                    "active",
                    now,
                    now,
                ),
            )
        updated += 1
    _set_state_once(KNOWLEDGE_SEED_KEY, KNOWLEDGE_SEED_VERSION, "Knowledge refresh marker.")
    return {"status": "refreshed", "documents": updated}


def _ensure_column(db, table: str, column: str, ddl: str) -> bool:
    """Add a column to an existing additive table without touching healthcare data."""
    dialect = getattr(db, "dialect", "sqlite")
    if dialect == "postgresql":
        present = db.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name=? AND column_name=?",
            (table, column),
        ).fetchone()
    else:
        present = any(
            str(item["name"]) == column
            for item in db.execute(f"PRAGMA table_info({table})").fetchall()
        )
    if present:
        return False
    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    return True


def ensure_corporate_schema() -> dict:
    """Create additive corporate tables and seed the reviewed registry once."""
    db = get_db()
    db.executescript(SCHEMA_SQL)
    _ensure_column(db, "corporate_agents", "output_contract", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(db, "corporate_tasks", "lease_expires_at", "TEXT")
    _ensure_column(db, "corporate_tasks", "retry_after_at", "TEXT")
    _ensure_column(db, "corporate_tasks", "agent_task_id", "INTEGER REFERENCES agent_tasks(id) ON DELETE SET NULL")
    _ensure_column(db, "corporate_approvals", "agent_approval_id", "INTEGER REFERENCES agent_approvals(id) ON DELETE SET NULL")
    _seed_state(db)
    _seed_registry(db)
    return {"status": "ready", "departments": len(DEPARTMENTS), "agents": len(AGENTS)}
