"""Explicit non-production-only PostgreSQL migration operator command."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from zendoc.database_migrations import MigrationError, apply_migrations, migration_plan, rollback_migration
from scripts.database_schema_inventory import InventoryError, verify_nonproduction_target


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Read the checksummed migration ledger and local plan.")
    commands.add_parser("apply", help="Apply pending additive migrations in order.")
    rollback = commands.add_parser("rollback", help="Run one reviewed down migration.")
    rollback.add_argument("version")
    args = parser.parse_args(argv)

    database_url = str(os.environ.get("ZENDOC_MIGRATION_DATABASE_URL") or "").strip()
    if not database_url:
        print("BLOCKED: set ZENDOC_MIGRATION_DATABASE_URL in the secure non-production operator environment.", file=sys.stderr)
        return 2
    target = urlsplit(database_url)
    if target.port == 6543 or (target.hostname or "").endswith(".pooler.supabase.com"):
        print("BLOCKED: migrations require the direct Supabase connection, not transaction pooling.", file=sys.stderr)
        return 2
    if args.command != "status" and str(os.environ.get("ZENDOC_ALLOW_SCHEMA_MIGRATIONS") or "").lower() != "true":
        print("BLOCKED: set ZENDOC_ALLOW_SCHEMA_MIGRATIONS=true only for the reviewed non-production migration run.", file=sys.stderr)
        return 2
    if args.command != "status" and str(os.environ.get("ZENDOC_SCHEMA_INVENTORY_APPROVED") or "").lower() != "true":
        print("BLOCKED: review the read-only schema inventory and set ZENDOC_SCHEMA_INVENTORY_APPROVED=true for this non-production target.", file=sys.stderr)
        return 2
    try:
        import psycopg

        with psycopg.connect(database_url, connect_timeout=10, sslmode="require", prepare_threshold=None) as conn:
            target_info = verify_nonproduction_target(conn, database_url)
            conn.rollback()
            if args.command == "status":
                result = migration_plan(conn)
            elif args.command == "apply":
                result = apply_migrations(conn)
            else:
                result = rollback_migration(conn, args.version)
            result["target"] = target_info
            print(result)
        return 0
    except (InventoryError, MigrationError) as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        # Avoid echoing the connection URI or driver exception parameters.
        print(f"FAILED: migration command encountered {type(error).__name__}.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
