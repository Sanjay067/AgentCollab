from __future__ import annotations

import json
from typing import Any
import psycopg


def write_audit_log(
    conn: psycopg.Connection,
    *,
    actor_type: str,
    actor_id: Any,
    action: str,
    target_type: str,
    target_id: Any,
    reason: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = conn.execute(
        """
        INSERT INTO audit_logs (actor_type, actor_id, action, target_type, target_id, reason, metadata)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
        RETURNING *
        """,
        (
            actor_type,
            str(actor_id),
            action,
            target_type,
            str(target_id),
            reason,
            json.dumps(metadata or {}),
        ),
    ).fetchone()
    return dict(row)
