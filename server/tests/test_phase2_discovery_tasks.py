from __future__ import annotations

import hashlib
import time
import uuid
from urllib.parse import quote

from tests.conftest import build_signed_headers, register_test_agent, sign_message
from app.db.pool import get_conn
from app.services.discovery import score_candidate
from app.services.fixtures import FINANCIAL_REPORT_FIXTURES


def test_score_candidate_math_unit():
    verified_entry, err1 = score_candidate(
        agent={
            "id": "a1",
            "name": "VerifiedBeta",
            "owner_id": "OrgB",
            "status": "active",
            "permissions": {"can_accept_tasks": True},
            "reputation": 50,
            "max_concurrent_tasks": 2,
            "active_tasks": 0,
        },
        agent_caps={"financial_analysis": {"verified": True}},
        required_capabilities=["financial_analysis"],
    )
    assert err1 is None
    assert verified_entry["score"] == 0.8  # 0.5*1.0 + 0.4*0.5 + 0.1*1.0

    self_declared_entry, err2 = score_candidate(
        agent={
            "id": "a2",
            "name": "UnverifiedBeta",
            "owner_id": "OrgC",
            "status": "active",
            "permissions": {"can_accept_tasks": True},
            "reputation": 50,
            "max_concurrent_tasks": 2,
            "active_tasks": 1,
        },
        agent_caps={"financial_analysis": {"verified": False}},
        required_capabilities=["financial_analysis"],
    )
    assert err2 is None
    assert self_declared_entry["score"] == 0.5  # 0.5*0.5 + 0.4*0.5 + 0.1*0.5

    paused_entry, err3 = score_candidate(
        agent={
            "id": "a3",
            "name": "Paused",
            "owner_id": "OrgD",
            "status": "paused",
            "permissions": {"can_accept_tasks": True},
            "reputation": 90,
        },
        agent_caps={"financial_analysis": {"verified": True}},
        required_capabilities=["financial_analysis"],
    )
    assert paused_entry is None
    assert err3 == "STATUS_PAUSED"
    assert "northstar_freight_q4_2025" in FINANCIAL_REPORT_FIXTURES


def _signed_request(client, method: str, path: str, *, keys, body=None):
    headers, raw = build_signed_headers(
        method=method,
        path=path,
        body=body,
        private_key=keys["private_key"],
        key_id=keys["key_id"],
    )
    if method == "GET":
        return client.get(path, headers=headers)
    return client.post(path, headers=headers, content=raw)


def test_discovery_ranking_and_heartbeat(client):
    reg_a = register_test_agent(client, name="AlphaOrch", owner_id="OrgA", capabilities=["financial_extraction"])
    reg_b1 = register_test_agent(client, name="BetaOne", owner_id="OrgB", capabilities=["financial_analysis"])
    reg_b2 = register_test_agent(client, name="BetaTwo", owner_id="OrgC", capabilities=["financial_analysis"])
    reg_p = register_test_agent(client, name="PausedBeta", owner_id="OrgD", capabilities=["financial_analysis"])

    with get_conn() as conn:
        with conn.transaction():
            conn.execute(
                "UPDATE agent_capabilities SET verified = TRUE WHERE agent_id = %s AND capability = 'financial_analysis'",
                (reg_b2["body"]["agent"]["id"],),
            )
            conn.execute("UPDATE agents SET status = 'paused' WHERE id = %s", (reg_p["body"]["agent"]["id"],))

    hb = _signed_request(client, "POST", "/api/agents/heartbeat", keys=reg_b1["keys"], body={"active_tasks": 1})
    assert hb.status_code == 200

    disc = _signed_request(
        client,
        "POST",
        "/api/discovery",
        keys=reg_a["keys"],
        body={"required_capabilities": ["financial_analysis"]},
    )
    assert disc.status_code == 200
    data = disc.json()
    assert len(data["ranked"]) == 2
    assert data["ranked"][0]["name"] == "BetaTwo"
    assert data["ranked"][0]["score"] == 0.8
    assert data["ranked"][1]["name"] == "BetaOne"
    assert data["ranked"][1]["score"] == 0.5
    paused = next(e for e in data["excluded"] if e["name"] == "PausedBeta")
    assert paused["reason"] == "STATUS_PAUSED"


