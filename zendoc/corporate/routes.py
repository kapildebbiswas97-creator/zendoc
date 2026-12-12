"""Owner-only routes for the ZENDOC Corporate AI Office.

Every route is protected by the existing server-configured owner identity
(``owner_required``). Mutating routes use the platform's CSRF check. There is no
public or provider-facing corporate endpoint.
"""
from __future__ import annotations

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from ..security import owner_required
from . import engine
from .common import loads, row
from .gateway import gateway_status
from .state import (
    CorporateControlError,
    apply_control,
    grant_permission,
    permission_catalog,
    revoke_permission,
    set_agent_status,
)
from .tools import list_tools
from .engine import CorporateTaskError
from .organization import AGENTS


bp = Blueprint("corporate", __name__, url_prefix="/corporate")


def _back():
    return redirect(url_for("corporate.command_center"))


def _flash_result(status: str, message: str) -> None:
    category = "success" if status in {
        "succeeded",
        "planned",
        "executed",
        "recorded",
        "created",
        "ok",
        "granted",
        "revoked",
        "refreshed",
        "already_planned",
    } else "warning" if status.startswith("blocked") or status in {
        "awaiting_human_execution",
        "already_active",
        "not_active",
    } else "error"
    flash(message, category)


@bp.get("/")
@owner_required
def command_center():
    snapshot = engine.corporate_overview()
    return render_template(
        "corporate/command_center.html",
        snapshot=snapshot,
        permissions=permission_catalog(),
        gateway=gateway_status(),
        tools=list_tools(),
        corporate_agent_keys=list(AGENTS),
    )


@bp.get("/api/overview.json")
@owner_required
def overview_json():
    return jsonify(engine.corporate_overview())


@bp.get("/api/audit-integrity.json")
@owner_required
def audit_integrity_json():
    return jsonify(engine.audit_integrity())


