from __future__ import annotations

import hmac
import json
import time
from typing import Any

from fastapi import Header, Request
from fastapi.concurrency import run_in_threadpool

from app.config import settings
from app.db.pool import get_conn
from app.errors import AppError
from app.services.audit import write_audit_log
from app.services.identity import build_request_canonical, verify_ed25519_signature
from app.services.trust_math import compute_reputation

IMPERSONATION_PENALTY = 20.0


def verify_operator(
    x_operator_key: str | None = Header(default=None),
    x_operator_id: str | None = Header(default=None),
) -> str:
    if not x_operator_key or not hmac.compare_digest(x_operator_key, settings.operator_api_key):
        raise AppError(401, "UNAUTHORIZED_OPERATOR", "Invalid or missing operator API key")
    return x_operator_id or "human-operator"


def _penalize_impersonator(attacker: dict[str, Any], claimed_target: Any, detail: dict[str, Any]) -> None:
    with get_conn() as conn:
        with conn.transaction():
            current = conn.execute(
                "SELECT * FROM agents WHERE id = %s FOR UPDATE",
                (attacker["id"],),
            ).fetchone()
            if not current:
                return
            score_before = float(current["reputation"])
            new_penalty = float(current["penalty_points"]) + IMPERSONATION_PENALTY
            score_after = compute_reputation(current["s_score"], current["f_score"], new_penalty)

            conn.execute(
                """
                UPDATE agents
                SET penalty_points = %s, reputation = %s, status = 'paused', updated_at = NOW()
                WHERE id = %s
                """,
                (new_penalty, score_after, attacker["id"]),
            )
            conn.execute(
                """
                INSERT INTO reputation_events
                  (agent_id, requester_weight, pair_decay, delta_s, delta_f, penalty_delta,
                   score_before, score_after, reason, evidence)
                VALUES (%s, 0, 1, 0, 0, %s, %s, %s, %s, %s::jsonb)
                """,
                (
                    attacker["id"],
                    IMPERSONATION_PENALTY,
                    score_before,
                    score_after,
                    "Confirmed dishonesty: impersonation attempt",
                    json.dumps({"claimed_target": str(claimed_target), **detail}),
                ),
            )
            write_audit_log(
                conn,
                actor_type="agent",
                actor_id=attacker["id"],
                action="IMPERSONATION_ATTEMPT",
                target_type="agent",
                target_id=str(claimed_target or "unknown"),
                reason=f"Agent {attacker['name']} attempted impersonation; penalized -{int(IMPERSONATION_PENALTY)} and suspended",
                metadata={"score_before": score_before, "score_after": score_after, **detail},
            )


