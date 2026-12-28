from __future__ import annotations

from tests.conftest import build_signed_headers, register_test_agent
from app.config import settings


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


def test_human_pause_resume_and_terminate_mid_task(client):
    reg_a = register_test_agent(client, name="AlphaCtrl", owner_id="OrgA", capabilities=["financial_extraction"])
    reg_b = register_test_agent(client, name="BetaCtrl", owner_id="OrgB", capabilities=["financial_analysis"])
    reg_c = register_test_agent(client, name="GammaBackup", owner_id="OrgC", capabilities=["financial_analysis"])

    created = _signed(client, "POST", "/api/tasks", keys=reg_a["keys"], body={"kind": "financial_risk_report"}).json()
    step2 = next(s for s in created["subtasks"] if s["step_order"] == 2)

    _signed(client, "POST", f"/api/tasks/subtasks/{step2['id']}/propose", keys=reg_a["keys"], body={"candidate_agent_id": reg_b["body"]["agent"]["id"]})
    _signed(client, "POST", f"/api/tasks/subtasks/{step2['id']}/respond", keys=reg_b["keys"], body={"decision": "accept"})

    # Reason is mandatory
    no_reason = client.post(
        f"/api/admin/agents/{reg_b['body']['agent']['id']}/pause",
        headers={"x-operator-key": settings.operator_api_key},
        json={"reason": "   "},
    )
    assert no_reason.status_code == 400
    assert no_reason.json()["code"] == "REASON_REQUIRED"

    # Pause blocks new actions
    p_res = client.post(
        f"/api/admin/agents/{reg_b['body']['agent']['id']}/pause",
        headers={"x-operator-key": settings.operator_api_key},
        json={"reason": "Suspicious spike in requests"},
    )
    assert p_res.status_code == 200
    assert p_res.json()["status"] == "paused"

    blocked = _signed(client, "POST", "/api/agents/ping", keys=reg_b["keys"], body={})
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "AGENT_PAUSED"

    # Terminate mid-task revokes key and marks open assignment interrupted
    t_res = client.post(
        f"/api/admin/agents/{reg_b['body']['agent']['id']}/terminate",
        headers={"x-operator-key": settings.operator_api_key},
        json={"reason": "Emergency stop mid-task"},
    )
    assert t_res.status_code == 200
    t_body = t_res.json()
    assert t_body["status"] == "terminated"
    assert len(t_body["interrupted_subtasks"]) == 1
    assert t_body["interrupted_subtasks"][0]["status"] == "interrupted"

    # Terminated agent key is rejected
    revoked_ping = _signed(client, "POST", "/api/agents/ping", keys=reg_b["keys"], body={})
    assert revoked_ping.status_code == 401
    assert revoked_ping.json()["code"] == "UNKNOWN_KEY"

    # Replacement can be proposed for the interrupted subtask
    reassigned = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step2['id']}/propose",
        keys=reg_a["keys"],
        body={"candidate_agent_id": reg_c["body"]["agent"]["id"]},
    )
    assert reassigned.status_code == 200
    assert reassigned.json()["subtask"]["status"] == "proposed"
