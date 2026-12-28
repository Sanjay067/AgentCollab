from __future__ import annotations

import math
import re
from typing import Any

NUMERIC_TOLERANCE = 0.01
RATIO_TOLERANCE = 0.005


def _to_num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _approx_equal(a: float | None, b: float | None, tol: float = NUMERIC_TOLERANCE) -> bool:
    return a is not None and b is not None and abs(a - b) <= tol


def compute_expected_risk_flags(*, profit_margin: float, debt_to_equity: float) -> list[str]:
    flags: list[str] = []
    if profit_margin < 0.10:
        flags.append("LOW_MARGIN")
    if debt_to_equity > 2.0:
        flags.append("HIGH_LEVERAGE")
    if profit_margin >= 0.15 and debt_to_equity <= 1.5:
        flags.append("HEALTHY_PROFILE")
    return flags


def validate_extraction(submitted: Any, answer_key: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    if not isinstance(submitted, dict):
        return {"valid": False, "errors": ["Submitted output must be a JSON object"], "normalized": None}

    revenue = _to_num(submitted.get("revenue"))
    expenses = _to_num(submitted.get("expenses"))
    profit = _to_num(submitted.get("profit"))
    total_debt = _to_num(submitted.get("total_debt"))
    equity = _to_num(submitted.get("equity"))
    currency = str(submitted.get("currency") or "").strip().upper()
    period = str(submitted.get("period") or "").strip().upper()

    if revenue is None or expenses is None or profit is None:
        errors.append("revenue, expenses, and profit must be finite numbers")
    elif not _approx_equal(revenue - expenses, profit, 0.01):
        errors.append(f"Accounting mismatch: revenue ({revenue}) - expenses ({expenses}) != profit ({profit})")

    if total_debt is None or equity is None or equity <= 0:
        errors.append("total_debt and positive equity must be finite numbers")

    if not _approx_equal(revenue, _to_num(answer_key.get("revenue"))):
        errors.append("revenue does not match financial statement")
    if not _approx_equal(expenses, _to_num(answer_key.get("expenses"))):
        errors.append("expenses does not match financial statement")
    if not _approx_equal(profit, _to_num(answer_key.get("profit"))):
        errors.append("profit does not match financial statement")
    if not _approx_equal(total_debt, _to_num(answer_key.get("total_debt"))):
        errors.append("total_debt does not match financial statement")
    if not _approx_equal(equity, _to_num(answer_key.get("equity"))):
        errors.append("equity does not match financial statement")

    if answer_key.get("currency") and currency != str(answer_key["currency"]).upper():
        errors.append(f"currency mismatch (expected {answer_key['currency']})")
    if answer_key.get("period") and period != str(answer_key["period"]).upper():
        errors.append(f"period mismatch (expected {answer_key['period']})")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "normalized": (
            {
                "revenue": revenue,
                "expenses": expenses,
                "profit": profit,
                "total_debt": total_debt,
                "equity": equity,
                "currency": currency,
                "period": str(submitted.get("period") or answer_key.get("period") or "").strip(),
            }
            if not errors
            else None
        ),
    }


def validate_analysis(submitted: Any, accepted_figures: dict[str, Any] | None) -> dict[str, Any]:
    errors: list[str] = []
    if not isinstance(submitted, dict):
        return {"valid": False, "errors": ["Submitted output must be a JSON object"], "normalized": None}

    if not accepted_figures:
        return {"valid": False, "errors": ["Missing valid upstream figures for ratio verification"], "normalized": None}

    revenue = _to_num(accepted_figures.get("revenue"))
    expenses = _to_num(accepted_figures.get("expenses"))
    profit = _to_num(accepted_figures.get("profit"))
    total_debt = _to_num(accepted_figures.get("total_debt"))
    equity = _to_num(accepted_figures.get("equity"))

    if not revenue or not equity or expenses is None or profit is None or total_debt is None:
        return {"valid": False, "errors": ["Missing valid upstream figures for ratio verification"], "normalized": None}

    expected_margin = profit / revenue
    expected_expense_ratio = expenses / revenue
    expected_debt_to_equity = total_debt / equity

    sub_margin = _to_num(submitted.get("profit_margin"))
    sub_expense = _to_num(submitted.get("expense_ratio"))
    sub_dte = _to_num(submitted.get("debt_to_equity"))

    if not _approx_equal(sub_margin, expected_margin, RATIO_TOLERANCE):
        errors.append(f"profit_margin invalid (submitted {sub_margin}, expected {expected_margin:.4f})")
    if not _approx_equal(sub_expense, expected_expense_ratio, RATIO_TOLERANCE):
        errors.append(f"expense_ratio invalid (submitted {sub_expense}, expected {expected_expense_ratio:.4f})")
    if not _approx_equal(sub_dte, expected_debt_to_equity, RATIO_TOLERANCE):
        errors.append(f"debt_to_equity invalid (submitted {sub_dte}, expected {expected_debt_to_equity:.4f})")

    expected_flags = compute_expected_risk_flags(
        profit_margin=expected_margin,
        debt_to_equity=expected_debt_to_equity,
    )
    raw_flags = submitted.get("risk_flags")
    submitted_flags = (
        [str(f).strip().upper() for f in raw_flags] if isinstance(raw_flags, list) else []
    )
    for req_flag in expected_flags:
        if req_flag not in submitted_flags:
            errors.append(f"Missing required risk flag: {req_flag}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "normalized": (
            {
                "profit_margin": round(expected_margin, 4),
                "expense_ratio": round(expected_expense_ratio, 4),
                "debt_to_equity": round(expected_debt_to_equity, 4),
                "risk_flags": sorted(set(submitted_flags)),
            }
            if not errors
            else None
        ),
    }


