from __future__ import annotations

import json
from typing import Any
import psycopg

from app.services.audit import write_audit_log
from app.services.trust_math import compute_reputation

PAIR_DECAY_SCHEDULE = [1.0, 0.5, 0.25]


def calculate_pair_decay(conn: psycopg.Connection, requester_owner: str, worker_owner: str) -> float:
    row = conn.execute(
        """
        SELECT COUNT(DISTINCT task_id) AS cnt
        FROM reputation_events re
        JOIN agents wa ON wa.id = re.agent_id
        WHERE re.requester_owner = %s
          AND wa.owner_id = %s
          AND re.delta_s > 0
          AND re.task_id IS NOT NULL
        """,
        (requester_owner, worker_owner),
    ).fetchone()
    completed = int((row or {}).get("cnt") or 0)
    if completed >= len(PAIR_DECAY_SCHEDULE):
        return 0.0
    return PAIR_DECAY_SCHEDULE[completed]


def _flag_same_owner_cluster(
    conn: psycopg.Connection,
    *,
    requester: dict[str, Any],
    worker: dict[str, Any],
    task_id: str,
) -> None:
    rows = conn.execute(
        "SELECT id FROM agents WHERE owner_id = %s ORDER BY created_at ASC",
        (worker["owner_id"],),
    ).fetchall()
    agent_ids = [r["id"] for r in rows]
    reason = f'Same-owner review/task pattern detected for owner "{worker["owner_id"]}" (weight forced to 0)'
    conn.execute(
        """
        INSERT INTO flagged_clusters (owner_ids, agent_ids, reason, evidence)
        VALUES (%s, %s, %s, %s::jsonb)
        """,
        (
            [worker["owner_id"]],
            agent_ids,
            reason,
            json.dumps(
                {
                    "requester_id": str(requester["id"]),
                    "worker_id": str(worker["id"]),
                    "task_id": str(task_id),
                }
            ),
        ),
    )
    write_audit_log(
        conn,
        actor_type="system",
        actor_id="trust_engine",
        action="CLUSTER_FLAGGED",
        target_type="owner",
        target_id=worker["owner_id"],
        reason=reason,
        metadata={"agent_ids": [str(a) for a in agent_ids], "task_id": str(task_id)},
    )


def apply_validation_reputation(
    conn: psycopg.Connection,
    *,
    agent_id: str,
    task: dict[str, Any],
    subtask: dict[str, Any],
    success: bool,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    worker = conn.execute("SELECT * FROM agents WHERE id = %s FOR UPDATE", (agent_id,)).fetchone()
    if not worker:
        return None

    requester = (
        conn.execute("SELECT * FROM agents WHERE id = %s", (task["requester_id"],)).fetchone()
        if task.get("requester_id")
        else None
    )

    requester_weight = 0.0
    pair_decay = 1.0
    requester_owner: str | None = None

    if success:
        if task["kind"] == "platform_test":
            requester_weight = 1.0
            pair_decay = 1.0
            requester_owner = "platform"
        elif requester:
            requester_owner = requester["owner_id"]
            if requester["owner_id"] == worker["owner_id"]:
                requester_weight = 0.0
                pair_decay = 0.0
                _flag_same_owner_cluster(conn, requester=dict(requester), worker=dict(worker), task_id=str(task["id"]))
            else:
                requester_weight = max(0.0, round((float(requester["reputation"]) - 50.0) / 50.0, 4))
                pair_decay = calculate_pair_decay(conn, requester["owner_id"], worker["owner_id"])
    else:
        requester_owner = "platform" if task["kind"] == "platform_test" else (requester["owner_id"] if requester else None)
        requester_weight = 1.0
        pair_decay = 1.0

    delta_s = round(requester_weight * pair_decay, 4) if success else 0.0
    delta_f = 0.0 if success else 1.0

    score_before = float(worker["reputation"])
    new_s = float(worker["s_score"]) + delta_s
    new_f = float(worker["f_score"]) + delta_f
    score_after = compute_reputation(new_s, new_f, worker["penalty_points"])

    conn.execute(
        "UPDATE agents SET s_score = %s, f_score = %s, reputation = %s, updated_at = NOW() WHERE id = %s",
        (new_s, new_f, score_after, worker["id"]),
    )

    if success:
        reason = (
            f"Passed platform verification for {subtask['capability_required']}"
            if task["kind"] == "platform_test"
            else f"Validated step {subtask['step_order']} ({subtask['capability_required']}) — weight={requester_weight}, decay={pair_decay}"
        )
    else:
        reason = f"Failed validation twice on step {subtask['step_order']} ({subtask['capability_required']})"

    ev_row = conn.execute(
        """
        INSERT INTO reputation_events
          (agent_id, task_id, subtask_id, requester_id, requester_owner, requester_weight, pair_decay,
           delta_s, delta_f, penalty_delta, score_before, score_after, reason, evidence)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s, %s, %s::jsonb)
        RETURNING *
        """,
        (
            worker["id"],
            task["id"],
            subtask["id"],
            requester["id"] if requester else None,
            requester_owner,
            requester_weight,
            pair_decay,
            delta_s,
            delta_f,
            score_before,
            score_after,
            reason,
            json.dumps(evidence or {}, default=str),
        ),
    ).fetchone()

    write_audit_log(
        conn,
        actor_type="system",
        actor_id="validator",
        action="REPUTATION_CREDITED" if success else "REPUTATION_PENALIZED",
        target_type="agent",
        target_id=worker["id"],
        reason=reason,
        metadata={"score_before": score_before, "score_after": score_after, "delta_s": delta_s, "delta_f": delta_f},
    )

    out = dict(ev_row)
    out["id"] = str(out["id"])
    out["agent_id"] = str(out["agent_id"])
    out["agent_name"] = worker["name"]
    if out.get("task_id"):
        out["task_id"] = str(out["task_id"])
    if out.get("subtask_id"):
        out["subtask_id"] = str(out["subtask_id"])
    if out.get("requester_id"):
        out["requester_id"] = str(out["requester_id"])
    for k in ("requester_weight", "pair_decay", "delta_s", "delta_f", "penalty_delta", "score_before", "score_after"):
        if out.get(k) is not None:
            out[k] = float(out[k])
    return out
