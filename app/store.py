"""Step 1, Receive: save the PDF and give it a case number. Also keeps the results and the sample orders.

On a laptop everything is kept in one SQLite file. Online, DATABASE_URL points to a Postgres database instead,
because the host does not keep files. Both use the same commands below.
"""
import csv
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from app.rules import TOLERANCE

ROOT = Path(__file__).resolve().parent.parent
STORAGE = ROOT / "storage"
TABLES = [
    """CREATE TABLE IF NOT EXISTS invoices (id {number}, file_name TEXT, received_at TEXT,
       reading TEXT, result TEXT, review TEXT, paid_at TEXT, paid_by TEXT)""",
    "CREATE TABLE IF NOT EXISTS pdfs (invoice_id INTEGER PRIMARY KEY, pdf {file})",
    "CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT)",
    """CREATE TABLE IF NOT EXISTS added_orders (po_number TEXT PRIMARY KEY, vendor_name TEXT, order_date TEXT,
       item TEXT, quantity INTEGER, unit_price TEXT, added_by TEXT)""",
    "CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, name TEXT, ends_at TEXT)",
]
this_computer = threading.Lock()
ready = set()           # the online databases whose tables were already made


class NoDatabase(Exception):
    """The message is shown to the user."""


def make_tables(run, **words):
    for table in TABLES:
        run(table.format(**words))
    # A database made before sign-in was added has no place for who paid.
    if "paid_by" not in [column[0] for column in run("SELECT * FROM invoices LIMIT 0").description]:
        run("ALTER TABLE invoices ADD COLUMN paid_by TEXT")


@contextmanager
def connect():
    """Gives a function that runs one command. Everything is saved together at the end, or not at all."""
    url = os.getenv("DATABASE_URL")
    if url:
        with psycopg.connect(url, row_factory=dict_row, prepare_threshold=None, connect_timeout=15) as db:
            def run(command, *values):
                return db.execute(command.replace("?", "%s"), values)
            if url not in ready:
                run("SELECT pg_advisory_xact_lock(1)")          # two copies of the app must not make the tables at once
                make_tables(run, number="SERIAL PRIMARY KEY", file="BYTEA")
                db.commit()
                ready.add(url)
            yield run
        return
    if os.getenv("VERCEL"):
        raise NoDatabase("The database is not connected. Add one in the project's Storage tab, then deploy again.")
    STORAGE.mkdir(exist_ok=True)
    db = sqlite3.connect(STORAGE / "app.db")
    try:
        db.row_factory = sqlite3.Row
        make_tables(db.execute, number="INTEGER PRIMARY KEY AUTOINCREMENT", file="BLOB")
        yield lambda command, *values: db.execute(command, values)
        db.commit()
    finally:
        db.close()


@contextmanager
def one_at_a_time():
    """Two bills must not both use the same remaining balance, even if two copies of the app are running online."""
    with this_computer:
        if not os.getenv("DATABASE_URL"):
            yield
            return
        with connect() as run:
            run("SELECT pg_advisory_xact_lock(2)")
            yield


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def receive(file_name, pdf):
    with connect() as run:
        invoice_id = run("INSERT INTO invoices (file_name, received_at) VALUES (?, ?) RETURNING id",
                         file_name, now()).fetchone()["id"]
        run("INSERT INTO pdfs VALUES (?, ?)", invoice_id, pdf)
    return get(invoice_id)


def pdf(invoice_id):
    with connect() as run:
        row = run("SELECT pdf FROM pdfs WHERE invoice_id = ?", invoice_id).fetchone()
    return bytes(row["pdf"]) if row else None


def get(invoice_id):
    with connect() as run:
        row = run("SELECT * FROM invoices WHERE id = ?", invoice_id).fetchone()
    if row is None:
        return None
    return unpack(row)


def unpack(row):
    return {**row, "case_number": f"CASE-{row['id']:04d}",
            "reading": json.loads(row["reading"]) if row["reading"] else None,
            "result": json.loads(row["result"]) if row["result"] else None,
            "review": json.loads(row["review"]) if row["review"] else None}


