"""Step 8, Act: fill in an email for a person to check and send. Fixed templates, no AI. Nothing is sent."""
from datetime import date

from app.rules import money, number, plain

PURCHASING = "purchasing@malabar-learning.example"
APPROVED = "It has been approved. You do not need to do anything."
SIGN_OFF = "Thank you,\nAccounts Payable\nMalabar Learning Centre"

# One request for each row of the decision table
ASK = {
    "duplicate": "We will not process this copy. "
                 "If it is meant to be a new bill, please send it with a new invoice number.",
    "number used before": "Please tell us which amount is right. "
                          "If this is a corrected bill, please confirm it replaces the earlier one.",
    "looks like an earlier bill": "Is this a new bill, or another copy of the earlier one?",
    "price too high": "Please send a corrected invoice, or tell us who agreed the new price.",
    "over what is left": "Please send a corrected invoice, or tell us who agreed the extra amount.",
    "no clear order": "Please reply with the order (PO) number this bill is for.",
    "missing or wrong sums": "Please send a corrected invoice.",
}


def for_vendor(reason):
    """Vendors must not learn our allowance, or they could bill that much extra every time."""
    return reason.split(" The limit is ")[0]


def draft(result, reading, vendors):
    """Returns the address, subject and text. The address comes from our own list, never from the invoice."""
    name = reading["invoice_number"] or "without a number"
    if result["row"] == "not an invoice":
        return {"to": "", "subject": "The file you sent is not an invoice",
                "body": "Hello,\n\nThe file you sent does not look like an invoice. "
                        f"Please send the invoice as a PDF.\n\n{SIGN_OFF}"}
    if result["row"] == "vendor not approved":
        return {"to": PURCHASING,
                "subject": f"Do we know this vendor? {reading['vendor_name'] or 'No name on the bill'}",
                "body": f"Hello,\n\nWe received invoice {name} and put it on hold. {result['reason']}\n\n"
                        f"Did anyone order from them? If so, please have them added to the approved list.\n\n{SIGN_OFF}"}

    if result["decision"].startswith("Approved"):
        return to_vendor(reading, vendors, "approved", APPROVED)
    state = {"On hold": "on hold", "Sent back": "returned", "Rejected": "not accepted"}[result["decision"]]
    reasons = "\n".join("- " + for_vendor(reason) for reason in [result["reason"], *result["others"]])
    return to_vendor(reading, vendors, state, f"It is {state} for now:\n{reasons}\n\n{ASK[result['row']]}")


def after_review(decision, result, reading, vendors):
    """The email that replaces the first draft once a person has decided."""
    if result["row"] == "vendor not approved":
        name = reading["invoice_number"] or "without a number"
        return {"to": PURCHASING,
                "subject": f"{reading['vendor_name'] or 'Unnamed vendor'}: bill {decision.lower()}",
                "body": f"Hello,\n\nA reviewer {decision.lower()} invoice {name} from this vendor, "
                        f"which is not on the approved list. Please check whether to add them.\n\n{SIGN_OFF}"}
    if decision == "Approved":
        return to_vendor(reading, vendors, "approved", APPROVED)
    return to_vendor(reading, vendors, "not accepted",
                     f"We reviewed it and cannot accept it:\n- {for_vendor(result['reason'])}\n\n"
                     "If you think this is wrong, please reply to this email.")


def to_vendor(reading, vendors, state, status):
    name = reading["invoice_number"] or "without a number"
    vendor = next(v for v in vendors if plain(v["vendor_name"]) == plain(reading["vendor_name"]))
    opening = f"We received your invoice {name}"
    try:
        day = date.fromisoformat(reading["invoice_date"])
        opening += f" dated {day.day} {day:%b %Y}"
    except (TypeError, ValueError):
        pass
    if reading["total"] is not None:
        opening += f" for {money(number(reading['total']))} including tax"
    return {"to": vendor["email"], "subject": f"Invoice {name}: {state}",
            "body": f"Hello {vendor['vendor_name']},\n\n{opening}. {status}\n\n{SIGN_OFF}"}
