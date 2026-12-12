"""Generate the complete candidate ownership inventory; never enables RLS."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "docs" / "LEGACY_SQLITE_SCHEMA_INVENTORY.json"
OUTPUT = ROOT / "docs" / "POSTGRESQL_TENANT_POLICY_MATRIX.md"
ACTOR_NAMES = {
    "user_id", "owner_id", "patient_id", "requested_by", "requesting_user_id",
    "created_by", "actor_id", "doctor_id", "hospital_id", "pharmacy_id",
    "government_id", "booked_by", "granted_by", "recipient_id", "sender_id",
    "receiver_id", "member_id", "beneficiary_id", "account_id", "requester_id",
    "verified_by", "decided_by", "approved_by", "assigned_to", "provider_id",
}
GLOBAL_CANDIDATES = {
    "diagnostic_catalog", "geography_nodes", "geography_relationships",
    "geography_entity_links", "geography_import_regions", "medication_skus",
    "medical_knowledge_documents", "medical_knowledge_chunks", "medical_knowledge_ingestions",
    "public_data_refresh_state", "public_healthcare_entities", "public_health_campaigns",
    "network_sites", "integration_health_checks", "model_candidates",
}


def _table_rows() -> list[dict]:
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    rows = []
    for table in inventory["tables"]:
        columns = [str(column["name"]) for column in table.get("columns", [])]
        actor = [name for name in columns if name.lower() in ACTOR_NAMES or name.lower().endswith("_user_id")]
        organizations = [name for name in columns if "organization" in name.lower() or "tenant" in name.lower()]
        foreign_keys = [
            f"{edge.get('from_column')} → {edge.get('table')}.{edge.get('to_column')}"
            for edge in table.get("foreign_keys", [])
        ]
        if actor:
            candidate = "Actor scoped candidate; confirm meaning and relationship"
        elif organizations:
            candidate = "Organization scoped candidate; membership lookup required"
        elif table["name"].startswith("corporate_"):
            candidate = "Corporate founder scope candidate; owner relationship required"
        elif table["name"] in GLOBAL_CANDIDATES:
            candidate = "Global/reference candidate; write authority still requires review"
        elif foreign_keys:
            candidate = "Inherited scope candidate through listed foreign keys"
        else:
            candidate = "System/tenant scope unknown; review required"
        rows.append({
            "name": str(table["name"]),
            "actor": ", ".join(actor) or "—",
            "organization": ", ".join(organizations) or "—",
            "references": "; ".join(foreign_keys) or "—",
            "candidate": candidate,
        })
    pg_only = inventory.get("postgres_only_or_extension_gated_tables", {})
    for name, definition in pg_only.items():
        columns = [str(column["name"]) for column in definition.get("columns", [])]
        refs = []
        for column in definition.get("columns", []):
            if column.get("references"):
                refs.append(f"{column['name']} → {column['references']}")
        rows.append({
            "name": str(name),
            "actor": "—",
            "organization": "—",
            "references": "; ".join(refs) or "—",
            "candidate": "Inherited scope candidate through medical knowledge chunk/document",
        })
    return sorted(rows, key=lambda item: item["name"])


def main() -> int:
    rows = _table_rows()
    lines = [
        "# PostgreSQL Tenant Policy Matrix",
        "",
        f"Captured and declared table schemas mapped: **{len(rows)}**.",
        "",
        "This is a complete candidate inventory, not an approved authorization policy. A column name or foreign key does not prove tenant ownership. Every row remains `RLS OFF / NOT APPROVED` until routes, services, jobs, token scopes, patient consent, organization membership, and support/admin access are reviewed and tested against a disposable PostgreSQL database.",
        "",
        "| Table | Direct actor candidates | Organization candidates | Foreign-key scope paths | Candidate classification | RLS decision |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        cells = [row["name"], row["actor"], row["organization"], row["references"], row["candidate"], "OFF — review required"]
        lines.append("| " + " | ".join(value.replace("|", "\\|").replace("\n", " ") for value in cells) + " |")
    lines.extend([
        "",
        "## Required policy decisions",
        "",
        "- Resolve the authenticated actor through the signed assertion bridge; ordinary user-set GUCs are not trusted.",
        "- Define a policy per table, including read, insert, update, delete, service worker, owner, emergency, consent, and support paths.",
        "- Verify cross-tenant read, insert, update, and delete denial plus valid same-tenant access using a disposable PostgreSQL database.",
        "- Grant runtime table privileges only with an approved policy and test evidence; no runtime application-table grants are in the bootstrap file.",
        "- Do not enable RLS from this generated matrix. The table-specific candidate columns need source-code and domain-owner review.",
        "",
    ])
    OUTPUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Mapped {len(rows)} schemas to {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
