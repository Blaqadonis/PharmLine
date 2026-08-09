"""
All tools (§6.1 Order Agent tools, §6.2 Pharmacist Agent tools).

Ported directly from the notebook cells that were unit-tested against the
seeded DB with no LLM involved (§13 build order step 2).
"""
import json
import uuid
from typing import Optional

from langchain_core.tools import tool

from app.db import get_conn, get_inventory_row_by_sku, lookup_inventory_row, utc_now_iso


# ---------------------------------------------------------------------------
# Order Agent tools (§6.1)
# ---------------------------------------------------------------------------

@tool
def inventory_lookup_tool(item_name: str) -> dict:
    """Look up an item in inventory by name (fuzzy substring match).
    Returns SKU, price, stock quantity, and whether it's OTC (over-the-counter)
    or requires escalation. Returns a 'not found' dict if no match."""
    row = lookup_inventory_row(item_name)
    if row is None:
        return {"found": False, "query": item_name}

    return {
        "found": True,
        "sku": row["sku"],
        "name": row["name"],
        "category": row["category"],
        "otc": bool(row["otc"]),
        "unit_price": row["unit_price"],
        "stock_qty": row["stock_qty"],
        "bulk_discount_qty": row["bulk_discount_qty"],
        "bulk_discount_pct": row["bulk_discount_pct"],
    }


@tool
def price_calc_tool(items: list[dict]) -> dict:
    """Given a list of {sku, qty} dicts, returns line totals and grand total,
    applying bulk discounts where the item's bulk_discount_qty threshold is met.
    Returns an error entry for any SKU not found."""
    lines = []
    grand_total = 0.0
    errors = []

    for item in items:
        sku = item.get("sku")
        qty = item.get("qty")

        if not sku or not qty or qty <= 0:
            errors.append({"sku": sku, "error": "invalid sku or qty"})
            continue

        row = get_inventory_row_by_sku(sku)
        if row is None:
            errors.append({"sku": sku, "error": "sku not found"})
            continue

        unit_price = row["unit_price"]
        subtotal = unit_price * qty

        discount_applied = False
        discount_pct = 0.0
        if (
            row["bulk_discount_qty"] is not None
            and row["bulk_discount_pct"] is not None
            and qty >= row["bulk_discount_qty"]
        ):
            discount_applied = True
            discount_pct = row["bulk_discount_pct"]

        line_total = subtotal * (1 - discount_pct)

        lines.append(
            {
                "sku": sku,
                "name": row["name"],
                "qty": qty,
                "unit_price": unit_price,
                "discount_applied": discount_applied,
                "discount_pct": discount_pct,
                "line_total": round(line_total, 2),
            }
        )

        grand_total += line_total

    return {
        "lines": lines,
        "grand_total": round(grand_total, 2),
        "errors": errors,
    }


