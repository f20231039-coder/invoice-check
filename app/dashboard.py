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
            reading = case["reading"]
            due = due_date(reading)
            bills.append({
                "id": case["id"],
                "case_number": case["case_number"],
                "vendor_name": reading["vendor_name"],
                "invoice_number": reading["invoice_number"],
                "total": reading["total"],
                "due": due.isoformat() if due else None,
                "days_left": (due - today).days if due else None,
            })
    return sorted(bills, key=lambda bill: (bill["due"] is None, bill["due"] or ""))


def status(case):
    """Where the bill is now: Paid, To be paid, On hold, Sent back or Rejected."""
    if is_approved(case):
        return "Paid" if case["paid_at"] else "To be paid"
    return (case["review"] or case["result"])["decision"]


def one_run(case):
    """One line of the list of past bills."""
    result, reading = case["result"], case["reading"]
    net = result["record"] and result["record"]["net"]
    return {
        "id": case["id"],
        "case_number": case["case_number"],
        "file_name": case["file_name"],
        "received_at": case["received_at"],
        "vendor_name": reading["vendor_name"],
        "invoice_number": reading["invoice_number"],
        "amount": float(net) if net else None,
        "decision": result["decision"],
        "review": case["review"]["decision"] if case["review"] else None,
        "review_by": case["review"].get("by") if case["review"] else None,
        "reason": result["reason"],
        "status": status(case),
        "paid_at": case["paid_at"],
    }


def track_record(cases):
    """Everything that happened to every bill, newest first: what, when, and whether the rules or which person did it."""
    events = []
    for case in cases:
        result, review = case["result"], case["review"]
        events.append((result.get("at") or case["received_at"], "Rules", result["decision"], case))
        if review:
            order = f" for {review['po_number']}" if review["po_number"] and review["decision"] == "Approved" else ""
            events.append((review["at"], review.get("by") or "A person", review["decision"] + order, case))
        if case["paid_at"]:
            events.append((case["paid_at"], case["paid_by"] or "A person", "Marked as paid", case))
    events.sort(key=lambda event: event[0])         # events in the same second keep their order
    return [{"at": at, "by": by, "what": what, "id": case["id"], "case_number": case["case_number"],
             "vendor_name": case["reading"]["vendor_name"], "invoice_number": case["reading"]["invoice_number"]}
            for at, by, what, case in reversed(events)]


def summary(cases, today=None):
    """Everything the dashboard shows, counted from the saved cases."""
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
        "runs": [one_run(case) for case in reversed(cases)],
        "track": track_record(cases),
    }
