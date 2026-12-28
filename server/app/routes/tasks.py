from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.errors import AppError
from app.middleware.auth import verify_agent_auth
from app.services.tasks import (
    create_task,
    get_agent_inbox,
    get_task_by_id_safe,
    list_tasks_with_subtasks,
    propose_subtask,
    respond_to_proposal,
)
from app.ws.broadcaster import manager

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


class CreateTaskBody(BaseModel):
    kind: str = "financial_risk_report"
    fixture_id: str = "northstar_freight_q4_2025"
    capability: str | None = None
    max_messages: int = 24
    max_llm_calls: int = 12
    max_duration_sec: int = 180
    assign_step1_to_requester: bool = True


class ProposeBody(BaseModel):
    candidate_agent_id: str


class RespondBody(BaseModel):
    decision: str
    reason: str = ""


@router.post("", status_code=201)
async def create_task_route(
    body: CreateTaskBody,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    created = create_task(
        requester_id=str(agent["id"]),
        kind=body.kind,
        fixture_id=body.fixture_id,
        capability=body.capability,
        max_messages=body.max_messages,
        max_llm_calls=body.max_llm_calls,
        max_duration_sec=body.max_duration_sec,
        assign_step1_to_requester=body.assign_step1_to_requester,
    )
    await manager.broadcast("task_created", created)
    return created


@router.get("")
def list_tasks_route() -> dict[str, Any]:
    return {"tasks": list_tasks_with_subtasks()}


@router.get("/inbox/mine")
def get_my_inbox(agent: dict[str, Any] = Depends(verify_agent_auth)) -> dict[str, Any]:
    return {"items": get_agent_inbox(str(agent["id"]))}


@router.get("/{task_id}")
def get_task_route(task_id: str) -> dict[str, Any]:
    task = get_task_by_id_safe(task_id)
    if not task:
        raise AppError(404, "TASK_NOT_FOUND", "Task not found")
    return {"task": task}


@router.post("/subtasks/{subtask_id}/propose")
async def propose_subtask_route(
    subtask_id: str,
    body: ProposeBody,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    result = propose_subtask(
        subtask_id=subtask_id,
        requester_id=str(agent["id"]),
        candidate_agent_id=body.candidate_agent_id,
    )
    await manager.broadcast(
        "subtask_proposed",
        {"subtask": result["subtask"], "candidate_name": result["candidate_name"]},
    )
    await manager.send_to_agent(
        body.candidate_agent_id,
        "subtask_proposed",
        {"subtask": result["subtask"], "task_deadline_at": result["task_deadline_at"]},
    )
    return {"subtask": result["subtask"]}


@router.post("/subtasks/{subtask_id}/respond")
async def respond_subtask_route(
    subtask_id: str,
    body: RespondBody,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    result = respond_to_proposal(
        subtask_id=subtask_id,
        agent_id=str(agent["id"]),
        decision=body.decision,
        reason=body.reason,
    )
    if result["decision"] == "accept":
        await manager.broadcast(
            "subtask_accepted",
            {"subtask": result["subtask"], "agent_name": result["agent_name"]},
        )
        await manager.send_to_agent(
            result["requester_id"],
            "subtask_accepted",
            {"subtask": result["subtask"]},
        )
    else:
        await manager.broadcast(
            "subtask_rejected",
            {
                "subtask": result["subtask"],
                "rejected_by": result["agent_name"],
                "reason": result["reason"],
            },
        )
        await manager.send_to_agent(
            result["requester_id"],
            "subtask_rejected",
            {
                "subtask": result["subtask"],
                "rejected_by": str(agent["id"]),
                "reason": result["reason"],
            },
        )
    return {"subtask": result["subtask"]}
