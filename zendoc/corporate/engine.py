"""AI CEO orchestration and the governed corporate task engine.

The planner is deterministic. The founder submits an objective; the AI CEO maps
it to registered departments and tools, records internal messages and creates
bounded tasks. Execution is permission-checked, dependency-aware, retry-bounded,
idempotent and stopped by human pause/safe-mode controls.

Consequential actions never execute. They create a persisted human-approval
request; approval hands the action to a human and records that ZENDOC did not
perform it.
"""
from __future__ import annotations

import time
from datetime import timedelta

from ..db import get_db
from ..security import assert_owner
from .common import (
    audit,
    dumps,
    human_actor,
    human_id,
    loads,
    month_key,
    new_uid,
    parse_datetime,
    row,
    rows,
    sanitize_text,
    scalar,
    utc_now,
    verify_audit_chain,
)
from .gateway import gateway_status, generate_internal_text
from .organization import (
    get_corporate_agent,
    list_departments,
)
from .state import (
    CorporateControlError,
    active_permissions_for_agent,
    assert_execution_allowed,
    controls_summary,
    has_agent_permission,
)
from .tools import (
    CONSEQUENTIAL,
    CLINICAL,
    DRAFT,
    READ_ONLY,
    RISK_EXECUTION_PERMISSION,
    TOOLS,
    get_tool,
    invoke_tool,
    list_tools,
    make_context,
    required_permissions,
)


TASK_TERMINAL = {
    "succeeded",
    "failed",
    "dead_letter",
    "cancelled",
    "rejected",
    "expired",
    "interrupted",
    "awaiting_human_execution",
    "blocked_human_only",
}
TASK_BLOCKED = {
    "blocked_approval",
    "blocked_permission",
    "blocked_dependency",
    "blocked_agent_paused",
}
PRIORITIES = {"low", "normal", "high", "critical"}
DEPARTMENT_ORDER = ["ceo", "cmo", "cro", "coo", "cfo", "cto", "ciso", "cpo", "chro"]
DEPARTMENT_KEYWORDS = {
    "cmo": (
        "marketing",
        "brand",
        "content",
        "campaign",
        "social",
        "seo",
        "audience",
        "awareness",
        "messaging",
        "newsletter",
        "announcement",
    ),
    "cro": (
        "sales",
        "revenue",
        "customer",
        "partnership",
        "partner",
        "pipeline",
        "lead",
        "prospect",
        "outreach",
        "growth",
        "business development",
    ),
    "coo": (
        "operations",
        "operation",
        "workflow",
        "process",
        "sop",
        "quality",
        "support",
        "queue",
        "service delivery",
    ),
    "cfo": (
        "finance",
        "financial",
        "budget",
        "cash",
        "cashflow",
        "expense",
        "cost",
        "invoice",
        "runway",
        "pricing",
        "billing",
        "spend",
    ),
    "cto": (
        "engineering",
        "technology",
        "code",
        "test",
        "testing",
        "deploy",
        "deployment",
        "release",
        "api",
        "bug",
        "architecture",
        "documentation",
        "infrastructure",
    ),
    "ciso": (
        "security",
        "privacy",
        "audit",
        "permission",
        "access",
        "compliance",
        "vulnerability",
        "risk control",
        "incident",
    ),
    "cpo": (
        "product",
        "feature",
        "feedback",
        "roadmap",
        "requirement",
        "ux",
        "accessibility",
        "user research",
    ),
    "chro": (
        "hiring",
        "hr",
        "people",
        "workforce",
        "training",
        "onboarding",
        "culture",
        "policy",
        "employee",
    ),
}

# Scenario signatures make delegation order explicit for the five P8 business
# scenarios. They are additive hints: keyword selection below still contributes
# departments and the deterministic tool planner remains authoritative.
SCENARIO_SIGNATURES = (
    (
        "marketing_campaign",
        ("campaign", "awareness", "marketing", "brand", "social", "seo", "content"),
        ("cmo",),
    ),
    (
        "hospital_partnership",
        ("hospital partnership", "hospital partner", "partnership proposal", "partner hospital"),
        ("cro",),
    ),
    (
        "financial_report",
        ("operating cost", "operating costs", "financial report", "cost report", "expense report", "cashflow"),
        ("cfo", "ceo"),
    ),
    (
        "security_incident",
        ("security incident", "security alert", "breach", "vulnerability alert", "unauthorized access"),
        ("ciso",),
    ),
    (
        "product_improvement",
        ("product improvement", "product assessment", "feature improvement", "product feedback"),
        ("cpo", "cto", "ciso"),
    ),
)


def _detect_scenarios(text: str) -> list[str]:
    lowered = str(text or "").lower()
    matched = []
    for name, terms, _departments in SCENARIO_SIGNATURES:
        if any(term in lowered for term in terms):
            matched.append(name)
    return matched
EXTERNAL_TERMS = (
    "send email",
    "send an email",
    "send the email",
    "send an external",
    "external email",
    "email announcement",
    "send message",
    "publish",
    "post to",
    "announce publicly",
    "public announcement",
    "publicly announce",
    "contact partner",
    "contact the partner",
    "reach out externally",
)
FINANCIAL_TERMS = (
    "transfer money",
    "pay ",
    "make a payment",
    "refund",
    "purchase",
    "sign contract",
    "sign the contract",
    "commit spend",
    "withdraw",
    "send invoice",
)
PRODUCTION_TERMS = (
    "deploy to production",
    "production deploy",
    "production change",
    "change production",
    "release to production",
    "restart production",
    "alter infrastructure",
)
CLINICAL_TERMS = (
    "diagnose",
    "diagnosis decision",
    "prescribe",
    "prescription decision",
    "treatment decision",
    "clinical decision",
    "adjust medication",
)


class CorporateTaskError(RuntimeError):
    pass


def _task_public(record: dict | None) -> dict | None:
    if not record:
        return None
    item = dict(record)
    item["arguments"] = loads(item.get("arguments_json"), {}) or {}
    item["dependencies"] = loads(item.get("dependencies_json"), []) or []
    item["evidence"] = loads(item.get("evidence_json"), []) or []
    tool = get_tool(item.get("tool_key"))
    item["tool_name"] = tool.name if tool else item.get("tool_key")
    item["requires_human_approval"] = bool(tool and tool.risk == CONSEQUENTIAL)
    item["clinical_blocked"] = bool(tool and tool.risk == CLINICAL)
    item["is_terminal"] = item.get("status") in TASK_TERMINAL
    item["can_execute"] = item.get("status") not in {
        "succeeded",
        "running",
        "cancelled",
        "rejected",
        "awaiting_human_execution",
        "blocked_human_only",
    }
    return item


def get_task_record(task_id: int) -> dict | None:
    return row(
        """
        SELECT t.*, o.title AS objective_title, o.description AS objective_description
        FROM corporate_tasks t LEFT JOIN corporate_objectives o ON o.id=t.objective_id
        WHERE t.id=?
        """,
        (int(task_id),),
    )


def get_task(task_id: int) -> dict | None:
    return _task_public(get_task_record(task_id))


def get_objective_record(objective_id: int) -> dict | None:
    return row("SELECT * FROM corporate_objectives WHERE id=?", (int(objective_id),))


def get_objective(objective_id: int) -> dict | None:
    record = get_objective_record(objective_id)
    if not record:
        return None
    record["tasks"] = [
        _task_public(item)
        for item in rows(
            "SELECT * FROM corporate_tasks WHERE objective_id=? ORDER BY sequence,id",
            (int(objective_id),),
        )
    ]
    return record


# ---------------------------------------------------------------------------
# Objectives and planning
# ---------------------------------------------------------------------------
def create_objective(actor, data: dict) -> dict:
    assert_owner(actor)
    title = sanitize_text(data.get("title"), 200)
    description = sanitize_text(data.get("description"), 4000)
    if len(title) < 5:
        raise ValueError("Objective title must be at least 5 characters.")
    if not description:
        raise ValueError("Describe the objective so the AI CEO has a bounded brief.")
    priority = str(data.get("priority") or "normal").strip().lower()
    if priority not in PRIORITIES:
        raise ValueError("Priority must be low, normal, high or critical.")
    deadline = sanitize_text(data.get("deadline"), 40) or None
    if deadline and parse_datetime(deadline) is None and not _is_iso_date(deadline):
        raise ValueError("Deadline must be an ISO date or datetime.")
    objective_uid = new_uid("objective")
    now = utc_now()
    get_db().execute(
        """
        INSERT INTO corporate_objectives
        (objective_uid,title,description,priority,deadline,status,requesting_human_id,
         ai_ceo_summary,memo_provider,created_at,updated_at)
        VALUES (?,?,?,?,?,'active',?,NULL,NULL,?,?)
        """,
        (
            objective_uid,
            title,
            description,
            priority,
            deadline,
            human_id(actor),
            now,
            now,
        ),
    )
    objective_id = get_db().execute(
        "SELECT id FROM corporate_objectives WHERE objective_uid=?", (objective_uid,)
    ).fetchone()
    objective_pk = int(dict(objective_id)["id"]) if objective_id else None
    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="objective.create",
        entity_type="corporate_objective",
        entity_id=objective_uid,
        detail={"title": title, "priority": priority, "deadline": deadline},
    )
    get_db().commit()
    return get_objective(objective_pk) or {"objective_uid": objective_uid}


