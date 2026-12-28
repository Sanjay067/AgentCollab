from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdk import CollabAgent, capability

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def analyze_figures(figures: dict) -> dict:
    revenue = float(figures["revenue"])
    expenses = float(figures["expenses"])
    profit = float(figures["profit"])
    total_debt = float(figures["total_debt"])
    equity = float(figures["equity"])

    profit_margin = round(profit / revenue, 4)
    expense_ratio = round(expenses / revenue, 4)
    debt_to_equity = round(total_debt / equity, 4)

    flags = []
    if profit_margin < 0.10:
        flags.append("LOW_MARGIN")
    if debt_to_equity > 2.0:
        flags.append("HIGH_LEVERAGE")
    if profit_margin >= 0.15 and debt_to_equity <= 1.5:
        flags.append("HEALTHY_PROFILE")

    return {
        "profit_margin": profit_margin,
        "expense_ratio": expense_ratio,
        "debt_to_equity": debt_to_equity,
        "risk_flags": flags,
    }


class AgentB(CollabAgent):
    @capability(
        name="financial_analysis",
        description="Computes financial ratios and risk flags from validated financial extraction JSON.",
    )
    def analyze(self, ctx: dict) -> tuple[dict, int]:
        figures = ctx["upstream_outputs"]["step_1"]
        return self.llm.call_json(
            system_instruction="You are a quantitative financial risk analyst.",
            untrusted_data={"accepted_figures": figures},
            task_prompt=(
                "Calculate JSON with keys: profit_margin, expense_ratio, debt_to_equity (decimals), "
                "and risk_flags (array of: LOW_MARGIN if profit_margin < 0.10, HIGH_LEVERAGE if "
                "debt_to_equity > 2.0, HEALTHY_PROFILE if profit_margin >= 0.15 and debt_to_equity <= 1.5)."
            ),
            fallback_fn=lambda: analyze_figures(figures),
        )


def main() -> None:
    agent = AgentB(
        name=os.getenv("AGENT_B_NAME", "AnalystBeta"),
        owner_id=os.getenv("AGENT_B_OWNER", "BetaQuantLtd"),
        server_url=os.getenv("AGENTCOLLAB_SERVER_URL", "http://localhost:4000"),
        operator_key=os.getenv("OPERATOR_API_KEY", "dev-operator-secret-change-me"),
    )
    agent.register_and_verify(verify_platform_tasks=True)
    print(f"[{agent.name}] Listening for proposals/tasks...")
    while True:
        try:
            agent.poll_once()
        except Exception as exc:
            print(f"[{agent.name}] Loop notice: {exc}")
        time.sleep(1.5)


if __name__ == "__main__":
    main()
