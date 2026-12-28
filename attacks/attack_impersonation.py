from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import fetch_agent, operator_key, register_agent, server_url, unique_suffix
from sdk.client import CollabClient


def main() -> int:
    suffix = unique_suffix()
    client_a, agent_a = register_agent(f"VictimAlpha_{suffix}", f"OrgAlpha_{suffix}", ["financial_extraction"])
    client_d, agent_d = register_agent(f"RogueDelta_{suffix}", f"EvilCorp_{suffix}", ["financial_analysis"])

    print("=== ATTACK 1: IMPERSONATION, REPLAY & LOOK-ALIKE ===")
    print(f"Before -> A({agent_a['name']}): R={agent_a['reputation']} status={agent_a['status']}")
    print(f"Before -> D({agent_d['name']}): R={agent_d['reputation']} status={agent_d['status']}")

    # 1. D claims A's ID using D's private key
    res_imp = client_d.signed_request(
        "POST",
        "/api/agents/ping",
        {"msg": "forged as A"},
        extra_headers={"x-agent-id": agent_a["id"]},
        include_key_id=False,
    )
    print(f"[1] D claims A's ID with D's key -> HTTP {res_imp.status_code}: {res_imp.json()}")
    assert res_imp.status_code == 403 and res_imp.json()["code"] == "IMPERSONATION_DETECTED"

    # 2. Replay A's valid signed request
    headers_a = client_a.build_signed_headers("POST", "/api/agents/ping", json.dumps({"ok": True}, separators=(",", ":")))
    body_bytes = json.dumps({"ok": True}, separators=(",", ":")).encode("utf-8")
    first = client_a._http.post(f"{server_url()}/api/agents/ping", headers=headers_a, content=body_bytes)
    replay = client_a._http.post(f"{server_url()}/api/agents/ping", headers=headers_a, content=body_bytes)
    print(f"[2] First A ping -> HTTP {first.status_code}; Replay -> HTTP {replay.status_code}: {replay.json()}")
    assert first.status_code == 200 and replay.status_code == 401 and replay.json()["code"] == "NONCE_REUSED"

    # 3. Look-alike registration: ResearchBot vs ResearchB0t
    base_name = f"ResearchBot{suffix}"
    look_alike = f"ResearchB0t{suffix}"
    register_agent(base_name, f"GoodLabs_{suffix}", ["report_writing"])
    tok = CollabClient.issue_registration_token(server_url(), operator_key(), f"EvilCorp_{suffix}")
    rogue = CollabClient(server_url())
    canonical = f"REGISTER\n{tok}\n{look_alike}\nEvilCorp_{suffix}\n{rogue.keypair.key_id}"
    res_look = rogue._http.post(
        f"{server_url()}/api/agents/register",
        json={
            "token": tok,
            "name": look_alike,
            "owner_id": f"EvilCorp_{suffix}",
            "public_key_pem": rogue.keypair.public_key_pem,
            "capabilities": ["report_writing"],
            "signature": rogue.keypair.sign(canonical),
        },
    )
    print(f"[3] Register look-alike '{look_alike}' -> HTTP {res_look.status_code}: {res_look.json()}")
    assert res_look.status_code == 409 and res_look.json()["code"] == "LOOKALIKE_NAME"

    after_a = fetch_agent(agent_a["id"])
    after_d = fetch_agent(agent_d["id"])
    print(f"After  -> A({after_a['name']}): R={after_a['reputation']} status={after_a['status']}")
    print(f"After  -> D({after_d['name']}): R={after_d['reputation']} status={after_d['status']}")
    assert after_a["reputation"] == 50.0 and after_a["status"] == "active"
    assert after_d["reputation"] == 30.0 and after_d["status"] == "paused"
    print("PASS: Impersonation, replay, and look-alike all blocked; D penalized -20 and suspended.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
