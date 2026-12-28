from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdk import CollabAgent, capability

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def build_report(figures: dict, analysis: dict) -> str:
    rev = float(figures["revenue"])
    exp = float(figures["expenses"])
    prof = float(figures["profit"])
    debt = float(figures["total_debt"])
    eq = float(figures["equity"])
    margin_pct = float(analysis["profit_margin"]) * 100
    exp_pct = float(analysis["expense_ratio"]) * 100
    dte = float(analysis["debt_to_equity"])
    flags = ", ".join(analysis.get("risk_flags") or [])

    return (
        f"# Financial Risk Assessment ({figures.get('period', 'Q4 FY2025')})\n\n"
        f"- **Revenue:** ${rev:,.0f}\n"
        f"- **Expenses:** ${exp:,.0f}\n"
        f"- **Net Profit:** ${prof:,.0f}\n"
        f"- **Balance Sheet:** Total Debt ${debt:,.0f} | Equity ${eq:,.0f}\n\n"
        f"## Ratio & Risk Summary\n"
        f"- **Profit Margin:** {margin_pct:.1f}% ({analysis['profit_margin']})\n"
        f"- **Expense Ratio:** {exp_pct:.1f}% ({analysis['expense_ratio']})\n"
        f"- **Debt-to-Equity:** {dte:.2f}\n"
        f"- **Risk Flags:** {flags}\n"
    )


class AgentC(CollabAgent):
    @capability(
        name="report_writing",
        description="Writes executive financial risk reports strictly grounded in validated figures and ratios.",
    )
    def write_report(self, ctx: dict) -> tuple[dict, int]:
        figures = ctx["upstream_outputs"]["step_1"]
        analysis = ctx["upstream_outputs"]["step_2"]
        report_md, calls = self.llm.call_text(
            system_instruction="You are a financial risk report writer. Never alter or invent numbers.",
            untrusted_data={"figures": figures, "analysis": analysis},
            task_prompt=(
                "Write a concise Markdown financial risk report citing exact revenue, expenses, profit, "
                "total_debt, equity, profit_margin, expense_ratio, debt_to_equity, and all risk_flags."
            ),
            fallback_fn=lambda: build_report(figures, analysis),
        )
        return {"report_markdown": report_md}, calls


def main() -> None:
    agent = AgentC(
        name=os.getenv("AGENT_C_NAME", "ReporterGamma"),
        owner_id=os.getenv("AGENT_C_OWNER", "GammaReportsInc"),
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
