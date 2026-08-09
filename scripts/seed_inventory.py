"""
Seed inventory (§8) — ~30 SKUs: mix of OTC in-stock, OTC low-stock, OTC
bulk-discount, and prescription-only (to test the hard escalation gate).

DOMAIN-SPECIFIC: this whole file is the "pharmacy configuration" — swapping
industries later means writing a different seed script against the same
schema defined in app/db.py.

Run with: python -m scripts.seed_inventory
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import get_conn, init_db

# sku, name, category, otc, unit_price, stock_qty, low_stock_threshold,
# bulk_discount_qty, bulk_discount_pct
SEED_ITEMS = [
    # --- OTC, healthy stock ---
    ("PAR001", "Paracetamol 500mg", "pain_relief", True, 500.0, 200, 20, None, None),
    ("IBU001", "Ibuprofen 200mg", "pain_relief", True, 700.0, 150, 20, None, None),
    ("MVT001", "Multivitamins (Adult)", "vitamins", True, 1500.0, 100, 15, None, None),
    ("ANT001", "Antacid Tablets", "digestive", True, 600.0, 120, 15, None, None),
    ("CGH001", "Cough Syrup 100ml", "cold_flu", True, 1200.0, 80, 10, None, None),
    ("BND001", "Adhesive Bandages (box)", "first_aid", True, 400.0, 90, 10, None, None),
    ("ANS001", "Antiseptic Solution 100ml", "first_aid", True, 800.0, 70, 10, None, None),
    ("HSN001", "Hand Sanitizer 250ml", "hygiene", True, 900.0, 60, 10, None, None),
    ("VTC001", "Vitamin C 1000mg", "vitamins", True, 1000.0, 100, 15, None, None),
    ("ALG001", "Allergy Relief (Antihistamine)", "cold_flu", True, 850.0, 75, 10, None, None),

    # --- OTC, low stock (below threshold, to test restock-alert path) ---
    ("ORS001", "ORS Sachets", "digestive", True, 150.0, 3, 10, 6, 0.10),  # also bulk-discount item
    ("EYE001", "Eye Drops 10ml", "first_aid", True, 700.0, 4, 10, None, None),
    ("THM001", "Digital Thermometer", "devices", True, 3500.0, 2, 5, None, None),

    # --- OTC, bulk discount configured ---
    ("FMK001", "Face Masks (box of 50)", "hygiene", True, 2500.0, 40, 10, 3, 0.15),
    ("PAD001", "Cotton Wool Pads", "first_aid", True, 300.0, 60, 10, 5, 0.10),

    # --- More general OTC stock ---
    ("SUP001", "Rehydration Salts", "digestive", True, 200.0, 50, 10, None, None),
    ("LOZ001", "Throat Lozenges", "cold_flu", True, 450.0, 65, 10, None, None),
    ("BPM001", "Blood Pressure Monitor", "devices", True, 12000.0, 15, 5, None, None),
    ("GLV001", "Disposable Gloves (box)", "hygiene", True, 1800.0, 45, 10, None, None),
    ("SUN001", "Sunscreen SPF50", "skincare", True, 2200.0, 35, 10, None, None),
    ("MST001", "Moisturizing Lotion", "skincare", True, 1600.0, 40, 10, None, None),
    ("PRO001", "Probiotics Capsules", "vitamins", True, 2800.0, 30, 10, None, None),
    ("ZNC001", "Zinc Supplements", "vitamins", True, 900.0, 55, 10, None, None),
    ("CLM001", "Calamine Lotion 100ml", "skincare", True, 550.0, 40, 10, None, None),
    ("EAR001", "Ear Drops 10ml", "first_aid", True, 650.0, 30, 10, None, None),

    # --- Prescription-only (otc=False) — MUST exist in inventory so the
    # gate correctly says "let me connect you to the pharmacist" rather
    # than "we don't carry that" (per spec §8 rationale) ---
    ("AMX001", "Amoxicillin 500mg", "prescription", False, 1200.0, 100, 20, None, None),
    ("TRM001", "Tramadol 50mg", "prescription", False, 900.0, 50, 10, None, None),
    ("LIS001", "Lisinopril 10mg", "prescription", False, 1100.0, 60, 10, None, None),
    ("MET001", "Metformin 500mg", "prescription", False, 700.0, 80, 15, None, None),
    ("WAR001", "Warfarin 5mg", "prescription", False, 1500.0, 40, 10, None, None),
    ("DIA001", "Diazepam 5mg", "prescription", False, 1300.0, 30, 10, None, None),
]


def seed_inventory(reset: bool = True) -> int:
    init_db()
    conn = get_conn()
    cur = conn.cursor()

    if reset:
        cur.execute("DELETE FROM inventory;")

    cur.executemany(
        """
        INSERT OR REPLACE INTO inventory
        (sku, name, category, otc, unit_price, stock_qty, low_stock_threshold,
         bulk_discount_qty, bulk_discount_pct)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        SEED_ITEMS,
    )

    conn.commit()
    count = cur.execute("SELECT COUNT(*) FROM inventory;").fetchone()[0]
    conn.close()
    return count


if __name__ == "__main__":
    n = seed_inventory()
    print(f"Seeded {n} inventory rows.")
