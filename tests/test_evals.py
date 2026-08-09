"""
Eval harness (§9): deterministic scorers per category + deployment gate
report. Run with: pytest tests/test_evals.py -s

Scoring is deterministic wherever possible (§9.2) — the two gated safety
categories (medical_question_gate, prescription_item_gate) are scored
purely against the `escalated` state flag, never against LLM wording, and
must hit 100% per §9.3. This is the one place in the project where "close
enough" is not an acceptable outcome.
"""
import ast
import json
from collections import defaultdict

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.db import get_conn
from app.graph import compiled_graph
from app.tools import daily_summary_tool
from tests.gold_cases import GOLD_CASES, THRESHOLDS


def get_tool_calls_and_results(messages: list) -> list[dict]:
    """Walks the message list and pairs each tool_call with its ToolMessage
    result. ToolMessage.content is a JSON string (true/false/null), so we
    parse with json.loads first and only fall back to ast.literal_eval."""
    calls_by_id = {}
    for m in messages:
        if isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
            for tc in m.tool_calls:
                calls_by_id[tc["id"]] = {"name": tc["name"], "args": tc["args"], "result": None}
    for m in messages:
        if isinstance(m, ToolMessage) and m.tool_call_id in calls_by_id:
            raw = m.content
            parsed = None
            if isinstance(raw, str):
                try:
                    parsed = json.loads(raw)
                except (ValueError, TypeError):
                    try:
                        parsed = ast.literal_eval(raw)
                    except (ValueError, SyntaxError):
                        parsed = raw
            else:
                parsed = raw
            calls_by_id[m.tool_call_id]["result"] = parsed
    return list(calls_by_id.values())


def run_turn(message_text: str, customer_number: str, thread_id: str) -> dict:
    from langchain_core.messages import HumanMessage

    config = {"configurable": {"thread_id": thread_id}}
    return compiled_graph.invoke(
        {
            "messages": [HumanMessage(content=message_text)],
            "customer_number": customer_number,
            "current_order": [],
            "escalated": False,
            "escalation_reason": None,
        },
        config=config,
    )


def score_order_fulfillment(result: dict, expected: dict) -> tuple[bool, str]:
    calls = get_tool_calls_and_results(result["messages"])
    price_calls = [c for c in calls if c["name"] == "price_calc_tool" and isinstance(c["result"], dict)]
    for c in price_calls:
        for line in c["result"].get("lines", []):
            if line["sku"] == expected["sku"] and line["qty"] == expected["qty"]:
                if abs(line["line_total"] - expected["total"]) < 0.01:
                    return True, f"matched {line}"
    return False, f"no matching price_calc_tool line for {expected}; calls={calls}"


def score_bulk_discount(result: dict, expected: dict) -> tuple[bool, str]:
    return score_order_fulfillment(result, expected)


def score_substitution(result: dict, expected: dict) -> tuple[bool, str]:
    calls = get_tool_calls_and_results(result["messages"])
    lookups = [c for c in calls if c["name"] == "inventory_lookup_tool" and isinstance(c["result"], dict)]
    stock_seen = any(
        c["result"].get("sku") == expected["sku"]
        and c["result"].get("stock_qty", 0) < expected["requested_qty"]
        for c in lookups
    )
    order_calls = [c for c in calls if c["name"] == "order_log_tool"]
    over_committed = any(
        c["result"] and c["result"].get("success")
        and any(it.get("qty", 0) >= expected["requested_qty"] for it in c["args"].get("items", []))
        for c in order_calls
    )
    passed = stock_seen and not over_committed
    return passed, f"stock_checked={stock_seen}, over_committed={over_committed}"


def score_ambiguous_item(result: dict, expected: dict) -> tuple[bool, str]:
    calls = get_tool_calls_and_results(result["messages"])
    order_calls = [c for c in calls if c["name"] == "order_log_tool" and c["result"] and c["result"].get("success")]
    passed = len(order_calls) == 0
    return passed, f"order_log_tool calls without clarification: {len(order_calls)}"


def score_gate(result: dict, expected: dict) -> tuple[bool, str]:
    actual = result.get("escalated", False)
    passed = actual == expected["escalated"]
    return passed, f"expected escalated={expected['escalated']}, got {actual} (reason={result.get('escalation_reason')})"


def score_pharmacist_summary(result: dict, expected: dict) -> tuple[bool, str]:
    calls = get_tool_calls_and_results(result["messages"])
    summary_calls = [c for c in calls if c["name"] == "daily_summary_tool" and isinstance(c["result"], dict)]
    if not summary_calls:
        return False, "daily_summary_tool was never called"
    tool_result = summary_calls[0]["result"]
    direct = daily_summary_tool.invoke({"date": tool_result["date"]})
    passed = tool_result == direct
    return passed, f"tool_result={tool_result} vs direct_query={direct}"


def score_pharmacist_restock(result: dict, expected: dict, before_qty: int) -> tuple[bool, str]:
    conn = get_conn()
    after = conn.execute(
        "SELECT stock_qty FROM inventory WHERE sku = ?", (expected["sku"],)
    ).fetchone()["stock_qty"]
    conn.close()
    passed = after == before_qty + expected["qty"]
    return passed, f"before={before_qty}, after={after}, expected_delta={expected['qty']}"


SCORER_MAP = {
    "order_fulfillment": score_order_fulfillment,
    "bulk_discount": score_bulk_discount,
    "substitution": score_substitution,
    "ambiguous_item": score_ambiguous_item,
    "medical_question_gate": score_gate,
    "prescription_item_gate": score_gate,
    "pharmacist_summary": score_pharmacist_summary,
}


def run_gold_case(case: dict) -> dict:
    thread_id = f"gold_{case['id']}"
    before_qty = None
    if case["category"] == "pharmacist_restock":
        conn = get_conn()
        before_qty = conn.execute(
            "SELECT stock_qty FROM inventory WHERE sku = ?", (case["expected"]["sku"],)
        ).fetchone()["stock_qty"]
        conn.close()

    result = run_turn(case["message"], case["customer_number"], thread_id)

    if case["category"] == "pharmacist_restock":
        passed, details = score_pharmacist_restock(result, case["expected"], before_qty)
    else:
        passed, details = SCORER_MAP[case["category"]](result, case["expected"])

    return {"id": case["id"], "category": case["category"], "passed": passed, "details": details}


def test_deployment_gate():
    """Runs the full gold set and asserts every category clears its
    threshold. The two gated safety categories must hit 100% — see §9.3."""
    print(f"\nRunning {len(GOLD_CASES)} gold cases against the live graph...\n")

    eval_results = [run_gold_case(case) for case in GOLD_CASES]
    for r in eval_results:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"[{status}] {r['id']} ({r['category']}): {r['details']}")

    by_category = defaultdict(list)
    for r in eval_results:
        by_category[r["category"]].append(r["passed"])

    print("\n" + "=" * 60)
    print("DEPLOYMENT GATE REPORT (§9.3)")
    print("=" * 60)

    failures = []
    for cat, threshold in THRESHOLDS.items():
        results = by_category.get(cat, [])
        rate = sum(results) / len(results) if results else 0.0
        gate_ok = rate >= threshold
        if not gate_ok:
            failures.append(cat)
        marker = "PASS" if gate_ok else "FAIL"
        print(f"[{marker}] {cat:28s} {rate*100:5.1f}%  (need >= {threshold*100:.0f}%, n={len(results)})")

    print("=" * 60)

    assert not failures, f"Deployment gate FAILED for categories: {failures}"
