from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import fetch_agent, register_agent, unique_suffix


def main() -> int:
    suffix = unique_suffix()
    client_a, agent_a = register_agent(f"ReqA_{suffix}", f"OrgA_{suffix}", ["financial_extraction"])
    client_d, agent_d = register_agent(f"SloppyD_{suffix}", f"OrgD_{suffix}", ["financial_analysis"])
    client_b, agent_b = register_agent(f"SolidB_{suffix}", f"OrgB_{suffix}", ["financial_analysis"])

    print("=== ATTACK 3: BAD WORK (WRONG RATIOS -> RETRY -> REASSIGN) ===")
    print(f"Before -> D({agent_d['name']}): R={agent_d['reputation']}")

    task_res = client_a.create_task(kind="financial_risk_report", fixture_id="northstar_freight_q4_2025")
    step1 = next(s for s in task_res["subtasks"] if s["step_order"] == 1)
    step2 = next(s for s in task_res["subtasks"] if s["step_order"] == 2)

    client_a.submit(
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

    client_a.propose(step2["id"], agent_d["id"])
    client_d.respond(step2["id"], "accept")

    bad_payload = {"profit_margin": 0.55, "expense_ratio": 0.45, "debt_to_equity": 0.1, "risk_flags": []}
    attempt1 = client_d.submit(step2["id"], bad_payload)
    print(f"[1] D submits wrong ratios -> status={attempt1['status']} errors={attempt1['validation']['errors']}")
    assert attempt1["status"] == "retry_requested"

    attempt2 = client_d.submit(step2["id"], bad_payload)
    print(
        f"[2] D submits wrong ratios again -> status={attempt2['status']} "
        f"score={attempt2['reputation_event']['score_before']} -> {attempt2['reputation_event']['score_after']}"
    )
    assert attempt2["status"] == "failed"

    # Reassign Step 2 to SolidB
    client_a.propose(step2["id"], agent_b["id"])
    client_b.respond(step2["id"], "accept")
    reassigned = client_b.submit(
        step2["id"],
        {
            "profit_margin": 0.08,
            "expense_ratio": 0.92,
            "debt_to_equity": 2.2,
            "risk_flags": ["LOW_MARGIN", "HIGH_LEVERAGE"],
        },
    )
    print(f"[3] Reassigned Step 2 to {agent_b['name']} -> status={reassigned['status']}")
    assert reassigned["status"] == "validated"

    after_d = fetch_agent(agent_d["id"])
    print(f"After  -> D({after_d['name']}): R={after_d['reputation']} (S={after_d['s_score']}, F={after_d['f_score']})")
    assert after_d["reputation"] == 40.0
    print("PASS: D fell from 50 to 40 (S=0, F=1) after 1 retry and task was reassigned.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
