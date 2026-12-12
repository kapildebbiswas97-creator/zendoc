"""Capture the complete schema produced by legacy app startup in disposable SQLite.

This is an offline schema inventory tool. It creates a temporary local SQLite
database, invokes TESTING startup initializers, records schema DDL and foreign
key dependencies, then deletes the temporary directory on process exit.
It never reads DATABASE_URL or connects to PostgreSQL.
"""
from __future__ import annotations

import ast
from graphlib import CycleError, TopologicalSorter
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
            startup_table_names = {
                str(row["name"])
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            # These schemas are installed lazily by their feature modules, so
            # startup-only capture would omit routes that create them on demand.
            # Every call below is restricted to the temporary SQLite app above.
            from zendoc.direct_uploads import ensure_upload_intent_schema
            from zendoc.integration_probes import ensure_integration_probe_schema
            from zendoc.public_data_refresh import ensure_public_refresh_schema

            lazy_initializers = {
                "zendoc.direct_uploads.ensure_upload_intent_schema": ensure_upload_intent_schema,
                "zendoc.integration_probes.ensure_integration_probe_schema": ensure_integration_probe_schema,
                "zendoc.public_data_refresh.ensure_public_refresh_schema": ensure_public_refresh_schema,
            }
            for initializer in lazy_initializers.values():
                initializer()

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
            foreign_key_edges = []
            for row in tables:
                name = str(row["name"])
                fk_rows = db.execute(f'PRAGMA foreign_key_list("{name}")').fetchall()
                column_rows = db.execute(f'PRAGMA table_info("{name}")').fetchall()
                foreign_key_edges.extend(
                    {
                        "from_table": name,
                        "from_column": str(item["from"]),
                        "to_table": str(item["table"]),
                        "to_column": str(item["to"]),
                        "on_update": str(item["on_update"]),
                        "on_delete": str(item["on_delete"]),
                        "match": str(item["match"]),
                    }
                    for item in fk_rows
                )
                inventory.append({
                    "name": name,
                    "ddl": row["sql"],
                    "definition_files": sorted(source_map.get(name, set())),
                    "initializer_functions": sorted(initializer_map.get(name, set())),
                    "columns": [
                        {
                            "name": str(column["name"]),
                            "type": str(column["type"] or ""),
                            "not_null": bool(column["notnull"]),
                            "default": column["dflt_value"],
                            "primary_key_position": int(column["pk"] or 0),
                        }
                        for column in column_rows
                    ],
                    "foreign_keys": [dict(item) for item in fk_rows],
                })
            table_names = {table["name"] for table in inventory}
            missing_fk_targets = sorted({
                edge["to_table"] for edge in foreign_key_edges
                if edge["to_table"] not in table_names
            })
            dependencies = {
                table["name"]: {
                    edge["to_table"] for edge in foreign_key_edges
                    if edge["from_table"] == table["name"]
                    and edge["to_table"] in table_names
                    and edge["to_table"] != table["name"]
                }
                for table in inventory
            }
            try:
                dependency_order = list(TopologicalSorter(dependencies).static_order())
                dependency_cycles = []
            except CycleError as error:
                dependency_order = []
                dependency_cycles = [str(item) for item in error.args[1]]
            ddl_text = "\n".join(str(table["ddl"] or "") for table in inventory)
            result = {
                "provenance": "created by current TESTING SQLite create_app startup against a temporary local database",
                "source_branch": "codex/zendoc-unified-platform-20261212",
                "postgres_connected": False,
                "table_count": len(inventory),
                "startup_table_count": len(startup_table_names),
                "source_declared_table_count": len(source_map),
                "index_count": len(indexes),
                "trigger_count": len(triggers),
                "foreign_key_count": len(foreign_key_edges),
                "tables_with_foreign_keys": sum(bool(table["foreign_keys"]) for table in inventory),
                "missing_foreign_key_targets": missing_fk_targets,
                "foreign_key_dependency_order": dependency_order,
                "foreign_key_dependency_cycles": dependency_cycles,
                "sqlite_ddl_features": {
                    "autoincrement_columns": len(re.findall(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", ddl_text, re.I)),
                    "check_constraints": len(re.findall(r"\bCHECK\s*\(", ddl_text, re.I)),
                    "strict_tables": sum(bool(re.search(r"\bSTRICT\s*$", str(table["ddl"] or ""), re.I)) for table in inventory),
                    "without_rowid_tables": sum("WITHOUT ROWID" in str(table["ddl"] or "").upper() for table in inventory),
                    "datetime_now_expressions": len(re.findall(r"datetime\s*\(\s*'now'", ddl_text, re.I)),
                },
                "tables": inventory,
                "source_declared_tables": [
                    {"name": name, "definition_files": sorted(source_files),
                     "initializer_functions": sorted(initializer_map.get(name, set())),
                    "created_during_startup": name in startup_table_names,
                     "captured_by_lazy_initializer": name not in startup_table_names
                     and name in {table["name"] for table in inventory},
                     "captured": name in {table["name"] for table in inventory}}
                    for name, source_files in sorted(source_map.items())
                ],
                "source_declared_but_not_created_at_startup": sorted(
                    set(source_map) - startup_table_names
                ),
                "source_declared_not_captured": sorted(
                    set(source_map) - {table["name"] for table in inventory}
                ),
                "startup_initializer_functions": startup_initializers,
                "captured_lazy_initializer_functions": sorted(lazy_initializers),
                "postgres_only_or_extension_gated_tables": {
                    "medical_knowledge_embeddings": {
                        "definition": "zendoc/medical_hybrid_retrieval.py::ensure_pgvector_schema",
                        "reason_not_captured": "Requires PostgreSQL with the vector extension; the offline capture intentionally never connects to PostgreSQL.",
                        "columns": [
                            {"name": "chunk_uid", "type": "TEXT", "not_null": True, "primary_key": True, "references": "medical_knowledge_chunks(chunk_uid)", "on_delete": "CASCADE"},
                            {"name": "embedding_model", "type": "TEXT", "not_null": True},
                            {"name": "dimensions", "type": "INTEGER", "not_null": True},
                            {"name": "embedding", "type": "vector", "not_null": True},
                            {"name": "created_at", "type": "TEXT", "not_null": True},
                            {"name": "updated_at", "type": "TEXT", "not_null": True},
                        ],
                        "indexes": [
                            "CREATE INDEX IF NOT EXISTS idx_medical_embeddings_model ON medical_knowledge_embeddings(embedding_model, dimensions)"
                        ],
                        "required_extension": "vector",
                    }
                },
                "indexes": [dict(row) for row in indexes],
                "triggers": [dict(row) for row in triggers],
                "limitations": [
                    "This records startup schemas plus the explicitly listed safe lazy SQLite initializers; arbitrary workflow-dependent DDL may require further static review.",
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
        "table_count", "startup_table_count", "source_declared_table_count",
        "index_count", "foreign_key_count", "trigger_count", "postgres_connected"
    )}, indent=2))
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
