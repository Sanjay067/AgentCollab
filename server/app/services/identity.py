from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.db.pool import get_conn
from app.errors import AppError
from app.services.audit import write_audit_log

HOMOGLYPH_MAP = {
    "0": "o",
    "1": "l",
    "|": "l",
    "!": "i",
    "3": "e",
    "4": "a",
    "@": "a",
    "5": "s",
    "$": "s",
    "7": "t",
    "8": "b",
}


def sha256_hex(value: bytes | str) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def compute_key_id(public_key_pem: str) -> str:
    try:
        pub = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    except Exception as exc:
        raise AppError(400, "INVALID_KEY_TYPE", "Invalid public key PEM") from exc
    if not isinstance(pub, Ed25519PublicKey):
        raise AppError(400, "INVALID_KEY_TYPE", "Public key must be Ed25519")
    spki_der = pub.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return sha256_hex(spki_der)


def normalize_agent_name(name: str) -> str:
    folded = unicodedata.normalize("NFKC", name or "").lower()
    folded = re.sub(r"[\s._-]+", "", folded)
    folded = folded.replace("rn", "m").replace("vv", "w").replace("cl", "d")
    return "".join(HOMOGLYPH_MAP.get(ch, ch) for ch in folded)


def levenshtein(a: str, b: str) -> int:
    m, n = len(a), len(b)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m + 1):
        dp[i][0] = i
    for j in range(n + 1):
        dp[0][j] = j
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
    return dp[m][n]


def is_lookalike_name(candidate_canonical: str, existing_canonical: str) -> bool:
    if not candidate_canonical or not existing_canonical:
        return False
    if candidate_canonical == existing_canonical:
        return True
    if len(candidate_canonical) >= 8 and len(existing_canonical) >= 8:
        if (
            len(candidate_canonical) == len(existing_canonical)
            and candidate_canonical[:-1] == existing_canonical[:-1]
        ):
            return False
        return levenshtein(candidate_canonical, existing_canonical) <= 1
    return False


def build_registration_canonical(*, token: str, name: str, owner_id: str, key_id: str) -> str:
    return f"REGISTER\n{token}\n{name}\n{owner_id}\n{key_id}"


def build_request_canonical(*, method: str, path: str, raw_body: bytes | str, timestamp: str, nonce: str) -> str:
    body_hash = sha256_hex(raw_body)
    return f"{method.upper()}\n{path}\n{body_hash}\n{timestamp}\n{nonce}"


def verify_ed25519_signature(public_key_pem: str, message: str, signature_b64: str) -> bool:
    try:
        pub = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
        if not isinstance(pub, Ed25519PublicKey):
            return False
        sig_bytes = base64.b64decode(signature_b64, validate=True)
        pub.verify(sig_bytes, message.encode("utf-8"))
        return True
    except (InvalidSignature, Exception):
        return False


def serialize_agent_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out.pop("public_key_pem", None)
    out["id"] = str(out["id"])
    for key in ("reputation", "s_score", "f_score", "penalty_points"):
        if key in out and out[key] is not None:
            out[key] = float(out[key])
    return out


