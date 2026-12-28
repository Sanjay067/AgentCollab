from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.db.pool import get_conn
from app.middleware.auth import verify_agent_auth, verify_operator
from app.services.human_control import control_agent_status
from app.services.identity import create_registration_token
from app.ws.broadcaster import manager

router = APIRouter(prefix="/api/admin", tags=["admin"])


class CreateTokenBody(BaseModel):
    owner_id: str
    allowed_capabilities: list[str] = []
    permissions: dict[str, Any] | None = None
    expires_in_minutes: int = 60


class AgentControlBody(BaseModel):
    reason: str = ""


@router.post("/registration-tokens", status_code=201)
def issue_registration_token(
    body: CreateTokenBody,
    operator_id: str = Depends(verify_operator),
) -> dict[str, Any]:
    return create_registration_token(
        owner_id=body.owner_id,
        allowed_capabilities=body.allowed_capabilities,
        permissions=body.permissions,
        expires_in_minutes=body.expires_in_minutes,
        created_by=operator_id,
    )


async def _handle_control(agent_id: str, action: str, reason: str, operator_id: str) -> dict[str, Any]:
    result = await run_in_threadpool(
        control_agent_status,
        agent_id=agent_id,
        action=action,
        reason=reason,
        operator_id=operator_id,
    )
    await manager.broadcast(
        "agent_status_changed",
        {
            "agent_id": result["agent_id"],
            "agent_name": result["name"],
            "status": result["status"],
            "reason": result["reason"],
            "interrupted_subtasks": result["interrupted_subtasks"],
        },
    )
    await manager.send_to_agent(
        result["agent_id"],
        "agent_status_changed",
        {"status": result["status"], "reason": result["reason"]},
    )
    for sub in result["interrupted_subtasks"]:
        await manager.broadcast("subtask_interrupted", {"subtask": sub, "reason": result["reason"]})
        req_id = result["requester_ids"].get(sub["id"])
        if req_id:
            await manager.send_to_agent(req_id, "subtask_interrupted", {"subtask": sub, "reason": result["reason"]})
    return {k: v for k, v in result.items() if k != "requester_ids"}


@router.post("/agents/{agent_id}/pause")
async def pause_agent_route(
    agent_id: str,
    body: AgentControlBody,
    operator_id: str = Depends(verify_operator),
) -> dict[str, Any]:
    return await _handle_control(agent_id, "pause", body.reason, operator_id)


@router.post("/agents/{agent_id}/resume")
async def resume_agent_route(
    agent_id: str,
    body: AgentControlBody,
    operator_id: str = Depends(verify_operator),
) -> dict[str, Any]:
    return await _handle_control(agent_id, "resume", body.reason, operator_id)


@router.post("/agents/{agent_id}/terminate")
async def terminate_agent_route(
    agent_id: str,
    body: AgentControlBody,
    operator_id: str = Depends(verify_operator),
) -> dict[str, Any]:
    return await _handle_control(agent_id, "terminate", body.reason, operator_id)


@router.get("/audit-logs")
def get_audit_logs(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT %s",
            (limit,),
        ).fetchall()
    logs = []
    for r in rows:
        item = dict(r)
        item["id"] = str(item["id"])
        logs.append(item)
    return {"audit_logs": logs}


@router.get("/reputation-events")
def get_reputation_events(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT re.*, a.name AS agent_name, ra.name AS requester_name
            FROM reputation_events re
            JOIN agents a ON a.id = re.agent_id
            LEFT JOIN agents ra ON ra.id = re.requester_id
            ORDER BY re.created_at DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
    events = []
    for r in rows:
        item = dict(r)
        for uid_col in ("id", "agent_id", "task_id", "subtask_id", "requester_id"):
            if item.get(uid_col):
                item[uid_col] = str(item[uid_col])
        for num_col in ("requester_weight", "pair_decay", "delta_s", "delta_f", "penalty_delta", "score_before", "score_after"):
            if item.get(num_col) is not None:
                item[num_col] = float(item[num_col])
        events.append(item)
    return {"events": events}


@router.get("/clusters")
def get_flagged_clusters() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM flagged_clusters ORDER BY created_at DESC").fetchall()
    clusters = []
    for r in rows:
        item = dict(r)
        item["id"] = str(item["id"])
        item["agent_ids"] = [str(aid) for aid in (item.get("agent_ids") or [])]
        clusters.append(item)
    return {"clusters": clusters}