def save_reading(invoice_id, reading):
    with connect() as run:
        run("UPDATE invoices SET reading = ? WHERE id = ?", json.dumps(reading), invoice_id)


def save_result(invoice_id, result):
    """Keeps the rules' decision and when it was made."""
    with connect() as run:
        run("UPDATE invoices SET result = ? WHERE id = ?", json.dumps({**result, "at": now()}), invoice_id)


def save_review(invoice_id, choice, po_number, email, name):
    """Keeps what the person chose, who they are and when. The rules' own result stays as it was."""
    review = {"decision": choice, "po_number": po_number, "email": email, "by": name, "at": now()}
    with connect() as run:
        run("UPDATE invoices SET review = ? WHERE id = ?", json.dumps(review), invoice_id)


def save_paid(invoice_id, name):
    """A person says the bill was paid. The app itself never pays anything."""
    with connect() as run:
        run("UPDATE invoices SET paid_at = ?, paid_by = ? WHERE id = ?", now(), name, invoice_id)


def save_session(token, name, hours):
    ends = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec="seconds")
    with connect() as run:
        run("DELETE FROM sessions WHERE ends_at < ?", now())
        run("INSERT INTO sessions VALUES (?, ?, ?)", token, name, ends)


def session_name(token):
    with connect() as run:
        row = run("SELECT name FROM sessions WHERE token = ? AND ends_at >= ?", token, now()).fetchone()
    return row["name"] if row else None


def end_session(token):
    with connect() as run:
        run("DELETE FROM sessions WHERE token = ?", token)


def decided():
    """Every case that has a decision, oldest first."""
    with connect() as run:
        return [unpack(row) for row in run("SELECT * FROM invoices WHERE result IS NOT NULL ORDER BY id")]


def tolerance():
    """The allowance in percent. Starts at the default in rules.py."""
    with connect() as run:
        row = run("SELECT value FROM settings WHERE name = 'tolerance'").fetchone()
    return Decimal(row["value"]) if row else TOLERANCE


def set_tolerance(percent):
    with connect() as run:
        run("INSERT INTO settings VALUES ('tolerance', ?) "
            "ON CONFLICT (name) DO UPDATE SET value = excluded.value", str(percent))


def history(this_id):
    """Every other bill that already has a decision, in the form the rules need.

    A person's choice replaces the rules'.
    """
    bills = []
    for case in decided():
        if case["id"] == this_id:
            continue
        record = case["result"]["record"]
        if record and record["net"] is not None:
            final = case["review"] or {"decision": case["result"]["decision"], "po_number": record["po_number"]}
            bills.append({**record, "net": Decimal(record["net"]), "quantity": Decimal(record["quantity"]),
                          "po_number": final["po_number"], "decision": final["decision"],
                          "case_number": case["case_number"]})
    return bills


def vendors():
    return read_csv("vendors.csv")


def orders():
    """The six sample orders, then the ones people added. What is left on one is worked out from the approved bills."""
    with connect() as run:
        added = [dict(row) for row in run("SELECT * FROM added_orders ORDER BY po_number")]
    lines = []
    for order in read_csv("purchase_orders.csv") + added:
        quantity, price = int(order["quantity"]), Decimal(order["unit_price"])
        lines.append({**order, "quantity": quantity, "unit_price": price, "amount": quantity * price,
                      "added_by": order.get("added_by")})
    return lines


def add_order(order, name):
    with connect() as run:
        run("INSERT INTO added_orders VALUES (?, ?, ?, ?, ?, ?, ?)", order["po_number"], order["vendor_name"],
            order["order_date"], order["item"], order["quantity"], str(order["unit_price"]), name)


def read_csv(name):
    with open(ROOT / "data" / name, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def reset():
    """Forget every bill and added order and put the allowance back, so the demo starts fresh at CASE-0001.

    Signed-in people stay signed in.
    """
    with connect() as run:
        if os.getenv("DATABASE_URL"):
            run("TRUNCATE invoices, pdfs, settings, added_orders RESTART IDENTITY")
        else:
            for table in ("invoices", "pdfs", "settings", "added_orders", "sqlite_sequence"):
                run(f"DELETE FROM {table}")
