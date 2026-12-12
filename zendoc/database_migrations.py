"""Explicit, checksummed PostgreSQL migrations (never run by app startup)."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path


MIGRATIONS_DIR = Path(__file__).with_name("migrations")
LEDGER = "public.zendoc_schema_migrations"
_VERSION_RE = re.compile(r"^V(?P<version>\d{4,})__(?P<name>[a-z0-9_]+)\.up\.sql$")


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    up_sql: str
    down_sql: str
    checksum: str
    path: Path


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    migrations = []
    seen = set()
    for path in Path(directory).glob("V*.up.sql"):
        match = _VERSION_RE.match(path.name)
        if not match:
            raise MigrationError(f"Invalid migration filename: {path.name}")
        version, name = match.group("version"), match.group("name")
        if version in seen:
            raise MigrationError(f"Duplicate migration version: {version}")
        seen.add(version)
        down_path = path.with_name(path.name.replace(".up.sql", ".down.sql"))
        if not down_path.is_file():
            raise MigrationError(f"Reversible migration is missing rollback SQL: {down_path.name}")
        up_sql, down_sql = path.read_text(encoding="utf-8"), down_path.read_text(encoding="utf-8")
        if not up_sql.strip() or not down_sql.strip():
            raise MigrationError(f"Migration and rollback must both contain SQL: {path.name}")
        digest = hashlib.sha256((up_sql + "\0" + down_sql).encode("utf-8")).hexdigest()
        migrations.append(Migration(version, name, up_sql, down_sql, digest, path))
    return sorted(migrations, key=lambda migration: int(migration.version))


def ledger_exists(connection) -> bool:
    row = connection.execute("SELECT to_regclass(%s) AS name", (LEDGER,)).fetchone()
    return bool(row and row["name"])


def applied_migrations(connection) -> dict[str, str]:
    if not ledger_exists(connection):
        return {}
    rows = connection.execute(
        f"SELECT version, checksum FROM {LEDGER} ORDER BY version"
    ).fetchall()
    return {str(row["version"]): str(row["checksum"]) for row in rows}


def migration_plan(connection, directory: Path = MIGRATIONS_DIR) -> dict:
    migrations = discover_migrations(directory)
    applied = applied_migrations(connection)
    known = {migration.version: migration for migration in migrations}
    unknown = sorted(set(applied) - set(known))
    changed = sorted(
        version for version, checksum in applied.items()
        if version in known and known[version].checksum != checksum
    )
    pending = [migration.version for migration in migrations if migration.version not in applied]
    max_applied = max(applied, key=lambda version: int(version), default=None)
    out_of_order = [
        version for version in pending
        if max_applied is not None and int(version) < int(max_applied)
    ]
    return {
        "ledger_exists": ledger_exists(connection),
        "applied": sorted(applied),
        "pending": pending,
        "unknown_applied": unknown,
        "checksum_mismatch": changed,
        "out_of_order_pending": out_of_order,
        "safe_to_apply": not unknown and not changed and not out_of_order,
    }


def _execute_script(connection, sql: str):
    # Psycopg supports multiple statements in a no-parameter execute call when
    # automatic prepared statements are disabled (required by shared Supabase
    # transaction pooling). Do not interpolate secrets or dynamic SQL here.
    connection.execute(sql)


def _require_migration_roles(connection):
    caller = connection.execute(
        """SELECT r.rolname,r.rolcanlogin,r.rolsuper,r.rolbypassrls,
                  r.rolcreatedb,r.rolcreaterole,r.rolinherit,
                  pg_has_role(current_user,'zendoc_schema_owner','MEMBER') AS member_schema_owner,
                  pg_has_role(current_user,'zendoc_identity_owner','MEMBER') AS member_identity_owner
           FROM pg_roles r WHERE r.rolname=current_user"""
    ).fetchone()
    if (
        not caller
        or str(caller["rolname"]) != "zendoc_migrator"
        or not bool(caller["rolcanlogin"])
        or bool(caller["rolsuper"])
        or bool(caller["rolbypassrls"])
        or bool(caller["rolcreatedb"])
        or bool(caller["rolcreaterole"])
        or bool(caller["rolinherit"])
        or not bool(caller["member_schema_owner"])
        or not bool(caller["member_identity_owner"])
    ):
        raise MigrationError(
            "Connect as zendoc_migrator: a non-superuser login granted only the reviewed schema and identity owner roles."
        )
    owners = connection.execute(
        """SELECT rolname,rolcanlogin,rolsuper,rolbypassrls,rolcreatedb,rolcreaterole
           FROM pg_roles WHERE rolname IN ('zendoc_schema_owner','zendoc_identity_owner')"""
    ).fetchall()
    owner_by_name = {str(item["rolname"]): item for item in owners}
    for name in ("zendoc_schema_owner", "zendoc_identity_owner"):
        owner = owner_by_name.get(name)
        if (
            not owner or bool(owner["rolcanlogin"]) or bool(owner["rolsuper"])
            or bool(owner["rolbypassrls"]) or bool(owner["rolcreatedb"])
            or bool(owner["rolcreaterole"])
        ):
            raise MigrationError(f"{name} must be a NOLOGIN role without elevated database privileges.")
    role = connection.execute(
        """SELECT oid,rolcanlogin,rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,rolinherit,
                  pg_has_role('zendoc_runtime','zendoc_schema_owner','MEMBER') AS can_own_schema,
                  pg_has_role('zendoc_runtime','zendoc_identity_owner','MEMBER') AS can_own_identity
           FROM pg_roles WHERE rolname='zendoc_runtime'"""
    ).fetchone()
    if not role:
        raise MigrationError("Create the dedicated zendoc_runtime role before applying migrations.")
    if (
        not bool(role["rolcanlogin"]) or bool(role["rolsuper"]) or bool(role["rolbypassrls"])
        or bool(role["rolcreatedb"]) or bool(role["rolcreaterole"]) or bool(role["rolinherit"])
        or bool(role["can_own_schema"]) or bool(role["can_own_identity"])
    ):
        raise MigrationError(
            "zendoc_runtime must be a login role without superuser, BYPASSRLS, or migration-owner membership."
        )
    owned = connection.execute(
        """SELECT COUNT(*) AS owned_count FROM pg_class c
           JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relowner=%s""",
        (role["oid"],),
    ).fetchone()
    if int(owned["owned_count"] or 0) > 0:
        raise MigrationError("zendoc_runtime must not own application tables.")


def _require_auth_schema_and_runtime_role(connection):
    rows = connection.execute(
        """SELECT table_name, column_name
           FROM information_schema.columns
           WHERE table_schema='public'
             AND table_name IN ('users','api_tokens')"""
    ).fetchall()
    found = {(str(row["table_name"]), str(row["column_name"])) for row in rows}
    required = {
        ("users", "id"), ("users", "role"), ("users", "active"),
        ("api_tokens", "user_id"), ("api_tokens", "token_hash"),
        ("api_tokens", "token_type"), ("api_tokens", "revoked_at"),
    }
    missing = sorted(required - found)
    if missing:
        raise MigrationError(
            "Identity migration schema preflight failed; missing public columns: "
            + ", ".join(f"{table}.{column}" for table, column in missing)
        )
def apply_migrations(connection, *, directory: Path = MIGRATIONS_DIR) -> dict:
    migrations = discover_migrations(directory)
    _require_migration_roles(connection)
    plan = migration_plan(connection, directory)
    if not plan["safe_to_apply"]:
        raise MigrationError(
            "Migration history drift detected; refusing to apply. "
            f"Unknown={plan['unknown_applied']}, checksum_mismatch={plan['checksum_mismatch']}, "
            f"out_of_order_pending={plan['out_of_order_pending']}"
        )
    pending = [migration for migration in migrations if migration.version in plan["pending"]]
    if not pending:
        return {**plan, "applied_now": []}
    applied_now = []
    for migration in pending:
        try:
            if migration.version >= "0001":
                _require_auth_schema_and_runtime_role(connection)
            with connection.transaction():
                connection.execute("SET LOCAL statement_timeout='30000ms'")
                connection.execute("SET LOCAL lock_timeout='5000ms'")
                connection.execute("SELECT pg_advisory_xact_lock(741020261211)")
                connection.execute("SET LOCAL ROLE zendoc_schema_owner")
                connection.execute(
                    f"CREATE TABLE IF NOT EXISTS {LEDGER} ("
                    "version text PRIMARY KEY, name text NOT NULL, "
                    "checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
                )
                # Recheck after lock: another operator may have migrated while
                # this process waited.
                current = applied_migrations(connection)
                if migration.version in current:
                    if current[migration.version] != migration.checksum:
                        raise MigrationError(f"Checksum mismatch for {migration.version}")
                    continue
                _execute_script(connection, migration.up_sql)
                connection.execute(
                    f"INSERT INTO {LEDGER}(version,name,checksum) VALUES (%s,%s,%s)",
                    (migration.version, migration.name, migration.checksum),
                )
            applied_now.append(migration.version)
        except Exception as error:
            raise MigrationError(
                f"Migration {migration.version} failed and was rolled back: {type(error).__name__}. "
                "See the operator's secured database logs for details."
            ) from error
    return {**migration_plan(connection, directory), "applied_now": applied_now}


def rollback_migration(connection, version: str, *, directory: Path = MIGRATIONS_DIR) -> dict:
    migration = next((m for m in discover_migrations(directory) if m.version == str(version)), None)
    if migration is None:
        raise MigrationError(f"Unknown migration version: {version}")
    try:
        with connection.transaction():
            connection.execute("SET LOCAL statement_timeout='30000ms'")
            connection.execute("SET LOCAL lock_timeout='5000ms'")
            connection.execute("SELECT pg_advisory_xact_lock(741020261211)")
            connection.execute("SET LOCAL ROLE zendoc_schema_owner")
            applied = applied_migrations(connection)
            if version not in applied:
                raise MigrationError(f"Migration {version} is not applied")
            if applied[version] != migration.checksum:
                raise MigrationError(f"Checksum mismatch for {version}; refusing rollback")
            later = [item for item in applied if int(item) > int(version)]
            if later:
                raise MigrationError(
                    f"Refusing out-of-order rollback of {version}; later versions are applied: {sorted(later)}"
                )
            _execute_script(connection, migration.down_sql)
            connection.execute(f"DELETE FROM {LEDGER} WHERE version=%s", (version,))
        return {"rolled_back": version, **migration_plan(connection, directory)}
    except MigrationError:
        raise
    except Exception as error:
        raise MigrationError(
            f"Rollback of {version} failed and was rolled back: {type(error).__name__}. "
            "See the operator's secured database logs for details."
        ) from error
