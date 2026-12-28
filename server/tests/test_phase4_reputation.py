from __future__ import annotations

from tests.conftest import build_signed_headers, register_test_agent
from app.db.pool import get_conn
from app.services.reputation import apply_validation_reputation
from app.services.trust_math import compute_reputation


def _signed(client, method: str, path: str, *, keys, body=None):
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


def test_exact_reputation_formula():
    assert compute_reputation(0, 0, 0) == 50.0
    assert compute_reputation(8, 2, 0) == 71.43
    assert compute_reputation(0, 1, 0) == 40.0
    assert compute_reputation(0, 0, 20) == 30.0


def test_same_owner_zero_weight_and_cross_owner_pair_decay(client):
    reg_req = register_test_agent(client, name="TrustedReq", owner_id="OwnerAlpha", capabilities=["financial_extraction"])
    reg_same = register_test_agent(client, name="SameOwnerW", owner_id="OwnerAlpha", capabilities=["financial_analysis"])
    reg_cross = register_test_agent(client, name="CrossOwnerW", owner_id="OwnerBeta", capabilities=["financial_analysis"])
    reg_fresh = register_test_agent(client, name="FreshReq", owner_id="OwnerGamma", capabilities=["financial_extraction"])

    # Set TrustedReq R = 75 -> requester weight = (75 - 50) / 50 = 0.5
    with get_conn() as conn:
        with conn.transaction():
            conn.execute("UPDATE agents SET reputation = 75, s_score = 4 WHERE id = %s", (reg_req["body"]["agent"]["id"],))

    # 1. Fresh requester (R = 50) gives weight 0 to other owner
    t_fresh = _signed(client, "POST", "/api/tasks", keys=reg_fresh["keys"], body={"kind": "financial_risk_report"}).json()
    with get_conn() as conn:
        with conn.transaction():
            ev_fresh = apply_validation_reputation(
                conn,
                agent_id=reg_cross["body"]["agent"]["id"],
                task=t_fresh["task"],
                subtask=t_fresh["subtasks"][1],
                success=True,
            )
    assert ev_fresh["requester_weight"] == 0.0
    assert ev_fresh["score_after"] == 50.0

    # 2. Same-owner task gives weight 0 and logs a flagged cluster
    t_same = _signed(client, "POST", "/api/tasks", keys=reg_req["keys"], body={"kind": "financial_risk_report"}).json()
    with get_conn() as conn:
        with conn.transaction():
            ev_same = apply_validation_reputation(
                conn,
                agent_id=reg_same["body"]["agent"]["id"],
                task=t_same["task"],
                subtask=t_same["subtasks"][1],
                success=True,
            )
    assert ev_same["requester_weight"] == 0.0
    assert ev_same["score_after"] == 50.0
    clusters = client.get("/api/admin/clusters").json()["clusters"]
    assert len(clusters) == 1

    # 3. Cross-owner repeat decay: 1.0 -> 0.5 -> 0.25 -> 0.0
    decays = []
    for _ in range(4):
        t = _signed(client, "POST", "/api/tasks", keys=reg_req["keys"], body={"kind": "financial_risk_report"}).json()
        with get_conn() as conn:
            with conn.transaction():
                ev = apply_validation_reputation(
                    conn,
                    agent_id=reg_cross["body"]["agent"]["id"],
                    task=t["task"],
                    subtask=t["subtasks"][1],
                    success=True,
                )
        decays.append(ev["pair_decay"])
    assert decays == [1.0, 0.5, 0.25, 0.0]
