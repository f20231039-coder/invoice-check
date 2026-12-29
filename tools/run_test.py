"""Runs the 30 test bills through the app's own reader and rules, and scores them against answers.csv.

Run:  python -X utf8 tools/run_test.py            (about a minute; uses about 30 free AI requests)
      python -X utf8 tools/run_test.py --fresh    (read every bill again)
What the AI read is kept in readings.json, so scoring again costs nothing. The demo's history is not touched.
"""
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")
from app import reader, rules, store  # noqa: E402

TEST = ROOT / "test-invoices"
GAP = 2.2               # seconds between requests, to stay polite to the free limit


def load(name):
    with open(TEST / name, encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def read_all(answers):
    kept = TEST / "readings.json"
    readings = json.loads(kept.read_text("utf8")) if kept.exists() and "--fresh" not in sys.argv else {}
    todo = [a["file"] for a in answers if a["file"] not in readings]
    began = time.time()

    def read(job):
        place, name = job
        time.sleep(max(0, began + place * GAP - time.time()))
        try:
            return name, reader.read_invoice((TEST / name).read_bytes())
        except reader.ReadError as error:
            print(name, "not read:", error)
            return name, None

    with ThreadPoolExecutor(4) as pool:
        readings.update((name, reading) for name, reading in pool.map(read, enumerate(todo)) if reading)
    kept.write_text(json.dumps(readings, indent=1, ensure_ascii=False), "utf8")
    return readings


def misreads(reading, answer):
    """Every main detail the AI read differently from what is printed."""
    printed = {"vendor_name": answer["vendor"], "invoice_number": answer["number"], "invoice_date": answer["date"], "po_number": answer["po"]}
    wrong = [f"{field}: printed '{value}', read '{reading[field] or ''}'" for field, value in printed.items()
             if rules.plain(value) != rules.plain(reading[field])]
    for field, column in (("amount_before_tax", "before_tax"), ("total", "total")):
        if reading[field] is None or abs(rules.number(reading[field]) - Decimal(answer[column])) > Decimal("0.01"):
            wrong.append(f"{field}: printed {answer[column]}, read {reading[field]}")
    due = rules.due_date(reading)
    if (due.isoformat() if due else "") != answer["due"]:
        wrong.append(f"due: should be '{answer['due']}', got '{due or ''}'")
    return wrong


answers = load("answers.csv")
vendors = store.vendors() + [{"vendor_name": v} for v in ("Sahyadri Stationers", "Godavari Electricals", "Malwa Furniture House")]
orders = [{**o, "quantity": int(o["quantity"]), "unit_price": Decimal(o["unit_price"]), "amount": Decimal(o["amount_before_tax"])}
          for o in load("purchase_orders.csv")]
readings, history, rows = read_all(answers), [], []
for i, answer in enumerate(answers, 1):
    reading = readings.get(answer["file"])
    if not reading:
        rows.append([answer["file"], answer["page"], answer["why"], answer["right_decision"], "Not read", "NO", "", ""])
        continue
    result = rules.run(reading, vendors, orders, history)
    record = result["record"]
    if record and record["net"]:
        history.append({**record, "net": Decimal(record["net"]), "quantity": Decimal(record["quantity"]),
                        "decision": result["decision"], "case_number": f"TEST-{i:02d}"})
    not_a_bill = answer["why"].startswith(("a quotation", "a delivery"))     # nothing to compare on these
    rows.append([answer["file"], answer["page"], answer["why"], answer["right_decision"], result["decision"],
                 "yes" if result["decision"] == answer["right_decision"] else "NO", result["reason"],
                 "" if not_a_bill else "; ".join(misreads(reading, answer))])

with open(TEST / "results.csv", "w", encoding="utf-8-sig", newline="") as file:
    csv.writer(file).writerows([["file", "page", "why", "right_decision", "app_decision", "correct", "app_reason", "misread"], *rows])
passes = ("Approved", "Approved with a note")
for row in rows:
    if row[5] == "NO" or row[7]:
        print(" | ".join(row))
print(f"\nRight decision: {sum(r[5] == 'yes' for r in rows)} of {len(rows)}")
print(f"Bad bills wrongly approved: {sum(r[3] not in passes and r[4] in passes for r in rows)} of {sum(r[3] not in passes for r in rows)}")
print(f"Good bills wrongly stopped: {sum(r[3] in passes and r[4] not in passes for r in rows)} of {sum(r[3] in passes for r in rows)}")
print(f"Bills with something misread: {sum(bool(r[7]) for r in rows)}")