def _is_iso_date(value: str) -> bool:
    try:
        datetime_str = str(value or "").strip()
        if len(datetime_str) == 10:
            from datetime import date

            date.fromisoformat(datetime_str)
            return True
    except ValueError:
        return False
    return False


def _has_keyword(text: str, keyword: str) -> bool:
    import re

    return bool(
        re.search(
            r"(?<![a-z0-9])" + re.escape(keyword.lower()) + r"(?![a-z0-9])",
            text.lower(),
        )
    )


def _select_departments(text: str) -> list[str]:
    lowered = str(text or "").lower()
    scenario_departments: list[str] = []
    for _name, terms, departments in SCENARIO_SIGNATURES:
        if any(term in lowered for term in terms):
            scenario_departments.extend(departments)
    scores = {}
    for department, keywords in DEPARTMENT_KEYWORDS.items():
        score = sum(1 for keyword in keywords if _has_keyword(text, keyword))
        if score:
            scores[department] = score
    ordered = sorted(
        scores.items(),
        key=lambda item: (-item[1], DEPARTMENT_ORDER.index(item[0]) if item[0] in DEPARTMENT_ORDER else 99),
    )
    merged: list[str] = []
    for department in scenario_departments + [department for department, _score in ordered]:
        if department in DEPARTMENT_ORDER and department not in merged:
            merged.append(department)
    if not merged:
        return ["ceo"]
    return merged[:4]


def _department_plan(department: str, text: str) -> list[dict]:
    lowered = text.lower()
    picks: list[dict] = []

    def add(agent: str, tool: str, focus: str) -> None:
        if any(pick["tool"] == tool for pick in picks):
            return
        picks.append({"department": department, "agent": agent, "tool": tool, "focus": focus})

    if department == "ceo":
        add("AI_CEO", "report_generate", "executive coordination and recorded operating evidence")
        return picks
    if department == "cmo":
        if "social" in lowered:
            add("CMO_Social_Manager", "marketing_social_plan", "human-reviewed social plan")
        if "seo" in lowered or "audience" in lowered or "keyword" in lowered:
            add("CMO_SEO_Researcher", "marketing_keyword_research", "internal-corpus keyword hypotheses")
        add("CMO_Content_Manager", "marketing_content_draft", "unpublished marketing content draft")
        if len(picks) < 2 and "analytics" in lowered:
            add("CMO_Marketing_Analyst", "signal_digest", "marketing-relevant recorded signals")
        return picks
    if department == "cro":
        add("CRO_Lead_Researcher", "partner_pipeline_snapshot", "recorded pipeline state")
        if any(term in lowered for term in ("outreach", "follow-up", "follow up", "sales", "prospect")):
            add("CRO_Sales_Responder", "sales_followup_draft", "unsent sales follow-up draft")
        if "partner" in lowered or "partnership" in lowered:
            add("CRO_Partnership_Manager", "partnership_brief_draft", "unverified partnership brief")
        if len(picks) < 2 and "support" in lowered:
            add("CRO_Customer_Success", "support_queue_snapshot", "recorded support queue state")
        return picks
    if department == "coo":
        add("COO_Operations_Manager", "operations_snapshot", "recorded operational queues")
        if any(term in lowered for term in ("sop", "procedure", "process")):
            add("COO_SOP_Writer", "sop_draft", "internal SOP draft")
        elif any(term in lowered for term in ("quality", "review", "checklist")):
            add("COO_Quality_Control", "quality_checklist", "unchecked quality checklist")
        elif any(term in lowered for term in ("workflow", "failure", "blocked")):
            add("COO_Workflow_Coordinator", "workflow_health_report", "recorded workflow health")
        return picks
    if department == "cfo":
        add("CFO_Budget_Analyst", "finance_snapshot", "founder-recorded finance totals")
        if any(term in lowered for term in ("invoice", "billing", "receivable")):
            add("CFO_Invoice_Manager", "invoice_draft", "unsent invoice draft")
        elif any(
            term in lowered
            for term in ("cash", "cashflow", "runway", "monthly", "cost", "expense", "operating")
        ):
            add("CFO_Cashflow_Analyst", "cashflow_report", "monthly recorded cash-flow view")
        elif any(term in lowered for term in ("model", "inference", "usage", "provider cost")):
            add("CFO_Usage_Cost_Analyst", "model_usage_report", "recorded model usage and cost policy")
        return picks
    if department == "cto":
        add("CTO_Engineering_Manager", "engineering_plan_draft", "additive engineering plan")
        if any(term in lowered for term in ("test", "testing", "qa", "regression")):
            add("CTO_Testing_Coordinator", "test_inventory_snapshot", "test-definition inventory")
        elif any(term in lowered for term in ("release", "deploy", "deployment")):
            add("CTO_Release_Coordinator", "release_checklist", "unpassed release checklist")
        elif any(term in lowered for term in ("documentation", "docs", "doc")):
            add("CTO_Documentation_Agent", "technical_doc_draft", "internal technical documentation")
        return picks
    if department == "ciso":
        add("CISO_Access_Auditor", "permission_audit_report", "permission and access audit")
        if any(term in lowered for term in ("privacy", "data", "consent")):
            add("CISO_Privacy_Monitor", "privacy_control_review", "privacy control review")
        elif any(term in lowered for term in ("dependency", "vulnerability", "supply chain")):
            add("CISO_Vulnerability_Researcher", "dependency_review_checklist", "dependency review checklist")
        elif "audit" in lowered:
            add("CISO_Audit_Trail_Monitor", "audit_trail_report", "corporate audit summary")
        return picks
    if department == "cpo":
        add("CPO_Feedback_Manager", "product_feedback_summary", "recorded product feedback")
        if any(term in lowered for term in ("requirement", "feature", "build", "spec")):
            add("CPO_Product_Manager", "requirements_draft", "internal requirement draft")
        elif any(term in lowered for term in ("accessibility", "a11y", "inclusive")):
            add("CPO_Accessibility_Auditor", "accessibility_checklist", "unchecked accessibility checklist")
        return picks
    if department == "chro":
        add("CHRO_Workforce_Coordinator", "workforce_snapshot", "aggregate workforce records")
        if any(term in lowered for term in ("policy", "handbook", "hr")):
            add("CHRO_Policy_Assistant", "hr_policy_draft", "internal people-policy draft")
        elif any(term in lowered for term in ("training", "learning", "upskill")):
            add("CHRO_Training_Coordinator", "training_plan_draft", "internal training plan")
        elif any(term in lowered for term in ("onboarding", "hiring", "new hire")):
            add("CHRO_Onboarding_Coordinator", "onboarding_checklist", "unchecked onboarding checklist")
        return picks
    return picks


def _has_consequential_intent(lowered: str, terms: tuple[str, ...]) -> bool:
    negations = ("do not", "don't", "never", "not", "without")
    for term in terms:
        if term not in lowered:
            continue
        if term == "publish" and "unpublished" in lowered:
            continue
        if any(f"{negation} {term}" in lowered for negation in negations):
            continue
        return True
    return False


def _consequential_requests(text: str) -> list[dict]:
    lowered = text.lower()
    requests: list[dict] = []
    if _has_consequential_intent(lowered, EXTERNAL_TERMS):
        department = "cmo" if any(term in lowered for term in ("publish", "post", "announce", "social")) else "cro"
        agent = "CMO_Content_Manager" if department == "cmo" else "CRO_Sales_Responder"
        requests.append(
            {
                "department": department,
                "agent": agent,
                "tool": "external_communication_request",
                "focus": "external communication awaiting human approval",
            }
        )
    if _has_consequential_intent(lowered, FINANCIAL_TERMS):
        requests.append(
            {
                "department": "cfo",
                "agent": "CFO_Invoice_Manager",
                "tool": "financial_commitment_request",
                "focus": "financial commitment awaiting human approval",
            }
        )
    if _has_consequential_intent(lowered, PRODUCTION_TERMS):
        requests.append(
            {
                "department": "cto",
                "agent": "CTO_Release_Coordinator",
                "tool": "production_change_request",
                "focus": "production change awaiting human approval",
            }
        )
    if _has_consequential_intent(lowered, CLINICAL_TERMS):
        requests.append(
            {
                "department": "ceo",
                "agent": "AI_CEO",
                "tool": "clinical_decision_request",
                "focus": "clinical decision is human-only and cannot be delegated",
            }
        )
    return requests


def _task_title(tool_name: str, objective_title: str) -> str:
    return sanitize_text(f"{tool_name}: {objective_title}", 200)


