from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg

from app.db.pool import get_conn
from app.errors import AppError
from app.services.audit import write_audit_log
from app.services.fixtures import FINANCIAL_REPORT_FIXTURES, PLATFORM_TEST_FIXTURES
from app.services.reputation import apply_validation_reputation
from app.services.validators import validate_subtask_submission


def sanitize_task(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out.pop("answer_key", None)
    out["id"] = str(out["id"])
    if out.get("requester_id"):
        out["requester_id"] = str(out["requester_id"])
    return out


def serialize_subtask(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["id"] = str(out["id"])
    out["task_id"] = str(out["task_id"])
    if out.get("assigned_agent_id"):
        out["assigned_agent_id"] = str(out["assigned_agent_id"])
    return out


def enforce_task_caps(
    conn: psycopg.Connection,
    task_id: str,
    *,
    increment_messages: int = 0,
    increment_llm_calls: int = 0,
) -> dict[str, Any]:
    task = conn.execute("SELECT * FROM tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone()
    if not task:
        raise AppError(404, "TASK_NOT_FOUND", "Task not found")

    if task["status"] in ("completed", "failed", "interrupted", "expired"):
        raise AppError(409, "TASK_NOT_ACTIVE", f"Task is already in terminal status: {task['status']}")

    if task["deadline_at"] < datetime.now(timezone.utc):
        conn.execute("UPDATE tasks SET status = 'expired' WHERE id = %s", (task_id,))
        raise AppError(408, "TASK_DEADLINE_EXCEEDED", "Task deadline exceeded")

    next_messages = int(task["message_count"]) + increment_messages
    if next_messages > int(task["max_messages"]):
        raise AppError(429, "TASK_MESSAGE_CAP_EXCEEDED", f"Task message cap exceeded ({task['max_messages']})")

    next_llm = int(task["llm_calls_used"]) + increment_llm_calls
    if next_llm > int(task["max_llm_calls"]):
        raise AppError(429, "TASK_LLM_CAP_EXCEEDED", f"Task LLM call cap exceeded ({task['max_llm_calls']})")

    if increment_messages > 0 or increment_llm_calls > 0:
        conn.execute(
            "UPDATE tasks SET message_count = %s, llm_calls_used = %s WHERE id = %s",
            (next_messages, next_llm, task_id),
        )

    out = dict(task)
    out["message_count"] = next_messages
    out["llm_calls_used"] = next_llm
    return out


def create_task(
    *,
    requester_id: str,
    kind: str = "financial_risk_report",
    fixture_id: str = "northstar_freight_q4_2025",
    capability: str | None = None,
    max_messages: int = 24,
    max_llm_calls: int = 12,
    max_duration_sec: int = 180,
    assign_step1_to_requester: bool = True,
) -> dict[str, Any]:
    with get_conn() as conn:
        with conn.transaction():
            requester = conn.execute("SELECT * FROM agents WHERE id = %s", (requester_id,)).fetchone()
            if not requester or (requester.get("permissions") or {}).get("can_request_tasks") is False:
                raise AppError(403, "NOT_PERMITTED", "Requester is not permitted to create tasks")

            if kind == "platform_test":
                fixture = PLATFORM_TEST_FIXTURES.get(capability or "")
                if not fixture:
                    raise AppError(400, "INVALID_CAPABILITY", f"Unknown platform_test capability: {capability}")
            elif kind == "financial_risk_report":
                fixture = FINANCIAL_REPORT_FIXTURES.get(fixture_id)
                if not fixture:
                    raise AppError(400, "INVALID_FIXTURE", f"Unknown financial fixture: {fixture_id}")
            else:
                raise AppError(400, "INVALID_TASK_KIND", f"Unsupported task kind: {kind}")

            deadline_at = datetime.now(timezone.utc) + timedelta(seconds=max(15, int(max_duration_sec or 180)))

            task_row = conn.execute(
                """
                INSERT INTO tasks (
                  kind, requester_id, title, input_payload, answer_key, status,
                  max_messages, max_llm_calls, max_duration_sec, deadline_at
                )
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, 'in_progress', %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    kind,
                    requester_id,
                    fixture["title"],
                    json.dumps(fixture["input_payload"]),
                    json.dumps(fixture["answer_key"]),
                    max_messages,
                    max_llm_calls,
                    max_duration_sec,
                    deadline_at,
                ),
            ).fetchone()
            task = sanitize_task(task_row)

            if kind == "platform_test":
                specs = [(1, capability, requester_id, "accepted")]
            else:
                specs = [
                    (
                        1,
                        "financial_extraction",
                        requester_id if assign_step1_to_requester else None,
                        "accepted" if assign_step1_to_requester else "pending",
                    ),
                    (2, "financial_analysis", None, "pending"),
                    (3, "report_writing", None, "pending"),
                ]

            subtasks: list[dict[str, Any]] = []
            for step_order, cap_req, assigned_id, status in specs:
                sub_row = conn.execute(
                    """
                    INSERT INTO subtasks (task_id, step_order, capability_required, assigned_agent_id, status)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (task["id"], step_order, cap_req, assigned_id, status),
                ).fetchone()
                subtasks.append(serialize_subtask(sub_row))

            write_audit_log(
                conn,
                actor_type="agent",
                actor_id=requester_id,
                action="TASK_CREATED",
                target_type="task",
                target_id=task["id"],
                reason=f'Created {kind} task "{task["title"]}"',
                metadata={
                    "kind": kind,
                    "deadline_at": task["deadline_at"].isoformat(),
                    "max_messages": max_messages,
                    "max_llm_calls": max_llm_calls,
                },
            )

    return {"task": task, "subtasks": subtasks}


def propose_subtask(*, subtask_id: str, requester_id: str, candidate_agent_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        with conn.transaction():
            subtask = conn.execute("SELECT * FROM subtasks WHERE id = %s FOR UPDATE", (subtask_id,)).fetchone()
            if not subtask:
                raise AppError(404, "SUBTASK_NOT_FOUND", "Subtask not found")

            task = enforce_task_caps(conn, str(subtask["task_id"]), increment_messages=1)
            if str(task["requester_id"]) != str(requester_id):
                raise AppError(403, "FORBIDDEN_REQUESTER", "Only the task requester can propose subtasks")

            if subtask["status"] not in ("pending", "failed", "interrupted"):
                raise AppError(
                    409,
                    "INVALID_SUBTASK_STATE",
                    f"Subtask cannot be proposed from status {subtask['status']}",
                )

            candidate = conn.execute("SELECT * FROM agents WHERE id = %s", (candidate_agent_id,)).fetchone()
            if not candidate:
                raise AppError(404, "CANDIDATE_NOT_FOUND", "Candidate agent not found")
            if candidate["status"] != "active" or (candidate.get("permissions") or {}).get("can_accept_tasks") is False:
                raise AppError(
                    409,
                    "CANDIDATE_INELIGIBLE",
                    f"Candidate agent {candidate['name']} is {candidate['status']} or not permitted",
                )

            updated = conn.execute(
                """
                UPDATE subtasks
                SET assigned_agent_id = %s, status = 'proposed', retry_count = 0,
                    validation_feedback = NULL, updated_at = NOW()
                WHERE id = %s
                RETURNING *
                """,
                (candidate_agent_id, subtask_id),
            ).fetchone()

            write_audit_log(
                conn,
                actor_type="agent",
                actor_id=requester_id,
                action="SUBTASK_PROPOSED",
                target_type="subtask",
                target_id=subtask_id,
                reason=f"Proposed step {subtask['step_order']} ({subtask['capability_required']}) to {candidate['name']}",
                metadata={"task_id": str(subtask["task_id"]), "candidate_agent_id": str(candidate_agent_id)},
            )

    return {
        "subtask": serialize_subtask(updated),
        "candidate_name": candidate["name"],
        "task_deadline_at": task["deadline_at"].isoformat(),
    }


def cancel_proposal(*, subtask_id: str, requester_id: str, reason: str = "Proposal timed out") -> dict[str, Any]:
    with get_conn() as conn:
        with conn.transaction():
            subtask = conn.execute("SELECT * FROM subtasks WHERE id = %s FOR UPDATE", (subtask_id,)).fetchone()
            if not subtask:
                raise AppError(404, "SUBTASK_NOT_FOUND", "Subtask not found")
            task = conn.execute("SELECT * FROM tasks WHERE id = %s", (subtask["task_id"],)).fetchone()
            if not task or str(task["requester_id"]) != str(requester_id):
                raise AppError(403, "FORBIDDEN_REQUESTER", "Only the task requester can cancel a proposal")
            if subtask["status"] != "proposed":
                raise AppError(409, "INVALID_SUBTASK_STATE", f"Cannot cancel proposal in status {subtask['status']}")

            updated = conn.execute(
                "UPDATE subtasks SET status = 'pending', assigned_agent_id = NULL, updated_at = NOW() WHERE id = %s RETURNING *",
                (subtask_id,),
            ).fetchone()
            write_audit_log(
                conn,
                actor_type="agent",
                actor_id=requester_id,
                action="SUBTASK_PROPOSAL_CANCELLED",
                target_type="subtask",
                target_id=subtask_id,
                reason=reason,
                metadata={"task_id": str(subtask["task_id"])},
            )
    return {"subtask": serialize_subtask(updated)}


def respond_to_proposal(*, subtask_id: str, agent_id: str, decision: str, reason: str = "") -> dict[str, Any]:
    if decision not in ("accept", "reject"):
        raise AppError(400, "INVALID_DECISION", 'decision must be "accept" or "reject"')

    with get_conn() as conn:
        with conn.transaction():
            subtask = conn.execute("SELECT * FROM subtasks WHERE id = %s FOR UPDATE", (subtask_id,)).fetchone()
            if not subtask:
                raise AppError(404, "SUBTASK_NOT_FOUND", "Subtask not found")

            if str(subtask["assigned_agent_id"]) != str(agent_id) or subtask["status"] != "proposed":
                raise AppError(409, "NOT_PROPOSED_TO_AGENT", "Subtask is not currently proposed to this agent")

            task = enforce_task_caps(conn, str(subtask["task_id"]), increment_messages=1)
            agent = conn.execute("SELECT * FROM agents WHERE id = %s FOR UPDATE", (agent_id,)).fetchone()

            if decision == "accept":
                if int(agent["active_tasks"]) >= int(agent["max_concurrent_tasks"]):
                    raise AppError(409, "AT_CAPACITY", "Agent is at max concurrent task capacity")

                conn.execute(
                    "UPDATE agents SET active_tasks = active_tasks + 1, updated_at = NOW() WHERE id = %s",
                    (agent_id,),
                )
                updated = conn.execute(
                    "UPDATE subtasks SET status = 'accepted', updated_at = NOW() WHERE id = %s RETURNING *",
                    (subtask_id,),
                ).fetchone()

                write_audit_log(
                    conn,
                    actor_type="agent",
                    actor_id=agent_id,
                    action="SUBTASK_ACCEPTED",
                    target_type="subtask",
                    target_id=subtask_id,
                    reason=reason or f"{agent['name']} accepted step {subtask['step_order']}",
                    metadata={"task_id": str(subtask["task_id"])},
                )
                return {
                    "subtask": serialize_subtask(updated),
                    "agent_name": agent["name"],
                    "requester_id": str(task["requester_id"]),
                    "decision": "accept",
                }

            updated = conn.execute(
                "UPDATE subtasks SET status = 'pending', assigned_agent_id = NULL, updated_at = NOW() WHERE id = %s RETURNING *",
                (subtask_id,),
            ).fetchone()
            write_audit_log(
                conn,
                actor_type="agent",
                actor_id=agent_id,
                action="SUBTASK_REJECTED",
                target_type="subtask",
                target_id=subtask_id,
                reason=reason or f"{agent['name']} rejected proposal",
                metadata={"task_id": str(subtask["task_id"]), "rejected_by": str(agent_id)},
            )
            return {
                "subtask": serialize_subtask(updated),
                "agent_name": agent["name"],
                "requester_id": str(task["requester_id"]),
                "decision": "reject",
                "reason": reason,
            }


def get_agent_inbox(agent_id: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        subtasks = conn.execute(
            """
            SELECT s.*, t.kind, t.title, t.requester_id, t.input_payload, t.deadline_at, t.status AS task_status
            FROM subtasks s
            JOIN tasks t ON t.id = s.task_id
            WHERE s.assigned_agent_id = %s
              AND s.status IN ('proposed', 'accepted', 'retry_requested')
              AND t.status = 'in_progress'
            ORDER BY s.created_at ASC
            """,
            (agent_id,),
        ).fetchall()

        enriched: list[dict[str, Any]] = []
        for row in subtasks:
            sub = serialize_subtask(row)
            sub["requester_id"] = str(sub["requester_id"])
            upstream_outputs: dict[str, Any] = {}
            upstream_ready = True

            if int(sub["step_order"]) > 1:
                prev_rows = conn.execute(
                    """
                    SELECT step_order, capability_required, status, accepted_output
                    FROM subtasks
                    WHERE task_id = %s AND step_order < %s
                    ORDER BY step_order ASC
                    """,
                    (sub["task_id"], sub["step_order"]),
                ).fetchall()
                for prev in prev_rows:
                    if prev["status"] != "validated":
                        upstream_ready = False
                    elif sub["status"] != "proposed":
                        upstream_outputs[f"step_{prev['step_order']}"] = prev["accepted_output"]

            sub["upstream_ready"] = upstream_ready
            sub["upstream_outputs"] = upstream_outputs
            enriched.append(sub)
        return enriched


def list_tasks_with_subtasks() -> list[dict[str, Any]]:
    with get_conn() as conn:
        tasks = conn.execute(
            """
            SELECT id, kind, requester_id, title, input_payload, status, max_messages, max_llm_calls,
                   max_duration_sec, message_count, llm_calls_used, deadline_at, created_at, completed_at
            FROM tasks
            ORDER BY created_at DESC
            """
        ).fetchall()
        subtasks = conn.execute(
            """
            SELECT s.*, a.name AS assigned_agent_name
            FROM subtasks s
            LEFT JOIN agents a ON a.id = s.assigned_agent_id
            ORDER BY s.step_order ASC
            """
        ).fetchall()

    by_task: dict[str, list[dict[str, Any]]] = {}
    for row in subtasks:
        sub = serialize_subtask(row)
        by_task.setdefault(sub["task_id"], []).append(sub)

    result = []
    for t in tasks:
        safe = sanitize_task(t)
        safe["subtasks"] = by_task.get(safe["id"], [])
        result.append(safe)
    return result


def get_task_by_id_safe(task_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        t = conn.execute(
            """
            SELECT id, kind, requester_id, title, input_payload, status, max_messages, max_llm_calls,
                   max_duration_sec, message_count, llm_calls_used, deadline_at, created_at, completed_at
            FROM tasks
            WHERE id = %s
            """,
            (task_id,),
        ).fetchone()
        if not t:
            return None
        sub_rows = conn.execute(
            """
            SELECT s.*, a.name AS assigned_agent_name
            FROM subtasks s
            LEFT JOIN agents a ON a.id = s.assigned_agent_id
            WHERE s.task_id = %s
            ORDER BY s.step_order ASC
            """,
            (task_id,),
        ).fetchall()
    safe = sanitize_task(t)
    safe["subtasks"] = [serialize_subtask(r) for r in sub_rows]
    return safe


def submit_subtask(
    *,
    subtask_id: str,
    agent_id: str,
    output: Any,
    llm_calls_used: int = 0,
) -> dict[str, Any]:
    with get_conn() as conn:
        with conn.transaction():
            subtask = conn.execute("SELECT * FROM subtasks WHERE id = %s FOR UPDATE", (subtask_id,)).fetchone()
            if not subtask:
                raise AppError(404, "SUBTASK_NOT_FOUND", "Subtask not found")
            if str(subtask["assigned_agent_id"]) != str(agent_id):
                raise AppError(403, "NOT_ASSIGNED_TO_AGENT", "Subtask is not assigned to this agent")
            if subtask["status"] not in ("accepted", "retry_requested"):
                raise AppError(
                    409,
                    "INVALID_SUBTASK_STATE",
                    f"Subtask cannot be submitted in status {subtask['status']}",
                )

            task = enforce_task_caps(
                conn,
                str(subtask["task_id"]),
                increment_messages=1,
                increment_llm_calls=max(0, int(llm_calls_used or 0)),
            )

            upstream_outputs: dict[str, Any] = {}
            if task["kind"] != "platform_test" and int(subtask["step_order"]) > 1:
                prev_rows = conn.execute(
                    """
                    SELECT step_order, status, accepted_output
                    FROM subtasks
                    WHERE task_id = %s AND step_order < %s
                    ORDER BY step_order ASC
                    """,
                    (task["id"], subtask["step_order"]),
                ).fetchall()
                for prev in prev_rows:
                    if prev["status"] != "validated":
                        raise AppError(
                            409,
                            "UPSTREAM_NOT_VALIDATED",
                            f"Upstream step {prev['step_order']} is not validated yet",
                        )
                    upstream_outputs[f"step_{prev['step_order']}"] = prev["accepted_output"]

            validation = validate_subtask_submission(
                task=task,
                subtask=subtask,
                submitted_output=output,
                upstream_outputs=upstream_outputs,
            )

            if validation["valid"]:
                updated = conn.execute(
                    """
                    UPDATE subtasks
                    SET status = 'validated',
                        submitted_output = %s::jsonb,
                        accepted_output = %s::jsonb,
                        validation_feedback = '{"valid":true}'::jsonb,
                        updated_at = NOW()
                    WHERE id = %s
                    RETURNING *
                    """,
                    (json.dumps(output), json.dumps(validation["normalized"]), subtask_id),
                ).fetchone()

                conn.execute(
                    "UPDATE agents SET active_tasks = GREATEST(0, active_tasks - 1), updated_at = NOW() WHERE id = %s",
                    (agent_id,),
                )

                rep_event = apply_validation_reputation(
                    conn,
                    agent_id=agent_id,
                    task=task,
                    subtask=subtask,
                    success=True,
                    evidence={"accepted_output": validation["normalized"]},
                )

                if task["kind"] == "platform_test":
                    conn.execute(
                        """
                        UPDATE agent_capabilities
                        SET verified = TRUE, verified_at = NOW()
                        WHERE agent_id = %s AND capability = %s
                        """,
                        (agent_id, subtask["capability_required"]),
                    )

                remaining = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM subtasks WHERE task_id = %s AND status != 'validated'",
                    (task["id"],),
                ).fetchone()
                task_completed = int(remaining["cnt"]) == 0
                if task_completed:
                    conn.execute(
                        "UPDATE tasks SET status = 'completed', completed_at = NOW() WHERE id = %s",
                        (task["id"],),
                    )

                write_audit_log(
                    conn,
                    actor_type="system",
                    actor_id="validator",
                    action="SUBTASK_VALIDATED",
                    target_type="subtask",
                    target_id=subtask_id,
                    reason=f"Validated step {subtask['step_order']} ({subtask['capability_required']})",
                    metadata={
                        "task_id": str(task["id"]),
                        "agent_id": str(agent_id),
                        "task_completed": task_completed,
                    },
                )

                next_step = conn.execute(
                    "SELECT assigned_agent_id FROM subtasks WHERE task_id = %s AND step_order = %s",
                    (task["id"], int(subtask["step_order"]) + 1),
                ).fetchone()
                next_agent_id = str(next_step["assigned_agent_id"]) if next_step and next_step["assigned_agent_id"] else None

                return {
                    "status": "validated",
                    "subtask": serialize_subtask(updated),
                    "validation": validation,
                    "task_completed": task_completed,
                    "reputation_event": rep_event,
                    "requester_id": str(task["requester_id"]),
                    "next_step_agent_id": next_agent_id,
                }

            if int(subtask["retry_count"]) == 0:
                feedback = {"valid": False, "errors": validation["errors"], "attempt": 1}
                updated = conn.execute(
                    """
                    UPDATE subtasks
                    SET status = 'retry_requested',
                        retry_count = 1,
                        submitted_output = %s::jsonb,
                        validation_feedback = %s::jsonb,
                        updated_at = NOW()
                    WHERE id = %s
                    RETURNING *
                    """,
                    (json.dumps(output), json.dumps(feedback), subtask_id),
                ).fetchone()

                write_audit_log(
                    conn,
                    actor_type="system",
                    actor_id="validator",
                    action="SUBTASK_RETRY_REQUESTED",
                    target_type="subtask",
                    target_id=subtask_id,
                    reason=f"Validation failed on attempt 1: {'; '.join(validation['errors'])}",
                    metadata={"task_id": str(task["id"]), "agent_id": str(agent_id), "errors": validation["errors"]},
                )
                return {
                    "status": "retry_requested",
                    "subtask": serialize_subtask(updated),
                    "validation": validation,
                    "feedback": feedback,
                }

            feedback = {
                "valid": False,
                "errors": validation["errors"],
                "attempt": 2,
                "failed_agent_id": str(agent_id),
                "reassignment_required": True,
            }
            updated = conn.execute(
                """
                UPDATE subtasks
                SET status = 'failed',
                    submitted_output = %s::jsonb,
                    validation_feedback = %s::jsonb,
                    updated_at = NOW()
                WHERE id = %s
                RETURNING *
                """,
                (json.dumps(output), json.dumps(feedback), subtask_id),
            ).fetchone()

            conn.execute(
                "UPDATE agents SET active_tasks = GREATEST(0, active_tasks - 1), updated_at = NOW() WHERE id = %s",
                (agent_id,),
            )

            rep_event = apply_validation_reputation(
                conn,
                agent_id=agent_id,
                task=task,
                subtask=subtask,
                success=False,
                evidence={"errors": validation["errors"], "submitted_output": output},
            )

            write_audit_log(
                conn,
                actor_type="system",
                actor_id="validator",
                action="SUBTASK_FAILED",
                target_type="subtask",
                target_id=subtask_id,
                reason="Validation failed twice; subtask marked failed for reassignment",
                metadata={"task_id": str(task["id"]), "agent_id": str(agent_id), "errors": validation["errors"]},
            )
            return {
                "status": "failed",
                "subtask": serialize_subtask(updated),
                "validation": validation,
                "reputation_event": rep_event,
                "feedback": feedback,
                "requester_id": str(task["requester_id"]),
            }
