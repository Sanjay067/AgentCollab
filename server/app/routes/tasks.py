from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.errors import AppError
from app.middleware.auth import verify_agent_auth
from app.services.tasks import (
    cancel_proposal,
    create_task,
    get_agent_inbox,
    get_task_by_id_safe,
    list_tasks_with_subtasks,
    propose_subtask,
    respond_to_proposal,
    submit_subtask,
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


class SubmitBody(BaseModel):
    output: Any
    llm_calls_used: int = 0


@router.post("", status_code=201)
async def create_task_route(
    body: CreateTaskBody,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    created = await run_in_threadpool(
        create_task,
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
    result = await run_in_threadpool(
        propose_subtask,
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


@router.post("/subtasks/{subtask_id}/cancel-proposal")
async def cancel_proposal_route(
    subtask_id: str,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    result = await run_in_threadpool(
        cancel_proposal,
        subtask_id=subtask_id,
        requester_id=str(agent["id"]),
    )
    await manager.broadcast("subtask_proposal_cancelled", {"subtask": result["subtask"]})
    return result


@router.post("/subtasks/{subtask_id}/respond")
async def respond_subtask_route(
    subtask_id: str,
    body: RespondBody,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    result = await run_in_threadpool(
        respond_to_proposal,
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


@router.post("/subtasks/{subtask_id}/submit")
async def submit_subtask_route(
    subtask_id: str,
    body: SubmitBody,
    agent: dict[str, Any] = Depends(verify_agent_auth),
) -> dict[str, Any]:
    result = await run_in_threadpool(
        submit_subtask,
        subtask_id=subtask_id,
        agent_id=str(agent["id"]),
        output=body.output,
        llm_calls_used=body.llm_calls_used,
    )
    status = result["status"]
    if status == "validated":
        await manager.broadcast(
            "subtask_validated",
            {
                "subtask": result["subtask"],
                "task_completed": result["task_completed"],
                "rep_event": result["reputation_event"],
            },
        )
        if result["task_completed"]:
            await manager.broadcast("task_completed", {"task_id": result["subtask"]["task_id"]})
        if result.get("requester_id"):
            await manager.send_to_agent(
                result["requester_id"],
                "subtask_validated",
                {"subtask": result["subtask"], "task_completed": result["task_completed"]},
            )
        if result.get("next_step_agent_id"):
            await manager.send_to_agent(
                result["next_step_agent_id"],
                "upstream_validated",
                {
                    "task_id": result["subtask"]["task_id"],
                    "validated_step": result["subtask"]["step_order"],
                },
            )
        if result.get("reputation_event"):
            await manager.broadcast("reputation_updated", result["reputation_event"])
    elif status == "retry_requested":
        await manager.broadcast(
            "subtask_retry_requested",
            {"subtask": result["subtask"], "feedback": result["feedback"]},
        )
        await manager.send_to_agent(
            str(agent["id"]),
            "subtask_retry_requested",
            {"subtask": result["subtask"], "feedback": result["feedback"]},
        )
    elif status == "failed":
        await manager.broadcast(
            "subtask_failed",
            {
                "subtask": result["subtask"],
                "feedback": result["feedback"],
                "rep_event": result["reputation_event"],
            },
        )
        if result.get("requester_id"):
            await manager.send_to_agent(
                result["requester_id"],
                "subtask_failed_reassign",
                {"subtask": result["subtask"], "feedback": result["feedback"]},
            )
        if result.get("reputation_event"):
            await manager.broadcast("reputation_updated", result["reputation_event"])

    return {
        "status": result["status"],
        "subtask": result["subtask"],
        "validation": result["validation"],
        "task_completed": result.get("task_completed", False),
        "reputation_event": result.get("reputation_event"),
    }