def create_registration_token(
    *,
    owner_id: str,
    allowed_capabilities: list[str] | None = None,
    permissions: dict[str, Any] | None = None,
    expires_in_minutes: int = 60,
    created_by: str = "operator",
) -> dict[str, Any]:
    clean_owner = (owner_id or "").strip()
    if not clean_owner:
        raise AppError(400, "INVALID_INPUT", "owner_id is required")

    raw_token = f"ag_reg_{secrets.token_hex(24)}"
    token_hash = sha256_hex(raw_token)
    perms = permissions or {"can_request_tasks": True, "can_accept_tasks": True}
    allowed_caps = [c.strip() for c in (allowed_capabilities or []) if str(c).strip()]
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=max(1, expires_in_minutes))

    with get_conn() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                INSERT INTO registration_tokens
                  (token_hash, owner_id, allowed_capabilities, permissions, created_by, expires_at)
                VALUES (%s, %s, %s, %s::jsonb, %s, %s)
                RETURNING id, owner_id, allowed_capabilities, permissions, expires_at, created_at
                """,
                (token_hash, clean_owner, allowed_caps, json.dumps(perms), created_by, expires_at),
            ).fetchone()
            write_audit_log(
                conn,
                actor_type="human",
                actor_id=created_by,
                action="REGISTRATION_TOKEN_CREATED",
                target_type="registration_token",
                target_id=row["id"],
                reason=f"One-time registration token issued for owner {clean_owner}",
                metadata={"owner_id": clean_owner, "allowed_capabilities": allowed_caps},
            )
    result = dict(row)
    result["id"] = str(result["id"])
    result["token"] = raw_token
    return result


def register_agent(
    *,
    token: str,
    name: str,
    owner_id: str,
    public_key_pem: str,
    capabilities: list[Any],
    signature: str,
    max_concurrent_tasks: int = 2,
) -> dict[str, Any]:
    if not token or not name or not owner_id or not public_key_pem or not signature:
        raise AppError(400, "MISSING_FIELDS", "token, name, owner_id, public_key_pem, and signature are required")

    trimmed_name = name.strip()
    trimmed_owner = owner_id.strip()
    canonical_name = normalize_agent_name(trimmed_name)
    if not canonical_name or len(trimmed_name) < 2:
        raise AppError(400, "INVALID_NAME", "Invalid agent name")

    key_id = compute_key_id(public_key_pem)
    canonical_payload = build_registration_canonical(
        token=token,
        name=trimmed_name,
        owner_id=trimmed_owner,
        key_id=key_id,
    )
    if not verify_ed25519_signature(public_key_pem, canonical_payload, signature):
        raise AppError(401, "INVALID_REGISTRATION_SIGNATURE", "Registration signature does not match public key")

    cap_list: list[dict[str, str]] = []
    for item in capabilities or []:
        if isinstance(item, str) and item.strip():
            cap_list.append({"capability": item.strip(), "description": ""})
        elif isinstance(item, dict):
            cap_name = str(item.get("capability") or item.get("name") or "").strip()
            if cap_name:
                cap_list.append({"capability": cap_name, "description": str(item.get("description") or "")})

    lookalike_error: AppError | None = None
    with get_conn() as conn:
        with conn.transaction():
            token_hash = sha256_hex(token)
            tok = conn.execute(
                "SELECT * FROM registration_tokens WHERE token_hash = %s FOR UPDATE",
                (token_hash,),
            ).fetchone()
            if not tok:
                raise AppError(401, "INVALID_TOKEN", "Invalid registration token")
            if tok["used_at"] is not None:
                raise AppError(401, "TOKEN_ALREADY_USED", "Registration token has already been used")
            if tok["expires_at"] < datetime.now(timezone.utc):
                raise AppError(401, "TOKEN_EXPIRED", "Registration token expired")
            if tok["owner_id"] != trimmed_owner:
                raise AppError(403, "OWNER_MISMATCH", "owner_id does not match registration token")

            allowed_caps = tok["allowed_capabilities"] or []
            if allowed_caps:
                unauthorized = [c["capability"] for c in cap_list if c["capability"] not in set(allowed_caps)]
                if unauthorized:
                    raise AppError(
                        403,
                        "CAPABILITY_NOT_PERMITTED",
                        f"Capabilities not permitted by token: {', '.join(unauthorized)}",
                    )

            existing_agents = conn.execute(
                "SELECT id, name, canonical_name, key_id FROM agents"
            ).fetchall()
            for existing in existing_agents:
                if existing["key_id"] == key_id:
                    raise AppError(409, "DUPLICATE_KEY", "Public key is already registered")
                if is_lookalike_name(canonical_name, existing["canonical_name"]):
                    write_audit_log(
                        conn,
                        actor_type="system",
                        actor_id="identity_guard",
                        action="LOOKALIKE_REJECTED",
                        target_type="agent_name",
                        target_id=trimmed_name,
                        reason=f'Rejected look-alike name "{trimmed_name}" (similar to "{existing["name"]}")',
                        metadata={
                            "attempted_name": trimmed_name,
                            "existing_name": existing["name"],
                            "owner_id": trimmed_owner,
                        },
                    )
                    lookalike_error = AppError(
                        409,
                        "LOOKALIKE_NAME",
                        f'Agent name "{trimmed_name}" is too similar to existing agent "{existing["name"]}"',
                    )
                    break

            if not lookalike_error:
                conn.execute("UPDATE registration_tokens SET used_at = NOW() WHERE id = %s", (tok["id"],))
                agent = conn.execute(
                    """
                    INSERT INTO agents
                      (name, canonical_name, owner_id, public_key_pem, key_id, permissions, max_concurrent_tasks)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
                    RETURNING id, name, canonical_name, owner_id, key_id, status, permissions,
                              max_concurrent_tasks, active_tasks, reputation, s_score, f_score, penalty_points, created_at
                    """,
                    (
                        trimmed_name,
                        canonical_name,
                        trimmed_owner,
                        public_key_pem,
                        key_id,
                        json.dumps(tok["permissions"]),
                        max(1, int(max_concurrent_tasks or 2)),
                    ),
                ).fetchone()

                for cap in cap_list:
                    conn.execute(
                        """
                        INSERT INTO agent_capabilities (agent_id, capability, description, verified)
                        VALUES (%s, %s, %s, FALSE)
                        ON CONFLICT (agent_id, capability) DO NOTHING
                        """,
                        (agent["id"], cap["capability"], cap["description"]),
                    )

                write_audit_log(
                    conn,
                    actor_type="agent",
                    actor_id=agent["id"],
                    action="AGENT_REGISTERED",
                    target_type="agent",
                    target_id=agent["id"],
                    reason=f"Registered agent {agent['name']} for owner {agent['owner_id']}",
                    metadata={"key_id": key_id, "capabilities": [c["capability"] for c in cap_list]},
                )

    if lookalike_error:
        raise lookalike_error

    result = serialize_agent_row(agent)
    result["capabilities"] = [{**c, "verified": False} for c in cap_list]
    return result
