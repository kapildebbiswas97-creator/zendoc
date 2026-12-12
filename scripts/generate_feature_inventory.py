"""Generate a source-derived ZENDOC feature inventory without importing the app."""
from __future__ import annotations

import ast
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "PLATFORM_FEATURE_INVENTORY.json"
ROUTE_DECORATORS = {"route", "get", "post", "put", "patch", "delete", "head", "options"}
TABLE_RE = re.compile(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`]?([A-Za-z_][A-Za-z0-9_]*)", re.I)
SQL_REF_RE = re.compile(r"\b(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+[\"`]?([A-Za-z_][A-Za-z0-9_]*)", re.I)


def literal(node):
    try:
        return ast.literal_eval(node)
    except Exception:
        return None


def static_value(node):
    value = literal(node)
    if value is not None:
        return value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [static_value(item) for item in node.elts]
    if isinstance(node, ast.Name):
        return f"${node.id}"
    if node is not None:
        return ast.unparse(node)
    return None


def module_name(path: Path) -> str:
    return ".".join(path.relative_to(ROOT).with_suffix("").parts)


def route_records(py_files):
    records = []
    module_text = {}
    for path in py_files:
        rel = path.relative_to(ROOT).as_posix()
        source = path.read_text(encoding="utf-8", errors="replace")
        module_text[rel] = source
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                call = decorator if isinstance(decorator, ast.Call) else None
                target = call.func if call else decorator
                attr = target.attr if isinstance(target, ast.Attribute) else None
                if attr not in ROUTE_DECORATORS:
                    continue
                path_value = literal(call.args[0]) if call and call.args else None
                if attr == "route" and path_value is None:
                    continue
                methods = [attr.upper()] if attr != "route" else None
                if call:
                    for kw in call.keywords:
                        if kw.arg == "methods":
                            methods = literal(kw.value)
                if not methods:
                    methods = ["GET"]
                templates = sorted({
                    literal(n.args[0]) for n in ast.walk(node)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id == "render_template" and n.args and literal(n.args[0])
                })
                records.append({
                    "method": ",".join(sorted(str(x).upper() for x in methods)),
                    "path": path_value,
                    "endpoint": f"{module_name(path)}.{node.name}",
                    "handler": node.name,
                    "backend_file": rel,
                    "blueprint_or_namespace": module_name(path).removeprefix("zendoc."),
                    "frontend_templates": templates,
                })
    records.sort(key=lambda x: (x["backend_file"], str(x["path"]), x["method"], x["handler"]))
    return records, module_text


