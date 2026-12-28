from __future__ import annotations

import base64
import hashlib
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

SERVER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER_DIR))

from app.config import settings
from app.db.migrate import run_migrations
from app.db.pool import close_pool, configure_pool, get_conn
from app.main import app


def _ensure_test_db() -> None:
    target_url = settings.test_database_url or settings.database_url
    if not target_url:
        pytest.skip("Set DATABASE_URL (or TEST_DATABASE_URL) in .env to run DB-backed tests.")

    if settings.test_database_url:
        configure_pool(database_url=settings.test_database_url)
    else:
        # Isolate tests into a dedicated schema so cloud `public` tables are never truncated
        configure_pool(database_url=settings.database_url, schema="agentcollab_test")
        with get_conn() as conn:
            with conn.transaction():
                conn.execute("CREATE SCHEMA IF NOT EXISTS agentcollab_test")


def reset_db() -> None:
    with get_conn() as conn:
        with conn.transaction():
            conn.execute(
                """
                TRUNCATE TABLE
                  disputes,
                  flagged_clusters,
                  reputation_events,
                  discovery_logs,
                  subtasks,
                  tasks,
                  used_nonces,
                  agent_capabilities,
                  agents,
                  registration_tokens,
                  audit_logs
                RESTART IDENTITY CASCADE
                """
            )


@pytest.fixture(scope="session")
def client() -> TestClient:
    _ensure_test_db()
    run_migrations()
    with TestClient(app) as c:
        yield c
    close_pool()


@pytest.fixture(autouse=True)
def clean_db(request: pytest.FixtureRequest) -> None:
    if "client" in request.fixturenames:
        reset_db()


def generate_keypair() -> dict[str, Any]:
    priv = Ed25519PrivateKey.generate()
    pub_der = priv.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    pub_pem = (
        priv.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    key_id = hashlib.sha256(pub_der).hexdigest()
    return {"private_key": priv, "public_key_pem": pub_pem, "key_id": key_id}


def sign_message(private_key: Ed25519PrivateKey, message: str) -> str:
    return base64.b64encode(private_key.sign(message.encode("utf-8"))).decode("ascii")


def build_signed_headers(
    *,
    method: str,
    path: str,
    body: Any = None,
    private_key: Ed25519PrivateKey,
    key_id: str | None = None,
    timestamp: int | None = None,
    nonce: str | None = None,
    claimed_agent_id: str | None = None,
) -> tuple[dict[str, str], bytes]:
    raw_body = b"" if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
    body_hash = hashlib.sha256(raw_body).hexdigest()
    ts = str(timestamp if timestamp is not None else int(time.time()))
    n = nonce or str(uuid.uuid4())
    canonical = f"{method.upper()}\n{path}\n{body_hash}\n{ts}\n{n}"
    headers = {
        "content-type": "application/json",
        "x-timestamp": ts,
        "x-nonce": n,
        "x-signature": sign_message(private_key, canonical),
    }
    if key_id:
        headers["x-key-id"] = key_id
    if claimed_agent_id:
        headers["x-agent-id"] = claimed_agent_id
    return headers, raw_body


def register_test_agent(
    client: TestClient,
    *,
    name: str,
    owner_id: str,
    capabilities: list[str] | None = None,
) -> dict[str, Any]:
    tok_res = client.post(
        "/api/admin/registration-tokens",
        headers={"x-operator-key": settings.operator_api_key},
        json={"owner_id": owner_id},
    )
    assert tok_res.status_code == 201, tok_res.text
    token = tok_res.json()["token"]
    keys = generate_keypair()
    canonical = f"REGISTER\n{token}\n{name}\n{owner_id}\n{keys['key_id']}"
    reg_res = client.post(
        "/api/agents/register",
        json={
            "token": token,
            "name": name,
            "owner_id": owner_id,
            "public_key_pem": keys["public_key_pem"],
            "capabilities": capabilities or ["financial_extraction"],
            "signature": sign_message(keys["private_key"], canonical),
        },
    )
    return {"status": reg_res.status_code, "body": reg_res.json(), "keys": keys, "token": token}
