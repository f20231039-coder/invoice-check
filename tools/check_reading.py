"""Reads every sample with the real AI and compares each value with what was printed.

Run:  python -X utf8 tools/check_reading.py
Uses at least 6 of the day's free AI requests. Reads 3 bills at a time. Does not touch the demo's history.
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from make_invoices import GST, INVOICES, OUT

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")
from app import reader  # noqa: E402

VENDORS = {"nilgiri": "nilgiri office supplies", "deccan": "deccan print works", "kaveri": "kaveri packaging"}
DAYS = {"nilgiri": 30, "deccan": None, "kaveri": 15}   # the payment terms printed on each layout


def check(invoice):
    """Returns (problems, seconds) for one sample."""
    name, layout, number, date, po, item, qty, price = invoice
    net = qty * Decimal(price)
    expected = {"is_invoice": True, "vendor_name": VENDORS[layout], "invoice_number": number,
                "invoice_date": datetime.strptime(date, "%d %b %Y").strftime("%Y-%m-%d"), "po_number": po,
                "description": item.lower(), "quantity": qty, "unit_price": float(price), "amount": float(net),
                "amount_before_tax": float(net), "tax": float(net * GST), "due_date": None, "payment_days": DAYS[layout], "total": float(net * (1 + GST))}
    started = time.time()
    try:
        reading = reader.read_invoice((OUT / f"{name}.pdf").read_bytes())
    except reader.ReadError as error:
        return [str(error)], time.time() - started
    seconds = time.time() - started
    items = reading.pop("items")
    got = {**reading, **(items[0] if items else {})}
    for field in ("vendor_name", "description"):
        got[field] = (got.get(field) or "").lower()
    problems = [f"{k}: printed {v!r}, read {got.get(k)!r}" for k, v in expected.items() if got.get(k) != v]
    if len(items) != 1:
        problems.append(f"{len(items)} item lines, printed 1")
    return problems, seconds


with ThreadPoolExecutor(3) as pool:
    results = list(pool.map(check, INVOICES))
for invoice, (problems, seconds) in zip(INVOICES, results):
    print(f"{invoice[0]}: {'; '.join(problems) or 'all correct'} ({seconds:.1f}s)")
sys.exit(any(problems for problems, _ in results))
