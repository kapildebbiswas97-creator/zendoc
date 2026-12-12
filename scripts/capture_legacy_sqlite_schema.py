"""Capture the complete schema produced by legacy app startup in disposable SQLite.

This is an offline schema inventory tool. It creates a temporary local SQLite
database, invokes TESTING startup initializers, records schema DDL and foreign
key dependencies, then deletes the temporary directory on process exit.
It never reads DATABASE_URL or connects to PostgreSQL.
"""
from __future__ import annotations

import ast
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zendoc import create_app
from zendoc.db import get_db


OUT = ROOT / "docs" / "LEGACY_SQLITE_SCHEMA_INVENTORY.json"
TABLE_RE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`]?([A-Za-z_][A-Za-z0-9_]*)", re.I)


def _source_map():
    found: dict[str, set[str]] = {}
    for path in sorted((ROOT / "zendoc").rglob("*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT).as_posix()
        for table in TABLE_RE.findall(text):
            if table.upper() in {"IF", "NOT", "EXISTS"}:
                continue
            found.setdefault(table, set()).add(rel)
    return found


def _initializer_map():
    found: dict[str, set[str]] = {}
    for path in sorted((ROOT / "zendoc").rglob("*.py")):
        source = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name != "init_db" and not node.name.startswith("ensure_"):
                continue
            body = ast.get_source_segment(source, node) or ""
            for table in TABLE_RE.findall(body):
                found.setdefault(table, set()).add(f"{path.relative_to(ROOT).as_posix()}::{node.name}")
    return found


def _startup_initializers():
    source = (ROOT / "zendoc" / "__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "create_app"]
    names = set()
    if functions:
        for node in ast.walk(functions[0]):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                name = node.func.id
                if name == "init_db" or name.startswith("ensure_"):
                    names.add(name)
    return sorted(names)


def capture() -> dict:
    source_map = _source_map()
    initializer_map = _initializer_map()
    startup_initializers = _startup_initializers()
    with tempfile.TemporaryDirectory(prefix="zendoc-schema-inventory-") as tmp:
        db_path = Path(tmp) / "schema-only.db"
        app = create_app({
            "TESTING": True,
            "DATABASE_ENGINE": "sqlite",
            "DATABASE": str(db_path),
            "UPLOAD_FOLDER": str(Path(tmp) / "uploads"),
            "SECRET_KEY": "schema-inventory-only-not-for-authentication",
            "ADMIN_EMAIL": "inventory-owner@example.invalid",
            "ADMIN_PASSWORD": "InventoryOnly-NotARealCredential-9371",
            "RATE_LIMIT_PER_MINUTE": 1000,
            "AUTH_RATE_LIMIT_PER_MINUTE": 1000,
        })
        with app.app_context():
            db = get_db()
            tables = db.execute(
                """SELECT name,sql FROM sqlite_master WHERE type='table'
                   AND name NOT LIKE 'sqlite_%' ORDER BY name"""
            ).fetchall()
            indexes = db.execute(
                "SELECT name,tbl_name,sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL ORDER BY tbl_name,name"
            ).fetchall()
            triggers = db.execute(
                "SELECT name,tbl_name,sql FROM sqlite_master WHERE type='trigger' ORDER BY tbl_name,name"
            ).fetchall()
            inventory = []
            for row in tables:
                name = str(row["name"])
                fk_rows = db.execute(f'PRAGMA foreign_key_list("{name}")').fetchall()
                inventory.append({
                    "name": name,
                    "ddl": row["sql"],
                    "definition_files": sorted(source_map.get(name, set())),
                    "initializer_functions": sorted(initializer_map.get(name, set())),
                    "foreign_keys": [dict(item) for item in fk_rows],
                })
            result = {
                "provenance": "created by current TESTING SQLite create_app startup against a temporary local database",
                "source_branch": "codex/zendoc-unified-platform-20261212",
                "postgres_connected": False,
                "table_count": len(inventory),
                "source_declared_table_count": len(source_map),
                "index_count": len(indexes),
                "trigger_count": len(triggers),
                "tables": inventory,
                "source_declared_tables": [
                    {"name": name, "definition_files": sorted(source_files),
                     "initializer_functions": sorted(initializer_map.get(name, set())),
                     "created_during_startup": name in {table["name"] for table in inventory}}
                    for name, source_files in sorted(source_map.items())
                ],
                "source_declared_but_not_created_at_startup": sorted(
                    set(source_map) - {table["name"] for table in inventory}
                ),
                "startup_initializer_functions": startup_initializers,
                "indexes": [dict(row) for row in indexes],
                "triggers": [dict(row) for row in triggers],
                "limitations": [
                    "This records the schema created by startup initializers; it does not include tables created only by later user workflows unless startup creates them.",
                    "SQLite DDL is preserved verbatim as source evidence and is not a PostgreSQL migration.",
                    "definition_files are source matches and can be multiple when compatibility migrations repeat CREATE statements.",
                    "Production PostgreSQL catalog inventory remains required before any live schema migration or RLS rollout.",
                ],
            }
        return result


def main() -> int:
    result = capture()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in (
        "table_count", "source_declared_table_count", "index_count", "trigger_count", "postgres_connected"
    )}, indent=2))
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
