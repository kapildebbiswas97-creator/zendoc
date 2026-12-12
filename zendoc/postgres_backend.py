"""Small DB-API compatibility adapter for ZENDOC's PostgreSQL transition.

The application still uses parameterized SQL directly.  This adapter keeps the
existing SQLite path stable while translating the narrow SQLite DB-API surface
used by ZENDOC to psycopg.  Credentials are never included in status output.
"""
from __future__ import annotations

import re
import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


LASTROWID_TABLES = {
    "data_ingestion_batches",
    "public_healthcare_entities",
    "geography_nodes",
    "agent_actions",
    "agent_alerts",
    "agent_approvals",
    "agent_runs",
    "agent_task_attempts",
    "agent_tasks",
    "agent_task_events",
    "agent_task_evidence",
    "agent_tool_calls",
    "ai_conversations",
    "ai_interactions",
    "ambulance_requests",
    "api_tokens",
    "appointments",
    "beta_invitations",
    "business_api_usage",
    "partner_booking_handoffs",
    "partner_slot_holds",
    "partner_api_audit_events",
    "startup_financial_snapshots",
    "startup_financial_entries",
    "business_api_keys",
    "business_api_clients",
    "audit_logs",
    "communication_permissions",
    "consultation_messages",
    "consultation_requests",
    "consultation_rooms",
    "conversations",
    "duplicate_account_groups",
    "exercises",
    "family_access_grants",
    "family_care_tasks",
    "family_members",
    "fitness_pose_feedback",
    "fitness_pose_sessions",
    "health_access_grants",
    "health_devices",
    "health_metrics",
    "health_timeline_events",
    "home_health_requests",
    "hospital_beds",
    "hospital_bed_events",
    "institution_pilot_events",
    "institution_pilots",
    "institution_pilot_usage_snapshots",
    "institution_pilot_milestones",
    "hydration_logs",
    "medical_records",
    "medicine_orders",
    "medicine_reminders",
    "message_attachments",
    "messages",
    "model_evaluation_results",
    "model_evaluation_runs",
    "model_execution_logs",
    "notification_deliveries",
    "notifications",
    "nutrition_logs",
    "platform_events",
    "product_analytics_events",
    "product_feedback",
    "public_entity_claims",
    "provider_profiles",
    "provider_invitations",
    "provider_schedules",
    "provider_organizations",
    "organization_locations",
    "organization_memberships",
    "report_metadata",
    "report_results",
    "saved_locations",
    "staff_profiles",
    "staff_task_events",
    "staff_tasks",
    "users",
    "video_search_history",
    "consent_grants",
    "diagnostic_bookings",
    "diagnostic_catalog",
    "diagnostic_offers",
    "fulfilment_plan_items",
    "fulfilment_plans",
    "geography_relationships",
    "geography_import_regions",
    "inventory_observations",
    "medication_skus",
    "order_events",
    "prescription_items",
    "prescriptions",
    "verified_reviews",
    "workout_plan_items",
    "workout_plans",
    "workout_session_items",
    "workout_sessions",
    "workout_set_logs",
    "automation_action_ledger",
    "automation_rules",
    "network_sites",
    "insurance_coverage_requests",
    "prior_authorization_requests",
    "benefit_estimation_records",
    "health_cohorts",
    "health_cohort_members",
    "public_health_campaigns",
    "campaign_enrollments",
}


_PARAM_SENTINEL = "__ZENDOC_PSYCOPG_PARAM__"


