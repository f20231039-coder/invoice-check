"""The numbers on the dashboard, worked out from the stored results."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.rules import due_date

INDIA = timezone(timedelta(hours=5, minutes=30))     # the host's clock may be set to another country


def is_approved(case):
    """Approved by the rules, or by a person after a hold."""
    final = case["review"] or case["result"]
    return bool(final) and final["decision"].startswith("Approved")


def unpaid(cases, today):
    """Approved bills nobody has marked as paid: soonest due date first, bills without one last."""
    bills = []
    for case in cases:
        if is_approved(case) and not case["paid_at"]:
            due = due_date(case["reading"])
            bills.append({"id": case["id"], "case_number": case["case_number"], "vendor_name": case["reading"]["vendor_name"],
                          "invoice_number": case["reading"]["invoice_number"], "total": case["reading"]["total"],
                          "due": due.isoformat() if due else None, "days_left": (due - today).days if due else None})
    return sorted(bills, key=lambda bill: (bill["due"] is None, bill["due"] or ""))


def summary(cases, today=None):
    results = [case["result"] for case in cases]
    held = [c["result"] for c in cases if c["result"]["decision"] == "On hold" and not c["review"]]
    cleared = [c["result"] for c in cases if c["review"] and c["review"]["decision"] == "Approved"]
    approved = sum(r["decision"].startswith("Approved") for r in results)
    return {
        "bills": len(results),
        "unpaid": unpaid(cases, today or datetime.now(INDIA).date()),
        "held_amount": float(sum(Decimal(r["record"]["net"] or 0) for r in held)),
        "held": len(held),
        "duplicates_rejected": sum("duplicate" in r["rows"] for r in results),
        "duplicates_held": sum("looks like an earlier bill" in r["rows"] for r in results if r not in cleared),
        "approved": approved,
        "no_person_percent": round(100 * approved / len(results)) if results else None,
        "runs": [{"id": c["id"], "file_name": c["file_name"], "case_number": c["case_number"], "received_at": c["received_at"],
                  "vendor_name": c["reading"]["vendor_name"], "invoice_number": c["reading"]["invoice_number"],
                  "amount": float(c["result"]["record"]["net"]) if c["result"]["record"] and c["result"]["record"]["net"] else None,
                  "decision": c["result"]["decision"],
                  "review": c["review"]["decision"] if c["review"] else None, "reason": c["result"]["reason"]} for c in reversed(cases)],
    }
