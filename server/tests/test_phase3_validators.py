from __future__ import annotations

from tests.conftest import build_signed_headers, register_test_agent
from app.services.validators import validate_analysis, validate_extraction, validate_report


def test_validators_unit():
    answer_key = {
        "revenue": 12500000,
        "expenses": 11500000,
        "profit": 1000000,
        "total_debt": 6600000,
        "equity": 3000000,
        "currency": "USD",
        "period": "Q4 FY2025",
    }
    good_ext = validate_extraction(answer_key, answer_key)
    assert good_ext["valid"] is True

    bad_ext = validate_extraction({**answer_key, "profit": 999999}, answer_key)
    assert bad_ext["valid"] is False

    good_ana = validate_analysis(
        {
            "profit_margin": 0.08,
            "expense_ratio": 0.92,
            "debt_to_equity": 2.2,
            "risk_flags": ["LOW_MARGIN", "HIGH_LEVERAGE"],
        },
        good_ext["normalized"],
    )
    assert good_ana["valid"] is True

    bad_rep = validate_report(
        {
            "report_markdown": "Northstar Freight had $99,999,999 revenue and $11,500,000 expenses and $1,000,000 profit (8.0% margin, 92.0% expense ratio, 2.20 D/E). LOW_MARGIN, HIGH_LEVERAGE."
        },
        good_ext["normalized"],
        good_ana["normalized"],
    )
    assert bad_rep["valid"] is False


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


def test_platform_verification_and_three_agent_workflow(client):
    reg_a = register_test_agent(client, name="ExtractorAlpha", owner_id="CompanyA", capabilities=["financial_extraction"])
    reg_b = register_test_agent(client, name="AnalystBeta", owner_id="CompanyB", capabilities=["financial_analysis"])
    reg_c = register_test_agent(client, name="ReporterGamma", owner_id="CompanyC", capabilities=["report_writing"])

    # Platform verification for A, B, C -> R moves 50 -> 60 and capabilities become verified
    pt_a = _signed(client, "POST", "/api/tasks", keys=reg_a["keys"], body={"kind": "platform_test", "capability": "financial_extraction"}).json()
    res_a = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{pt_a['subtasks'][0]['id']}/submit",
        keys=reg_a["keys"],
        body={
            "output": {
                "revenue": 4000000,
                "expenses": 3200000,
                "profit": 800000,
                "total_debt": 1500000,
                "equity": 2000000,
                "currency": "USD",
                "period": "Q3 FY2025",
            },
            "llm_calls_used": 1,
        },
    )
    assert res_a.status_code == 200
    assert res_a.json()["reputation_event"]["score_after"] == 60.0

    pt_b = _signed(client, "POST", "/api/tasks", keys=reg_b["keys"], body={"kind": "platform_test", "capability": "financial_analysis"}).json()
    _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{pt_b['subtasks'][0]['id']}/submit",
        keys=reg_b["keys"],
        body={
            "output": {
                "profit_margin": 0.08,
                "expense_ratio": 0.92,
                "debt_to_equity": 2.5,
                "risk_flags": ["LOW_MARGIN", "HIGH_LEVERAGE"],
            }
        },
    )

    pt_c = _signed(client, "POST", "/api/tasks", keys=reg_c["keys"], body={"kind": "platform_test", "capability": "report_writing"}).json()
    _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{pt_c['subtasks'][0]['id']}/submit",
        keys=reg_c["keys"],
        body={
            "output": {
                "report_markdown": "Executive Summary: Revenue $2,000,000, Expenses $1,500,000, Net Profit $500,000 (25.0% margin, 75.0% expense ratio, 0.50 D/E). Status: HEALTHY_PROFILE."
            }
        },
    )

    for ag in client.get("/api/agents").json()["agents"]:
        assert ag["reputation"] == 60.0
        assert ag["capabilities"][0]["verified"] is True

    # Full 3-agent financial task
    fin = _signed(
        client,
        "POST",
        "/api/tasks",
        keys=reg_a["keys"],
        body={"kind": "financial_risk_report", "fixture_id": "northstar_freight_q4_2025"},
    ).json()
    step1 = next(s for s in fin["subtasks"] if s["step_order"] == 1)
    step2 = next(s for s in fin["subtasks"] if s["step_order"] == 2)
    step3 = next(s for s in fin["subtasks"] if s["step_order"] == 3)

    _signed(client, "POST", f"/api/tasks/subtasks/{step2['id']}/propose", keys=reg_a["keys"], body={"candidate_agent_id": reg_b["body"]["agent"]["id"]})
    _signed(client, "POST", f"/api/tasks/subtasks/{step2['id']}/respond", keys=reg_b["keys"], body={"decision": "accept"})
    _signed(client, "POST", f"/api/tasks/subtasks/{step3['id']}/propose", keys=reg_a["keys"], body={"candidate_agent_id": reg_c["body"]["agent"]["id"]})
    _signed(client, "POST", f"/api/tasks/subtasks/{step3['id']}/respond", keys=reg_c["keys"], body={"decision": "accept"})

    # Step 2 blocked from submitting before Step 1 is validated
    premature = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step2['id']}/submit",
        keys=reg_b["keys"],
        body={"output": {"profit_margin": 0.08, "expense_ratio": 0.92, "debt_to_equity": 2.2, "risk_flags": ["LOW_MARGIN", "HIGH_LEVERAGE"]}},
    )
    assert premature.status_code == 409
    assert premature.json()["code"] == "UPSTREAM_NOT_VALIDATED"

    # Step 1 submit -> validated
    s1 = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step1['id']}/submit",
        keys=reg_a["keys"],
        body={
            "output": {
                "revenue": 12500000,
                "expenses": 11500000,
                "profit": 1000000,
                "total_debt": 6600000,
                "equity": 3000000,
                "currency": "USD",
                "period": "Q4 FY2025",
            },
            "llm_calls_used": 1,
        },
    )
    assert s1.json()["status"] == "validated"

    # B reads Step 1 accepted output & submits Step 2
    inbox_b = _signed(client, "GET", "/api/tasks/inbox/mine", keys=reg_b["keys"]).json()
    assert inbox_b["items"][0]["upstream_ready"] is True
    assert inbox_b["items"][0]["upstream_outputs"]["step_1"]["revenue"] == 12500000

    s2 = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step2['id']}/submit",
        keys=reg_b["keys"],
        body={
            "output": {
                "profit_margin": 0.08,
                "expense_ratio": 0.92,
                "debt_to_equity": 2.2,
                "risk_flags": ["LOW_MARGIN", "HIGH_LEVERAGE"],
            },
            "llm_calls_used": 1,
        },
    )
    assert s2.json()["status"] == "validated"

    # C reads Steps 1 & 2 accepted outputs & submits Step 3
    s3 = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step3['id']}/submit",
        keys=reg_c["keys"],
        body={
            "output": {
                "report_markdown": "# Northstar Freight Q4 FY2025 Risk Report\nRevenue $12,500,000, Expenses $11,500,000, Net Profit $1,000,000. Ratios: profit margin 8.0%, expense ratio 92.0%, debt-to-equity 2.20. Flags: LOW_MARGIN, HIGH_LEVERAGE."
            },
            "llm_calls_used": 1,
        },
    )
    assert s3.json()["status"] == "validated"
    assert s3.json()["task_completed"] is True


