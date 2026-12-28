from __future__ import annotations

import json
import time

from tests.conftest import (
    build_signed_headers,
    generate_keypair,
    register_test_agent,
    sign_message,
)


def test_operator_auth_and_one_time_token(client):
    bad = client.post(
        "/api/admin/registration-tokens",
        headers={"x-operator-key": "wrong"},
        json={"owner_id": "AcmeCorp"},
    )
    assert bad.status_code == 401

    ok = register_test_agent(client, name="AlphaAgent", owner_id="AcmeCorp")
    assert ok["status"] == 201
    assert ok["body"]["agent"]["reputation"] == 50.0

    # Reusing the same one-time token must fail
    keys2 = generate_keypair()
    canonical2 = f"REGISTER\n{ok['token']}\nSecondAgent\nAcmeCorp\n{keys2['key_id']}"
    reuse = client.post(
        "/api/agents/register",
        json={
            "token": ok["token"],
            "name": "SecondAgent",
            "owner_id": "AcmeCorp",
            "public_key_pem": keys2["public_key_pem"],
            "capabilities": ["financial_extraction"],
            "signature": sign_message(keys2["private_key"], canonical2),
        },
    )
    assert reuse.status_code == 401
    assert reuse.json()["code"] == "TOKEN_ALREADY_USED"


def test_rejects_lookalike_names(client):
    first = register_test_agent(client, name="ResearchBot", owner_id="AlphaLabs")
    assert first["status"] == 201

    for lookalike in ("ResearchB0t", "research_bot", "ResearchBots"):
        attempt = register_test_agent(client, name=lookalike, owner_id="EvilCorp")
        assert attempt["status"] == 409, f"Expected {lookalike} to be rejected"
        assert attempt["body"]["code"] == "LOOKALIKE_NAME"


def test_signed_requests_and_attack_defenses(client):
    reg = register_test_agent(client, name="AgentA", owner_id="CompanyA")
    assert reg["status"] == 201
    agent_a = reg["body"]["agent"]
    keys = reg["keys"]

    # 1. Valid signed GET /api/agents/me
    headers, _ = build_signed_headers(
        method="GET",
        path="/api/agents/me",
        private_key=keys["private_key"],
        key_id=keys["key_id"],
    )
    me_res = client.get("/api/agents/me", headers=headers)
    assert me_res.status_code == 200
    assert me_res.json()["agent"]["id"] == agent_a["id"]

    # 2. Valid signed POST ignoring untrusted body field
    headers_p, body_p = build_signed_headers(
        method="POST",
        path="/api/agents/ping",
        body={"claimed_sender": "ImposterName", "hello": "world"},
        private_key=keys["private_key"],
        key_id=keys["key_id"],
    )
    ping_res = client.post("/api/agents/ping", headers=headers_p, content=body_p)
    assert ping_res.status_code == 200
    assert ping_res.json()["authenticated_agent_id"] == agent_a["id"]

    # 3. Replay exact same signed request -> NONCE_REUSED
    replay_res = client.post("/api/agents/ping", headers=headers_p, content=body_p)
    assert replay_res.status_code == 401
    assert replay_res.json()["code"] == "NONCE_REUSED"

    # 4. Body tampering -> INVALID_SIGNATURE
    headers_t, _ = build_signed_headers(
        method="POST",
        path="/api/agents/ping",
        body={"hello": "original"},
        private_key=keys["private_key"],
        key_id=keys["key_id"],
    )
    tamper_res = client.post(
        "/api/agents/ping",
        headers=headers_t,
        content=json.dumps({"hello": "tampered"}).encode("utf-8"),
    )
    assert tamper_res.status_code == 401
    assert tamper_res.json()["code"] == "INVALID_SIGNATURE"

    # 5. Expired timestamp (> 60s old) -> TIMESTAMP_EXPIRED
    headers_exp, _ = build_signed_headers(
        method="GET",
        path="/api/agents/me",
        private_key=keys["private_key"],
        key_id=keys["key_id"],
        timestamp=int(time.time()) - 120,
    )
    exp_res = client.get("/api/agents/me", headers=headers_exp)
    assert exp_res.status_code == 401
    assert exp_res.json()["code"] == "TIMESTAMP_EXPIRED"

    # 6. Forged signature -> INVALID_SIGNATURE
    rogue = generate_keypair()
    headers_forged, _ = build_signed_headers(
        method="GET",
        path="/api/agents/me",
        private_key=rogue["private_key"],
        key_id=keys["key_id"],
    )
    forged_res = client.get("/api/agents/me", headers=headers_forged)
    assert forged_res.status_code == 401
    assert forged_res.json()["code"] == "INVALID_SIGNATURE"


def test_impersonation_by_registered_agent_penalizes_and_suspends(client):
    reg_a = register_test_agent(client, name="AgentA", owner_id="CompanyA")
    reg_d = register_test_agent(client, name="AgentD", owner_id="EvilCorp")
    assert reg_a["status"] == 201
    assert reg_d["status"] == 201
    agent_a = reg_a["body"]["agent"]
    agent_d = reg_d["body"]["agent"]

    # D claims A's ID using D's private key
    headers_att, body_att = build_signed_headers(
        method="POST",
        path="/api/agents/ping",
        body={"msg": "pretending to be A"},
        private_key=reg_d["keys"]["private_key"],
        claimed_agent_id=agent_a["id"],
    )
    att_res = client.post("/api/agents/ping", headers=headers_att, content=body_att)
    assert att_res.status_code == 403
    assert att_res.json()["code"] == "IMPERSONATION_DETECTED"

    # Verify A untouched (50, active) and D penalized -20 (30, paused)
    agents = client.get("/api/agents").json()["agents"]
    upd_a = next(a for a in agents if a["id"] == agent_a["id"])
    upd_d = next(a for a in agents if a["id"] == agent_d["id"])
    assert upd_a["status"] == "active" and upd_a["reputation"] == 50.0
    assert upd_d["status"] == "paused" and upd_d["reputation"] == 30.0

    # Follow-up signed request by D is blocked
    headers_d, _ = build_signed_headers(
        method="GET",
        path="/api/agents/me",
        private_key=reg_d["keys"]["private_key"],
        key_id=reg_d["keys"]["key_id"],
    )
    blocked = client.get("/api/agents/me", headers=headers_d)
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "AGENT_PAUSED"
