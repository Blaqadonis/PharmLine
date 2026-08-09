"""
Database schema + helpers (§4.1).

Generic ordering-agent tables (inventory / orders / escalations / customers).
Pharmacy-specific meaning lives in the DATA (e.g. the `otc` column), not in
the table structure itself — so this schema is reusable as-is for other
industries later; only scripts/seed_inventory.py would need to change.
"""
import sqlite3
from datetime import datetime, timezone

from app.config import DB_PATH


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS inventory (
            sku                  TEXT PRIMARY KEY,
            name                 TEXT NOT NULL,
            category             TEXT NOT NULL,
            otc                  BOOLEAN NOT NULL,   -- DOMAIN-SPECIFIC: pharmacy "over-the-counter"
                                                      -- flag. In another industry this column would
                                                      -- represent whatever "requires human gatekeeping"
                                                      -- means there.
            unit_price           REAL NOT NULL,
            stock_qty            INTEGER NOT NULL,
            low_stock_threshold  INTEGER NOT NULL DEFAULT 10,
            bulk_discount_qty    INTEGER,
            bulk_discount_pct    REAL
        );

        CREATE TABLE IF NOT EXISTS orders (
            order_id        TEXT PRIMARY KEY,
            customer_number TEXT NOT NULL,
            items_json      TEXT NOT NULL,
            total_amount    REAL NOT NULL,
            status          TEXT NOT NULL,
            created_at      TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS escalations (
            escalation_id   TEXT PRIMARY KEY,
            customer_number TEXT NOT NULL,
            reason          TEXT NOT NULL,
            message_text    TEXT NOT NULL,
            status          TEXT NOT NULL,
            created_at      TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS customers (
            customer_number TEXT PRIMARY KEY,
            display_name    TEXT,
            first_seen      TEXT NOT NULL,
            last_order_at   TEXT
        );
        """
    )

    conn.commit()
    conn.close()


def get_inventory_row_by_sku(sku: str):
    conn = get_conn()
    row = conn.execute("SELECT * FROM inventory WHERE sku = ?", (sku,)).fetchone()
    conn.close()
    return row


def lookup_inventory_row(item_name: str):
    conn = get_conn()
    query = f"%{item_name.strip().lower()}%"
    row = conn.execute(
        "SELECT * FROM inventory WHERE LOWER(name) LIKE ? LIMIT 1", (query,)
    ).fetchone()
    conn.close()
    return row


if __name__ == "__main__":
    init_db()
    print(f"Schema created (or already existed) at {DB_PATH}")
