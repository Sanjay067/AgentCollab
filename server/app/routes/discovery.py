from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.db.pool import get_conn
from app.middleware.auth import verify_agent_auth
from app.services.discovery import discover_candidates
from app.ws.broadcaster import manager

router = APIRouter(prefix="/api/discovery", tags=["discovery"])


class DiscoveryBody(BaseModel):
    required_capabilities: list[str]
    task_id: str | None = None
    subtask_id: str | None = None
    exclude_agent_ids: list[str] = []


@router.post("")
async def discover(
    body: DiscoveryBody,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    result = await run_in_threadpool(
        discover_candidates,
        requester_id=str(agent["id"]),
        required_capabilities=body.required_capabilities,
        task_id=body.task_id,
        subtask_id=body.subtask_id,
        exclude_agent_ids=body.exclude_agent_ids,
    )
    await manager.broadcast(
        "discovery_completed",
        {
            "discovery_log": result["discovery_log"],
            "ranked": result["ranked"],
            "excluded": result["excluded"],
        },
    )
    return {
        "discovery_log_id": result["discovery_log_id"],
        "required_capabilities": result["required_capabilities"],
        "ranked": result["ranked"],
        "excluded": result["excluded"],
    }


@router.get("/logs")
def get_discovery_logs(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT dl.*, a.name AS requester_name, sa.name AS selected_agent_name
            FROM discovery_logs dl
            JOIN agents a ON a.id = dl.requester_id
            LEFT JOIN agents sa ON sa.id = dl.selected_agent_id
            ORDER BY dl.created_at DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
    logs = []
    for r in rows:
        item = dict(r)
        item["id"] = str(item["id"])
        item["requester_id"] = str(item["requester_id"])
        if item.get("task_id"):
            item["task_id"] = str(item["task_id"])
        if item.get("subtask_id"):
            item["subtask_id"] = str(item["subtask_id"])
        if item.get("selected_agent_id"):
            item["selected_agent_id"] = str(item["selected_agent_id"])
        logs.append(item)
    return {"discovery_logs": logs}
