"""Build honest per-route, per-schema, per-tool, and per-agent acceptance ledgers.

The source inventory is not test evidence. Only the explicitly enumerated local
synthetic executions below receive PARTIAL status; all other records remain
NOT TESTED or BLOCKED until individually exercised and independently verified.
"""
from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
inventory = json.loads((DOCS / "PLATFORM_FEATURE_INVENTORY.json").read_text(encoding="utf-8"))
schema = json.loads((DOCS / "LEGACY_SQLITE_SCHEMA_INVENTORY.json").read_text(encoding="utf-8"))
evidence_path = ROOT / "outputs" / "acceptance" / "specialist-execution-evidence.json"
local_evidence = json.loads(evidence_path.read_text(encoding="utf-8")) if evidence_path.exists() else {}

route_evidence = {
    "zendoc.routes.home": ("PARTIAL", "Local disposable Flask app returned HTTP 200 for GET /. This is a landing-route smoke check only."),
    "zendoc.routes.login": ("PARTIAL", "Synthetic test accounts logged in through local routes; no registration/Terms flow was performed in the evidence run."),
    "zendoc.routes.dashboard": ("PARTIAL", "Synthetic patient, doctor, hospital, pharmacy, government and owner/admin dashboards returned HTTP 200; workflows beyond dashboard rendering are not implied."),
    "zendoc.specialist_agents.agent_os_page": ("PARTIAL", "Local synthetic patient GET and POST workflow returned HTTP 200. Current regression asserts the shared task exists in running state before care-chain preparation and tools, then verifies persisted redacted evidence. No visual screenshot or model-provider execution."),
    "zendoc.health_routes.api_health_profile": ("PARTIAL", "Disposable SQLite API: authorized patient update/read HTTP 200; cross-patient read/write HTTP 403; unauthenticated read HTTP 401; denied update left the original synthetic value unchanged."),
    "zendoc.corporate.routes.command_center": ("PARTIAL", "Synthetic owner loaded /corporate/ with HTTP 200; a doctor received HTTP 403. This does not accept all Corporate Office role workflows."),
    "zendoc.corporate.routes.create_objective": ("PARTIAL", "Local owner created one internal, recorded-data-only objective; HTTP 200 and objective persisted in disposable SQLite."),
    "zendoc.corporate.routes.plan_objective": ("PARTIAL", "Local owner planned the internal objective; HTTP 200 and tasks persisted. No external research or outreach was authorized."),
    "zendoc.corporate.routes.run_objective": ("PARTIAL", "Local owner ran recorded-data-only tasks; three shared tasks completed and an internal report row was independently read back. No bank, audited, revenue, or external-contact result was claimed."),
}

tested_tables = {
    "users": "Synthetic isolated accounts were inserted/read by local acceptance setup.",
    "patient_health_profiles": "Cross-tenant API denial and preservation of Patient A's synthetic profile value were verified in disposable SQLite.",
    "agent_tasks": "Local specialist and Corporate tasks were read back with their persisted states.",
    "agent_task_events": "New specialist tests assert task state transitions and evidence event persistence.",
    "agent_task_evidence": "New specialist test asserts a redacted trace hash/pointer and source_verified=false.",
    "platform_events": "Specialist execution correlation is referenced by evidence; complete event-store durability/restart was not verified.",
    "corporate_tasks": "Three internal objective tasks were read back in the local disposable run.",
    "corporate_objectives": "One internal objective was created and read through the local Corporate workflow.",
    "corporate_reports": "One internal generated report row was read back; it used recorded founder-entered data only.",
}

tested_tools = {
    "get_health_memory_context": "Executed by HealthMemoryAgent in a synthetic local test and independently checked through task/tool evidence assertions.",
    "search_health_memory_evidence": "Executed by HealthMemoryAgent in a synthetic local test and independently checked through task/tool evidence assertions.",
    "finance_snapshot": "Executed in a local Corporate internal objective using recorded data only.",
    "cashflow_report": "Executed by CFO_Cashflow_Analyst in a local Corporate internal objective using recorded data only.",
    "report_generate": "Executed by AI_CEO to create an internal report; no external distribution occurred.",
}

