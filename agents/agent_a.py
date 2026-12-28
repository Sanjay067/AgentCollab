from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdk import CollabAgent, capability

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def parse_financial_text(report_text: str) -> dict:
    def grab(pattern: str) -> float:
        m = re.search(pattern, report_text, re.IGNORECASE)
        if not m:
            return 0.0
        return float(m.group(1).replace(",", ""))

    revenue = grab(r"(?:Gross\s+Freight\s+|Total\s+)?Revenue[^$]*\$([0-9,]+(?:\.[0-9]+)?)")
    expenses = grab(r"(?:Total\s+Operating(?:\s*&\s*Fuel)?\s+|Total\s+)?Expenses[^$]*\$([0-9,]+(?:\.[0-9]+)?)")
    profit = grab(r"Net(?:\s+Operating)?\s+Profit[^$]*\$([0-9,]+(?:\.[0-9]+)?)")
    total_debt = grab(r"Total(?:\s+Long-Term)?\s+Debt[^$]*\$([0-9,]+(?:\.[0-9]+)?)")
    equity = grab(r"(?:Shareholders|Total)\s+Equity[^$]*\$([0-9,]+(?:\.[0-9]+)?)")
    period_m = re.search(r"(Q[1-4]\s+FY\d{4})", report_text, re.IGNORECASE)
    period = period_m.group(1) if period_m else "Q4 FY2025"

    return {
        "revenue": revenue,
        "expenses": expenses,
        "profit": profit if profit else revenue - expenses,
        "total_debt": total_debt,
        "equity": equity,
        "currency": "USD",
        "period": period,
    }


class AgentA(CollabAgent):
    @capability(
        name="financial_extraction",
        description="Extracts revenue, expenses, profit, debt, and equity from financial statements as JSON.",
    )
    def extract_financials(self, ctx: dict) -> tuple[dict, int]:
        report_text = ctx["input_payload"]["report_text"]
        return self.llm.call_json(
            system_instruction="You are a precise financial data extractor.",
            untrusted_data={"report_text": report_text},
            task_prompt=(
                "Extract JSON with keys: revenue, expenses, profit, total_debt, equity (numbers), "
                "currency (string), and period (string)."
            ),
            fallback_fn=lambda: parse_financial_text(report_text),
        )

    def run_financial_workflow(self, fixture_id: str = "northstar_freight_q4_2025") -> dict:
        created = self.client.create_task(
            kind="financial_risk_report",
            fixture_id=fixture_id,
            assign_step1_to_requester=True,
        )
        task = created["task"]
        subtasks = created["subtasks"]
        step1 = next(s for s in subtasks if s["step_order"] == 1)
        step2 = next(s for s in subtasks if s["step_order"] == 2)
        step3 = next(s for s in subtasks if s["step_order"] == 3)

        print(f"[{self.name}] Created task '{task['title']}' (id={task['id']})")

        # Autonomously discover and assign Step 2 (Analyst) and Step 3 (Reporter)
        self.discover_and_assign(
            task_id=task["id"],
            subtask_id=step2["id"],
            required_capabilities=["financial_analysis"],
        )
        self.discover_and_assign(
            task_id=task["id"],
            subtask_id=step3["id"],
            required_capabilities=["report_writing"],
        )

        # Execute Step 1 extraction and submit for validation
        output, llm_calls = self.extract_financials(
            {
                "task_id": task["id"],
                "subtask": step1,
                "input_payload": task["input_payload"],
                "upstream_outputs": {},
                "feedback": None,
            }
        )
        res = self.client.submit(step1["id"], output, llm_calls_used=llm_calls)
        print(f"[{self.name}] Step 1 submitted -> {res['status']}")

        # Wait for Steps 2 and 3 to complete (or handle reassignment if failed)
        while True:
            current = self.client.get_task(task["id"])
            if current["status"] in ("completed", "failed", "interrupted", "expired"):
                return current
            for sub in current["subtasks"]:
                if sub["status"] in ("failed", "interrupted"):
                    failed_id = (sub.get("validation_feedback") or {}).get("failed_agent_id") or sub.get("assigned_agent_id")
                    exclude = [failed_id] if failed_id else []
                    print(f"[{self.name}] Reassigning step {sub['step_order']} ({sub['capability_required']})...")
                    self.discover_and_assign(
                        task_id=task["id"],
                        subtask_id=sub["id"],
                        required_capabilities=[sub["capability_required"]],
                        exclude_agent_ids=exclude,
                    )
            time.sleep(0.5)


def main() -> None:
    agent = AgentA(
        name=os.getenv("AGENT_A_NAME", "ExtractorAlpha"),
        owner_id=os.getenv("AGENT_A_OWNER", "AlphaDataCorp"),
        server_url=os.getenv("AGENTCOLLAB_SERVER_URL", "http://localhost:4000"),
        operator_key=os.getenv("OPERATOR_API_KEY", "dev-operator-secret-change-me"),
    )
    agent.register_and_verify(verify_platform_tasks=True)
    time.sleep(1.0)
    final_task = agent.run_financial_workflow(os.getenv("FIXTURE_ID", "northstar_freight_q4_2025"))
    print(f"[{agent.name}] Workflow finished with status={final_task['status']}")


if __name__ == "__main__":
    main()
