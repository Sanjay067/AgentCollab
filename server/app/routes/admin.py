from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.db.pool import get_conn
from app.middleware.auth import verify_operator
from app.services.identity import create_registration_token

router = APIRouter(prefix="/api/admin", tags=["admin"])


class CreateTokenBody(BaseModel):
    owner_id: str
    allowed_capabilities: list[str] = []
    permissions: dict[str, Any] | None = None
    expires_in_minutes: int = 60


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
