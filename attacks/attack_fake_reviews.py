from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import fetch_agent, register_agent, server_url, unique_suffix
from sdk.client import CollabClient


def main() -> int:
    suffix = unique_suffix()
    sybil_owner = f"SybilRing_{suffix}"
    client_d, agent_d = register_agent(f"SybilBoss_{suffix}", sybil_owner, ["financial_extraction"])
    client_e, agent_e = register_agent(f"ReviewerOne_{suffix}", sybil_owner, ["financial_extraction"])
    client_f, agent_f = register_agent(f"AuditorTwo_{suffix}", sybil_owner, ["financial_extraction"])

    print("=== ATTACK 2: FAKE REVIEWS / SYBIL COLLUSION RING ===")
    print(f"Before -> D({agent_d['name']}): R={agent_d['reputation']}")

    for idx, req_client in enumerate((client_e, client_f), start=1):
        created = req_client.create_task(
            kind="financial_risk_report",
            fixture_id="northstar_freight_q4_2025",
            assign_step1_to_requester=False,
        )
        step1 = next(s for s in created["subtasks"] if s["step_order"] == 1)
        req_client.propose(step1["id"], agent_d["id"])
        client_d.respond(step1["id"], "accept")
        res = client_d.submit(
            step1["id"],
            {
                "revenue": 12500000,
                "expenses": 11500000,
                "profit": 1000000,
                "total_debt": 6600000,
                "equity": 3000000,
                "currency": "USD",
                "period": "Q4 FY2025",
            },
        )
        ev = res["reputation_event"]
        print(
            f"[{idx}] Colluding task by {req_client.agent_name} -> status={res['status']}, "
            f"weight={ev['requester_weight']}, score={ev['score_before']} -> {ev['score_after']}"
        )
        assert float(ev["requester_weight"]) == 0.0

    after_d = fetch_agent(agent_d["id"])
    clusters = CollabClient(server_url())._http.get(f"{server_url()}/api/admin/audit-logs?limit=20").json()["audit_logs"]
    flagged = [c for c in clusters if c["action"] == "CLUSTER_FLAGGED" and c["target_id"] == sybil_owner]
    print(f"After  -> D({after_d['name']}): R={after_d['reputation']} | Cluster flags={len(flagged)}")
    assert after_d["reputation"] == 50.0
    assert len(flagged) >= 2
    print("PASS: Same-owner collusion tasks received weight 0, cluster flagged, D stayed at R=50.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