@bp.post("/recovery/run")
@owner_required
def run_recovery():
    try:
        result = engine.recover_stale_tasks(_current_owner())
        _flash_result(
            "ok",
            "Recovery completed: "
            f"{len(result.get('interrupted') or [])} interrupted task(s), "
            f"{len(result.get('cancelled_approvals') or [])} cancelled approval(s), "
            f"{len(result.get('expired_approvals') or [])} expired approval(s). "
            "Nothing was executed or replayed.",
        )
    except (ValueError, CorporateControlError, CorporateTaskError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.get("/reports/<report_uid>.json")
@owner_required
def report_json(report_uid: str):
    record = row(
        "SELECT report_uid,period,title,body_json,created_by_agent,created_at "
        "FROM corporate_reports WHERE report_uid=?",
        (report_uid,),
    )
    if record is None:
        return jsonify({"error": {"code": 404, "message": "Report not found."}}), 404
    record["body"] = loads(record.pop("body_json"), {}) or {}
    return jsonify(record)


@bp.post("/objectives")
@owner_required
def create_objective():
    try:
        objective = engine.create_objective(
            _current_owner(),
            {
                "title": request.form.get("title"),
                "description": request.form.get("description"),
                "priority": request.form.get("priority"),
                "deadline": request.form.get("deadline"),
            },
        )
        _flash_result(
            "created",
            f"Objective {objective.get('objective_uid', '')} recorded. Ask the AI CEO to plan it next.",
        )
    except (ValueError, CorporateControlError, CorporateTaskError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/objectives/<int:objective_id>/plan")
@owner_required
def plan_objective(objective_id: int):
    try:
        result = engine.plan_objective(objective_id, _current_owner())
        _flash_result(
            result.get("status", "planned"),
            f"AI CEO plan recorded with {len(result.get('tasks') or [])} bounded task(s).",
        )
    except (ValueError, CorporateControlError, CorporateTaskError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/objectives/<int:objective_id>/run")
@owner_required
def run_objective(objective_id: int):
    try:
        result = engine.execute_objective(objective_id, _current_owner())
        _flash_result(
            "executed",
            f"Executed {result.get('steps', 0)} task attempt(s) within a budget of "
            f"{result.get('step_budget')} step(s). Review each task result; no external action is implied.",
        )
    except (ValueError, CorporateControlError, CorporateTaskError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/tasks/<int:task_id>/execute")
@owner_required
def execute_task(task_id: int):
    try:
        from ..execution_service import execute_corporate_task

        task = execute_corporate_task(task_id, _current_owner())
        _flash_result(
            task.get("status", "unknown"),
            f"Task {task.get('task_uid')}: {task.get('status')}. "
            f"{task.get('output_summary') or task.get('error_detail') or ''}",
        )
    except (ValueError, CorporateControlError, CorporateTaskError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/tasks/<int:task_id>/cancel")
@owner_required
def cancel_task(task_id: int):
    try:
        from ..execution_service import cancel_corporate_task

        task = cancel_corporate_task(task_id, _current_owner())
        _flash_result("ok", f"Task {task.get('task_uid')} cancelled by the founder.")
    except (ValueError, CorporateControlError, CorporateTaskError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/approvals/<int:approval_id>/decide")
@owner_required
def decide_approval(approval_id: int):
    decision = request.form.get("decision")
    try:
        approval = engine.decide_approval(
            approval_id,
            _current_owner(),
            decision or "",
            request.form.get("note") or "",
        )
        if decision == "approve":
            flash(
                "Approval recorded. The action is handed to a human for manual execution; "
                "ZENDOC did not perform the external action.",
                "success",
            )
        else:
            flash("Request rejected. Nothing was executed.", "warning")
        _ = approval
    except (ValueError, CorporateControlError, CorporateTaskError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/controls")
@owner_required
def controls():
    action = request.form.get("action") or ""
    try:
        result = apply_control(_current_owner(), action, request.form.get("note") or "")
        _flash_result("ok", f"Founder control applied: {action.replace('_', ' ')}.")
        _ = result
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/permissions/grant")
@owner_required
def grant_permission_route():
    try:
        result = grant_permission(
            _current_owner(),
            request.form.get("agent_key") or "",
            request.form.get("permission_key") or "",
            request.form.get("note") or "",
        )
        _flash_result(result.get("status", "granted"), f"Permission {result.get('status')}.")
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/permissions/<int:permission_id>/revoke")
@owner_required
def revoke_permission_route(permission_id: int):
    try:
        result = revoke_permission(
            _current_owner(), permission_id, request.form.get("note") or ""
        )
        _flash_result(result.get("status", "revoked"), "Permission revoked immediately.")
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/agents/<agent_key>/status")
@owner_required
def agent_status(agent_key: str):
    try:
        result = set_agent_status(
            _current_owner(), agent_key, request.form.get("status") or "active"
        )
        _flash_result("ok", f"{agent_key} is now {result.get('agent_status')}.")
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/knowledge")
@owner_required
def add_knowledge():
    try:
        result = engine.add_knowledge(
            _current_owner(),
            {
                "title": request.form.get("title"),
                "content": request.form.get("content"),
                "department": request.form.get("department"),
                "classification": request.form.get("classification"),
            },
        )
        _flash_result("created", f"Founder knowledge recorded: {result.get('title')}.")
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/knowledge/refresh")
@owner_required
def refresh_knowledge():
    try:
        result = engine.refresh_knowledge(_current_owner())
        _flash_result(
            "refreshed",
            f"Allowlisted repository knowledge refreshed: {result.get('documents', 0)} document(s).",
        )
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/messages")
@owner_required
def send_message():
    try:
        result = engine.send_human_message(
            _current_owner(),
            {
                "receiver": request.form.get("receiver") or "AI_CEO",
                "context": request.form.get("context"),
                "requested_action": request.form.get("requested_action"),
            },
        )
        _flash_result("recorded", f"Internal direction recorded for {result.get('receiver')}.")
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


@bp.post("/reports")
@owner_required
def generate_report():
    try:
        result = engine.generate_executive_report(_current_owner())
        _flash_result(
            "created",
            f"Executive report {result.get('report_uid')} generated from recorded aggregate data.",
        )
    except (ValueError, PermissionError) as error:
        flash(str(error), "error")
    return _back()


def _current_owner():
    from flask import g

    return g.user
