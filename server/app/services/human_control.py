from __future__ import annotations

import json
from typing import Any

from app.db.pool import get_conn
from app.errors import AppError
from app.services.audit import write_audit_log


def control_agent_status(
    *,
    agent_id: str,
    action: str,
    reason: str,
    operator_id: str = "human-operator",
) -> dict[str, Any]:
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise AppError(400, "REASON_REQUIRED", "A non-empty reason is required for human control actions")

    interrupted_subtasks: list[dict[str, Any]] = []
    requester_ids: dict[str, str] = {}

    with get_conn() as conn:
        with conn.transaction():
            agent = conn.execute("SELECT * FROM agents WHERE id = %s FOR UPDATE", (agent_id,)).fetchone()
            if not agent:
                raise AppError(404, "AGENT_NOT_FOUND", "Agent not found")
            if agent["status"] == "terminated":
                raise AppError(409, "AGENT_ALREADY_TERMINATED", "Terminated agents cannot be modified or resumed")

            prev_status = agent["status"]
            if action == "pause":
                next_status = "paused"
                conn.execute("UPDATE agents SET status = 'paused', updated_at = NOW() WHERE id = %s", (agent_id,))
            elif action == "resume":
                next_status = "active"
                conn.execute("UPDATE agents SET status = 'active', updated_at = NOW() WHERE id = %s", (agent_id,))
            elif action == "terminate":
                next_status = "terminated"
                conn.execute(
                    """
                    UPDATE agents
                    SET status = 'terminated',
                        active_tasks = 0,
                        public_key_pem = 'REVOKED',
                        key_id = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (f"REVOKED_{agent_id}", agent_id),
                )
                rows = conn.execute(
                    """
                    UPDATE subtasks
                    SET status = 'interrupted',
                        validation_feedback = jsonb_build_object(
                          'interrupted_reason', %s::text,
                          'previous_agent_id', %s::text,
                          'reassignment_required', true
                        ),
                        updated_at = NOW()
                    WHERE assigned_agent_id = %s
                      AND status IN ('proposed', 'accepted', 'retry_requested')
                    RETURNING *
                    """,
                    (clean_reason, str(agent_id), agent_id),
                ).fetchall()

                for r in rows:
                    item = dict(r)
                    item["id"] = str(item["id"])
                    item["task_id"] = str(item["task_id"])
                    if item.get("assigned_agent_id"):
                        item["assigned_agent_id"] = str(item["assigned_agent_id"])
                    interrupted_subtasks.append(item)
                    t_row = conn.execute("SELECT requester_id FROM tasks WHERE id = %s", (r["task_id"],)).fetchone()
                    if t_row and t_row.get("requester_id"):
                        requester_ids[item["id"]] = str(t_row["requester_id"])
            else:
                raise AppError(400, "INVALID_ACTION", f"Unsupported control action: {action}")

            write_audit_log(
                conn,
                actor_type="human",
                actor_id=operator_id,
                action=f"AGENT_{action.upper()}",
                target_type="agent",
                target_id=agent_id,
                reason=clean_reason,
                metadata={
                    "agent_name": agent["name"],
                    "previous_status": prev_status,
                    "new_status": next_status,
                    "interrupted_subtask_ids": [s["id"] for s in interrupted_subtasks],
                },
            )

    return {
        "agent_id": str(agent_id),
        "name": agent["name"],
        "previous_status": prev_status,
        "status": next_status,
        "reason": clean_reason,
        "interrupted_subtasks": interrupted_subtasks,
        "requester_ids": requester_ids,
    }
