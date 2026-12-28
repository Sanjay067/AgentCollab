from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.db.pool import get_conn
from app.middleware.auth import verify_agent_auth
from app.services.identity import register_agent, serialize_agent_row
from app.ws.broadcaster import manager

router = APIRouter(prefix="/api/agents", tags=["agents"])


class RegisterAgentBody(BaseModel):
    token: str
    name: str
    owner_id: str
    public_key_pem: str
    capabilities: list[Any] = []
    signature: str
    max_concurrent_tasks: int = 2


class HeartbeatBody(BaseModel):
    active_tasks: int | None = None


@router.post("/register", status_code=201)
async def register_agent_route(body: RegisterAgentBody) -> dict[str, Any]:
    agent = await run_in_threadpool(
        register_agent,
        token=body.token,
        name=body.name,
        owner_id=body.owner_id,
        public_key_pem=body.public_key_pem,
        capabilities=body.capabilities,
        signature=body.signature,
        max_concurrent_tasks=body.max_concurrent_tasks,
    )
    await manager.broadcast(
        "agent_registered",
        {
            "id": agent["id"],
            "name": agent["name"],
            "owner_id": agent["owner_id"],
            "reputation": agent["reputation"],
        },
    )
    return {"agent": agent}


@router.get("")
def list_agents() -> dict[str, Any]:
    with get_conn() as conn:
        agent_rows = conn.execute(
            """
            SELECT id, name, owner_id, key_id, status, permissions, max_concurrent_tasks,
                   active_tasks, last_heartbeat_at, reputation, s_score, f_score, penalty_points, created_at
            FROM agents
            ORDER BY created_at ASC
            """
        ).fetchall()
        cap_rows = conn.execute(
            "SELECT agent_id, capability, description, verified, verified_at FROM agent_capabilities"
        ).fetchall()

    caps_by_agent: dict[str, list[dict[str, Any]]] = {}
    for c in cap_rows:
        item = dict(c)
        aid = str(item["agent_id"])
        item["agent_id"] = aid
        caps_by_agent.setdefault(aid, []).append(item)

    agents = []
    for row in agent_rows:
        ag = serialize_agent_row(row)
        ag["capabilities"] = caps_by_agent.get(ag["id"], [])
        agents.append(ag)
    return {"agents": agents}


@router.get("/me")
def get_me(agent: dict[str, Any] = Depends(verify_agent_auth)) -> dict[str, Any]:
    return {"agent": serialize_agent_row(agent)}


@router.post("/ping")
def ping_agent(agent: dict[str, Any] = Depends(verify_agent_auth)) -> dict[str, Any]:
    return {
        "ok": True,
        "authenticated_agent_id": str(agent["id"]),
        "authenticated_agent_name": agent["name"],
        "owner_id": agent["owner_id"],
    }


def _update_heartbeat(agent_id: Any, active_tasks: int) -> dict[str, Any]:
    with get_conn() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE agents
                SET active_tasks = %s, last_heartbeat_at = NOW(), updated_at = NOW()
                WHERE id = %s
                RETURNING id, name, active_tasks, max_concurrent_tasks, last_heartbeat_at
                """,
                (active_tasks, agent_id),
            ).fetchone()
    hb = dict(row)
    hb["id"] = str(hb["id"])
    return hb


@router.post("/heartbeat")
async def heartbeat_agent(
    body: HeartbeatBody,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    active_tasks = max(0, int(body.active_tasks if body.active_tasks is not None else agent["active_tasks"]))
    hb = await run_in_threadpool(_update_heartbeat, agent["id"], active_tasks)
    await manager.broadcast("agent_heartbeat", hb)
    return {"heartbeat": hb}


@router.get("/{agent_id}/reputation")
def get_agent_reputation(agent_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT re.*, ra.name AS requester_name
            FROM reputation_events re
            LEFT JOIN agents ra ON ra.id = re.requester_id
            WHERE re.agent_id = %s
            ORDER BY re.created_at DESC
            """,
            (agent_id,),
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