def _extract_numbers_from_report(text: str) -> tuple[list[float], list[float], list[float]]:
    numbers: list[float] = []
    percentages: list[float] = []
    currency_amounts: list[float] = []

    for m in re.finditer(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)", text):
        val = float(m.group(1).replace(",", ""))
        currency_amounts.append(val)
        numbers.append(val)

    for m in re.finditer(r"([0-9]+(?:\.[0-9]+)?)\s*%", text):
        percentages.append(float(m.group(1)) / 100.0)

    for m in re.finditer(r"(?<![\w.$])([0-9][0-9,]*(?:\.[0-9]+)?)(?!\s*%)", text):
        numbers.append(float(m.group(1).replace(",", "")))

    return numbers, percentages, currency_amounts


def validate_report(
    submitted: Any,
    accepted_figures: dict[str, Any],
    accepted_analysis: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    if isinstance(submitted, str):
        report_text = submitted
    elif isinstance(submitted, dict):
        report_text = str(submitted.get("report_markdown") or submitted.get("report_text") or "")
    else:
        report_text = ""

    if len(report_text.strip()) < 40:
        return {"valid": False, "errors": ["Report text must be a non-empty string (>= 40 chars)"], "normalized": None}

    numbers, percentages, currency_amounts = _extract_numbers_from_report(report_text)

    for label in ("revenue", "expenses", "profit"):
        val = _to_num(accepted_figures.get(label))
        if not any(_approx_equal(n, val, 1.0) for n in numbers):
            errors.append(f"Report missing accepted {label} figure ({val})")

    for label in ("profit_margin", "expense_ratio", "debt_to_equity"):
        val = _to_num(accepted_analysis.get(label))
        found_dec = any(_approx_equal(n, val, RATIO_TOLERANCE) for n in numbers)
        found_pct = any(_approx_equal(p, val, RATIO_TOLERANCE) for p in percentages)
        if not found_dec and not found_pct:
            errors.append(f"Report missing accepted {label} ratio ({val})")

    allowed_amounts = [
        v
        for v in (
            _to_num(accepted_figures.get("revenue")),
            _to_num(accepted_figures.get("expenses")),
            _to_num(accepted_figures.get("profit")),
            _to_num(accepted_figures.get("total_debt")),
            _to_num(accepted_figures.get("equity")),
        )
        if v is not None
    ]
    for amt in currency_amounts:
        if amt >= 1000 and not any(_approx_equal(amt, allowed, 1.0) for allowed in allowed_amounts):
            errors.append(f"Report contains unverified dollar amount ${amt:,.0f}")

    upper_report = report_text.upper()
    for flag in accepted_analysis.get("risk_flags") or []:
        if str(flag).upper() not in upper_report:
            errors.append(f"Report must mention risk flag {flag}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "normalized": {"report_markdown": report_text.strip()} if not errors else None,
    }


def validate_subtask_submission(
    *,
    task: dict[str, Any],
    subtask: dict[str, Any],
    submitted_output: Any,
    upstream_outputs: dict[str, Any],
) -> dict[str, Any]:
    if task["kind"] == "platform_test":
        cap = subtask["capability_required"]
        if cap == "financial_extraction":
            return validate_extraction(submitted_output, task["answer_key"])
        if cap == "financial_analysis":
            return validate_analysis(submitted_output, task["input_payload"]["upstream_figures"])
        if cap == "report_writing":
            return validate_report(
                submitted_output,
                task["input_payload"]["upstream_figures"],
                task["input_payload"]["upstream_analysis"],
            )

    step_order = int(subtask["step_order"])
    if step_order == 1:
        return validate_extraction(submitted_output, task["answer_key"])
    if step_order == 2:
        return validate_analysis(submitted_output, upstream_outputs.get("step_1"))
    if step_order == 3:
        return validate_report(submitted_output, upstream_outputs.get("step_1", {}), upstream_outputs.get("step_2", {}))

    return {"valid": False, "errors": ["Unknown subtask validation step"], "normalized": None}