def test_autonomous_discovery_failover_and_websockets(client):
    reg_a = register_test_agent(client, name="AlphaExtract", owner_id="OrgA", capabilities=["financial_extraction"])
    reg_b1 = register_test_agent(client, name="BusyAnalyst", owner_id="OrgB", capabilities=["financial_analysis"])
    reg_b2 = register_test_agent(client, name="ReadyAnalyst", owner_id="OrgC", capabilities=["financial_analysis"])
    reg_c = register_test_agent(client, name="GammaReport", owner_id="OrgD", capabilities=["report_writing"])

    with get_conn() as conn:
        with conn.transaction():
            conn.execute("UPDATE agents SET reputation = 75 WHERE id = %s", (reg_b1["body"]["agent"]["id"],))

    ts = str(int(time.time()))
    nonce = str(uuid.uuid4())
    empty_hash = hashlib.sha256(b"").hexdigest()
    ws_sig = sign_message(reg_b2["keys"]["private_key"], f"GET\n/ws/agents\n{empty_hash}\n{ts}\n{nonce}")

    with client.websocket_connect("/ws/dashboard") as dash_ws, client.websocket_connect(
        f"/ws/agents?key_id={reg_b2['keys']['key_id']}&timestamp={ts}&nonce={nonce}&signature={quote(ws_sig, safe='')}"
    ) as agent_ws:
        assert dash_ws.receive_json()["event"] == "connected"
        assert agent_ws.receive_json()["event"] == "connected"

        created = _signed_request(
            client,
            "POST",
            "/api/tasks",
            keys=reg_a["keys"],
            body={"kind": "financial_risk_report", "fixture_id": "northstar_freight_q4_2025"},
        )
        assert created.status_code == 201
        task = created.json()["task"]
        assert "answer_key" not in task
        subtasks = created.json()["subtasks"]
        step2 = next(s for s in subtasks if s["step_order"] == 2)
        step3 = next(s for s in subtasks if s["step_order"] == 3)

        # Discovery for step 2 -> propose to BusyAnalyst -> reject -> propose to ReadyAnalyst -> accept
        disc2 = _signed_request(
            client,
            "POST",
            "/api/discovery",
            keys=reg_a["keys"],
            body={"required_capabilities": ["financial_analysis"], "task_id": task["id"], "subtask_id": step2["id"]},
        ).json()
        assert disc2["ranked"][0]["agent_id"] == reg_b1["body"]["agent"]["id"]

        _signed_request(
            client,
            "POST",
            f"/api/tasks/subtasks/{step2['id']}/propose",
            keys=reg_a["keys"],
            body={"candidate_agent_id": disc2["ranked"][0]["agent_id"]},
        )
        rej = _signed_request(
            client,
            "POST",
            f"/api/tasks/subtasks/{step2['id']}/respond",
            keys=reg_b1["keys"],
            body={"decision": "reject", "reason": "At capacity"},
        )
        assert rej.status_code == 200
        assert rej.json()["subtask"]["status"] == "pending"

        _signed_request(
            client,
            "POST",
            f"/api/tasks/subtasks/{step2['id']}/propose",
            keys=reg_a["keys"],
            body={"candidate_agent_id": disc2["ranked"][1]["agent_id"]},
        )
        assert agent_ws.receive_json()["event"] == "subtask_proposed"

        acc2 = _signed_request(
            client,
            "POST",
            f"/api/tasks/subtasks/{step2['id']}/respond",
            keys=reg_b2["keys"],
            body={"decision": "accept"},
        )
        assert acc2.status_code == 200
        assert acc2.json()["subtask"]["status"] == "accepted"

        inbox_b = _signed_request(client, "GET", "/api/tasks/inbox/mine", keys=reg_b2["keys"]).json()
        assert inbox_b["items"][0]["upstream_ready"] is False
        assert inbox_b["items"][0]["upstream_outputs"] == {}

        # Step 3 discovery & accept
        disc3 = _signed_request(
            client,
            "POST",
            "/api/discovery",
            keys=reg_a["keys"],
            body={"required_capabilities": ["report_writing"], "task_id": task["id"], "subtask_id": step3["id"]},
        ).json()
        _signed_request(
            client,
            "POST",
            f"/api/tasks/subtasks/{step3['id']}/propose",
            keys=reg_a["keys"],
            body={"candidate_agent_id": disc3["ranked"][0]["agent_id"]},
        )
        acc3 = _signed_request(
            client,
            "POST",
            f"/api/tasks/subtasks/{step3['id']}/respond",
            keys=reg_c["keys"],
            body={"decision": "accept"},
        )
        assert acc3.json()["subtask"]["status"] == "accepted"


def test_task_message_cap_enforced(client):
    reg_a = register_test_agent(client, name="AlphaCap", owner_id="OrgA", capabilities=["financial_extraction"])
    reg_b = register_test_agent(client, name="BetaCap", owner_id="OrgB", capabilities=["financial_analysis"])

    created = _signed_request(
        client,
        "POST",
        "/api/tasks",
        keys=reg_a["keys"],
        body={"kind": "financial_risk_report", "max_messages": 1},
    ).json()
    step2 = next(s for s in created["subtasks"] if s["step_order"] == 2)

    p = _signed_request(
        client,
        "POST",
        f"/api/tasks/subtasks/{step2['id']}/propose",
        keys=reg_a["keys"],
        body={"candidate_agent_id": reg_b["body"]["agent"]["id"]},
    )
    assert p.status_code == 200

    r = _signed_request(
        client,
        "POST",
        f"/api/tasks/subtasks/{step2['id']}/respond",
        keys=reg_b["keys"],
        body={"decision": "accept"},
    )
    assert r.status_code == 429
    assert r.json()["code"] == "TASK_MESSAGE_CAP_EXCEEDED"
