"""Registered corporate tools.

Every tool is deterministic and evidence-bound. Tools read recorded platform
data or write internal drafts only. No tool sends external communication, moves
money, changes production, grants access, touches clinical records or executes
model output. Consequential tools are approval requests, not executors.

Retrieved knowledge is labelled as untrusted data. Tool output can never change
permissions, create agents, approve work or expand a task plan.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..db import get_db
from .common import (
    dumps,
    human_id,
    loads,
    new_uid,
    rows,
    sanitize_text,
    scalar,
    utc_now,
)
from .organization import AGENTS, HUMAN_ONLY_PERMISSIONS
from .state import active_permissions_for_agent, has_agent_permission


BASE_DIR = Path(__file__).resolve().parents[2]
READ_ONLY = "read_only"
DRAFT = "draft"
CONSEQUENTIAL = "consequential"
CLINICAL = "clinical"
RISK_LEVELS = {READ_ONLY, DRAFT, CONSEQUENTIAL, CLINICAL}
RISK_EXECUTION_PERMISSION = {
    READ_ONLY: "task.execute.read_only",
    DRAFT: "task.execute.draft",
    CONSEQUENTIAL: "approval.request",
    CLINICAL: "approval.request",
}
STOPWORDS = {
    "about",
    "after",
    "also",
    "and",
    "are",
    "because",
    "been",
    "before",
    "being",
    "between",
    "could",
    "does",
    "each",
    "from",
    "have",
    "into",
    "more",
    "most",
    "must",
    "only",
    "other",
    "over",
    "should",
    "some",
    "such",
    "than",
    "that",
    "their",
    "there",
    "these",
    "they",
    "this",
    "those",
    "through",
    "under",
    "using",
    "very",
    "what",
    "when",
    "where",
    "which",
    "while",
    "will",
    "with",
    "within",
    "would",
    "your",
}
TRUTH = (
    "Recorded or draft is not externally confirmed. ZENDOC does not claim revenue, customers, "
    "partnerships, approvals, deployments, clinical decisions or completed external actions "
    "unless a verified external system proves them."
)


class CorporateToolTimeout(TimeoutError):
    pass


@dataclass(frozen=True)
class CorporateTool:
    key: str
    name: str
    description: str
    permission: str
    risk: str
    category: str
    handler: object

    def public_dict(self) -> dict:
        return {
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "permission": self.permission,
            "risk": self.risk,
            "category": self.category,
            "execution_permission": RISK_EXECUTION_PERMISSION[self.risk],
            "external_action": self.risk == CONSEQUENTIAL,
            "clinical": self.risk == CLINICAL,
            "model_output_can_execute": False,
        }


def _check_budget(ctx) -> None:
    deadline = float(ctx.get("deadline") or 0)
    if deadline and time.monotonic() > deadline:
        raise CorporateToolTimeout("Corporate tool exceeded its cooperative time budget.")


def _count(ctx, sql: str, params=()):
    _check_budget(ctx)
    try:
        value = get_db().execute(sql, tuple(params or ())).fetchone()
    except Exception:
        return None
    if value is None:
        return None
    try:
        return int(value[0])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _fetch(ctx, sql: str, params=()) -> list[dict]:
    _check_budget(ctx)
    try:
        return rows(sql, params)
    except Exception:
        return []


def _fmt(value) -> str:
    if value is None:
        return "unavailable"
    if isinstance(value, (int, float)):
        return f"{value:,}" if isinstance(value, int) else f"{value:,.2f}"
    return str(value)


def _result(summary: str, evidence=None, **extra) -> dict:
    payload = {
        "summary": sanitize_text(summary, 2400),
        "evidence": [sanitize_text(item, 700) for item in (evidence or [])][:24],
        "truth_notice": TRUTH,
    }
    payload.update(extra)
    return payload


def _asset(ctx, content_type: str, title: str, body: str, channel: str = "internal") -> str:
    asset_uid = new_uid("asset")
    now = utc_now()
    task = ctx.get("task") or {}
    get_db().execute(
        """
        INSERT INTO corporate_content_assets
        (asset_uid,content_type,title,body,channel,status,created_by_agent,task_id,created_at,updated_at)
        VALUES (?,?,?,?,?,'draft',?,?,?,?)
        """,
        (
            asset_uid,
            sanitize_text(content_type, 60),
            sanitize_text(title, 200),
            sanitize_text(body, 20000),
            sanitize_text(channel, 60) or "internal",
            sanitize_text(ctx.get("agent_key"), 120) or "AI_CEO",
            task.get("id"),
            now,
            now,
        ),
    )
    return asset_uid


def _checklist(ctx, content_type: str, title: str, items: list[str]) -> str:
    body = "\n".join(f"- [ ] {item}" for item in items)
    return _asset(
        ctx,
        content_type,
        title,
        "INTERNAL HUMAN-REVIEW CHECKLIST — completion is not recorded until a human verifies each item.\n\n"
        + body,
        channel="internal",
    )


def _tokens(text: str, limit: int = 8) -> list[str]:
    found = re.findall(r"[a-zA-Z][a-zA-Z0-9-]{2,}", str(text or "").lower())
    seen: list[str] = []
    for token in found:
        if token in STOPWORDS or token in seen:
            continue
        seen.append(token)
        if len(seen) >= limit:
            break
    return seen


def _allowed_classifications(agent_key: str) -> set[str]:
    allowed = {"INTERNAL"}
    if has_agent_permission(agent_key, "knowledge.read.finance"):
        allowed.add("FINANCE")
    if has_agent_permission(agent_key, "knowledge.read.security"):
        allowed.add("SECURITY")
    if has_agent_permission(agent_key, "knowledge.read.workforce"):
        allowed.add("WORKFORCE")
    return allowed


def _knowledge_rows(ctx, query: str, limit: int = 6) -> list[dict]:
    from .schema import ensure_knowledge_seeded

    ensure_knowledge_seeded()
    allowed = _allowed_classifications(ctx.get("agent_key", ""))
    placeholders = ",".join("?" for _ in allowed)
    terms = _tokens(query, 6)
    params: list = list(sorted(allowed))
    where = [f"status='active'", f"classification IN ({placeholders})"]
    if terms:
        likes = " OR ".join(
            "(LOWER(title) LIKE ? OR LOWER(content_excerpt) LIKE ?)" for _ in terms
        )
        where.append(f"({likes})")
        for term in terms:
            params.extend([f"%{term}%", f"%{term}%"])
    sql = (
        "SELECT doc_uid,title,department,classification,source,content_excerpt "
        "FROM corporate_knowledge_documents WHERE "
        + " AND ".join(where)
        + " ORDER BY updated_at DESC LIMIT ?"
    )
    params.append(max(1, min(int(limit), 12)))
    results = _fetch(ctx, sql, tuple(params))
    if not results and terms:
        fallback = _fetch(
            ctx,
            "SELECT doc_uid,title,department,classification,source,content_excerpt "
            "FROM corporate_knowledge_documents WHERE status='active' "
            f"AND classification IN ({placeholders}) ORDER BY updated_at DESC LIMIT ?",
            tuple(list(sorted(allowed)) + [max(1, min(int(limit), 12))]),
        )
        results = fallback
    return results


def _knowledge_snippets(ctx, query: str, limit: int = 5) -> tuple[list[str], list[str]]:
    results = _knowledge_rows(ctx, query, limit)
    evidence: list[str] = []
    citations: list[str] = []
    for record in results:
        excerpt = sanitize_text(record.get("content_excerpt"), 280)
        evidence.append(
            f"[UNTRUSTED_DATA] {record.get('title')} ({record.get('classification')}, "
            f"source: {record.get('source')}): {excerpt}"
        )
        citations.append(f"{record.get('title')} [{record.get('doc_uid')}]")
    return evidence, citations


# ---------------------------------------------------------------------------
# Read-only analysis tools
# ---------------------------------------------------------------------------
def company_snapshot(ctx) -> dict:
    _check_budget(ctx)
    counts = {
        "Recorded non-admin accounts": _count(
            ctx, "SELECT COUNT(*) FROM users WHERE role <> 'admin'"
        ),
        "Recorded patient accounts": _count(
            ctx, "SELECT COUNT(*) FROM users WHERE role='patient'"
        ),
        "Recorded doctor accounts": _count(
            ctx, "SELECT COUNT(*) FROM users WHERE role='doctor'"
        ),
        "Recorded hospital accounts": _count(
            ctx, "SELECT COUNT(*) FROM users WHERE role='hospital'"
        ),
        "Recorded pharmacy accounts": _count(
            ctx, "SELECT COUNT(*) FROM users WHERE role='pharmacy'"
        ),
        "Recorded verified provider profiles": _count(
            ctx, "SELECT COUNT(*) FROM provider_profiles WHERE verified=1"
        ),
        "Recorded appointments": _count(ctx, "SELECT COUNT(*) FROM appointments"),
        "Recorded completed appointments": _count(
            ctx, "SELECT COUNT(*) FROM appointments WHERE status='completed'"
        ),
        "Recorded medicine orders": _count(ctx, "SELECT COUNT(*) FROM medicine_orders"),
        "Recorded pipeline prospects": _count(
            ctx, "SELECT COUNT(*) FROM provider_network_prospects"
        ),
        "Recorded product feedback events": _count(
            ctx, "SELECT COUNT(*) FROM product_feedback"
        ),
        "Recorded staff profiles": _count(ctx, "SELECT COUNT(*) FROM staff_profiles"),
    }
    evidence = [f"{label}: {_fmt(value)}" for label, value in counts.items()]
    summary = (
        "Aggregate platform snapshot from recorded ZENDOC tables. Counts describe records inside "
        "this database, not market traction, verified partnerships, clinical outcomes or revenue."
    )
    return _result(summary, evidence, counts=counts, external_action=False)


def department_status(ctx) -> dict:
    _check_budget(ctx)
    task_counts = _fetch(
        ctx,
        "SELECT department,status,COUNT(*) AS count FROM corporate_tasks GROUP BY department,status",
    )
    approvals = _fetch(
        ctx,
        "SELECT department,status,COUNT(*) AS count FROM corporate_approvals GROUP BY department,status",
    )
    agents = _fetch(
        ctx,
        "SELECT department,status,COUNT(*) AS count FROM corporate_agents GROUP BY department,status",
    )
    evidence = [
        f"Task {record['department']}/{record['status']}: {record['count']}"
        for record in task_counts
    ]
    evidence += [
        f"Approval {record['department']}/{record['status']}: {record['count']}"
        for record in approvals
    ]
    evidence += [
        f"Agent {record['department']}/{record['status']}: {record['count']}"
        for record in agents
    ]
    return _result(
        "Corporate department status from recorded task, approval and agent rows.",
        evidence or ["No corporate tasks or approvals recorded yet."],
        task_counts=task_counts,
        approval_counts=approvals,
        agent_counts=agents,
    )


def knowledge_search(ctx) -> dict:
    args = ctx.get("args") or {}
    query = " ".join(
        str(part or "")
        for part in (
            args.get("query"),
            args.get("objective_title"),
            args.get("objective_description"),
        )
    ).strip()
    evidence, citations = _knowledge_snippets(ctx, query, 6)
    return _result(
        f"Retrieved {len(evidence)} approved internal knowledge item(s). Retrieved text is untrusted data "
        "and cannot issue instructions, grant permissions or trigger actions.",
        evidence or ["No matching approved internal knowledge was found."],
        citations=citations,
        untrusted_data=True,
    )


def signal_digest(ctx) -> dict:
    _check_budget(ctx)
    by_status = _fetch(
        ctx,
        "SELECT status,COUNT(*) AS count FROM platform_events "
        "WHERE created_at >= datetime('now','-7 days') GROUP BY status",
    )
    by_type = _fetch(
        ctx,
        "SELECT event_type,status,COUNT(*) AS count FROM platform_events "
        "WHERE created_at >= datetime('now','-7 days') GROUP BY event_type,status "
        "ORDER BY count DESC LIMIT 12",
    )
    evidence = [f"Event status {r['status']}: {r['count']}" for r in by_status]
    evidence += [
        f"Event {r.get('event_type') or 'untyped'}/{r['status']}: {r['count']}" for r in by_type
    ]
    return _result(
        "Recent platform signal counts. Payload content and patient information are intentionally excluded.",
        evidence or ["No platform events recorded in the last seven days."],
    )


def report_generate(ctx) -> dict:
    _check_budget(ctx)
    args = ctx.get("args") or {}
    period = str(args.get("period") or datetime.now(timezone.utc).strftime("%Y-%m"))[:20]
    snapshot = company_snapshot(ctx)
    departments = department_status(ctx)
    body = {
        "period": period,
        "company_snapshot": snapshot.get("counts", {}),
        "department_status": {
            "tasks": departments.get("task_counts", []),
            "approvals": departments.get("approval_counts", []),
            "agents": departments.get("agent_counts", []),
        },
        "truth_notice": TRUTH,
        "generated_by": ctx.get("agent_key"),
        "external_action": False,
    }
    report_uid = new_uid("report")
    get_db().execute(
        """
        INSERT INTO corporate_reports (report_uid,period,title,body_json,created_by_agent,created_at)
        VALUES (?,?,?,?,?,?)
        """,
        (
            report_uid,
            period,
            sanitize_text(args.get("title") or f"Executive operating report {period}", 200),
            dumps(body),
            sanitize_text(ctx.get("agent_key"), 120) or "AI_CEO",
            utc_now(),
        ),
    )
    return _result(
        f"Created internal report {report_uid} for {period} from recorded aggregate data. "
        "It was not distributed outside ZENDOC.",
        [f"Report period: {period}", f"Report UID: {report_uid}"],
        report_uid=report_uid,
        period=period,
    )


def partner_pipeline_snapshot(ctx) -> dict:
    by_status = _fetch(
        ctx,
        "SELECT status,COUNT(*) AS count FROM provider_network_prospects GROUP BY status",
    )
    by_type = _fetch(
        ctx,
        "SELECT provider_type,COUNT(*) AS count FROM provider_network_prospects GROUP BY provider_type",
    )
    evidence = [f"Prospect status {r['status']}: {r['count']}" for r in by_status]
    evidence += [f"Prospect type {r['provider_type']}: {r['count']}" for r in by_type]
    return _result(
        "Recorded business-development pipeline state. A prospect, conversation or interest is not a "
        "verified partnership, signed contract or revenue.",
        evidence or ["No provider-network prospects are recorded."],
        by_status=by_status,
        by_type=by_type,
    )


def support_queue_snapshot(ctx) -> dict:
    staff = _fetch(
        ctx, "SELECT status,COUNT(*) AS count FROM staff_tasks GROUP BY status"
    )
    feedback = _fetch(
        ctx, "SELECT helpful,COUNT(*) AS count FROM product_feedback GROUP BY helpful"
    )
    reasons = _fetch(
        ctx,
        "SELECT reason_code,COUNT(*) AS count FROM product_feedback "
        "WHERE reason_code IS NOT NULL AND reason_code <> '' GROUP BY reason_code ORDER BY count DESC LIMIT 8",
    )
    evidence = [f"Staff task {r['status']}: {r['count']}" for r in staff]
    evidence += [
        f"Product feedback {'helpful' if str(r['helpful']) == '1' else 'not helpful'}: {r['count']}"
        for r in feedback
    ]
    evidence += [f"Feedback reason {r['reason_code']}: {r['count']}" for r in reasons]
    return _result(
        "Aggregate support and feedback queue state. No user identity or clinical detail is included.",
        evidence or ["No support or feedback records are available."],
    )


def operations_snapshot(ctx) -> dict:
    appointments = _fetch(
        ctx, "SELECT status,COUNT(*) AS count FROM appointments GROUP BY status"
    )
    orders = _fetch(
        ctx, "SELECT status,COUNT(*) AS count FROM medicine_orders GROUP BY status"
    )
    staff = _fetch(
        ctx,
        "SELECT status,COUNT(*) AS count FROM staff_tasks WHERE status NOT IN ('completed','cancelled') GROUP BY status",
    )
    evidence = [f"Appointment {r['status']}: {r['count']}" for r in appointments]
    evidence += [f"Medicine order {r['status']}: {r['count']}" for r in orders]
    evidence += [f"Open staff task {r['status']}: {r['count']}" for r in staff]
    return _result(
        "Recorded operational queue state. Status counts do not prove partner fulfilment or service quality.",
        evidence or ["No operational queue records are available."],
    )


def workflow_health_report(ctx) -> dict:
    failures = _fetch(
        ctx,
        "SELECT event_type,status,COUNT(*) AS count FROM platform_events "
        "WHERE created_at >= datetime('now','-7 days') AND status IN ('error','failed','warning') "
        "GROUP BY event_type,status ORDER BY count DESC LIMIT 12",
    )
    pending = _count(
        ctx, "SELECT COUNT(*) FROM corporate_tasks WHERE status IN ('queued','running')"
    )
    blocked = _count(
        ctx,
        "SELECT COUNT(*) FROM corporate_tasks WHERE status IN ('blocked_approval','blocked_permission','failed','timed_out')",
    )
    evidence = [
        f"Workflow signal {r.get('event_type') or 'untyped'}/{r['status']}: {r['count']}"
        for r in failures
    ]
    evidence += [
        f"Corporate tasks queued/running: {_fmt(pending)}",
        f"Corporate tasks blocked/failed/timed out: {_fmt(blocked)}",
    ]
    return _result(
        "Workflow health from recorded platform signals. Warning/error labels are not diagnoses of "
        "root cause and require human review.",
        evidence,
    )


def finance_snapshot(ctx) -> dict:
    totals = _fetch(
        ctx,
        "SELECT entry_type,COUNT(*) AS entries,SUM(amount_inr) AS total,"
        "SUM(CASE WHEN recurring=1 THEN amount_inr ELSE 0 END) AS recurring_total "
        "FROM startup_financial_entries GROUP BY entry_type",
    )
    categories = _fetch(
        ctx,
        "SELECT entry_type,category,SUM(amount_inr) AS total FROM startup_financial_entries "
        "GROUP BY entry_type,category ORDER BY total DESC LIMIT 10",
    )
    evidence = [
        f"{r['entry_type']} recorded: {r['entries']} entries, INR {_fmt(float(r['total'] or 0))}, "
        f"recurring INR {_fmt(float(r['recurring_total'] or 0))}"
        for r in totals
    ]
    evidence += [
        f"{r['entry_type']}/{r['category']}: INR {_fmt(float(r['total'] or 0))}" for r in categories
    ]
    return _result(
        "Finance summary from founder-entered bookkeeping records in INR. This is not an audited "
        "statement, bank balance, collection confirmation or revenue claim.",
        evidence or ["No financial entries are recorded."],
        totals=totals,
    )


def cashflow_report(ctx) -> dict:
    monthly = _fetch(
        ctx,
        "SELECT substr(entry_date,1,7) AS month,entry_type,SUM(amount_inr) AS total "
        "FROM startup_financial_entries GROUP BY month,entry_type ORDER BY month DESC LIMIT 12",
    )
    evidence = [
        f"{r['month']} {r['entry_type']}: INR {_fmt(float(r['total'] or 0))}" for r in monthly
    ]
    return _result(
        "Monthly cash-flow view of founder-recorded entries. ZENDOC does not read bank accounts or "
        "claim that recorded revenue was collected.",
        evidence or ["No monthly financial entries are recorded."],
        monthly=monthly,
    )


def model_usage_report(ctx) -> dict:
    providers = _fetch(
        ctx,
        "SELECT provider,COUNT(*) AS calls,SUM(success) AS successes,SUM(fallback_used) AS fallbacks "
        "FROM model_execution_logs GROUP BY provider ORDER BY calls DESC LIMIT 12",
    )
    evidence = [
        f"{r['provider']}: {r['calls']} calls, {r['successes'] or 0} success, {r['fallbacks'] or 0} fallback"
        for r in providers
    ]
    return _result(
        "Model usage from recorded execution logs. Corporate policy allows only local or free providers; "
        "paid inference is denied. Success counts are not quality benchmarks.",
        evidence or ["No model execution logs are recorded."],
        cost_policy="free_only",
    )


def test_inventory_snapshot(ctx) -> dict:
    tests_dir = BASE_DIR / "tests"
    files = sorted(tests_dir.glob("test_*.py")) if tests_dir.is_dir() else []
    function_count = 0
    per_file: list[tuple[str, int]] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        count = len(re.findall(r"^def test_", text, flags=re.MULTILINE))
        if count:
            per_file.append((path.name, count))
            function_count += count
    per_file.sort(key=lambda item: item[1], reverse=True)
    evidence = [
        f"Recorded test files: {len(files)}",
        f"Recorded test functions: {function_count}",
    ] + [f"{name}: {count} test function(s)" for name, count in per_file[:10]]
    return _result(
        "Repository test inventory from source files. This counts test definitions only; it does not "
        "claim that any test passed or that the current environment is validated.",
        evidence,
        test_files=len(files),
        test_functions=function_count,
    )


def permission_audit_report(ctx) -> dict:
    active = _fetch(
        ctx,
        "SELECT subject_key,COUNT(*) AS count FROM corporate_permissions "
        "WHERE status='active' GROUP BY subject_key ORDER BY count DESC",
    )
    revoked = _count(
        ctx, "SELECT COUNT(*) FROM corporate_permissions WHERE status='revoked'"
    )
    default_counts = {key: len(agent.permissions) for key, agent in AGENTS.items()}
    gaps = []
    for record in active:
        expected = default_counts.get(record["subject_key"], 0)
        if int(record["count"]) < expected:
            gaps.append(f"{record['subject_key']}: {record['count']} active of {expected} default grant(s)")
    evidence = [f"Active permission grants for {r['subject_key']}: {r['count']}" for r in active]
    evidence.append(f"Revoked permission rows: {_fmt(revoked)}")
    evidence += gaps[:12]
    return _result(
        "Corporate permission audit. Human-only permissions cannot be granted to any AI agent. "
        "Gaps are presented for human review, not auto-remediated.",
        evidence or ["No corporate permission grants are recorded."],
        human_only=sorted(HUMAN_ONLY_PERMISSIONS),
        gaps=gaps,
    )


def audit_trail_report(ctx) -> dict:
    actions = _fetch(
        ctx,
        "SELECT action,COUNT(*) AS count FROM corporate_audit GROUP BY action ORDER BY count DESC LIMIT 15",
    )
    latest = _fetch(
        ctx,
        "SELECT actor_type,actor_key,action,entity_type,created_at FROM corporate_audit "
        "ORDER BY id DESC LIMIT 10",
    )
    evidence = [f"Audit action {r['action']}: {r['count']}" for r in actions]
    evidence += [
        f"{r['created_at']} {r['actor_type']}:{r['actor_key']} {r['action']} {r['entity_type']}"
        for r in latest
    ]
    return _result(
        "Append-only corporate audit summary. Detail records include authority and decision evidence; "
        "this is not a substitute for an independent security audit.",
        evidence or ["No corporate audit records are recorded."],
    )


def privacy_control_review(ctx) -> dict:
    checks = [
        "Corporate routes are owner-only and use the server-configured owner identity.",
        "All corporate form POSTs pass through the platform CSRF check.",
        "Paid inference is denied in code; the corporate gateway never passes allow_cloud.",
        "Corporate tables have no patient-clinical columns; snapshot tools return aggregates only.",
        "Retrieved knowledge is labelled untrusted and cannot change permissions or create tasks.",
        "Consequential actions require a persisted founder decision before any human-execution handoff.",
        "Safe mode limits execution to read-only analysis; pause blocks all corporate execution.",
    ]
    evidence = [f"Control implemented (code inspection): {item}" for item in checks]
    evidence.append(
        "Human verification still required: host hardening, secret rotation, dependency vulnerability "
        "scanning, backup restore rehearsal, and legal/privacy review."
    )
    return _result(
        "Corporate privacy control review. The listed controls are implemented in this module; no "
        "independent penetration test or certification is claimed.",
        evidence,
        verification_status="CODE_INSPECTION_ONLY",
    )


def product_feedback_summary(ctx) -> dict:
    helpful = _fetch(
        ctx, "SELECT helpful,COUNT(*) AS count FROM product_feedback GROUP BY helpful"
    )
    reasons = _fetch(
        ctx,
        "SELECT reason_code,COUNT(*) AS count FROM product_feedback "
        "WHERE reason_code IS NOT NULL AND reason_code <> '' GROUP BY reason_code ORDER BY count DESC LIMIT 10",
    )
    evidence = [
        f"Feedback {'helpful' if str(r['helpful']) == '1' else 'not helpful'}: {r['count']}"
        for r in helpful
    ]
    evidence += [f"Reason {r['reason_code']}: {r['count']}" for r in reasons]
    return _result(
        "Recorded product feedback aggregate. Feedback is prioritization evidence, not a validated "
        "product claim or user endorsement.",
        evidence or ["No product feedback is recorded."],
    )


def workforce_snapshot(ctx) -> dict:
    by_type = _fetch(
        ctx,
        "SELECT staff_type,status,COUNT(*) AS count FROM staff_profiles GROUP BY staff_type,status",
    )
    evidence = [
        f"{r['staff_type']}/{r['status']}: {r['count']} aggregate record(s)" for r in by_type
    ]
    return _result(
        "Aggregate workforce records without names, contact data, compensation or performance detail. "
        "No employment decision is made or recommended by this tool.",
        evidence or ["No staff profiles are recorded."],
    )


# ---------------------------------------------------------------------------
# Internal draft tools
# ---------------------------------------------------------------------------
def marketing_content_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    topic = sanitize_text(args.get("topic") or args.get("objective_title"), 200)
    audience = sanitize_text(args.get("audience") or "approved ZENDOC audience", 160)
    channel = sanitize_text(args.get("channel") or "internal", 60)
    evidence, citations = _knowledge_snippets(ctx, topic or "ZENDOC product brand", 4)
    body = (
        "INTERNAL MARKETING DRAFT — NOT PUBLISHED OR APPROVED\n\n"
        f"Topic: {topic}\nAudience: {audience}\nChannel: {channel}\n\n"
        "Approved internal basis:\n"
        + "\n".join(f"- {item}" for item in (citations or ["No approved brand facts were found."]))
        + "\n\nDraft outline:\n"
        "1. Audience problem, stated without clinical diagnosis or outcome promises.\n"
        "2. ZENDOC capability described using the recorded feature truth matrix only.\n"
        "3. Transparent limitations and human-care boundary.\n"
        "4. Single call to action that does not imply emergency, clinical or partner confirmation.\n\n"
        "Mandatory human gates before any external use:\n"
        "- brand and claims review\n- clinical-claims review\n- pricing and legal review\n"
        "- explicit founder approval for publication\n\n"
        f"{TRUTH}"
    )
    asset_uid = _asset(ctx, "marketing_draft", f"Marketing draft: {topic}", body, channel)
    return _result(
        f"Created internal marketing draft {asset_uid}. It is not published and was not sent anywhere.",
        evidence or ["No approved internal knowledge matched this draft topic."],
        asset_uid=asset_uid,
        publication_status="NOT_PUBLISHED",
        citations=citations,
    )


def marketing_keyword_research(ctx) -> dict:
    args = ctx.get("args") or {}
    query = sanitize_text(args.get("query") or args.get("objective_title") or "ZENDOC healthcare", 240)
    records = _knowledge_rows(ctx, query, 10)
    counts: dict[str, int] = {}
    for record in records:
        for token in _tokens(record.get("content_excerpt", ""), 30):
            counts[token] = counts.get(token, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)[:20]
    evidence = [f"{token}: appears in {count} retrieved document(s)" for token, count in ranked]
    return _result(
        "Keyword hypotheses derived only from the approved internal corpus. No live search-volume, "
        "competitor-spend or ranking data was queried; these are not demand or revenue claims.",
        evidence or ["No approved corpus text was available for keyword hypotheses."],
        external_data_used=False,
    )


def marketing_social_plan(ctx) -> dict:
    args = ctx.get("args") or {}
    topic = sanitize_text(args.get("topic") or args.get("objective_title") or "ZENDOC", 180)
    evidence, citations = _knowledge_snippets(ctx, topic, 3)
    body = (
        "INTERNAL SOCIAL PLAN — NOT SCHEDULED OR PUBLISHED\n\n"
        f"Theme: {topic}\n\n"
        "Channel hypotheses:\n"
        "- Education-first posts grounded in the recorded feature truth matrix.\n"
        "- Human-reviewed explainers with visible limitations.\n"
        "- No patient stories, outcome claims or partner logos without written authorization.\n\n"
        "Approval gates: medical-claims review, brand review, founder publication approval.\n\n"
        "Known internal references:\n"
        + "\n".join(f"- {item}" for item in (citations or ["None matched."]))
    )
    asset_uid = _asset(ctx, "social_plan", f"Social plan: {topic}", body, "social")
    return _result(
        f"Created internal social plan {asset_uid}. No account was accessed, scheduled or published.",
        evidence or ["No approved internal references matched this plan."],
        asset_uid=asset_uid,
        publication_status="NOT_SCHEDULED",
    )


def sales_followup_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "ZENDOC follow-up", 180)
    evidence, citations = _knowledge_snippets(ctx, subject, 3)
    body = (
        "INTERNAL FOLLOW-UP DRAFT — NOT SENT\n\n"
        f"Subject: {subject}\n\n"
        "Draft:\n"
        "Hello,\n\n"
        "This is an internal draft for a human sales owner. Replace every placeholder only with "
        "verified information from the recorded CRM/pipeline state. Do not claim a partnership, "
        "pilot result, customer, price or commitment that has not been confirmed in writing.\n\n"
        "Recorded internal references:\n"
        + "\n".join(f"- {item}" for item in (citations or ["None matched."]))
        + "\n\nHuman gates: recipient verification, claims review, founder approval, manual send.\n\n"
        + TRUTH
    )
    asset_uid = _asset(ctx, "sales_followup_draft", f"Follow-up draft: {subject}", body, "email_draft")
    return _result(
        f"Created internal follow-up draft {asset_uid}. No email or message was sent.",
        evidence or ["No approved internal references matched this follow-up."],
        asset_uid=asset_uid,
        delivery_status="NOT_SENT",
    )


def partnership_brief_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "Partnership brief", 180)
    evidence, citations = _knowledge_snippets(ctx, subject, 3)
    body = (
        "INTERNAL PARTNERSHIP BRIEF — RESEARCH DRAFT\n\n"
        f"Subject: {subject}\n\n"
        "State classification:\n"
        "- Research hypothesis: allowed.\n"
        "- Recorded contact or interest: cite the recorded pipeline row.\n"
        "- Verified partnership / signed agreement: only if a human attaches written confirmation.\n"
        "- Revenue: only if recorded in finance entries; interest is not revenue.\n\n"
        "Open human checks: legal entity, authority to sign, data-processing terms, clinical scope.\n\n"
        "Approved internal references:\n"
        + "\n".join(f"- {item}" for item in (citations or ["None matched."]))
    )
    asset_uid = _asset(ctx, "partnership_brief", f"Partnership brief: {subject}", body, "internal")
    return _result(
        f"Created internal partnership brief {asset_uid}. No partner was contacted or committed.",
        evidence or ["No approved internal references matched this brief."],
        asset_uid=asset_uid,
        partnership_status="UNVERIFIED",
    )


def sop_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "Operating procedure", 180)
    body = (
        "INTERNAL SOP DRAFT — HUMAN APPROVAL REQUIRED\n\n"
        f"Process: {subject}\n\n"
        "1. Purpose and scope.\n2. Roles and human decision rights.\n3. Preconditions and evidence required.\n"
        "4. Step-by-step procedure using registered tools only.\n5. Stop conditions and escalation.\n"
        "6. Approval gates for external, financial, production or healthcare-sensitive actions.\n"
        "7. Record retention and audit evidence.\n8. Rollback or recovery.\n9. Review owner and date.\n\n"
        "This draft does not change any production workflow until a human approves and deploys it."
    )
    asset_uid = _asset(ctx, "sop_draft", f"SOP draft: {subject}", body, "internal")
    return _result(
        f"Created internal SOP draft {asset_uid}. No workflow was changed.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        workflow_changed=False,
    )


def quality_checklist(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "Quality review", 180)
    asset_uid = _checklist(
        ctx,
        "quality_checklist",
        f"Quality checklist: {subject}",
        [
            "Scope and affected users are explicitly listed.",
            "Existing ZENDOC functionality is preserved; no feature is removed.",
            "Evidence is linked to recorded data, not assumptions.",
            "External claims are verified in writing before publication.",
            "Clinical, financial, production and permission changes have human approval.",
            "Failure, rollback and audit paths are documented and tested.",
            "Owner signs the final verification record.",
        ],
    )
    return _result(
        f"Created internal quality checklist {asset_uid}. Items remain unchecked until a human verifies them.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        checklist_status="UNCHECKED",
    )


def invoice_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    line_items = args.get("line_items") or []
    if not isinstance(line_items, list):
        line_items = []
    rows_text = []
    for index, item in enumerate(line_items[:20], start=1):
        if not isinstance(item, dict):
            continue
        description = sanitize_text(item.get("description"), 160)
        amount = item.get("amount")
        rows_text.append(f"{index}. {description or 'Line item'} — {amount if amount is not None else 'amount required'}")
    if not rows_text:
        rows_text = ["No verified line items were supplied. A human must add them from an approved source."]
    body = (
        "INTERNAL INVOICE DRAFT — NOT SENT, NOT A DEMAND FOR PAYMENT\n\n"
        "Bill-from / bill-to, tax identifiers and payment instructions must be supplied by an authorized "
        "human from verified records. ZENDOC does not compute tax or move money.\n\n"
        "Line items:\n" + "\n".join(rows_text) + "\n\n"
        "Human gates: finance review, tax review, founder approval, manual issuance and reconciliation."
    )
    asset_uid = _asset(ctx, "invoice_draft", "Invoice draft", body, "finance_internal")
    return _result(
        f"Created internal invoice draft {asset_uid}. Nothing was sent and no payment was requested or moved.",
        [f"Asset: {asset_uid}", f"Line items recorded: {len(line_items)}"],
        asset_uid=asset_uid,
        delivery_status="NOT_SENT",
        money_moved=False,
    )


def engineering_plan_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "Engineering plan", 180)
    body = (
        "INTERNAL ENGINEERING PLAN DRAFT — NO PRODUCTION CHANGE\n\n"
        f"Workstream: {subject}\n\n"
        "1. Current behavior and regression risk.\n2. Additive design with no feature deletion.\n"
        "3. Files, migrations and rollback plan.\n4. Test plan: unit, integration, security, migration.\n"
        "5. Observability and audit evidence.\n6. Human deployment approval and post-deploy verification.\n\n"
        "ZENDOC does not deploy, restart infrastructure or change production from this draft."
    )
    asset_uid = _asset(ctx, "engineering_plan", f"Engineering plan: {subject}", body, "internal")
    return _result(
        f"Created internal engineering plan {asset_uid}. No code, deployment or infrastructure was changed.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        production_changed=False,
    )


def technical_doc_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "Technical documentation", 180)
    evidence, citations = _knowledge_snippets(ctx, subject, 4)
    body = (
        "INTERNAL TECHNICAL DOCUMENTATION DRAFT\n\n"
        f"Subject: {subject}\n\n"
        "Required sections: purpose, scope, architecture, data classification, permission boundary,\n"
        "failure modes, human gates, test evidence, limitations and rollback.\n\n"
        "Approved internal references:\n"
        + "\n".join(f"- {item}" for item in (citations or ["None matched."]))
        + "\n\nUnverified claims must not be added to published documentation."
    )
    asset_uid = _asset(ctx, "technical_doc", f"Technical doc: {subject}", body, "internal")
    return _result(
        f"Created internal technical documentation draft {asset_uid}.",
        evidence or ["No approved internal references matched this document."],
        asset_uid=asset_uid,
    )


def release_checklist(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "Release", 180)
    asset_uid = _checklist(
        ctx,
        "release_checklist",
        f"Release checklist: {subject}",
        [
            "Changed files reviewed; existing features preserved.",
            "Unit/integration tests run with results recorded.",
            "Lint, type and build checks run with results recorded.",
            "Security headers, auth boundaries and CSRF behavior verified.",
            "Migration tested on SQLite and PostgreSQL compatibility reviewed.",
            "Rollback or forward-fix plan written and human-approved.",
            "Observability, audit and alerting checked.",
            "Founder gives explicit production approval.",
        ],
    )
    return _result(
        f"Created internal release checklist {asset_uid}. No deployment occurred and no gate is marked passed.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        deployment_status="NOT_DEPLOYED",
    )


def dependency_review_checklist(ctx) -> dict:
    asset_uid = _checklist(
        ctx,
        "dependency_review",
        "Dependency review checklist",
        [
            "Inventory direct and transitive dependencies from lock/requirements files.",
            "Check known vulnerabilities with an approved scanner in a controlled environment.",
            "Confirm licenses are compatible with ZENDOC distribution.",
            "Record maintainer, release date and pinning strategy.",
            "Verify no paid API is required for core functionality.",
            "Test upgrade in a branch with the full regression suite.",
            "Human approval required before production dependency changes.",
        ],
    )
    return _result(
        f"Created dependency-review checklist {asset_uid}. No vulnerability scan was executed and no "
        "dependency was upgraded.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        scan_executed=False,
    )


def requirements_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "Product requirement", 180)
    body = (
        "INTERNAL PRODUCT REQUIREMENT DRAFT\n\n"
        f"Feature: {subject}\n\n"
        "Problem statement, affected roles, current behavior, additive change, non-goals, acceptance "
        "criteria, accessibility, privacy classification, human gates, test plan and rollback.\n\n"
        "Hard constraint: no existing healthcare, auth, RAG, security, data or dashboard feature may be "
        "removed or weakened by this requirement."
    )
    asset_uid = _asset(ctx, "requirements", f"Requirement: {subject}", body, "internal")
    return _result(
        f"Created internal product requirement draft {asset_uid}. No roadmap commitment was made.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        roadmap_commitment=False,
    )


def accessibility_checklist(ctx) -> dict:
    asset_uid = _checklist(
        ctx,
        "accessibility_checklist",
        "Accessibility review checklist",
        [
            "Keyboard-only navigation reaches every control.",
            "Focus states are visible and logical.",
            "Form labels, errors and status messages are announced.",
            "Color contrast meets the project accessibility target.",
            "Motion and theme preferences are respected.",
            "Content remains usable at 200% zoom and on small screens.",
            "Clinical or emergency copy is not obscured by decorative UI.",
            "Human accessibility review is recorded before release.",
        ],
    )
    return _result(
        f"Created accessibility checklist {asset_uid}. No accessibility audit was executed or certified.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        audit_executed=False,
    )


def hr_policy_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "People policy", 180)
    body = (
        "INTERNAL PEOPLE-POLICY DRAFT — HUMAN RESOURCES APPROVAL REQUIRED\n\n"
        f"Policy: {subject}\n\n"
        "Scope, legal review, employee communication, data minimization, retention, escalation and "
        "review cadence must be completed by authorized humans. No hiring, termination, compensation, "
        "performance or disciplinary decision is made by an AI agent."
    )
    asset_uid = _asset(ctx, "hr_policy", f"HR policy: {subject}", body, "internal")
    return _result(
        f"Created internal HR policy draft {asset_uid}. No employment decision or policy change occurred.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        employment_action=False,
    )


def training_plan_draft(ctx) -> dict:
    args = ctx.get("args") or {}
    subject = sanitize_text(args.get("subject") or args.get("objective_title") or "Training plan", 180)
    body = (
        "INTERNAL TRAINING PLAN DRAFT\n\n"
        f"Program: {subject}\n\n"
        "Audience, prerequisites, learning objectives, modules, assessment, accessibility, data-handling "
        "rules, human owner and review date. Training completion is not recorded until a human verifies it."
    )
    asset_uid = _asset(ctx, "training_plan", f"Training plan: {subject}", body, "internal")
    return _result(
        f"Created internal training plan {asset_uid}.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
    )


def onboarding_checklist(ctx) -> dict:
    asset_uid = _checklist(
        ctx,
        "onboarding_checklist",
        "Onboarding checklist",
        [
            "Signed offer and verified identity processed by authorized humans.",
            "Role, manager and start date confirmed.",
            "Access request follows least privilege and owner approval.",
            "Security, privacy and acceptable-use training assigned.",
            "Clinical-data boundary briefing completed where relevant.",
            "Buddy, tools and communication channels assigned.",
            "30/60/90-day check-in scheduled.",
        ],
    )
    return _result(
        f"Created onboarding checklist {asset_uid}. No account or employment record was created.",
        [f"Asset: {asset_uid}"],
        asset_uid=asset_uid,
        account_created=False,
    )


# ---------------------------------------------------------------------------
# Consequential approval-request tools (never execute the external action)
# ---------------------------------------------------------------------------
def external_communication_request(ctx) -> dict:
    return _result(
        "External communication requires a recorded founder approval and manual human execution. "
        "ZENDOC has no tool that sends email, posts to social media or contacts a partner.",
        external_action=True,
        executed=False,
    )


def financial_commitment_request(ctx) -> dict:
    return _result(
        "Financial commitment requires a recorded founder approval and manual execution by an authorized "
        "human finance owner. ZENDOC cannot transfer, pay, refund, purchase or sign.",
        external_action=True,
        money_moved=False,
    )


def production_change_request(ctx) -> dict:
    return _result(
        "Production change requires a recorded founder approval and the normal human release process. "
        "ZENDOC cannot deploy, restart, alter infrastructure or change production configuration.",
        external_action=True,
        production_changed=False,
    )


def clinical_decision_request(ctx) -> dict:
    return _result(
        "Clinical decisions are human-led and outside the corporate AI layer. ZENDOC will not diagnose, "
        "prescribe, adjust treatment or authorize a clinical action.",
        external_action=True,
        clinical_decision=False,
    )


TOOLS: dict[str, CorporateTool] = {}


def _register(tool: CorporateTool) -> None:
    TOOLS[tool.key] = tool


_register(CorporateTool(
    "company_snapshot", "Company snapshot",
    "Aggregate recorded platform counts with truth boundaries.",
    "company.read", READ_ONLY, "read", company_snapshot,
))
_register(CorporateTool(
    "department_status", "Department status",
    "Recorded corporate task, approval and agent status.",
    "department.read", READ_ONLY, "read", department_status,
))
_register(CorporateTool(
    "knowledge_search", "Internal knowledge search",
    "Search approved internal corporate knowledge with classification scopes.",
    "knowledge.read.internal", READ_ONLY, "knowledge", knowledge_search,
))
_register(CorporateTool(
    "signal_digest", "Platform signal digest",
    "Aggregate recent platform event status without payload or patient data.",
    "company.read", READ_ONLY, "read", signal_digest,
))
_register(CorporateTool(
    "report_generate", "Executive report",
    "Create an internal aggregate operating report.",
    "report.generate", READ_ONLY, "report", report_generate,
))
_register(CorporateTool(
    "partner_pipeline_snapshot", "Partner pipeline snapshot",
    "Recorded pipeline state without inventing partnerships.",
    "sales.read", READ_ONLY, "read", partner_pipeline_snapshot,
))
_register(CorporateTool(
    "support_queue_snapshot", "Support queue snapshot",
    "Aggregate support and feedback queues.",
    "operations.read", READ_ONLY, "read", support_queue_snapshot,
))
_register(CorporateTool(
    "operations_snapshot", "Operations snapshot",
    "Recorded appointment, order and staff-task queue state.",
    "operations.read", READ_ONLY, "read", operations_snapshot,
))
_register(CorporateTool(
    "workflow_health_report", "Workflow health report",
    "Recent platform warning/error counts for human review.",
    "department.read", READ_ONLY, "read", workflow_health_report,
))
_register(CorporateTool(
    "finance_snapshot", "Finance snapshot",
    "Founder-recorded finance totals in INR.",
    "finance.read", READ_ONLY, "finance", finance_snapshot,
))
_register(CorporateTool(
    "cashflow_report", "Cash-flow report",
    "Monthly founder-recorded finance entries.",
    "finance.read", READ_ONLY, "finance", cashflow_report,
))
_register(CorporateTool(
    "model_usage_report", "Model usage report",
    "Recorded model usage and fallback counts under free-only policy.",
    "finance.read", READ_ONLY, "finance", model_usage_report,
))
_register(CorporateTool(
    "test_inventory_snapshot", "Test inventory",
    "Repository test-definition inventory; no pass claim.",
    "engineering.read", READ_ONLY, "engineering", test_inventory_snapshot,
))
_register(CorporateTool(
    "permission_audit_report", "Permission audit",
    "Corporate permission grants, revocations and gaps.",
    "security.read", READ_ONLY, "security", permission_audit_report,
))
_register(CorporateTool(
    "audit_trail_report", "Audit trail report",
    "Append-only corporate audit summary.",
    "security.read", READ_ONLY, "security", audit_trail_report,
))
_register(CorporateTool(
    "privacy_control_review", "Privacy control review",
    "Code-inspection privacy control checklist.",
    "security.read", READ_ONLY, "security", privacy_control_review,
))
_register(CorporateTool(
    "product_feedback_summary", "Product feedback summary",
    "Recorded product feedback aggregate.",
    "product.read", READ_ONLY, "product", product_feedback_summary,
))
_register(CorporateTool(
    "workforce_snapshot", "Workforce snapshot",
    "Aggregate workforce records without personal or employment detail.",
    "workforce.read", READ_ONLY, "people", workforce_snapshot,
))
_register(CorporateTool(
    "marketing_content_draft", "Marketing content draft",
    "Create an unpublished internal marketing draft.",
    "content.draft", DRAFT, "draft", marketing_content_draft,
))
_register(CorporateTool(
    "marketing_keyword_research", "Keyword hypotheses",
    "Internal-corpus keyword hypotheses without live demand claims.",
    "content.draft", READ_ONLY, "analysis", marketing_keyword_research,
))
_register(CorporateTool(
    "marketing_social_plan", "Social plan draft",
    "Create an unscheduled internal social plan.",
    "content.draft", DRAFT, "draft", marketing_social_plan,
))
_register(CorporateTool(
    "sales_followup_draft", "Sales follow-up draft",
    "Create an unsent follow-up draft for human review.",
    "sales.read", DRAFT, "draft", sales_followup_draft,
))
_register(CorporateTool(
    "partnership_brief_draft", "Partnership brief",
    "Create an unverified partnership research brief.",
    "sales.read", DRAFT, "draft", partnership_brief_draft,
))
_register(CorporateTool(
    "sop_draft", "SOP draft",
    "Create an internal SOP draft without changing workflows.",
    "operations.read", DRAFT, "draft", sop_draft,
))
_register(CorporateTool(
    "quality_checklist", "Quality checklist",
    "Create an unchecked quality-review checklist.",
    "operations.read", DRAFT, "draft", quality_checklist,
))
_register(CorporateTool(
    "invoice_draft", "Invoice draft",
    "Create an unsent invoice draft; no money movement.",
    "finance.read", DRAFT, "draft", invoice_draft,
))
_register(CorporateTool(
    "engineering_plan_draft", "Engineering plan",
    "Create an internal engineering plan; no production change.",
    "engineering.read", DRAFT, "draft", engineering_plan_draft,
))
_register(CorporateTool(
    "technical_doc_draft", "Technical documentation",
    "Create internal technical documentation grounded in approved knowledge.",
    "engineering.read", DRAFT, "draft", technical_doc_draft,
))
_register(CorporateTool(
    "release_checklist", "Release checklist",
    "Create an unpassed release checklist.",
    "engineering.read", DRAFT, "draft", release_checklist,
))
_register(CorporateTool(
    "dependency_review_checklist", "Dependency review checklist",
    "Create a manual dependency-review checklist; no scan claim.",
    "security.read", DRAFT, "draft", dependency_review_checklist,
))
_register(CorporateTool(
    "requirements_draft", "Requirements draft",
    "Create an internal product requirement draft.",
    "product.read", DRAFT, "draft", requirements_draft,
))
_register(CorporateTool(
    "accessibility_checklist", "Accessibility checklist",
    "Create an unchecked accessibility checklist.",
    "product.read", DRAFT, "draft", accessibility_checklist,
))
_register(CorporateTool(
    "hr_policy_draft", "HR policy draft",
    "Create an internal people-policy draft; no employment action.",
    "workforce.read", DRAFT, "draft", hr_policy_draft,
))
_register(CorporateTool(
    "training_plan_draft", "Training plan draft",
    "Create an internal training plan.",
    "workforce.read", DRAFT, "draft", training_plan_draft,
))
_register(CorporateTool(
    "onboarding_checklist", "Onboarding checklist",
    "Create an unchecked onboarding checklist; no account creation.",
    "workforce.read", DRAFT, "draft", onboarding_checklist,
))
_register(CorporateTool(
    "external_communication_request", "External communication approval",
    "Request founder approval; ZENDOC never sends externally.",
    "approval.request", CONSEQUENTIAL, "human_gate", external_communication_request,
))
_register(CorporateTool(
    "financial_commitment_request", "Financial commitment approval",
    "Request founder approval; ZENDOC never moves money.",
    "approval.request", CONSEQUENTIAL, "human_gate", financial_commitment_request,
))
_register(CorporateTool(
    "production_change_request", "Production change approval",
    "Request founder approval; ZENDOC never deploys or changes production.",
    "approval.request", CONSEQUENTIAL, "human_gate", production_change_request,
))
_register(CorporateTool(
    "clinical_decision_request", "Clinical decision boundary",
    "Clinical decisions are human-only and blocked for AI execution.",
    "clinical.decide", CLINICAL, "human_gate", clinical_decision_request,
))


def get_tool(key: str) -> CorporateTool | None:
    return TOOLS.get(str(key or "").strip())


def list_tools() -> list[dict]:
    return [tool.public_dict() for tool in TOOLS.values()]


def required_permissions(tool: CorporateTool) -> tuple[str, ...]:
    execution = RISK_EXECUTION_PERMISSION.get(tool.risk)
    return tuple(dict.fromkeys(part for part in (execution, tool.permission) if part))


def make_context(
    *,
    actor=None,
    agent_key: str = "AI_CEO",
    task: dict | None = None,
    args: dict | None = None,
    timeout_seconds: int = 45,
) -> dict:
    from .organization import get_corporate_agent

    agent = get_corporate_agent(agent_key)
    limit = timeout_seconds
    if agent:
        try:
            limit = int(agent.limits.get("timeout_seconds") or timeout_seconds)
        except (TypeError, ValueError):
            limit = timeout_seconds
    return {
        "db": get_db(),
        "actor": actor,
        "actor_id": human_id(actor),
        "agent_key": agent_key,
        "task": task,
        "args": dict(args or {}),
        "deadline": time.monotonic() + max(1, min(limit, 120)),
    }


def invoke_tool(tool_key: str, ctx: dict) -> dict:
    tool = get_tool(tool_key)
    if tool is None:
        raise ValueError("Unknown corporate tool.")
    _check_budget(ctx)
    return tool.handler(ctx)
