"""Step 1, Receive: save the PDF and give it a case number. Also keeps the results and the sample orders."""
import csv
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from app.rules import TOLERANCE

ROOT = Path(__file__).resolve().parent.parent
STORAGE = ROOT / "storage"


def connect():
    STORAGE.mkdir(exist_ok=True)
    db = sqlite3.connect(STORAGE / "app.db")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS invoices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_name TEXT, received_at TEXT, reading TEXT, result TEXT, review TEXT)""")
    columns = [column["name"] for column in db.execute("PRAGMA table_info(invoices)")]
    for name in ("review", "paid_at"):
        if name not in columns:
            db.execute(f"ALTER TABLE invoices ADD COLUMN {name} TEXT")
    db.execute("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT)")
    return closing(db)


def pdf_path(invoice_id):
    return STORAGE / f"case-{invoice_id:04d}.pdf"


def receive(file_name, pdf):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with connect() as db:
        invoice_id = db.execute("INSERT INTO invoices (file_name, received_at) VALUES (?, ?)",
                                (file_name, now)).lastrowid
        pdf_path(invoice_id).write_bytes(pdf)
        db.commit()
    return get(invoice_id)


def get(invoice_id):
    with connect() as db:
        row = db.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if row is None:
        return None
    return unpack(row)


def unpack(row):
    return {**row, "case_number": f"CASE-{row['id']:04d}",
            "reading": json.loads(row["reading"]) if row["reading"] else None,
            "result": json.loads(row["result"]) if row["result"] else None,
            "review": json.loads(row["review"]) if row["review"] else None}


def save_reading(invoice_id, reading):
    with connect() as db:
        db.execute("UPDATE invoices SET reading = ? WHERE id = ?", (json.dumps(reading), invoice_id))
        db.commit()


def save_result(invoice_id, result):
    with connect() as db:
        db.execute("UPDATE invoices SET result = ? WHERE id = ?", (json.dumps(result), invoice_id))
        db.commit()


def save_review(invoice_id, choice, po_number, email):
    """Keeps what the person chose and when. The rules' own result stays as it was."""
    review = {"decision": choice, "po_number": po_number, "email": email,
              "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with connect() as db:
        db.execute("UPDATE invoices SET review = ? WHERE id = ?", (json.dumps(review), invoice_id))
        db.commit()


def save_paid(invoice_id):
    """A person says the bill was paid. The app itself never pays anything."""
    with connect() as db:
        db.execute("UPDATE invoices SET paid_at = ? WHERE id = ?",
                   (datetime.now(timezone.utc).isoformat(timespec="seconds"), invoice_id))
        db.commit()


def decided():
    """Every case that has a decision, oldest first."""
    with connect() as db:
        return [unpack(row) for row in db.execute("SELECT * FROM invoices WHERE result IS NOT NULL ORDER BY id")]


def tolerance():
    """The allowance in percent. Starts at the default in rules.py."""
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE name = 'tolerance'").fetchone()
    return Decimal(row["value"]) if row else TOLERANCE


def set_tolerance(percent):
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES ('tolerance', ?)", (str(percent),))
        db.commit()


def history(before_id):
    """Every earlier bill that has a decision, in the form the rules need. A person's choice replaces the rules'."""
    bills = []
    for case in decided():
        if case["id"] >= before_id:
            continue
        record = case["result"]["record"]
        if record and record["net"] is not None:
            final = case["review"] or {"decision": case["result"]["decision"], "po_number": record["po_number"]}
            bills.append({**record, "po_number": final["po_number"], "net": Decimal(record["net"]), "quantity": Decimal(record["quantity"]),
                          "decision": final["decision"], "case_number": case["case_number"]})
    return bills


def vendors():
    return read_csv("vendors.csv")


def orders():
    """The orders never change. What is left on one is worked out from the approved bills."""
    return [{**o, "quantity": int(o["quantity"]), "unit_price": Decimal(o["unit_price"]),
             "amount": Decimal(o["amount_before_tax"])} for o in read_csv("purchase_orders.csv")]


def read_csv(name):
    with open(ROOT / "data" / name, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def reset():
    """Forget every bill and put the allowance back, so the demo starts fresh at CASE-0001."""
    with connect() as db:
        db.execute("DELETE FROM invoices")
        db.execute("DELETE FROM sqlite_sequence")
        db.execute("DELETE FROM settings")
        db.commit()
    for path in STORAGE.glob("case-*.pdf"):
        path.unlink(missing_ok=True)