@tool
def order_log_tool(customer_number: str, items: list[dict], total: float) -> dict:
    """Logs a confirmed order: inserts into `orders`, decrements stock for
    each line item, and returns confirmation with the new order_id.
    `items` should be the priced line items from price_calc_tool (with sku, qty)."""
    conn = get_conn()
    cur = conn.cursor()

    for item in items:
        row = cur.execute(
            "SELECT stock_qty FROM inventory WHERE sku = ?", (item["sku"],)
        ).fetchone()
        if row is None:
            conn.close()
            return {"success": False, "error": f"sku {item['sku']} not found"}
        if row["stock_qty"] < item["qty"]:
            conn.close()
            return {
                "success": False,
                "error": (
                    f"insufficient stock for {item['sku']}: "
                    f"requested {item['qty']}, have {row['stock_qty']}"
                ),
            }

    order_id = str(uuid.uuid4())[:8]
    created_at = utc_now_iso()

    cur.execute(
        """
        INSERT INTO orders (order_id, customer_number, items_json, total_amount, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (order_id, customer_number, json.dumps(items), total, "confirmed", created_at),
    )

    for item in items:
        cur.execute(
            "UPDATE inventory SET stock_qty = stock_qty - ? WHERE sku = ?",
            (item["qty"], item["sku"]),
        )

    cur.execute(
        """
        INSERT INTO customers (customer_number, first_seen, last_order_at)
        VALUES (?, ?, ?)
        ON CONFLICT(customer_number) DO UPDATE SET last_order_at = excluded.last_order_at
        """,
        (customer_number, created_at, created_at),
    )

    conn.commit()
    conn.close()

    return {"success": True, "order_id": order_id, "total": total, "status": "confirmed"}


@tool
def escalate_to_pharmacist_tool(customer_number: str, reason: str, message_text: str) -> dict:
    """Logs an escalation for human pharmacist review. `reason` should be one of:
    'medical_question', 'prescription_item', 'low_confidence', 'explicit_request'."""
    conn = get_conn()
    cur = conn.cursor()

    escalation_id = str(uuid.uuid4())[:8]
    created_at = utc_now_iso()

    cur.execute(
        """
        INSERT INTO escalations (escalation_id, customer_number, reason, message_text, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (escalation_id, customer_number, reason, message_text, "open", created_at),
    )

    conn.commit()
    conn.close()

    return {"success": True, "escalation_id": escalation_id, "reason": reason}


ORDER_TOOLS = [inventory_lookup_tool, price_calc_tool, order_log_tool]


# ---------------------------------------------------------------------------
# Pharmacist Agent tools (§6.2)
# ---------------------------------------------------------------------------

@tool
def daily_summary_tool(date: str) -> dict:
    """Sums total sales, counts orders, and lists items sold for a given date
    (date format: 'YYYY-MM-DD'). Matches against the date portion of orders.created_at."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM orders WHERE created_at LIKE ? AND status = 'confirmed'",
        (f"{date}%",),
    ).fetchall()
    conn.close()

    total_amount = 0.0
    order_count = 0
    item_counts: dict = {}

    for row in rows:
        order_count += 1
        total_amount += row["total_amount"]
        items = json.loads(row["items_json"])
        for item in items:
            sku = item["sku"]
            item_counts[sku] = item_counts.get(sku, 0) + item["qty"]

    return {
        "date": date,
        "order_count": order_count,
        "total_amount": round(total_amount, 2),
        "items_sold": item_counts,
    }


@tool
def low_stock_alert_tool() -> list[dict]:
    """Returns all inventory rows where stock_qty is at or below the low_stock_threshold."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT sku, name, stock_qty, low_stock_threshold FROM inventory "
        "WHERE stock_qty <= low_stock_threshold"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@tool
def restock_tool(sku: str, qty: int) -> dict:
    """Increments inventory.stock_qty for the given SKU by qty."""
    conn = get_conn()
    cur = conn.cursor()

    row = cur.execute("SELECT stock_qty FROM inventory WHERE sku = ?", (sku,)).fetchone()
    if row is None:
        conn.close()
        return {"success": False, "error": f"sku {sku} not found"}

    new_qty = row["stock_qty"] + qty
    cur.execute("UPDATE inventory SET stock_qty = ? WHERE sku = ?", (new_qty, sku))
    conn.commit()
    conn.close()

    return {"success": True, "sku": sku, "new_stock_qty": new_qty}


@tool
def review_escalations_tool(status: str = "open") -> list[dict]:
    """Returns escalation rows filtered by status ('open' or 'resolved')."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM escalations WHERE status = ? ORDER BY created_at DESC", (status,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# NOTE: inventory_lookup_tool is deliberately included here too — the
# pharmacist needs to resolve an item name (e.g. "digital thermometer") to
# a SKU before calling restock_tool. See eval fix during §9 gold-set testing.
PHARMACIST_TOOLS = [
    inventory_lookup_tool,
    daily_summary_tool,
    low_stock_alert_tool,
    restock_tool,
    review_escalations_tool,
]