def _find_matching_signer(canonical: str, signature: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        candidates = conn.execute(
            """
            SELECT id, name, owner_id, public_key_pem, key_id, status, reputation, s_score, f_score, penalty_points
            FROM agents
            WHERE status != 'terminated'
            """
        ).fetchall()
    for cand in candidates:
        if verify_ed25519_signature(cand["public_key_pem"], canonical, signature):
            return dict(cand)
    return None


async def verify_agent_auth(request: Request) -> dict[str, Any]:
    key_id = request.headers.get("x-key-id")
    ts_raw = request.headers.get("x-timestamp")
    nonce = request.headers.get("x-nonce")
    signature = request.headers.get("x-signature")
    claimed_agent_id = request.headers.get("x-agent-id")

    if not ts_raw or not nonce or not signature or (not key_id and not claimed_agent_id):
        raise AppError(
            401,
            "MISSING_AUTH_HEADERS",
            "Missing required signature headers (X-Key-Id, X-Timestamp, X-Nonce, X-Signature)",
        )

    raw_path = request.url.path + (f"?{request.url.query}" if request.url.query else "")

    raw_body = await request.body()
    return await run_in_threadpool(
        _verify_agent_auth_sync,
        method=request.method,
        raw_path=raw_path,
        raw_body=raw_body,
        key_id=key_id,
        ts_raw=ts_raw,
        nonce=nonce,
        signature=signature,
        claimed_agent_id=claimed_agent_id,
    )


def _verify_agent_auth_sync(
    *,
    method: str,
    raw_path: str,
    raw_body: bytes,
    key_id: str | None,
    ts_raw: str,
    nonce: str,
    signature: str,
    claimed_agent_id: str | None,
) -> dict[str, Any]:
    try:
        ts_int = int(ts_raw)
    except ValueError as exc:
        raise AppError(401, "TIMESTAMP_EXPIRED", "Timestamp invalid") from exc

    now_sec = int(time.time())
    if abs(now_sec - ts_int) > settings.replay_window_seconds:
        with get_conn() as conn:
            with conn.transaction():
                write_audit_log(
                    conn,
                    actor_type="system",
                    actor_id=key_id or claimed_agent_id or "unknown",
                    action="AUTH_TIMESTAMP_REJECTED",
                    target_type="request",
                    target_id=raw_path,
                    reason=f"Timestamp {ts_raw} outside {settings.replay_window_seconds}s window",
                )
        raise AppError(401, "TIMESTAMP_EXPIRED", "Timestamp expired or invalid")

    canonical = build_request_canonical(
        method=method,
        path=raw_path,
        raw_body=raw_body,
        timestamp=ts_raw,
        nonce=nonce,
    )

    with get_conn() as conn:
        agent = None
        if key_id:
            agent = conn.execute("SELECT * FROM agents WHERE key_id = %s", (key_id,)).fetchone()
        elif claimed_agent_id:
            agent = conn.execute(
                "SELECT * FROM agents WHERE id::text = %s OR name = %s",
                (claimed_agent_id, claimed_agent_id),
            ).fetchone()

    if not agent:
        forensic_signer = _find_matching_signer(canonical, signature)
        if forensic_signer and claimed_agent_id:
            _penalize_impersonator(
                forensic_signer,
                claimed_agent_id,
                {"method": method, "path": raw_path},
            )
            raise AppError(403, "IMPERSONATION_DETECTED", "Impersonation detected; attacker penalized and suspended")
        raise AppError(401, "UNKNOWN_KEY", "Unknown signing key")

    if agent["status"] == "terminated":
        raise AppError(403, "AGENT_TERMINATED", "Agent has been terminated")
    if agent["status"] == "paused":
        raise AppError(403, "AGENT_PAUSED", "Agent is currently paused")

    if not verify_ed25519_signature(agent["public_key_pem"], canonical, signature):
        forensic_signer = _find_matching_signer(canonical, signature)
        if forensic_signer and str(forensic_signer["id"]) != str(agent["id"]):
            _penalize_impersonator(
                forensic_signer,
                agent["id"],
                {"claimed_name": agent["name"], "method": method, "path": raw_path},
            )
            raise AppError(403, "IMPERSONATION_DETECTED", "Impersonation detected; attacker penalized and suspended")

        with get_conn() as conn:
            with conn.transaction():
                write_audit_log(
                    conn,
                    actor_type="system",
                    actor_id=agent["id"],
                    action="INVALID_SIGNATURE_REJECTED",
                    target_type="agent",
                    target_id=agent["id"],
                    reason=f"Invalid signature on {method} {raw_path}",
                )
        raise AppError(401, "INVALID_SIGNATURE", "Invalid Ed25519 signature")

    body_claim = None
    if raw_body:
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
            if isinstance(parsed, dict):
                body_claim = parsed.get("agent_id")
        except Exception:
            body_claim = None

    claim_to_check = claimed_agent_id or body_claim
    if claim_to_check and str(claim_to_check) not in (str(agent["id"]), agent["name"]):
        _penalize_impersonator(
            dict(agent),
            claim_to_check,
            {"method": method, "path": raw_path},
        )
        raise AppError(
            403,
            "IMPERSONATION_DETECTED",
            "Claimed agent identity does not match signing key; agent penalized and suspended",
        )

    with get_conn() as conn:
        with conn.transaction():
            inserted = conn.execute(
                """
                INSERT INTO used_nonces (key_id, nonce, expires_at)
                VALUES (%s, %s, NOW() + INTERVAL '5 minutes')
                ON CONFLICT (key_id, nonce) DO NOTHING
                RETURNING nonce
                """,
                (agent["key_id"], str(nonce)),
            ).fetchone()
            if not inserted:
                write_audit_log(
                    conn,
                    actor_type="system",
                    actor_id=agent["id"],
                    action="REPLAY_REJECTED",
                    target_type="request",
                    target_id=raw_path,
                    reason=f'Reused nonce "{nonce}" rejected',
                )
            elif now_sec % 20 == 0:
                conn.execute("DELETE FROM used_nonces WHERE expires_at < NOW()")

    if not inserted:
        raise AppError(401, "NONCE_REUSED", "Nonce has already been used (replay rejected)")

    return dict(agent)