def main():
    py_files = sorted((ROOT / "zendoc").rglob("*.py"))
    routes, sources = route_records(py_files)
    all_sources = {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8", errors="replace")
                   for p in sorted(ROOT.rglob("*.py"))
                   if not any(part in {".git", ".venv", "node_modules", "__pycache__"} for part in p.parts)}

    created_tables = set()
    table_users = defaultdict(set)
    for rel, source in all_sources.items():
        for table in TABLE_RE.findall(source):
            created_tables.add(table)
        for table in SQL_REF_RE.findall(source):
            table_users[table].add(rel)

    test_files = {rel: source for rel, source in all_sources.items()
                  if rel.startswith("tests/") and (Path(rel).name.startswith("test_") or "/test_" in rel)}
    templates = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "templates").rglob("*") if p.is_file())
    template_texts = {rel: (ROOT / rel).read_text(encoding="utf-8", errors="replace") for rel in templates}
    static_files = sorted(p.relative_to(ROOT).as_posix() for folder in (ROOT / "static", ROOT / "public")
                          if folder.exists() for p in folder.rglob("*") if p.is_file())
    requirements = []
    for name in ("requirements.txt", "requirements-oci.txt"):
        path = ROOT / name
        if path.exists():
            requirements.extend({"file": name, "requirement": line.strip()}
                                for line in path.read_text(encoding="utf-8").splitlines()
                                if line.strip() and not line.lstrip().startswith("#"))

    # Registry extraction is source-only and does not execute application code.
    agent_records = []
    agent_path = ROOT / "zendoc" / "agent_registry.py"
    try:
        tree = ast.parse(agent_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if ((isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "AGENT_REGISTRY" for t in node.targets))
                or (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "AGENT_REGISTRY")):
                if isinstance(node.value, ast.Dict):
                    for key, value in zip(node.value.keys, node.value.values):
                        identifier = literal(key)
                        if identifier:
                            fields = {kw.arg: static_value(kw.value) for kw in getattr(value, "keywords", [])}
                            agent_records.append({"identifier": identifier, "name": fields.get("name"),
                                                  "status": fields.get("status"),
                                                  "allowed_tools": fields.get("allowed_tools", [])})
    except (OSError, SyntaxError):
        pass

    corporate_count = None
    corporate_agents = []
    org_path = ROOT / "zendoc" / "corporate" / "organization.py"
    try:
        tree = ast.parse(org_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if ((isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "AGENTS" for t in node.targets))
                or (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "AGENTS")):
                if isinstance(node.value, ast.Dict):
                    corporate_count = len([key for key in node.value.keys if literal(key)])
                    for key, value in zip(node.value.keys, node.value.values):
                        if not literal(key) or not isinstance(value, ast.Call):
                            continue
                        fields = {kw.arg: static_value(kw.value) for kw in value.keywords}
                        corporate_agents.append({
                            "identifier": literal(key), "name": fields.get("name"),
                            "department": fields.get("department"), "tools": fields.get("tools", []),
                            "permissions": fields.get("permissions", []),
                            "registry_file": org_path.relative_to(ROOT).as_posix(),
                        })
    except (OSError, SyntaxError):
        pass

    integration_probes = []
    probe_path = ROOT / "zendoc" / "integration_probes.py"
    try:
        tree = ast.parse(probe_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if ((isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PROBE_DEFINITIONS" for t in node.targets))
                or (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "PROBE_DEFINITIONS")):
                if isinstance(node.value, ast.Dict):
                    for key, value in zip(node.value.keys, node.value.values):
                        if not literal(key) or not isinstance(value, ast.Dict):
                            continue
                        integration_probes.append({
                            "key": literal(key),
                            "declared_properties": {literal(k): literal(v) for k, v in zip(value.keys, value.values)},
                            "source_file": probe_path.relative_to(ROOT).as_posix(),
                            "verification_status": "not run by inventory generator",
                        })
    except (OSError, SyntaxError):
        pass

    healthcare_tools = []
    tool_path = ROOT / "zendoc" / "tool_registry.py"
    try:
        tree = ast.parse(tool_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            target = None
            value = None
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "TOOL_REGISTRY":
                value = node.value
            if isinstance(value, ast.Dict):
                for key, call in zip(value.keys, value.values):
                    if not literal(key) or not isinstance(call, ast.Call):
                        continue
                    fields = {kw.arg: static_value(kw.value) for kw in call.keywords}
                    healthcare_tools.append({"key": literal(key), "name": fields.get("name"),
                        "allowed_agents": fields.get("allowed_agents", []),
                        "allowed_roles": fields.get("allowed_roles", []),
                        "risk_class": fields.get("risk_class"),
                        "requires_consent": fields.get("requires_consent", False),
                        "requires_owner_approval": fields.get("requires_owner_approval", False),
                        "requires_doctor_approval": fields.get("requires_doctor_approval", False),
                        "idempotent": fields.get("idempotent", True), "registry_file": tool_path.relative_to(ROOT).as_posix()})
    except (OSError, SyntaxError):
        pass

    corporate_tools = []
    corporate_tool_path = ROOT / "zendoc" / "corporate" / "tools.py"
    try:
        tree = ast.parse(corporate_tool_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                continue
            reg_call = node.value
            if not isinstance(reg_call.func, ast.Name) or reg_call.func.id != "_register" or not reg_call.args:
                continue
            call = reg_call.args[0]
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != "CorporateTool":
                continue
            values = [static_value(arg) for arg in call.args]
            if len(values) >= 6:
                corporate_tools.append(dict(zip(("key", "name", "description", "permission", "risk", "category"), values[:6]))
                    | {"registry_file": corporate_tool_path.relative_to(ROOT).as_posix()})
    except (OSError, SyntaxError):
        pass

    # Use direct module references and distinctive handler/path tokens as a
    # navigational crosswalk. This is not proof that a test exercises a route.
    for route in routes:
        rel = route["backend_file"]
        base = Path(rel).stem.lower()
        tokens = {route["handler"].lower(), base}
        path_tokens = {x.lower() for x in re.findall(r"[a-zA-Z]{4,}", str(route.get("path") or ""))}
        candidates = []
        for test_name, test_source in test_files.items():
            text = test_source.lower()
            if route["handler"].lower() in text or f"zendoc.{rel[6:-3].replace('/', '.')}".lower() in text:
                candidates.append(test_name)
            elif base.replace("_routes", "") in Path(test_name).stem.lower() and path_tokens.intersection(text.split()):
                candidates.append(test_name)
        route["database_tables_in_backend_module"] = sorted(t for t, users in table_users.items() if rel in users)
        route["tests_referencing_handler_or_module"] = sorted(set(candidates))
        route["templates_referencing_endpoint"] = sorted(
            name for name, source in template_texts.items()
            if re.search(r"url_for\(['\"](?:[a-zA-Z_][a-zA-Z0-9_]*\.)?" + re.escape(route["handler"]) + r"(?:['\"),])", source)
        )
        route["mapping_status"] = "source-derived; test links are heuristic references, not coverage proof"

    by_namespace = Counter((r["blueprint_or_namespace"].split(".")[0], r["method"]) for r in routes)
    by_feature = Counter()
    module_route_counts = Counter(r["backend_file"] for r in routes)
    modules = []
    for path in py_files:
        rel = path.relative_to(ROOT).as_posix()
        modules.append({
            "file": rel,
            "route_count": module_route_counts[rel],
            "database_tables_referenced": sorted(t for t, users in table_users.items() if rel in users),
            "test_files_referencing_module": sorted(
                name for name, source in test_files.items()
                if rel[6:-3].replace("/", ".").lower() in source.lower()
            ),
        })
    for route in routes:
        parts = [p for p in str(route.get("path") or "/").strip("/").split("/") if p and not p.startswith("<")]
        if parts and parts[0] == "api" and len(parts) > 2 and parts[1] == "v1":
            group = "/".join(parts[:3])
        elif parts and parts[0] == "api" and len(parts) > 1:
            group = "/".join(parts[:2])
        else:
            group = parts[0] if parts else "root"
        by_feature[group] += 1
    catalog = {
        "generated_from": "current integration worktree source; no app import or external calls",
        "branch": "codex/zendoc-unified-platform-20261212",
        "route_count": len(routes),
        "python_module_count": len(py_files),
        "python_source_file_count_repository_wide": len(all_sources),
        "test_file_count": len(test_files),
        "template_count": len(templates),
        "frontend_static_asset_count": len(static_files),
        "declared_database_table_count": len(created_tables),
        "registered_specialist_agent_count": len(agent_records),
        "corporate_agent_count_from_declarative_registry": corporate_count,
        "route_namespace_counts": {f"{ns}:{method}": count for (ns, method), count in sorted(by_namespace.items())},
        "route_feature_groups": dict(sorted(by_feature.items())),
        "routes": routes,
        "vercel_functions": [
            {"route": "/api/ai/chat", "source_file": "api/ai/chat.ts", "runtime": "Node.js TypeScript", "deployment_config": "vercel.json"},
            {"route": "/api/ai/structured", "source_file": "api/ai/structured.ts", "runtime": "Node.js TypeScript", "deployment_config": "vercel.json"},
            {"route": "/api/blob-upload", "source_file": "api/blob-upload.js", "runtime": "Node.js CommonJS", "deployment_config": "vercel.json"},
            {"route": "/* Flask routes", "source_file": "app.py -> run.py -> zendoc.create_app", "runtime": "Python/Flask", "deployment_config": "vercel.json"},
            {"route": "/internal/cron/direct-upload-cleanup", "source_file": "Flask internal cron route", "runtime": "Vercel Cron -> Flask", "deployment_config": "vercel.json", "schedule": "0 * * * *"},
        ],
        "backend_modules": modules,
        "agents": agent_records,
        "healthcare_tool_registry": healthcare_tools,
        "corporate_agents": corporate_agents,
        "corporate_tool_registry": corporate_tools,
        "external_integration_probes": integration_probes,
        "database_tables": [{"table": name, "definition_files": sorted(
            rel for rel, source in all_sources.items() if TABLE_RE.search(source) and
            any(m.group(1) == name for m in TABLE_RE.finditer(source))),
            "referenced_by": sorted(table_users.get(name, []))} for name in sorted(created_tables)],
        "test_files": sorted(test_files),
        "frontend_templates": templates,
        "frontend_static_assets": static_files,
        "python_dependencies": requirements,
        "limitations": [
            "Route-to-test links are heuristic source references and do not assert behavioral coverage.",
            "Database table references are extracted from SQL text; dynamic SQL and provider-side schemas may be absent.",
            "External integration presence is inventoried from source/config, not verified against live providers.",
            "Availability, authorization, consent and production completion require separate real-user and provider evidence.",
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: catalog[k] for k in (
        "route_count", "python_module_count", "test_file_count", "template_count",
        "frontend_static_asset_count", "declared_database_table_count",
        "registered_specialist_agent_count", "corporate_agent_count_from_declarative_registry",
    )}, indent=2))
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
