"""Capture redacted Agent OS execution evidence in a disposable SQLite app."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zendoc import create_app
from zendoc.db import get_db, now_iso
from zendoc.specialist_workflow_store import run_persisted_specialist_workflow


OUTPUT = ROOT / "outputs" / "acceptance" / "specialist-execution-evidence.json"


def _git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="zendoc-acceptance-") as temp_dir:
        temp_root = Path(temp_dir)
        app = create_app({
            "TESTING": True,
            "DATABASE": str(temp_root / "zendoc.sqlite3"),
            "UPLOAD_FOLDER": str(temp_root / "uploads"),
            "SECRET_KEY": "disposable-local-acceptance-only",
            "ADMIN_EMAIL": "acceptance-admin@example.test",
            "ADMIN_PASSWORD": "not-used-for-this-fixture",
            "RATE_LIMIT_PER_MINUTE": 1000,
            "AUTH_RATE_LIMIT_PER_MINUTE": 1000,
            "AI_PROVIDER": "",
            "AI_API_KEY": "",
            "LOCAL_AI_ENABLED": False,
            "SLM_ENABLED": False,
            "MODEL_EVALUATION_REAL_ENABLED": False,
        })
        with app.app_context():
            db = get_db()
            stamp = now_iso()
            actor_id = db.execute(
                """INSERT INTO users
                   (name,email,email_normalized,password_hash,role,active,city,created_at,updated_at)
                   VALUES ('Synthetic Acceptance Patient','acceptance@example.test',
                           'acceptance@example.test','fixture-only','patient',1,'Kalyani',?,?)""",
                (stamp, stamp),
            ).lastrowid
            db.commit()
            actor = dict(db.execute("SELECT * FROM users WHERE id=?", (actor_id,)).fetchone())

            result = run_persisted_specialist_workflow(
                actor,
                "Summarize my recent health history",
                {},
                input_channel="typed",
            )
            task_id = int(result["workflow_task"]["id"])
            task = db.execute(
                "SELECT id,status,metadata_json FROM agent_tasks WHERE id=?", (task_id,),
            ).fetchone()
            metadata = json.loads(task["metadata_json"] or "{}")
            trace = metadata.get("execution_trace") or {}
            evidence = db.execute(
                """SELECT id,evidence_type,source,source_reference,content_sha256,source_verified
                   FROM agent_task_evidence WHERE task_id=? ORDER BY id DESC LIMIT 1""",
                (task_id,),
            ).fetchone()
            if not evidence:
                raise RuntimeError("Expected bounded task evidence was not persisted.")
            events = db.execute(
                "SELECT event_type FROM platform_events WHERE correlation_id=? ORDER BY id",
                (trace.get("run_id"),),
            ).fetchall()
            event_types = sorted({str(row["event_type"]) for row in events})

            assert task["status"] == "completed"
            assert result["workflow_task"]["status"] == "completed"
            assert trace.get("run_id")
            assert trace.get("tool_calls")
            assert evidence["evidence_type"] == "tool_execution_trace"
            assert evidence["source"] == "platform_events"
            assert evidence["source_reference"] == f"correlation_id:{trace['run_id']}"
            assert evidence["content_sha256"]
            assert int(evidence["source_verified"]) == 0
            assert {"agent.plan.started", "agent.tool.completed", "agent.plan.completed"}.issubset(event_types)

            artifact = {
                "format": "zendoc-local-specialist-evidence-v1",
                "branch": _git("branch", "--show-current"),
                "head_at_capture": _git("rev-parse", "HEAD"),
                "worktree": str(ROOT),
                "environment": "temporary isolated SQLite database; synthetic user; deleted after capture",
                "external_service_or_model_calls": False,
                "task_id": task_id,
                "task_status": str(task["status"]),
                "assigned_agent": str(result.get("assigned_agent") or ""),
                "intent": str(result.get("intent") or ""),
                "execution_correlation_id": str(trace["run_id"]),
                "tool_calls": trace["tool_calls"],
                "evidence_id": int(evidence["id"]),
                "evidence_type": str(evidence["evidence_type"]),
                "evidence_source_reference": str(evidence["source_reference"]),
                "evidence_sha256": str(evidence["content_sha256"]),
                "source_verified": False,
                "correlated_event_types": event_types,
                "assertions": {
                    "task_persisted_after_execution": True,
                    "tool_calls_independently_read_back": True,
                    "no_tool_payload_persisted_in_trace": all("output" not in item for item in trace["tool_calls"]),
                    "event_correlation_read_back": True,
                    "evidence_is_not_claimed_source_verified": True,
                },
            }
            if not artifact["assertions"]["no_tool_payload_persisted_in_trace"]:
                raise RuntimeError("Tool payload appeared in the bounded trace artifact.")
            OUTPUT.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print(json.dumps({
                "artifact": str(OUTPUT),
                "task_id": task_id,
                "task_status": task["status"],
                "execution_correlation_id": trace["run_id"],
                "evidence_id": int(evidence["id"]),
                "tool_names": [item["tool_name"] for item in trace["tool_calls"]],
            }, sort_keys=True))


if __name__ == "__main__":
    main()
