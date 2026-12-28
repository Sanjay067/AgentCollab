from __future__ import annotations

PLATFORM_TEST_FIXTURES = {
    "financial_extraction": {
        "title": "Platform Verification: Financial Extraction",
        "input_payload": {
            "instruction": "Extract revenue, expenses, profit, total_debt, equity, currency, and period as JSON.",
            "report_text": (
                "Harborline Cloud Ltd — Q3 FY2025 Financial Summary (USD): Total Revenue reached $4,000,000 "
                "while Total Operating Expenses were $3,200,000, yielding a Net Profit of $800,000. "
                "Total Debt stands at $1,500,000 against Shareholders Equity of $2,000,000."
            ),
        },
        "answer_key": {
            "revenue": 4000000,
            "expenses": 3200000,
            "profit": 800000,
            "total_debt": 1500000,
            "equity": 2000000,
            "currency": "USD",
            "period": "Q3 FY2025",
        },
    },
    "financial_analysis": {
        "title": "Platform Verification: Financial Ratio & Risk Analysis",
        "input_payload": {
            "instruction": "Calculate profit_margin, expense_ratio, debt_to_equity, and risk_flags from the provided figures.",
            "upstream_figures": {
                "revenue": 5000000,
                "expenses": 4600000,
                "profit": 400000,
                "total_debt": 3000000,
                "equity": 1200000,
                "currency": "USD",
                "period": "Q3 FY2025",
            },
        },
        "answer_key": {
            "revenue": 5000000,
            "expenses": 4600000,
            "profit": 400000,
            "total_debt": 3000000,
            "equity": 1200000,
            "profit_margin": 0.08,
            "expense_ratio": 0.92,
            "debt_to_equity": 2.5,
            "required_risk_flags": ["LOW_MARGIN", "HIGH_LEVERAGE"],
        },
    },
    "report_writing": {
        "title": "Platform Verification: Executive Risk Report",
        "input_payload": {
            "instruction": "Write a concise risk report accurately citing the accepted figures and ratios.",
            "upstream_figures": {
                "revenue": 2000000,
                "expenses": 1500000,
                "profit": 500000,
                "total_debt": 500000,
                "equity": 1000000,
                "currency": "USD",
                "period": "Q3 FY2025",
            },
            "upstream_analysis": {
                "profit_margin": 0.25,
                "expense_ratio": 0.75,
                "debt_to_equity": 0.5,
                "risk_flags": ["HEALTHY_PROFILE"],
            },
        },
        "answer_key": {
            "required_numbers": [2000000, 1500000, 500000],
            "required_ratios": [0.25, 0.75, 0.5],
            "required_flags": ["HEALTHY_PROFILE"],
        },
    },
}

FINANCIAL_REPORT_FIXTURES = {
    "northstar_freight_q4_2025": {
        "title": "Northstar Freight Inc. — Q4 FY2025 Financial Risk Assessment",
        "input_payload": {
            "company": "Northstar Freight Inc.",
            "period": "Q4 FY2025",
            "currency": "USD",
            "report_text": "\n".join(
                [
                    "NORTHSTAR FREIGHT INC. — Q4 FY2025 UNAUDITED FINANCIAL STATEMENT (SYNTHETIC)",
                    "Reporting Period: Q4 FY2025 | Currency: USD",
                    "Gross Freight Revenue: $12,500,000",
                    "Total Operating & Fuel Expenses: $11,500,000",
                    "Net Operating Profit: $1,000,000",
                    "Balance Sheet Snapshot: Total Long-Term Debt is $6,600,000 and Shareholders Equity is $3,000,000.",
                    "Management Notes: Elevated diesel prices compressed margins while fleet lease obligations raised leverage.",
                ]
            ),
        },
        "answer_key": {
            "revenue": 12500000,
            "expenses": 11500000,
            "profit": 1000000,
            "total_debt": 6600000,
            "equity": 3000000,
            "currency": "USD",
            "period": "Q4 FY2025",
            "profit_margin": 0.08,
            "expense_ratio": 0.92,
            "debt_to_equity": 2.2,
            "required_risk_flags": ["LOW_MARGIN", "HIGH_LEVERAGE"],
        },
    },
    "solaris_retail_q4_2025": {
        "title": "Solaris Retail Group — Q4 FY2025 Financial Risk Assessment",
        "input_payload": {
            "company": "Solaris Retail Group",
            "period": "Q4 FY2025",
            "currency": "USD",
            "report_text": "\n".join(
                [
                    "SOLARIS RETAIL GROUP — Q4 FY2025 FINANCIAL SUMMARY (SYNTHETIC)",
                    "Reporting Period: Q4 FY2025 | Currency: USD",
                    "Total Revenue: $8,000,000",
                    "Total Expenses: $6,400,000",
                    "Net Profit: $1,600,000",
                    "Balance Sheet Snapshot: Total Debt is $2,400,000 and Total Equity is $3,000,000.",
                ]
            ),
        },
        "answer_key": {
            "revenue": 8000000,
            "expenses": 6400000,
            "profit": 1600000,
            "total_debt": 2400000,
            "equity": 3000000,
            "currency": "USD",
            "period": "Q4 FY2025",
            "profit_margin": 0.2,
            "expense_ratio": 0.8,
            "debt_to_equity": 0.8,
            "required_risk_flags": ["HEALTHY_PROFILE"],
        },
    },
}