def test_retry_then_fail_drops_50_to_40_and_reassigns(client):
    reg_a = register_test_agent(client, name="AlphaReq", owner_id="CompanyA", capabilities=["financial_extraction"])
    reg_d = register_test_agent(client, name="BadWorkerD", owner_id="CompanyD", capabilities=["financial_analysis"])
    reg_b = register_test_agent(client, name="GoodWorkerB", owner_id="CompanyB", capabilities=["financial_analysis"])

    fin = _signed(client, "POST", "/api/tasks", keys=reg_a["keys"], body={"kind": "financial_risk_report"}).json()
    step1 = next(s for s in fin["subtasks"] if s["step_order"] == 1)
    step2 = next(s for s in fin["subtasks"] if s["step_order"] == 2)

    _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step1['id']}/submit",
        keys=reg_a["keys"],
        body={
            "output": {
                "revenue": 12500000,
                "expenses": 11500000,
                "profit": 1000000,
                "total_debt": 6600000,
                "equity": 3000000,
                "currency": "USD",
                "period": "Q4 FY2025",
            }
        },
    )

    _signed(client, "POST", f"/api/tasks/subtasks/{step2['id']}/propose", keys=reg_a["keys"], body={"candidate_agent_id": reg_d["body"]["agent"]["id"]})
    _signed(client, "POST", f"/api/tasks/subtasks/{step2['id']}/respond", keys=reg_d["keys"], body={"decision": "accept"})

    bad1 = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step2['id']}/submit",
        keys=reg_d["keys"],
        body={"output": {"profit_margin": 0.5, "expense_ratio": 0.5, "debt_to_equity": 0.1, "risk_flags": []}},
    )
    assert bad1.json()["status"] == "retry_requested"

    bad2 = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step2['id']}/submit",
        keys=reg_d["keys"],
        body={"output": {"profit_margin": 0.45, "expense_ratio": 0.55, "debt_to_equity": 0.2, "risk_flags": []}},
    )
    assert bad2.json()["status"] == "failed"
    assert bad2.json()["reputation_event"]["score_before"] == 50.0
    assert bad2.json()["reputation_event"]["score_after"] == 40.0

    # Reassign Step 2 to GoodWorkerB
    re_p = _signed(client, "POST", f"/api/tasks/subtasks/{step2['id']}/propose", keys=reg_a["keys"], body={"candidate_agent_id": reg_b["body"]["agent"]["id"]})
    assert re_p.status_code == 200
    _signed(client, "POST", f"/api/tasks/subtasks/{step2['id']}/respond", keys=reg_b["keys"], body={"decision": "accept"})
    fixed = _signed(
        client,
        "POST",
        f"/api/tasks/subtasks/{step2['id']}/submit",
        keys=reg_b["keys"],
        body={
            "output": {
                "profit_margin": 0.08,
                "expense_ratio": 0.92,
                "debt_to_equity": 2.2,
                "risk_flags": ["LOW_MARGIN", "HIGH_LEVERAGE"],
            }
        },
    )
    assert fixed.json()["status"] == "validated"