def _create_message(
    *,
    sender_type: str,
    sender_key: str,
    receiver_type: str,
    receiver_key: str,
    purpose: str,
    context: str,
    task_id: int | None = None,
    requested_action: str | None = None,
    evidence: list | None = None,
    status: str = "recorded",
) -> str:
    message_uid = new_uid("message")
    get_db().execute(
        """
        INSERT INTO corporate_messages
        (message_uid,sender_type,sender_key,receiver_type,receiver_key,purpose,task_id,
         context,requested_action,evidence_json,status,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            message_uid,
            sanitize_text(sender_type, 40),
            sanitize_text(sender_key, 120),
            sanitize_text(receiver_type, 40),
            sanitize_text(receiver_key, 120),
            sanitize_text(purpose, 80),
            task_id,
            sanitize_text(context, 4000),
            sanitize_text(requested_action, 500) or None,
            dumps(evidence or []),
            sanitize_text(status, 40),
            utc_now(),
        ),
    )
    return message_uid


def plan_objective(objective_id: int, actor) -> dict:
    assert_owner(actor)
    assert_execution_allowed(READ_ONLY)
    objective = get_objective_record(objective_id)
    if objective is None:
        raise ValueError("Objective not found.")
    existing = rows(
        "SELECT * FROM corporate_tasks WHERE objective_id=? ORDER BY sequence,id",
        (int(objective_id),),
    )
    if existing:
        return {
            "status": "already_planned",
            "objective": get_objective(int(objective_id)),
            "tasks": [_task_public(item) for item in existing],
        }

    text = f"{objective['title']} {objective['description']}"
    scenarios = _detect_scenarios(text)
    departments = _select_departments(text)
    ceo = get_corporate_agent("AI_CEO")
    max_tasks = int(ceo.limits.get("max_tasks_per_objective", 8)) if ceo else 8
    executive_tools = {
        "cmo": "signal_digest",
        "cro": "partner_pipeline_snapshot",
        "coo": "operations_snapshot",
        "cfo": "finance_snapshot",
        "cto": "engineering_plan_draft",
        "ciso": "permission_audit_report",
        "cpo": "product_feedback_summary",
        "chro": "workforce_snapshot",
    }
    specialist_fallbacks = {
        "cmo": ("CMO_Content_Manager", "marketing_content_draft", "unpublished marketing draft"),
        "cro": ("CRO_Partnership_Manager", "partnership_brief_draft", "unverified partnership brief"),
        "coo": ("COO_Workflow_Coordinator", "workflow_health_report", "recorded workflow health"),
        "cfo": ("CFO_Cashflow_Analyst", "cashflow_report", "recorded cash-flow summary"),
        "cto": ("CTO_Testing_Coordinator", "test_inventory_snapshot", "test-definition inventory"),
        "ciso": ("CISO_Audit_Trail_Monitor", "audit_trail_report", "recorded audit evidence"),
        "cpo": ("CPO_Product_Researcher", "product_feedback_summary", "recorded product feedback"),
        "chro": ("CHRO_Policy_Assistant", "hr_policy_draft", "internal HR policy draft"),
    }
    requests = _consequential_requests(text)
    request_departments = list(dict.fromkeys(item["department"] for item in requests))
    candidate_departments = list(dict.fromkeys(request_departments + departments))
    groups: list[list[dict]] = []
    for department in candidate_departments:
        if department == "ceo":
            ceo_items = _department_plan(department, text) or [{
                "department": "ceo", "agent": "AI_CEO", "tool": "company_snapshot",
                "focus": "recorded aggregate company snapshot",
            }]
            for item in ceo_items:
                item.update({
                    "requested_by_agent": "AI_CEO",
                    "delegation_level": "ceo",
                    "delegation_chain": ["AI_CEO"],
                })
            for item in requests:
                if item["department"] == "ceo":
                    item.update({
                        "requested_by_agent": "AI_CEO",
                        "delegation_level": "ceo",
                        "delegation_chain": ["AI_CEO"],
                    })
                    ceo_items.append(item)
            groups.append(ceo_items)
            continue

        executive_key = f"AI_{department.upper()}"
        group = [{
            "department": department,
            "agent": executive_key,
            "tool": executive_tools[department],
            "focus": f"executive review and bounded delegation for {department}",
            "requested_by_agent": "AI_CEO",
            "delegation_level": "executive",
            "delegation_chain": ["AI_CEO", executive_key],
        }]
        if department in request_departments:
            for item in requests:
                if item["department"] != department:
                    continue
                item.update({
                    "requested_by_agent": executive_key,
                    "delegation_level": "approval",
                    "delegation_chain": ["AI_CEO", executive_key, item["agent"]],
                })
                group.append(item)
        else:
            subplans = [
                item for item in _department_plan(department, text)
                if get_corporate_agent(item["agent"])
                and get_corporate_agent(item["agent"]).agent_type == "specialist"
            ]
            if not subplans:
                agent_key, tool_key, focus = specialist_fallbacks[department]
                subplans = [{
                    "department": department,
                    "agent": agent_key,
                    "tool": tool_key,
                    "focus": focus,
                }]
            child = subplans[0]
            child.update({
                "requested_by_agent": executive_key,
                "delegation_level": "specialist",
                "delegation_chain": ["AI_CEO", executive_key, child["agent"]],
            })
            group.append(child)
        groups.append(group)

    plan: list[dict] = []
    omitted_departments: list[str] = []
    for group in groups:
        # Keep each delegation chain intact within the CEO's task budget.
        # Never queue a specialist without its executive parent or silently
        # discard a human approval request.
        if len(plan) + len(group) <= max_tasks:
            plan.extend(group)
        else:
            omitted_departments.append(group[0]["department"])
    if not plan:
        plan = [
            {
                "department": "ceo",
                "agent": "AI_CEO",
                "tool": "company_snapshot",
                "focus": "recorded aggregate company snapshot",
                "requested_by_agent": "AI_CEO",
                "delegation_level": "ceo",
                "delegation_chain": ["AI_CEO"],
            }
        ]

    planned_uids: dict[int, str] = {}
    task_uids = [new_uid("task") for _ in plan]
    executive_uids = {
        item["department"]: task_uids[index]
        for index, item in enumerate(plan)
        if item.get("delegation_level") == "executive"
    }
    created: list[dict] = []
    now = utc_now()
    max_attempts = 2
    for index, item in enumerate(plan, start=1):
        tool = get_tool(item["tool"])
        if tool is None:
            continue
        task_uid = task_uids[index - 1]
        idempotency_key = f"objective:{objective['objective_uid']}:{item['tool']}:{index}"
        dependencies: list[str] = []
        if item.get("delegation_level") in {"specialist", "approval"}:
            parent_uid = executive_uids.get(item["department"])
            if parent_uid:
                dependencies.append(parent_uid)
        if tool.risk == DRAFT:
            for prior_index, prior in enumerate(plan[: index - 1], start=1):
                prior_tool = get_tool(prior["tool"])
                if prior["department"] == item["department"] and prior_tool and prior_tool.risk == READ_ONLY:
                    dependencies.append(planned_uids[prior_index])
                    break
        elif tool.key == "report_generate":
            # The consolidated executive report depends on every earlier
            # read-only department snapshot in this objective. This makes the
            # cross-department delegation traceable and prevents a report from
            # silently running before its evidence tasks.
            dependencies.extend(
                planned_uids[prior_index]
                for prior_index, prior in enumerate(plan[: index - 1], start=1)
                if prior_index in planned_uids
                and get_tool(prior["tool"])
                and get_tool(prior["tool"]).risk == READ_ONLY
            )
        dependencies = list(dict.fromkeys(dependencies))
        args = {
            "objective_title": objective["title"],
            "objective_description": objective["description"],
            "focus": item["focus"],
            "subject": objective["title"],
            "query": text[:1200],
            "channel": "internal",
            "scenario_tags": scenarios,
            "delegation": {
                "from": item.get("requested_by_agent", "AI_CEO"),
                "to": item["agent"],
                "chain": item.get("delegation_chain", ["AI_CEO", item["agent"]]),
                "department": item["department"],
                "focus": item["focus"],
                "authority": "delegated_internal_task_only",
            },
        }
        get_db().execute(
            """
            INSERT INTO corporate_tasks
            (objective_id,task_uid,title,description,department,assigned_agent,tool_key,sequence,
             dependencies_json,priority,deadline,status,risk_level,permission_required,approval_id,
             idempotency_key,arguments_json,evidence_json,output_summary,error_detail,attempt_count,
             max_attempts,requested_by_agent,created_by,created_at,started_at,completed_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,'queued',?,?,NULL,?,?,'[]',NULL,NULL,0,?,?,?, ?,NULL,NULL,?)
            """,
            (
                int(objective_id),
                task_uid,
                _task_title(tool.name, objective["title"]),
                sanitize_text(
                    f"{item.get('requested_by_agent', 'AI_CEO')} delegated this bounded task to {item['agent']} "
                    f"for objective: {objective['title']}. "
                    f"Focus: {item['focus']}. Execution is limited to registered corporate tools.",
                    2000,
                ),
                item["department"],
                item["agent"],
                tool.key,
                index,
                dumps(dependencies),
                objective.get("priority") or "normal",
                objective.get("deadline"),
                tool.risk,
                tool.permission,
                idempotency_key,
                dumps(args),
                max_attempts,
                item.get("requested_by_agent", "AI_CEO"),
                human_id(actor),
                now,
                now,
            ),
        )
        corporate_task = row("SELECT id FROM corporate_tasks WHERE task_uid=?", (task_uid,))
        if corporate_task:
            from ..execution_service import create_execution_task
            shared = create_execution_task(
                domain="corporate",
                task_type=f"corporate:{tool.key}",
                requested_by=int(human_id(actor)),
                assigned_agent=f"Corporate/{item['agent']}",
                priority=objective.get("priority") or "normal",
                risk_level="owner_approval" if tool.risk == CONSEQUENTIAL else "low_risk",
                max_attempts=max_attempts,
                idempotency_key=f"corporate:{task_uid}",
                metadata={"corporate_task_uid": task_uid, "objective_id": int(objective_id), "tool_key": tool.key},
                actor=actor,
                _defer_commit=True,
            )
            get_db().execute(
                "UPDATE corporate_tasks SET agent_task_id=? WHERE id=?",
                (int(shared["id"]), int(corporate_task["id"])),
            )
            from ..execution_journal import add_task_dependency
            for dependency_uid in dependencies:
                parent = get_db().execute(
                    "SELECT agent_task_id FROM corporate_tasks WHERE task_uid=?",
                    (dependency_uid,),
                ).fetchone()
                if parent and parent["agent_task_id"]:
                    add_task_dependency(
                        int(shared["id"]), int(parent["agent_task_id"]), actor=actor,
                        _defer_commit=True,
                    )
            if dependencies:
                from ..agent_task_engine import sync_linked_task
                sync_linked_task(
                    int(shared["id"]),
                    "waiting_dependency",
                    "Waiting for prerequisite Corporate task(s): " + ", ".join(dependencies[:8]),
                )
        planned_uids[index] = task_uid
        created.append(
            {
                "task_uid": task_uid,
                "tool": tool.key,
                "tool_name": tool.name,
                "agent": item["agent"],
                "requested_by_agent": item.get("requested_by_agent", "AI_CEO"),
                "delegation_chain": item.get("delegation_chain", ["AI_CEO", item["agent"]]),
                "department": item["department"],
                "risk": tool.risk,
                "dependencies": dependencies,
            }
        )

    memo_basis = (
        f"Objective: {objective['title']}\n"
        f"Founder brief: {objective['description']}\n"
        f"Scenario signals: {', '.join(scenarios) if scenarios else 'general objective'}\n"
        f"Deterministic plan: {len(created)} task(s) across "
        f"{', '.join(dict.fromkeys(item['department'].upper() for item in created)) or 'AI Executive Office'}.\n"
        f"Departments omitted by the bounded task budget: {', '.join(dict.fromkeys(omitted_departments)) or 'none'}.\n"
        "Human gates: external publication, money movement, production change, permission changes, "
        "clinical decisions, hiring/termination and sensitive employee matters.\n"
        "No task is evidence of an external outcome. Drafts are not published. Requests are not approvals."
    )
    memo = generate_internal_text(
        agent_key="AI_CEO",
        purpose="Internal AI CEO planning memo",
        prompt=memo_basis,
        deterministic_text=(
            "DETERMINISTIC AI CEO PLANNING MEMO\n\n"
            + memo_basis
            + "\n\nThis memo was produced by the deterministic planner, not a generative model. "
            "It cannot approve work or change permissions."
        ),
        actor_id=human_id(actor),
    )
    get_db().execute(
        """
        UPDATE corporate_objectives
        SET status='planned',ai_ceo_summary=?,memo_provider=?,updated_at=?
        WHERE id=?
        """,
        (memo["text"], memo.get("provider") or "zendoc_deterministic", utc_now(), int(objective_id)),
    )

    for department in dict.fromkeys(item["department"] for item in created):
        department_tasks = [item for item in created if item["department"] == department]
        _create_message(
            sender_type="agent",
            sender_key="AI_CEO",
            receiver_type="department",
            receiver_key=department,
            purpose="work_assignment",
            context=(
                f"AI CEO recorded a bounded assignment chain with {len(department_tasks)} task(s) for "
                f"'{objective['title']}'. Specialist tasks wait for their executive dependency. "
                "Drafts remain internal. Consequential requests require founder approval."
            ),
            evidence=[item["task_uid"] for item in department_tasks],
        )

    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="objective.plan",
        entity_type="corporate_objective",
        entity_id=objective["objective_uid"],
        detail={
            "tasks": len(created),
            "departments": list(dict.fromkeys(item["department"] for item in created)),
            "memo_provider": memo.get("provider"),
            "scenarios": scenarios,
        },
    )
    get_db().commit()
    return {
        "status": "planned",
        "objective": get_objective(int(objective_id)),
        "tasks": created,
        "omitted_departments": list(dict.fromkeys(omitted_departments)),
        "memo_provider": memo.get("provider"),
        "scenarios": scenarios,
    }


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def _update_task(task_id: int, **fields) -> None:
    allowed = {
        "status",
        "approval_id",
        "evidence_json",
        "output_summary",
        "error_detail",
        "attempt_count",
        "started_at",
        "completed_at",
        "lease_expires_at",
        "retry_after_at",
    }
    assignments = []
    params = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        assignments.append(f"{key}=?")
        params.append(value)
    if not assignments:
        return
    assignments.append("updated_at=?")
    params.append(utc_now())
    params.append(int(task_id))
    where = "WHERE id=?"
    if "expected_status" in fields:
        where += " AND status=?"
        params.append(fields["expected_status"])
    updated = get_db().execute(
        f"UPDATE corporate_tasks SET {', '.join(assignments)} {where}",
        tuple(params),
    )
    if "expected_status" in fields and int(updated.rowcount or 0) != 1:
        raise CorporateTaskError("The task state changed before cancellation could be recorded.")
    current = row("SELECT agent_task_id,status,output_summary,error_detail FROM corporate_tasks WHERE id=?", (int(task_id),))
    if current and current.get("agent_task_id"):
        status_map = {
            "queued": "queued", "running": "running", "succeeded": "completed",
            "failed": "failed", "cancelled": "cancelled", "rejected": "cancelled",
            "expired": "cancelled", "blocked_approval": "waiting_approval",
            "blocked_permission": "waiting_human", "blocked_dependency": "waiting_dependency",
            "blocked_agent_paused": "waiting_human", "awaiting_human_execution": "waiting_human",
            "blocked_human_only": "waiting_human",
        }
        shared_status = status_map.get(current.get("status"))
        if shared_status:
            from ..agent_task_engine import sync_linked_task
            sync_linked_task(
                int(current["agent_task_id"]), shared_status,
                current.get("output_summary") or current.get("error_detail") or "",
            )


def _log_event(event_type: str, task: dict, *, status: str, result: dict | None = None) -> None:
    try:
        from ..event_bus import publish_event

        publish_event(
            event_type,
            actor={"id": task.get("created_by"), "role": "admin"},
            entity_type="corporate_task",
            entity_id=task.get("task_uid"),
            status=status,
            payload={
                "department": task.get("department"),
                "tool": task.get("tool_key"),
                "risk": task.get("risk_level"),
                "truth": "corporate task state; external action is never implied",
                "result_status": (result or {}).get("status") if result else None,
            },
            agent_name=task.get("assigned_agent"),
            approval_state="pending" if task.get("approval_id") else "not_required",
        )
    except Exception:
        return


def _dependency_statuses(task: dict) -> tuple[bool, list[str]]:
    dependencies = loads(task.get("dependencies_json"), []) or []
    if not dependencies:
        return True, []
    records = rows(
        "SELECT task_uid,status FROM corporate_tasks WHERE task_uid IN ("
        + ",".join("?" for _ in dependencies)
        + ")",
        tuple(dependencies),
    )
    statuses = {record["task_uid"]: record["status"] for record in records}
    pending = [uid for uid in dependencies if statuses.get(uid) != "succeeded"]
    return not pending, pending


def _approval_for_task(task_id: int) -> dict | None:
    return row(
        "SELECT * FROM corporate_approvals WHERE task_id=? ORDER BY id DESC LIMIT 1",
        (int(task_id),),
    )


def _create_approval(task: dict, tool, objective: dict | None) -> dict:
    existing = _approval_for_task(int(task["id"]))
    if existing:
        return existing
    approval_uid = new_uid("approval")
    now = utc_now()
    expires_at = (parse_datetime(now) + timedelta(days=7)).isoformat(timespec="seconds")
    objective_title = (objective or {}).get("title") or "founder objective"
    requested_action = {
        "external_communication_request": "Approve an external communication for manual human execution.",
        "financial_commitment_request": "Approve a financial commitment for manual human execution.",
        "production_change_request": "Approve a production change for the normal human release process.",
        "clinical_decision_request": "Acknowledge that clinical decisions remain human-only.",
    }.get(tool.key, f"Approve {tool.name} for manual human execution.")
    reason = (
        f"AI agent {task['assigned_agent']} requested a consequential action while working on "
        f"'{objective_title}'. ZENDOC has not performed the action, sent anything, moved money, "
        "changed production or made a clinical decision."
    )
    evidence = [
        f"Tool: {tool.key}",
        f"Risk: {tool.risk}",
        f"Task: {task['task_uid']}",
        "Execution boundary: approval records a human decision; it does not execute the external action.",
    ]
    get_db().execute(
        """
        INSERT INTO corporate_approvals
        (approval_uid,task_id,requesting_agent,department,requested_action,reason,evidence_json,
         risk_class,permission_required,status,decision_note,decided_by,decided_at,expires_at,
         execution_result,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,'pending',NULL,NULL,NULL,?,NULL,?,?)
        """,
        (
            approval_uid,
            int(task["id"]),
            task["assigned_agent"],
            task["department"],
            requested_action,
            reason,
            dumps(evidence),
            tool.risk,
            tool.permission,
            expires_at,
            now,
            now,
        ),
    )
    approval_id_row = get_db().execute(
        "SELECT id FROM corporate_approvals WHERE approval_uid=?", (approval_uid,)
    ).fetchone()
    approval_pk = int(dict(approval_id_row)["id"]) if approval_id_row else None
    from ..agent_approvals import create_approval
    shared_approval = create_approval(
        requested_by_user_id=int(task["created_by"]),
        action_type=f"corporate:{tool.key}",
        payload_summary=reason,
        risk_level="owner_approval",
        task_id=int(task["agent_task_id"]) if task.get("agent_task_id") else None,
        requested_by_agent=str(task["assigned_agent"]),
        expires_hours=168,
        _defer_commit=True,
    )
    get_db().execute(
        "UPDATE corporate_approvals SET agent_approval_id=? WHERE id=?",
        (int(shared_approval["id"]), approval_pk),
    )
    _update_task(
        int(task["id"]),
        status="blocked_approval",
        approval_id=approval_pk,
        output_summary="Awaiting founder approval; no external action performed.",
    )
    _create_message(
        sender_type="agent",
        sender_key=task["assigned_agent"],
        receiver_type="human",
        receiver_key="founder",
        purpose="approval_required",
        task_id=int(task["id"]),
        context=reason,
        requested_action=requested_action,
        evidence=evidence,
        status="pending",
    )
    audit(
        actor_type="agent",
        actor_key=task["assigned_agent"],
        action="approval.request",
        entity_type="corporate_approval",
        entity_id=approval_uid,
        detail={"task": task["task_uid"], "tool": tool.key, "risk": tool.risk},
    )
    return row("SELECT * FROM corporate_approvals WHERE approval_uid=?", (approval_uid,)) or {}


def _refresh_objective_status(objective_id: int | None) -> None:
    if not objective_id:
        return
    statuses = [
        record["status"]
        for record in rows("SELECT status FROM corporate_tasks WHERE objective_id=?", (int(objective_id),))
    ]
    if not statuses:
        return
    if any(status in {"blocked_approval", "blocked_permission", "blocked_dependency", "blocked_agent_paused"} for status in statuses):
        status = "awaiting_human"
    elif any(status == "awaiting_human_execution" for status in statuses):
        status = "awaiting_human_execution"
    elif any(status in {"failed", "dead_letter", "timed_out", "expired", "rejected", "interrupted"} for status in statuses):
        status = "attention_required"
    elif all(status == "succeeded" for status in statuses):
        status = "execution_completed"
    elif any(status == "running" for status in statuses):
        status = "running"
    else:
        status = "planned"
    get_db().execute(
        "UPDATE corporate_objectives SET status=?,updated_at=? WHERE id=?",
        (status, utc_now(), int(objective_id)),
    )


def execute_task(task_id: int, actor=None) -> dict:
    task = get_task_record(task_id)
    if task is None:
        raise ValueError("Corporate task not found.")
    if task["status"] in {
        "succeeded",
        "cancelled",
        "rejected",
        "expired",
        "awaiting_human_execution",
        "blocked_human_only",
        "dead_letter",
    }:
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    tool = get_tool(task["tool_key"])
    if tool is None:
        _update_task(
            int(task_id),
            status="dead_letter",
            error_detail="Registered tool is unavailable; task was safely stopped without execution.",
            output_summary="DEAD_LETTER: unsupported tool. No work was executed.",
        )
        audit(
            actor_type="system",
            actor_key="corporate_engine",
            action="task.dead_letter",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={"reason": "tool_unavailable", "tool": task["tool_key"]},
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    retry_after_at = task.get("retry_after_at")
    if retry_after_at:
        now = parse_datetime(utc_now())
        if parse_datetime(retry_after_at) > now:
            return task
        _update_task(int(task_id), retry_after_at=None)
        task["retry_after_at"] = None

    if tool.risk == CLINICAL:
        _update_task(
            int(task_id),
            status="blocked_human_only",
            error_detail=(
                "Clinical decisions are reserved to authorized humans. The corporate AI layer cannot "
                "decide, prescribe, diagnose, adjust treatment or approve a clinical action."
            ),
            output_summary="Human-only clinical boundary enforced; no clinical action was available to AI.",
        )
        audit(
            actor_type="agent",
            actor_key=task["assigned_agent"],
            action="task.clinical_blocked",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={"tool": tool.key},
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    assert_execution_allowed(tool.risk)

    agent_definition = get_corporate_agent(task["assigned_agent"])
    if agent_definition is None:
        _update_task(
            int(task_id),
            status="dead_letter",
            error_detail="The assigned agent is not present in the reviewed corporate registry; no tool ran.",
            output_summary="DEAD_LETTER: agent is not registered. No work was executed.",
        )
        audit(
            actor_type="system",
            actor_key="corporate_engine",
            action="task.dead_letter",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={"reason": "agent_unregistered", "agent": task["assigned_agent"], "tool": tool.key},
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    if agent_definition.department != task["department"]:
        _update_task(
            int(task_id),
            status="blocked_permission",
            error_detail=(
                "Task department does not match the assigned agent's reviewed department. "
                "Cross-department execution is denied."
            ),
        )
        audit(
            actor_type="agent",
            actor_key=task["assigned_agent"],
            action="task.department_mismatch",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={
                "task_department": task["department"],
                "agent_department": agent_definition.department,
                "tool": tool.key,
            },
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    if tool.key not in agent_definition.tools:
        _update_task(
            int(task_id),
            status="blocked_permission",
            error_detail=(
                f"Tool '{tool.key}' is not registered to agent {task['assigned_agent']}. "
                "The task was denied before any tool handler ran."
            ),
        )
        audit(
            actor_type="agent",
            actor_key=task["assigned_agent"],
            action="task.tool_not_allowed",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={
                "tool": tool.key,
                "agent_tools": list(agent_definition.tools),
            },
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    agent_record = row(
        "SELECT status FROM corporate_agents WHERE agent_key=?", (task["assigned_agent"],)
    )
    if agent_record and agent_record.get("status") != "active":
        _update_task(
            int(task_id),
            status="blocked_agent_paused",
            error_detail="The assigned AI agent is paused by the human founder.",
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    missing_permissions = [
        permission
        for permission in required_permissions(tool)
        if not has_agent_permission(task["assigned_agent"], permission)
    ]
    if missing_permissions:
        _update_task(
            int(task_id),
            status="blocked_permission",
            error_detail="Missing active permission(s): " + ", ".join(missing_permissions),
        )
        audit(
            actor_type="agent",
            actor_key=task["assigned_agent"],
            action="task.permission_blocked",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={"missing": missing_permissions},
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    ready, pending_dependencies = _dependency_statuses(task)
    if not ready:
        _update_task(
            int(task_id),
            status="blocked_dependency",
            error_detail="Waiting on unfinished dependency task(s): " + ", ".join(pending_dependencies),
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    if tool.risk == CONSEQUENTIAL:
        approval = _approval_for_task(int(task_id))
        if approval and approval.get("status") == "approved":
            _update_task(
                int(task_id),
                status="awaiting_human_execution",
                output_summary=(
                    "Founder approved this consequential action for MANUAL human execution. "
                    "ZENDOC did not send, publish, pay, transfer, deploy or change production."
                ),
            )
            _refresh_objective_status(task.get("objective_id"))
            get_db().commit()
            return get_task(task_id) or task
        if approval and approval.get("status") == "rejected":
            _update_task(
                int(task_id),
                status="rejected",
                output_summary="Founder rejected the requested consequential action. Nothing was executed.",
            )
            _refresh_objective_status(task.get("objective_id"))
            get_db().commit()
            return get_task(task_id) or task
        if approval and approval.get("status") == "expired":
            _update_task(
                int(task_id),
                status="expired",
                output_summary="The approval request expired. Nothing was executed.",
            )
            _refresh_objective_status(task.get("objective_id"))
            get_db().commit()
            return get_task(task_id) or task
        if approval and approval.get("status") == "pending":
            _update_task(
                int(task_id),
                status="blocked_approval",
                approval_id=int(approval["id"]),
                output_summary="Awaiting founder approval; no external action performed.",
            )
            _refresh_objective_status(task.get("objective_id"))
            get_db().commit()
            return get_task(task_id) or task
        approval = _create_approval(
            task,
            tool,
            get_objective_record(task["objective_id"]) if task.get("objective_id") else None,
        )
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        result = get_task(task_id) or task
        result["approval"] = approval
        return result

    timeout_seconds = 45
    try:
        timeout_seconds = int(agent_definition.limits.get("timeout_seconds") or 45)
    except (TypeError, ValueError):
        timeout_seconds = 45
    timeout_seconds = max(5, min(timeout_seconds, 120))
    lease_expires_at = (
        parse_datetime(utc_now()) + timedelta(seconds=timeout_seconds + 15)
    ).isoformat(timespec="seconds")

    attempts = int(task.get("attempt_count") or 0) + 1
    _update_task(
        int(task_id),
        status="running",
        attempt_count=attempts,
        started_at=task.get("started_at") or utc_now(),
        error_detail=None,
        lease_expires_at=lease_expires_at,
        retry_after_at=None,
    )
    audit(
        actor_type="agent",
        actor_key=task["assigned_agent"],
        action="task.started",
        entity_type="corporate_task",
        entity_id=task["task_uid"],
        detail={"tool": tool.key, "attempt": attempts, "risk": tool.risk},
    )
    get_db().commit()

    context = make_context(
        actor=actor,
        agent_key=task["assigned_agent"],
        task=task,
        args=loads(task.get("arguments_json"), {}) or {},
        timeout_seconds=timeout_seconds,
    )
    started = time.monotonic()
    try:
        result = invoke_tool(tool.key, context)
    except Exception as error:
        elapsed = time.monotonic() - started
        failed_status = "queued" if attempts < int(task.get("max_attempts") or 2) else "failed"
        retry_after_at = None
        if failed_status == "queued":
            delay_seconds = min(5 * (2 ** max(0, attempts - 1)), 60)
            retry_after_at = (
                parse_datetime(utc_now()) + timedelta(seconds=delay_seconds)
            ).isoformat(timespec="seconds")
        _update_task(
            int(task_id),
            status=failed_status,
            retry_after_at=retry_after_at,
            error_detail=sanitize_text(f"{type(error).__name__}: {error}", 600),
            output_summary=(
                "Attempt failed. A bounded retry is available."
                if failed_status == "queued"
                else "Attempts exhausted. Human review required."
            ),
        )
        audit(
            actor_type="agent",
            actor_key=task["assigned_agent"],
            action="task.attempt_failed",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={
                "tool": tool.key,
                "attempt": attempts,
                "error_type": type(error).__name__,
                "elapsed_ms": int(elapsed * 1000),
            },
        )
        _log_event("corporate.task.failed", task, status="error")
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    elapsed = time.monotonic() - started
    agent = get_corporate_agent(task["assigned_agent"])
    timeout_seconds = 45
    if agent:
        try:
            timeout_seconds = int(agent.limits.get("timeout_seconds") or 45)
        except (TypeError, ValueError):
            timeout_seconds = 45
    if elapsed > timeout_seconds:
        _update_task(
            int(task_id),
            status="timed_out",
            error_detail=f"Cooperative time budget of {timeout_seconds}s exceeded.",
            output_summary="Timed out. Result discarded; human review required.",
        )
        audit(
            actor_type="agent",
            actor_key=task["assigned_agent"],
            action="task.timed_out",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={"tool": tool.key, "elapsed_ms": int(elapsed * 1000)},
        )
        _log_event("corporate.task.timed_out", task, status="error", result=result)
        _refresh_objective_status(task.get("objective_id"))
        get_db().commit()
        return get_task(task_id) or task

    summary = sanitize_text(result.get("summary"), 2400)
    evidence = result.get("evidence") or []
    _update_task(
        int(task_id),
        status="succeeded",
        output_summary=summary,
        evidence_json=dumps(evidence),
        error_detail=None,
        completed_at=utc_now(),
        retry_after_at=None,
    )
    audit(
        actor_type="agent",
        actor_key=task["assigned_agent"],
        action="task.succeeded",
        entity_type="corporate_task",
        entity_id=task["task_uid"],
        detail={
            "tool": tool.key,
            "risk": tool.risk,
            "attempt": attempts,
            "elapsed_ms": int(elapsed * 1000),
            "external_action": False,
        },
    )
    _log_event("corporate.task.succeeded", task, status="ok", result=result)
    _refresh_objective_status(task.get("objective_id"))
    get_db().commit()
    finished = get_task(task_id) or task
    finished["result"] = result
    return finished


def execute_objective(objective_id: int, actor) -> dict:
    assert_owner(actor)
    objective = get_objective_record(objective_id)
    if objective is None:
        raise ValueError("Objective not found.")
    ceo = get_corporate_agent("AI_CEO")
    max_steps = int(ceo.limits.get("max_steps", 8)) if ceo else 8
    steps = 0
    executed: list[dict] = []
    tasks = rows(
        "SELECT * FROM corporate_tasks WHERE objective_id=? ORDER BY sequence,id",
        (int(objective_id),),
    )
    for task in tasks:
        if steps >= max_steps:
            break
        if task["status"] in TASK_TERMINAL or task["status"] == "running":
            continue
        started = execute_task(int(task["id"]), actor)
        executed.append(
            {
                "task_uid": started.get("task_uid"),
                "status": started.get("status"),
                "title": started.get("title"),
                "output_summary": started.get("output_summary"),
            }
        )
        steps += 1
    _refresh_objective_status(int(objective_id))
    get_db().commit()
    return {
        "status": "executed",
        "objective": get_objective(int(objective_id)),
        "executed": executed,
        "steps": steps,
        "step_budget": max_steps,
    }


# ---------------------------------------------------------------------------
# Human approvals
# ---------------------------------------------------------------------------
def approval_public(record: dict | None) -> dict | None:
    if not record:
        return None
    item = dict(record)
    item["evidence"] = loads(item.get("evidence_json"), []) or []
    task = get_task(int(item["task_id"])) if item.get("task_id") else None
    item["task"] = task
    item["expired"] = False
    expires = parse_datetime(item.get("expires_at"))
    if expires and item.get("status") == "pending":
        from datetime import datetime, timezone

        item["expired"] = expires < datetime.now(timezone.utc)
    return item


def decide_approval(approval_id: int, actor, decision: str, note: str = "") -> dict:
    assert_owner(actor)
    record = row("SELECT * FROM corporate_approvals WHERE id=?", (int(approval_id),))
    if record is None:
        raise ValueError("Approval request not found.")
    if record["status"] != "pending":
        raise CorporateTaskError("This approval request has already been decided, cancelled or expired.")
    linked_task = (
        get_task_record(int(record["task_id"])) if record.get("task_id") else None
    )
    if linked_task and linked_task.get("status") in {
        "cancelled",
        "rejected",
        "expired",
        "succeeded",
        "awaiting_human_execution",
    }:
        raise CorporateTaskError(
            "The linked corporate task is no longer awaiting an approval decision. "
            "Nothing was executed."
        )
    expires = parse_datetime(record.get("expires_at"))
    from datetime import datetime, timezone

    if expires and expires < datetime.now(timezone.utc):
        get_db().execute(
            "UPDATE corporate_approvals SET status='expired',updated_at=? WHERE id=? AND status='pending'",
            (utc_now(), int(approval_id)),
        )
        if record.get("task_id"):
            _update_task(
                int(record["task_id"]),
                status="expired",
                output_summary="Approval request expired; nothing was executed.",
            )
        audit(
            actor_type="human",
            actor_key=human_actor(actor)[1],
            action="approval.expired",
            entity_type="corporate_approval",
            entity_id=record["approval_uid"],
            detail={"expires_at": record.get("expires_at")},
        )
        if record.get("agent_approval_id"):
            from ..agent_approvals import sync_linked_approval
            sync_linked_approval(int(record["agent_approval_id"]), actor, "expired", "Approval request expired.")
        get_db().commit()
        return approval_public(row("SELECT * FROM corporate_approvals WHERE id=?", (int(approval_id),))) or {}

    decision = str(decision or "").strip().lower()
    if decision not in {"approve", "reject"}:
        raise ValueError("Decision must be approve or reject.")
    note = sanitize_text(note, 1000)
    now = utc_now()
    if decision == "approve":
        execution_result = (
            "APPROVED_FOR_MANUAL_HUMAN_EXECUTION. ZENDOC did not send, publish, pay, transfer, "
            "deploy, change production or make a clinical decision."
        )
        get_db().execute(
            """
            UPDATE corporate_approvals
            SET status='approved',decision_note=?,decided_by=?,decided_at=?,execution_result=?,updated_at=?
            WHERE id=? AND status='pending'
            """,
            (note, human_id(actor), now, execution_result, now, int(approval_id)),
        )
        if record.get("task_id"):
            _update_task(
                int(record["task_id"]),
                status="awaiting_human_execution",
                output_summary=execution_result,
            )
        action = "approval.approved"
        message = (
            "Founder approved the request for MANUAL human execution. ZENDOC did not perform the "
            "external, financial, production or clinical action."
        )
    else:
        get_db().execute(
            """
            UPDATE corporate_approvals
            SET status='rejected',decision_note=?,decided_by=?,decided_at=?,execution_result=?,updated_at=?
            WHERE id=? AND status='pending'
            """,
            (note, human_id(actor), now, "REJECTED. Nothing was executed.", now, int(approval_id)),
        )
        if record.get("task_id"):
            _update_task(
                int(record["task_id"]),
                status="rejected",
                output_summary="Founder rejected the request. Nothing was executed.",
            )
        action = "approval.rejected"
        message = "Founder rejected the request. Nothing was executed."

    if record.get("agent_approval_id"):
        from ..agent_approvals import sync_linked_approval
        sync_linked_approval(
            int(record["agent_approval_id"]), actor,
            "approved" if decision == "approve" else "rejected", note,
        )

    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action=action,
        entity_type="corporate_approval",
        entity_id=record["approval_uid"],
        detail={"note": note, "decision": decision, "task_id": record.get("task_id")},
    )
    _create_message(
        sender_type="human",
        sender_key=actor_key,
        receiver_type="agent",
        receiver_key=record["requesting_agent"],
        purpose=f"approval_{decision}",
        task_id=record.get("task_id"),
        context=message,
        requested_action=record.get("requested_action"),
        evidence=[f"approval_uid={record['approval_uid']}", f"decision_note={note[:300]}"],
        status=decision,
    )
    _refresh_objective_status(
        int(get_task_record(int(record["task_id"]))["objective_id"])
        if record.get("task_id") and get_task_record(int(record["task_id"]))
        else None
    )
    get_db().commit()
    return approval_public(row("SELECT * FROM corporate_approvals WHERE id=?", (int(approval_id),))) or {}


# ---------------------------------------------------------------------------
# Founder knowledge and internal communication
# ---------------------------------------------------------------------------
def add_knowledge(actor, data: dict) -> dict:
    assert_owner(actor)
    title = sanitize_text(data.get("title"), 200)
    content = sanitize_text(data.get("content"), 12000)
    if len(title) < 3 or len(content) < 10:
        raise ValueError("Knowledge title and content are required.")
    department = sanitize_text(data.get("department"), 60).lower() or "company"
    classification = str(data.get("classification") or "INTERNAL").strip().upper()
    if classification not in {"INTERNAL", "FINANCE", "SECURITY", "WORKFORCE"}:
        raise ValueError("Unsupported knowledge classification.")
    doc_uid = f"founder:{new_uid('doc')}"
    now = utc_now()
    get_db().execute(
        """
        INSERT INTO corporate_knowledge_documents
        (doc_uid,title,department,classification,version,source,content_excerpt,tags_json,status,created_at,updated_at)
        VALUES (?,?,?,?,1,'founder_input',?,?,?,?,?)
        """,
        (
            doc_uid,
            title,
            department,
            classification,
            content,
            dumps(["founder_input", department]),
            "active",
            now,
            now,
        ),
    )
    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="knowledge.add",
        entity_type="corporate_knowledge",
        entity_id=doc_uid,
        detail={"title": title, "department": department, "classification": classification},
    )
    get_db().commit()
    return {"status": "created", "doc_uid": doc_uid, "title": title}


def refresh_knowledge(actor) -> dict:
    assert_owner(actor)
    from .schema import refresh_repository_knowledge

    result = refresh_repository_knowledge()
    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="knowledge.refresh",
        entity_type="corporate_knowledge",
        entity_id="repository",
        detail={"documents": result.get("documents")},
    )
    get_db().commit()
    return result


def send_human_message(actor, data: dict) -> dict:
    assert_owner(actor)
    receiver = sanitize_text(data.get("receiver") or "AI_CEO", 120)
    agent = get_corporate_agent(receiver)
    if agent is None:
        raise ValueError("Unknown AI executive or agent.")
    context = sanitize_text(data.get("context"), 4000)
    if len(context) < 3:
        raise ValueError("Message context is required.")
    actor_type, actor_key, _ = human_actor(actor)
    _create_message(
        sender_type="human",
        sender_key=actor_key,
        receiver_type="agent",
        receiver_key=receiver,
        purpose="founder_direction",
        context=context,
        requested_action=sanitize_text(data.get("requested_action"), 500) or None,
        status="recorded",
    )
    _create_message(
        sender_type="agent",
        sender_key=receiver,
        receiver_type="human",
        receiver_key=actor_key,
        purpose="acknowledgement",
        context=(
            "Message recorded by the corporate office. No external or consequential action was taken. "
            "Any consequential request must pass through the founder approval queue and manual execution."
            if receiver == "AI_CEO"
            else "Message recorded for this agent. No action is implied by receipt."
        ),
        status="acknowledged",
    )
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="message.founder_direction",
        entity_type="corporate_agent",
        entity_id=receiver,
        detail={"characters": len(context)},
    )
    get_db().commit()
    return {"status": "recorded", "receiver": receiver}


def generate_executive_report(actor) -> dict:
    assert_owner(actor)
    context = make_context(
        actor=actor,
        agent_key="AI_CEO",
        args={"period": month_key(), "title": "Founder-requested executive operating report"},
    )
    result = invoke_tool("report_generate", context)
    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="report.generate",
        entity_type="corporate_report",
        entity_id=result.get("report_uid"),
        detail={"period": result.get("period")},
    )
    get_db().commit()
    return result


def audit_integrity() -> dict:
    """Report the additive audit hash-chain state without changing any event."""
    status = verify_audit_chain()
    status["anchored_events"] = int(
        scalar("SELECT COUNT(*) FROM corporate_audit_chain", default=0) or 0
    )
    status["latest_anchor"] = row(
        "SELECT sequence,event_hash,created_at FROM corporate_audit_chain ORDER BY sequence DESC LIMIT 1"
    )
    return status


def stale_task_candidates(stale_after_seconds: int = 900) -> list[dict]:
    """Return running tasks whose execution lease has elapsed.

    This is read-only. Nothing is executed or resumed while inspecting.
    """
    now = parse_datetime(utc_now())
    threshold = now - timedelta(seconds=max(0, int(stale_after_seconds)))
    stale: list[dict] = []
    for task in rows("SELECT * FROM corporate_tasks WHERE status='running' ORDER BY id"):
        lease = parse_datetime(task.get("lease_expires_at"))
        started = parse_datetime(task.get("started_at")) or parse_datetime(task.get("updated_at"))
        expired = bool(lease and lease < now) or bool(started and started < threshold)
        if expired:
            stale.append(dict(task))
    return stale


def recover_stale_tasks(actor, stale_after_seconds: int = 900) -> dict:
    """Mark crash-interrupted work as ``interrupted`` for human review.

    Recovery never resumes or replays a task. Consequential tasks keep their
    human-gate semantics; a stale approval is expired, not approved. Old audit
    events are never deleted or rewritten; the recovery itself is audited.
    """
    assert_owner(actor)
    stale = stale_task_candidates(stale_after_seconds)
    now = utc_now()
    interrupted: list[str] = []
    cancelled_approvals: list[str] = []
    expired_approvals: list[str] = []
    for task in stale:
        pending = rows(
            "SELECT id,approval_uid,agent_approval_id,expires_at FROM corporate_approvals "
            "WHERE task_id=? AND status='pending'",
            (int(task["id"]),),
        )
        for approval in pending:
            get_db().execute(
                """
                UPDATE corporate_approvals
                SET status='cancelled',decision_note=?,decided_by=?,decided_at=?,
                    execution_result=?,updated_at=?
                WHERE id=? AND status='pending'
                """,
                (
                    "Execution lease elapsed; recovery cancelled the pending request.",
                    "system_recovery",
                    now,
                    "CANCELLED_BY_RECOVERY. Nothing was executed.",
                    now,
                    int(approval["id"]),
                ),
            )
            if approval.get("agent_approval_id"):
                from ..agent_approvals import sync_linked_approval
                sync_linked_approval(
                    int(approval["agent_approval_id"]), actor, "cancelled",
                    "Execution lease elapsed; recovery cancelled the pending request.",
                )
            cancelled_approvals.append(approval["approval_uid"])
        _update_task(
            int(task["id"]),
            status="interrupted",
            error_detail=(
                "Execution lease elapsed before completion. The task was not resumed or replayed. "
                "A human must review the evidence and decide whether a new bounded attempt is appropriate."
            ),
            lease_expires_at=None,
        )
        interrupted.append(task["task_uid"])
        audit(
            actor_type="system",
            actor_key="corporate_recovery",
            action="task.interrupted_recovery",
            entity_type="corporate_task",
            entity_id=task["task_uid"],
            detail={
                "previous_status": task["status"],
                "started_at": task.get("started_at"),
                "lease_expires_at": task.get("lease_expires_at"),
                "approvals_cancelled": len(pending),
            },
        )
        _refresh_objective_status(task.get("objective_id"))

    overdue = rows(
        "SELECT a.id,a.approval_uid,a.agent_approval_id,a.task_id,a.expires_at,t.task_uid "
        "FROM corporate_approvals a LEFT JOIN corporate_tasks t ON t.id=a.task_id "
        "WHERE a.status='pending' AND a.expires_at IS NOT NULL AND a.expires_at<>''"
    )
    for approval in overdue:
        expires = parse_datetime(approval.get("expires_at"))
        if not expires or expires >= parse_datetime(now):
            continue
        get_db().execute(
            "UPDATE corporate_approvals SET status='expired',decided_by=?,decided_at=?,"
            "execution_result=?,updated_at=? WHERE id=? AND status='pending'",
            (
                "system_recovery",
                now,
                "EXPIRED_BY_RECOVERY. Nothing was executed.",
                now,
                int(approval["id"]),
            ),
        )
        expired_approvals.append(approval["approval_uid"])
        if approval.get("agent_approval_id"):
            from ..agent_approvals import sync_linked_approval
            sync_linked_approval(
                int(approval["agent_approval_id"]), actor, "expired",
                "Approval request expired during recovery.",
            )
        if approval.get("task_id"):
            linked = get_task_record(int(approval["task_id"]))
            if linked and linked.get("status") not in TASK_TERMINAL:
                _update_task(
                    int(approval["task_id"]),
                    status="expired",
                    output_summary="Approval request expired during recovery; nothing was executed.",
                )
                _refresh_objective_status(linked.get("objective_id"))
        audit(
            actor_type="system",
            actor_key="corporate_recovery",
            action="approval.expired_recovery",
            entity_type="corporate_approval",
            entity_id=approval["approval_uid"],
            detail={"expires_at": approval.get("expires_at"), "task_uid": approval.get("task_uid")},
        )

    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="recovery.run",
        entity_type="corporate_system",
        entity_id="recovery",
        detail={
            "interrupted": len(interrupted),
            "cancelled_approvals": len(cancelled_approvals),
            "expired_approvals": len(expired_approvals),
            "stale_after_seconds": int(stale_after_seconds),
        },
    )
    get_db().commit()
    return {
        "status": "recovery_completed",
        "interrupted": interrupted,
        "cancelled_approvals": cancelled_approvals,
        "expired_approvals": expired_approvals,
        "executed_tasks": 0,
        "note": "Recovery only marks state for human review. It never resumes or replays work.",
    }


def cancel_task(actor, task_id: int) -> dict:
    assert_owner(actor)
    task = get_task_record(task_id)
    if task is None:
        raise ValueError("Corporate task not found.")
    if task["status"] in {"succeeded", "awaiting_human_execution"}:
        raise CorporateTaskError("Completed or human-execution tasks cannot be cancelled.")
    if task["status"] == "running":
        raise CorporateTaskError(
            "This task is already running. Its execution may have produced effects; "
            "ZENDOC cannot claim it was stopped or cancelled."
        )
    pending_approvals = rows(
        "SELECT id,agent_approval_id FROM corporate_approvals WHERE task_id=? AND status='pending'",
        (int(task_id),),
    )
    now = utc_now()
    for approval in pending_approvals:
        get_db().execute(
            """
            UPDATE corporate_approvals
            SET status='cancelled',decision_note=?,decided_by=?,decided_at=?,
                execution_result=?,updated_at=?
            WHERE id=? AND status='pending'
            """,
            (
                "Linked corporate task cancelled by the human founder.",
                human_id(actor),
                now,
                "CANCELLED_WITH_TASK. Nothing was executed.",
                now,
                int(approval["id"]),
            ),
        )
        if approval.get("agent_approval_id"):
            from ..agent_approvals import sync_linked_approval
            sync_linked_approval(
                int(approval["agent_approval_id"]), actor, "cancelled",
                "Linked corporate task cancelled by the human founder.",
            )
    _update_task(
        int(task_id),
        status="cancelled",
        output_summary="Cancelled by the human founder. No execution result is claimed.",
        expected_status=str(task["status"]),
    )
    actor_type, actor_key, _ = human_actor(actor)
    audit(
        actor_type=actor_type,
        actor_key=actor_key,
        action="task.cancel",
        entity_type="corporate_task",
        entity_id=task["task_uid"],
        detail={
            "previous_status": task["status"],
            "approvals_cancelled": len(pending_approvals),
        },
    )
    _refresh_objective_status(task.get("objective_id"))
    get_db().commit()
    return get_task(task_id) or task


# ---------------------------------------------------------------------------
# Command-center snapshot
# ---------------------------------------------------------------------------
def _agent_public(record: dict) -> dict:
    agent = dict(record)
    agent["tools"] = loads(agent.get("tools_json"), []) or []
    agent["default_permissions"] = loads(agent.get("permissions_json"), []) or []
    agent["limits"] = loads(agent.get("limits_json"), {}) or {}
    agent["active_permissions"] = sorted(active_permissions_for_agent(agent["agent_key"]))
    agent["revoked_permissions"] = sorted(
        set(agent["default_permissions"]) - set(agent["active_permissions"])
    )
    return agent


def corporate_overview() -> dict:
    from .schema import ensure_knowledge_seeded

    ensure_knowledge_seeded()
    get_db().commit()
    controls = controls_summary()
    agent_rows = rows("SELECT * FROM corporate_agents ORDER BY department,agent_key")
    agents = [_agent_public(record) for record in agent_rows]
    agents_by_department: dict[str, list[dict]] = {}
    for agent in agents:
        agents_by_department.setdefault(agent["department"], []).append(agent)

    task_counts_by_department = {
        record["department"]: int(record["count"])
        for record in rows(
            "SELECT department,COUNT(*) AS count FROM corporate_tasks GROUP BY department"
        )
    }
    pending_approval_counts = {
        record["department"]: int(record["count"])
        for record in rows(
            "SELECT department,COUNT(*) AS count FROM corporate_approvals WHERE status='pending' GROUP BY department"
        )
    }

    department_cards = []
    for definition in list_departments():
        department_cards.append(
            {
                **definition,
                "agents": agents_by_department.get(definition["key"], []),
                "task_count": task_counts_by_department.get(definition["key"], 0),
                "pending_approvals": pending_approval_counts.get(definition["key"], 0),
            }
        )

    objectives = []
    for record in rows(
        "SELECT * FROM corporate_objectives ORDER BY id DESC LIMIT 12"
    ):
        item = dict(record)
        item["task_count"] = int(
            (row("SELECT COUNT(*) AS c FROM corporate_tasks WHERE objective_id=?", (item["id"],)) or {}).get("c")
            or 0
        )
        item["succeeded_count"] = int(
            (
                row(
                    "SELECT COUNT(*) AS c FROM corporate_tasks WHERE objective_id=? AND status='succeeded'",
                    (item["id"],),
                )
                or {}
            ).get("c")
            or 0
        )
        item["pending_approvals"] = int(
            (
                row(
                    "SELECT COUNT(*) AS c FROM corporate_approvals WHERE status='pending' AND task_id IN "
                    "(SELECT id FROM corporate_tasks WHERE objective_id=?)",
                    (item["id"],),
                )
                or {}
            ).get("c")
            or 0
        )
        item["can_plan"] = item["task_count"] == 0 and item.get("status") in {"active", "planned"}
        objectives.append(item)

    tasks = [
        _task_public(record)
        for record in rows(
            """
            SELECT t.*, o.title AS objective_title FROM corporate_tasks t
            LEFT JOIN corporate_objectives o ON o.id=t.objective_id
            ORDER BY t.id DESC LIMIT 60
            """
        )
    ]

    approvals = [
        approval_public(record)
        for record in rows(
            "SELECT * FROM corporate_approvals WHERE status='pending' ORDER BY id DESC LIMIT 30"
        )
    ]

    reports = [
        dict(record)
        for record in rows(
            "SELECT report_uid,period,title,created_by_agent,created_at FROM corporate_reports "
            "ORDER BY id DESC LIMIT 10"
        )
    ]
    messages = [
        dict(record)
        for record in rows(
            "SELECT message_uid,sender_type,sender_key,receiver_type,receiver_key,purpose,context,"
            "requested_action,status,created_at FROM corporate_messages ORDER BY id DESC LIMIT 24"
        )
    ]
    audit_rows = [
        dict(record)
        for record in rows(
            "SELECT actor_type,actor_key,action,entity_type,entity_id,created_at "
            "FROM corporate_audit ORDER BY id DESC LIMIT 30"
        )
    ]
    active_permissions = [
        dict(record)
        for record in rows(
            "SELECT id,permission_uid,subject_key,permission_key,status,granted_at "
            "FROM corporate_permissions WHERE status='active' ORDER BY subject_key,permission_key LIMIT 400"
        )
    ]

    kpis = {
        "agents_total": len(agents),
        "agents_active": sum(1 for agent in agents if agent["status"] == "active"),
        "departments": len(department_cards),
        "objectives_open": int(
            (row("SELECT COUNT(*) AS c FROM corporate_objectives WHERE status NOT IN ('execution_completed','cancelled')") or {}).get("c")
            or 0
        ),
        "tasks_total": int((row("SELECT COUNT(*) AS c FROM corporate_tasks") or {}).get("c") or 0),
        "tasks_succeeded": int(
            (row("SELECT COUNT(*) AS c FROM corporate_tasks WHERE status='succeeded'") or {}).get("c") or 0
        ),
        "tasks_blocked": int(
            (row("SELECT COUNT(*) AS c FROM corporate_tasks WHERE status LIKE 'blocked_%'") or {}).get("c") or 0
        ),
        "approvals_pending": len(approvals),
        "reports_total": int((row("SELECT COUNT(*) AS c FROM corporate_reports") or {}).get("c") or 0),
        "permissions_active": len(active_permissions),
    }

    knowledge = [
        dict(record)
        for record in rows(
            "SELECT doc_uid,title,department,classification,source,status,updated_at "
            "FROM corporate_knowledge_documents ORDER BY updated_at DESC LIMIT 12"
        )
    ]

    return {
        "controls": controls,
        "kpis": kpis,
        "department_cards": department_cards,
        "objectives": objectives,
        "tasks": tasks,
        "approvals": approvals,
        "reports": reports,
        "messages": messages,
        "audit": audit_rows,
        "audit_chain": audit_integrity(),
        "recovery": {
            "stale_running": len(stale_task_candidates()),
            "policy": "Recovery marks interrupted work for human review. It never resumes or replays tasks.",
        },
        "active_permissions": active_permissions,
        "knowledge": knowledge,
        "agents": agents,
        "tools": list_tools(),
        "gateway": gateway_status(),
        "existing_infrastructure": [
            {
                "key": "auth",
                "name": "ZENDOC auth and owner identity",
                "status": "reused",
                "detail": "Owner-only routes use the server-configured ADMIN_EMAIL identity and existing CSRF protection.",
            },
            {
                "key": "database",
                "name": "SQLite / PostgreSQL data layer",
                "status": "reused",
                "detail": "Corporate tables are additive in the same database; no second database service was introduced.",
            },
            {
                "key": "model_router",
                "name": "Privacy-aware model router",
                "status": "reused",
                "detail": "Corporate inference pins allow_cloud=False and INTERNAL privacy; paid providers remain denied.",
            },
            {
                "key": "healthcare_fleet",
                "name": "Existing healthcare agent fleet",
                "status": "preserved",
                "detail": "Healthcare agent definitions, task engine and clinical boundaries are unchanged.",
            },
            {
                "key": "operating_data",
                "name": "Recorded operating data",
                "status": "read_only",
                "detail": "Finance, pipeline, feedback, staff and appointment tables are read as aggregates only.",
            },
            {
                "key": "observability",
                "name": "Platform events and model logs",
                "status": "reused",
                "detail": "Corporate task events publish through the existing event bus; model routing writes existing logs.",
            },
        ],
        "truth_statement": (
            "The Human Chairman/CEO remains the sole authority. The AI CEO and executives can analyze, "
            "draft and request approval. They cannot approve themselves, publish, move money, change "
            "production, grant permissions, make employment or clinical decisions, or claim an external "
            "outcome. Draft is not published; requested is not approved; approved is not executed."
        ),
        "generated_at": utc_now(),
    }


def task_json(task_id: int) -> dict | None:
    return get_task(task_id)
