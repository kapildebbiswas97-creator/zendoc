"""Guard the generated legacy schema coverage map against source drift."""
from __future__ import annotations

import json
from pathlib import Path


def test_captured_schema_inventory_accounts_for_static_tables_and_fk_edges():
    path = Path(__file__).parents[1] / "docs" / "LEGACY_SQLITE_SCHEMA_INVENTORY.json"
    inventory = json.loads(path.read_text(encoding="utf-8"))

    captured = {table["name"] for table in inventory["tables"]}
    declared = {table["name"] for table in inventory["source_declared_tables"]}
    assert inventory["table_count"] == 183
    assert inventory["startup_table_count"] == 180
    assert inventory["source_declared_table_count"] == 184
    assert len(captured) == 183
    assert len(declared) == 184
    assert declared - captured == {"medical_knowledge_embeddings"}
    assert inventory["missing_foreign_key_targets"] == []
    assert inventory["foreign_key_dependency_cycles"] == []
    assert inventory["postgres_connected"] is False
    assert len(inventory["captured_lazy_initializer_functions"]) == 3
