from __future__ import annotations

import json
from typing import Any

from app.db.pool import get_conn
from app.errors import AppError
from app.services.audit import write_audit_log


def score_candidate(
    *,
    agent: dict[str, Any],
    agent_caps: dict[str, dict[str, Any]],
    required_capabilities: list[str],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    Pure scoring helper:
    score = 0.5 * capability_match + 0.4 * (reputation / 100) + 0.1 * availability
    """
    if agent["status"] in ("paused", "terminated"):
        return None, f"STATUS_{agent['status'].upper()}"

    perms = agent.get("permissions") or {}
    if perms.get("can_accept_tasks") is False:
        return None, "NOT_PERMITTED"

    match_sum = 0.0
    cap_details: list[dict[str, Any]] = []
    for req_cap in required_capabilities:
        found = agent_caps.get(req_cap)
        if not found:
            cap_details.append({"capability": req_cap, "status": "missing", "weight": 0.0})
        elif found.get("verified"):
            match_sum += 1.0
            cap_details.append({"capability": req_cap, "status": "verified", "weight": 1.0})
        else:
            match_sum += 0.5
            cap_details.append({"capability": req_cap, "status": "self_declared", "weight": 0.5})

    cap_match = round(match_sum / len(required_capabilities), 4)
    if cap_match == 0.0:
        return None, "NO_CAPABILITY_MATCH"

    reputation = float(agent["reputation"])
    rep_factor = reputation / 100.0
    max_conc = max(1, int(agent.get("max_concurrent_tasks") or 1))
    active_tasks = max(0, int(agent.get("active_tasks") or 0))
    availability = round(max(0.0, 1.0 - active_tasks / max_conc), 4)

    score = round(0.5 * cap_match + 0.4 * rep_factor + 0.1 * availability, 4)
    caps_str = ", ".join(f"{c['capability']}:{c['status']}" for c in cap_details)
    reason = (
        f"cap_match={cap_match:.2f} ({caps_str}), "
        f"R={reputation:.1f}, avail={availability:.2f} ({active_tasks}/{max_conc}) => {score:.4f}"
    )

    return {
        "agent_id": str(agent["id"]),
        "name": agent["name"],
        "owner_id": agent["owner_id"],
        "reputation": reputation,
        "capability_match": cap_match,
        "availability": availability,
        "score": score,
        "capabilities": cap_details,
        "reason": reason,
    }, None


def discover_candidates(
    *,
    requester_id: str,
    required_capabilities: list[str],
    task_id: str | None = None,
    subtask_id: str | None = None,
    exclude_agent_ids: list[str] | None = None,
) -> dict[str, Any]:
    req_caps = [str(c).strip() for c in (required_capabilities or []) if str(c).strip()]
    if not req_caps:
        raise AppError(400, "INVALID_DISCOVERY_QUERY", "required_capabilities must be a non-empty array")

    excluded_set = {str(requester_id)} | {str(x) for x in (exclude_agent_ids or []) if x}

    with get_conn() as conn:
        with conn.transaction():
            agents = conn.execute("SELECT * FROM agents ORDER BY created_at ASC").fetchall()
            cap_rows = conn.execute("SELECT * FROM agent_capabilities").fetchall()

            caps_by_agent: dict[str, dict[str, dict[str, Any]]] = {}
            for row in cap_rows:
                caps_by_agent.setdefault(str(row["agent_id"]), {})[row["capability"]] = dict(row)

            ranked: list[dict[str, Any]] = []
            excluded: list[dict[str, Any]] = []

            for agent in agents:
                aid = str(agent["id"])
                if aid in excluded_set:
                    excluded.append(
                        {
                            "agent_id": aid,
                            "name": agent["name"],
                            "owner_id": agent["owner_id"],
                            "reason": "REQUESTER_SELF" if aid == str(requester_id) else "EXPLICITLY_EXCLUDED",
                        }
                    )
                    continue

                entry, excl_reason = score_candidate(
                    agent=dict(agent),
                    agent_caps=caps_by_agent.get(aid, {}),
                    required_capabilities=req_caps,
                )
                if excl_reason:
                    excluded.append(
                        {
                            "agent_id": aid,
                            "name": agent["name"],
                            "owner_id": agent["owner_id"],
                            "reason": excl_reason,
                        }
                    )
                elif entry:
                    ranked.append(entry)

            ranked.sort(key=lambda item: (item["score"], item["reputation"]), reverse=True)
            selected_id = ranked[0]["agent_id"] if ranked else None
            log_payload = {"ranked": ranked, "excluded": excluded}

            log_row = conn.execute(
                """
                INSERT INTO discovery_logs
                  (task_id, subtask_id, requester_id, required_capabilities, candidates, selected_agent_id, outcome)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
                RETURNING *
                """,
                (
                    task_id,
                    subtask_id,
                    requester_id,
                    req_caps,
                    json.dumps(log_payload),
                    selected_id,
                    "candidates_ranked" if ranked else "no_candidates",
                ),
            ).fetchone()

            write_audit_log(
                conn,
                actor_type="agent",
                actor_id=requester_id,
                action="DISCOVERY_RANKED",
                target_type="discovery_log",
                target_id=log_row["id"],
                reason=f"Ranked {len(ranked)} candidate(s) for [{', '.join(req_caps)}]",
                metadata={
                    "top_candidate": (
                        {"id": ranked[0]["agent_id"], "name": ranked[0]["name"], "score": ranked[0]["score"]}
                        if ranked
                        else None
                    ),
                    "excluded_count": len(excluded),
                },
            )

    log_dict = dict(log_row)
    log_dict["id"] = str(log_dict["id"])
    log_dict["requester_id"] = str(log_dict["requester_id"])
    if log_dict.get("task_id"):
        log_dict["task_id"] = str(log_dict["task_id"])
    if log_dict.get("subtask_id"):
        log_dict["subtask_id"] = str(log_dict["subtask_id"])
    if log_dict.get("selected_agent_id"):
        log_dict["selected_agent_id"] = str(log_dict["selected_agent_id"])

    return {
        "discovery_log_id": log_dict["id"],
        "discovery_log": log_dict,
        "required_capabilities": req_caps,
        "ranked": ranked,
        "excluded": excluded,
    }