def _replace_qmark_parameters(sql: str) -> str:
    """Convert qmark parameters to psycopg format without corrupting literal `%`.

    Psycopg treats percent characters specially whenever parameters are bound,
    including percent signs inside SQL string literals such as LIKE '%term%'.
    ZENDOC writes portable qmark SQL, so we first mark real qmark parameters with
    a sentinel.  Only when at least one real parameter exists do we escape the
    pre-existing literal percent signs, then restore the sentinel as `%s`.
    """
    output = []
    in_single = False
    in_double = False
    replaced_parameter = False
    index = 0
    while index < len(sql):
        char = sql[index]
        if char == "'" and not in_double:
            output.append(char)
            if in_single and index + 1 < len(sql) and sql[index + 1] == "'":
                output.append("'")
                index += 2
                continue
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
            output.append(char)
        elif char == "?" and not in_single and not in_double:
            output.append(_PARAM_SENTINEL)
            replaced_parameter = True
        else:
            output.append(char)
        index += 1

    translated = "".join(output)
    if replaced_parameter:
        translated = translated.replace("%", "%%")
        translated = translated.replace(_PARAM_SENTINEL, "%s")
    return translated


def translate_sql(sql: str, *, return_inserted_id: bool = True) -> tuple[str, bool]:
    """Translate the SQLite-compatible subset used by application queries."""
    translated = str(sql)
    translated = re.sub(r"\bBEGIN\s+IMMEDIATE\b", "BEGIN", translated, flags=re.IGNORECASE)
    translated = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "BIGSERIAL PRIMARY KEY",
        translated,
        flags=re.IGNORECASE,
    )
    translated = re.sub(
        r"\bINTEGER(\s+[^,;()]*\bREFERENCES\b)",
        r"BIGINT\1",
        translated,
        flags=re.IGNORECASE,
    )
    translated = re.sub(r"\bAUTOINCREMENT\b", "", translated, flags=re.IGNORECASE)

    # Translate SQLite datetime('now') expressions to PostgreSQL CURRENT_TIMESTAMP
    translated = re.sub(
        r"\bdatetime\s*\(\s*'now'\s*,\s*'([+-]?\d+\s+[a-zA-Z]+)'\s*\)",
        r"(CURRENT_TIMESTAMP + INTERVAL '\1')",
        translated,
        flags=re.IGNORECASE,
    )
    translated = re.sub(
        r"\bdatetime\s*\(\s*'now'\s*(?:,\s*'localtime')?\s*\)",
        "CURRENT_TIMESTAMP",
        translated,
        flags=re.IGNORECASE,
    )

    ignore_insert = bool(re.search(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", translated, re.IGNORECASE))
    if ignore_insert:
        translated = re.sub(
            r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b",
            "INSERT INTO",
            translated,
            count=1,
            flags=re.IGNORECASE,
        )
        translated = translated.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"

    table_match = re.search(r"^\s*INSERT\s+INTO\s+([A-Za-z_][A-Za-z0-9_]*)", translated, re.IGNORECASE)
    wants_lastrowid = bool(
        return_inserted_id
        and table_match
        and table_match.group(1).lower() in LASTROWID_TABLES
        and not re.search(r"\bRETURNING\b", translated, re.IGNORECASE)
    )
    if wants_lastrowid:
        translated = translated.rstrip().rstrip(";") + " RETURNING id"

    return _replace_qmark_parameters(translated), wants_lastrowid


def split_sql_script(script: str) -> list[str]:
    statements = []
    current = []
    in_single = False
    in_double = False
    index = 0
    while index < len(script):
        char = script[index]
        if char == "'" and not in_double:
            current.append(char)
            if in_single and index + 1 < len(script) and script[index + 1] == "'":
                current.append("'")
                index += 2
                continue
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
            current.append(char)
        elif char == ";" and not in_single and not in_double:
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(char)
        index += 1
    final = "".join(current).strip()
    if final:
        statements.append(final)
    return statements


class PostgreSQLCursor:
    def __init__(self, cursor, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()


class PostgreSQLConnection:
    dialect = "postgresql"

    def __init__(self, connection, pool, *, statement_timeout_ms=15000, lock_timeout_ms=5000,
                 idle_transaction_timeout_ms=10000, actor_context_enabled=False,
                 actor_hmac_key=None, actor_key_id=""):
        self._connection = connection
        self._pool = pool
        self._closed = False
        self._identity = None
        self._actor_context_enabled = bool(actor_context_enabled)
        self._actor_hmac_key = actor_hmac_key
        self._actor_key_id = str(actor_key_id or "")
        if self._actor_context_enabled and (not isinstance(actor_hmac_key, bytes) or len(actor_hmac_key) < 32):
            raise RuntimeError("Trusted PostgreSQL actor context is enabled but its key is unavailable.")
        self._timeouts = (
            max(1000, int(statement_timeout_ms)),
            max(250, int(lock_timeout_ms)),
            max(1000, int(idle_transaction_timeout_ms)),
        )

    def _status_is_idle(self):
        try:
            status = self._connection.info.transaction_status
            return status == 0 or getattr(status, "name", str(status)).upper() == "IDLE"
        except Exception as error:
            raise RuntimeError("Cannot safely inspect PostgreSQL transaction state.") from error

    def _apply_local_context(self):
        timeout, lock_timeout, idle_timeout = self._timeouts
        self._connection.execute(
            "SELECT set_config('statement_timeout', %s, true), "
            "set_config('lock_timeout', %s, true), "
            "set_config('idle_in_transaction_session_timeout', %s, true)",
            (str(timeout), str(lock_timeout), str(idle_timeout)),
        )
        if not self._actor_context_enabled:
            return
        if self._identity is None:
            self._connection.execute("SELECT zendoc_private.clear_actor_context()")
            return
        from .postgres_identity import make_actor_assertion

        actor_id, actor_role = self._identity
        payload, signature = make_actor_assertion(
            actor_id, actor_role, self._actor_hmac_key, self._actor_key_id,
        )
        self._connection.execute(
            "SELECT zendoc_private.bind_actor_assertion(%s, %s)",
            (payload, signature),
        )

    def set_request_identity(self, user_id=None, role=None):
        """Set trusted actor context for this request's current and next transactions.

        Callers must pass an actor resolved by ZENDOC's authenticated session or
        credential path. Actor identity is never copied into mutable PostgreSQL
        GUCs; when enabled, a server HMAC assertion is bound by the private SQL
        verifier to the current backend and transaction.
        """
        if user_id in (None, ""):
            identity = (None, None)
        else:
            actor_id = int(user_id)
            if actor_id < 1:
                raise ValueError("PostgreSQL actor id must be positive.")
            actor_role = str(role or "").strip().lower()
            if actor_role not in {"patient", "doctor", "hospital", "pharmacy", "government", "admin"}:
                raise ValueError("PostgreSQL actor role is invalid.")
            identity = (actor_id, actor_role)
        self._identity = identity
        # Refresh the current transaction immediately after authentication; if
        # it is idle, SET LOCAL starts the next transaction with this context.
        self._apply_local_context()

    def resolve_api_token(self, token_hash, token_type):
        """Use the narrowly scoped migration-installed token resolver when RLS is enabled."""
        cursor = self.execute(
            "SELECT user_id, role FROM zendoc_private.resolve_api_token(?, ?)",
            (str(token_hash), str(token_type)),
        )
        return cursor.fetchone()

    def execute(self, sql, params=()):
        translated, returns_id = translate_sql(sql)
        # SET LOCAL values are re-established at every new transaction. This is
        # compatible with transaction-mode poolers and does not leak state when
        # a connection is returned to the local client pool.
        if self._status_is_idle():
            if re.match(r"^\s*BEGIN(?:\s|$)", translated, flags=re.IGNORECASE):
                self._connection.execute(translated, tuple(params or ()))
                self._apply_local_context()
                return PostgreSQLCursor(self._connection.cursor())
            self._apply_local_context()
        cursor = self._connection.execute(translated, tuple(params or ()))
        inserted_id = None
        if returns_id:
            row = cursor.fetchone()
            if row:
                inserted_id = row.get("id") if hasattr(row, "get") else row[0]
        return PostgreSQLCursor(cursor, inserted_id)

    def executescript(self, script):
        cursor = None
        for statement in split_sql_script(script):
            cursor = self.execute(statement)
        return cursor

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if not getattr(self._connection, "closed", False) and not self._status_is_idle():
                self._connection.rollback()
        except Exception:
            pass
        self._pool.putconn(self._connection)


def normalize_transaction_pooler_url(database_url, *, require_ssl=True):
    url = str(database_url or "").strip().replace("postgresql+psycopg://", "postgresql://", 1)
    parts = urlsplit(url)
    if parts.scheme not in {"postgres", "postgresql"} or not parts.hostname:
        raise ValueError("DATABASE_URL must be a PostgreSQL connection URI.")
    query = parse_qsl(parts.query, keep_blank_values=True)
    options = dict(query)
    require_ssl = bool(require_ssl or parts.hostname.lower().endswith((".supabase.co", ".pooler.supabase.com")))
    if require_ssl and options.get("sslmode", "").lower() == "disable":
        raise ValueError("PostgreSQL TLS is required; sslmode=disable is not allowed.")
    if require_ssl and not options.get("sslmode"):
        query.append(("sslmode", "require"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def create_postgresql_pool(database_url, *, max_size=1, timeout=3, connect_timeout=10,
                           statement_timeout_ms=15000, lock_timeout_ms=5000,
                           idle_transaction_timeout_ms=10000, require_ssl=True):
    try:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
    except ImportError as error:  # pragma: no cover - exercised in a misbuilt deployment
        raise RuntimeError(
            "PostgreSQL pooling is configured but psycopg-pool is unavailable. Install project requirements."
        ) from error

    url = normalize_transaction_pooler_url(database_url, require_ssl=require_ssl)
    pool = ConnectionPool(
        conninfo=url,
        min_size=0,
        max_size=max(1, min(int(max_size), 8)),
        timeout=max(1, min(int(timeout), 15)),
        max_idle=60,
        max_lifetime=300,
        check=ConnectionPool.check_connection,
        kwargs={
            "row_factory": dict_row,
            "connect_timeout": max(2, min(int(connect_timeout), 30)),
            # Supabase shared transaction pooling does not preserve prepared
            # statements across backend transactions.
            "prepare_threshold": None,
        },
        open=True,
    )
    return pool


def connect_postgresql(database_url, *, pool, statement_timeout_ms=15000,
                       lock_timeout_ms=5000, idle_transaction_timeout_ms=10000,
                       pool_timeout=3, actor_context_enabled=None,
                       actor_hmac_key=None, actor_key_id=None):
    if actor_context_enabled is None:
        actor_context_enabled = os.environ.get("ZENDOC_DATABASE_ACTOR_CONTEXT_ENABLED") == "1"
    if actor_context_enabled and actor_hmac_key is None:
        from .postgres_identity import decode_hmac_key

        try:
            actor_hmac_key = decode_hmac_key(os.environ.get("ZENDOC_DATABASE_ACTOR_HMAC_KEY", ""))
        except Exception as error:
            raise RuntimeError("Trusted PostgreSQL actor context is enabled but its key is invalid.") from error
    if actor_key_id is None:
        actor_key_id = os.environ.get("ZENDOC_DATABASE_ACTOR_KEY_ID", "v1")
    try:
        connection = pool.getconn(timeout=max(1, min(int(pool_timeout), 15)))
    except Exception as error:
        raise RuntimeError("PostgreSQL connection pool could not provide a healthy connection.") from error
    return PostgreSQLConnection(
        connection,
        pool,
        statement_timeout_ms=statement_timeout_ms,
        lock_timeout_ms=lock_timeout_ms,
        idle_transaction_timeout_ms=idle_transaction_timeout_ms,
        actor_context_enabled=actor_context_enabled,
        actor_hmac_key=actor_hmac_key,
        actor_key_id=actor_key_id,
    )


def is_postgresql_integrity_error(error):
    sqlstate = str(getattr(error, "sqlstate", "") or "")
    return sqlstate.startswith("23")