probe_blockers = {
    "database": "BLOCKED: no explicitly disposable PostgreSQL target or local PostgreSQL server was available; migrations/RLS were not applied.",
    "smtp": "BLOCKED: no authorized disposable SMTP sink was identified; no email was sent.",
    "object_storage": "BLOCKED: no disposable storage bucket was configured; no upload/restore was attempted.",
    "razorpay": "BLOCKED: no payment sandbox credentials were supplied; no payment API or charge was attempted.",
    "official_public_data": "BLOCKED: no authorized official-service test tenant or transaction endpoint was identified.",
    "turn": "BLOCKED: no two-device TURN test environment was available; no live call was attempted.",
    "places": "BLOCKED: live Places probe may incur cost and was not authorized; no provider result is asserted from it.",
    "ai_runtime": "BLOCKED: no model-provider call was used in the acceptance run; local deterministic fallback is not provider verification.",
}

def md(value: object) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def tool_record(tool: dict) -> tuple[str, str]:
    key = str(tool.get("key") or tool.get("name") or "")
    if key in tested_tools:
        return "PARTIAL", tested_tools[key]
    return "NOT TESTED", "No individual execution and independent outcome verification recorded in this acceptance run. Registry presence is not proof of working behavior."


def generate_feature_ledger() -> None:
    records: list[tuple[str, str, str, str, str, str, str, str]] = []
    for index, route in enumerate(inventory["routes"], 1):
        endpoint = route.get("endpoint") or route.get("handler") or "unknown"
        status, result = route_evidence.get(endpoint, ("NOT TESTED", "No feature-specific acceptance execution recorded. Source inventory and heuristic test links are not proof."))
        command = (
            "python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q; exit 0 (focused route code regression)"
            if endpoint == "zendoc.specialist_agents.agent_os_page"
            else "Direct local HTTP exercise; exact command transcript and process exit code were not retained."
            if status == "PARTIAL"
            else "Not individually executed; no command or exit code."
        )
        records.append((
            f"ROUTE-{index:04d}", f"{route.get('method')} {route.get('path')}",
            md(route.get("blueprint_or_namespace")), status, command,
            md(route.get("backend_file")), md(route.get("frontend_templates") or "—"), result,
        ))

    table_names = {str(item.get("name")) for item in schema.get("tables", [])}
    for index, declared in enumerate(schema.get("source_declared_tables", []), 1):
        name = str(declared.get("name") if isinstance(declared, dict) else declared)
        if not name:
            continue
        if name in tested_tables:
            status, result = "PARTIAL", tested_tables[name]
        else:
            status = "NOT TESTED"
            result = "No table-specific persistence/restart/security acceptance was recorded. This row identifies a declared schema object, not verified storage behavior."
        state = "captured SQLite schema" if name in table_names else "declared schema; not in captured startup schema"
        command = (
            "python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q; exit 0"
            if name in {"agent_tasks", "agent_task_events", "agent_task_evidence"}
            else "Direct local API/route read-back; exact command transcript and process exit code were not retained."
            if status == "PARTIAL"
            else "Not individually executed; no command or exit code."
        )
        records.append((f"TABLE-{index:03d}", name, state, status, command,
                        md(declared.get("definition_files", []) if isinstance(declared, dict) else ""), "—", result))

    counter = 0
    for domain, tool_list in (("healthcare", inventory["healthcare_tool_registry"]), ("corporate", inventory["corporate_tool_registry"])):
        for tool in tool_list:
            counter += 1
            status, result = tool_record(tool)
            tool_name = tool.get("key") or tool.get("name")
            command = (
                "python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q; exit 0"
                if tool_name in {"get_health_memory_context", "search_health_memory_evidence"}
                else "Direct local Corporate workflow; exact command transcript and process exit code were not retained."
                if tool_name in tested_tools
                else "Not individually executed; no command or exit code."
            )
            records.append((f"TOOL-{domain.upper()}-{counter:03d}", md(tool_name), domain, status, command,
                            md(tool.get("registry_file")), md(tool.get("allowed_agents") or tool.get("permission")), result))

    for probe in inventory["external_integration_probes"]:
        key = str(probe.get("key") or "")
        records.append((f"INTEGRATION-{key}", md(probe.get("declared_properties", {}).get("label") or key),
                        "external/service dependency", "BLOCKED", "Not run; no authorized isolated target; no exit code.", md(probe.get("source_file")),
                        "authorization/infrastructure required", probe_blockers.get(key, "BLOCKED: no authorized isolated target was available.")))

    counts = {status: sum(1 for row in records if row[3] == status) for status in ("PASS", "PARTIAL", "BLOCKED", "FAIL", "NOT TESTED")}
    lines = [
        "# Feature-by-Feature Acceptance Ledger", "",
        f"Generated from the current source inventory on branch `{inventory.get('branch')}`. This ledger has {len(records)} individual records: {len(inventory['routes'])} route declarations, {len(inventory['healthcare_tool_registry']) + len(inventory['corporate_tool_registry'])} registered tools, {len(inventory['external_integration_probes'])} integration probes, and {len(inventory['source_declared_tables']) if 'source_declared_tables' in inventory else len(schema.get('source_declared_tables', []))} statically declared schema objects.", "",
        "A route declaration is not a unique product feature and a source mapping is not proof of user acceptance. The rows below are separate acceptance surfaces. Each surface remains NOT TESTED unless the specific route/table/tool was executed and its outcome independently checked. PARTIAL indicates only the exact local case named; it is not a full feature PASS. PostgreSQL and external integrations were not used.", "",
        "## Coverage totals", "",
        "| Status | Count |", "|---|---:|",
    ]
    lines += [f"| {status} | {count} |" for status, count in counts.items()]
    lines += ["", "## Individual records", "", "| ID | Feature/surface | Role/domain | Status | Test command / exit | Interface/source | Related template/permission | Expected/actual result and evidence |", "|---|---|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(md(value) for value in row) + " |" for row in records]
    lines += ["", "## Evidence sources", "", "- Current source inventory: [PLATFORM_FEATURE_INVENTORY.json](PLATFORM_FEATURE_INVENTORY.json). Route test associations in it are heuristic only.", "- Schema capture: [LEGACY_SQLITE_SCHEMA_INVENTORY.json](LEGACY_SQLITE_SCHEMA_INVENTORY.json). It records 186 captured SQLite schemas (183 startup and 3 lazy), 187 source-declared names including one pgvector-only object; it is not PostgreSQL execution evidence.", "- Redacted actual execution IDs, tool names, evidence digest and correlated event types: [specialist-execution-evidence.json](../outputs/acceptance/specialist-execution-evidence.json). The database was temporary SQLite and deleted after capture; the evidence remains marked unverified at source.", "- Focused execution and local role evidence: [END_TO_END_TEST_RESULTS.md](END_TO_END_TEST_RESULTS.md), [REAL_USER_DEMONSTRATION.md](REAL_USER_DEMONSTRATION.md), and [SECURITY_AND_TENANT_ISOLATION_RESULTS.md](SECURITY_AND_TENANT_ISOLATION_RESULTS.md).", "- Reproduce the source-based generation with `python scripts/generate_feature_inventory.py` and then `python scripts/generate_acceptance_evidence_docs.py`.", ""]
    (DOCS / "FEATURE_BY_FEATURE_ACCEPTANCE.md").write_text("\n".join(lines), encoding="utf-8")


def generate_agent_ledger() -> None:
    agents = []
    for domain, entries in (("Healthcare", inventory["agents"]), ("Corporate Office", inventory["corporate_agents"])):
        for item in entries:
            identifier = str(item.get("identifier") or "")
            test_detail = None
            status = "NOT TESTED"
            if identifier == "HealthMemoryAgent":
                status = "PARTIAL"
                run_id = local_evidence.get("execution_correlation_id")
                task_id = local_evidence.get("task_id")
                evidence_id = local_evidence.get("evidence_id")
                capture = (
                    f" Current isolated capture: task `{task_id}`, evidence `{evidence_id}`, correlation `{run_id}`; see [redacted JSON evidence](../outputs/acceptance/specialist-execution-evidence.json)."
                    if run_id else ""
                )
                test_detail = "Actual local synthetic task: ‘Summarize my recent health history’. Current regression `tests/test_specialist_durable_dispatch_v1.py::test_shared_task_exists_before_healthcare_tools_and_keeps_redacted_evidence` asserts the shared task is already running before care-chain preparation and registered tools; it independently verifies completion, tool metadata, evidence hash/correlation pointer, and `source_verified=false`." + capture + " This does not validate a model provider or clinical correctness."
            elif identifier == "AI_CEO":
                status = "PARTIAL"
                test_detail = "Local Corporate owner objective executed an internal recorded-data report; AI_CEO invoked report generation and a report row was read back. This does not verify external research, audited finance, external distribution, model behavior, or full multi-role acceptance."
            elif identifier == "CFO_Cashflow_Analyst":
                status = "PARTIAL"
                test_detail = "Local Corporate owner objective invoked cashflow_report from recorded internal data; the governed task completed. No bank/invoice source or audited figures were connected."

            tools = item.get("allowed_tools") or item.get("tools") or []
            registry = item.get("registry_file") or ("zendoc/agent_registry.py" if domain == "Healthcare" else "zendoc/corporate/organization.py")
            responsibility = item.get("name") or identifier
            permissions = item.get("permissions") or ("Bounded by agent tool allowlist and tool_registry role/risk/consent/approval checks; individual runtime validation not complete." if domain == "Healthcare" else "" )
            availability = item.get("status", "declared in source registry")
            if test_detail:
                actual = test_detail
            else:
                actual = "No individual task submitted and no independent output, persistence, failure, or recovery evidence recorded. This agent is NOT TESTED."
            agents.append((domain, identifier, responsibility, availability, ", ".join(tools) or "none", permissions, registry, status, actual))

    lines = [
        "# Agent-by-Agent Acceptance Ledger", "",
        f"Registry-derived inventory from branch `{inventory.get('branch')}`: {len(inventory['agents'])} healthcare agents and {len(inventory['corporate_agents'])} Corporate Office agents. Static status and declared tools below do not prove runtime health. Model/provider configuration was not captured as verified evidence; no agent is marked PASS.", "",
        "## Counts", "", "| Status | Count |", "|---|---:|",
    ]
    for status in ("PASS", "PARTIAL", "BLOCKED", "FAIL", "NOT TESTED"):
        lines.append(f"| {status} | {sum(1 for row in agents if row[7] == status)} |")
    lines += ["", "## Individual agent records", "", "| Domain | Agent ID | Responsibility/name | Declared availability | Registered tools | Permissions boundary | Registry source | Status | Actual task/execution evidence |", "|---|---|---|---|---|---|---|---|---|"]
    for row in agents:
        lines.append("| " + " | ".join(md(value) for value in row) + " |")
    lines += [
        "", "## Additional runtime label observed", "",
        "A local Corporate execution trace also labeled a finance snapshot task `AI_CFO`. That identifier is not in the current 33-entry declarative Corporate registry, so it is not counted as a verified registered agent. Reconcile this runtime label with the registry before claiming complete agent coverage.", "",
        "## Required evidence to close remaining records", "",
        "For each NOT TESTED agent: execute a meaningful real task in a disposable tenant; record actual tool calls without payload/secret leakage; verify the result independently; assert task/evidence persistence; inject safe failure and exercise permitted recovery; test unauthorized actions; record exact command, environment, task ID and correlation ID. Agents requiring external access remain BLOCKED until an authorized nonproduction integration exists.", "",
        "Current reproducible regression: `python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q` (28 passed at the recorded run). Corporate local demonstration is described in [REAL_USER_DEMONSTRATION.md](REAL_USER_DEMONSTRATION.md).",
        "",
    ]
    (DOCS / "AGENT_BY_AGENT_ACCEPTANCE.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    generate_feature_ledger()
    generate_agent_ledger()
    print("Generated FEATURE_BY_FEATURE_ACCEPTANCE.md and AGENT_BY_AGENT_ACCEPTANCE.md")
