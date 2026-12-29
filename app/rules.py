"""Steps 3 to 7: fixed rules, no AI. The same bill and history always give the same answer.

Each check adds what it found to a list. The decision is the finding highest in the decision table.
"""
import re
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

APPROVED, NOTE = "Approved", "Approved with a note"
HOLD, SENT_BACK, REJECTED = "On hold", "Sent back", "Rejected"

# The decision table, top row first. The first row that applies wins.
TABLE = [
    ("duplicate", REJECTED),
    ("vendor not approved", HOLD),
    ("number used before", HOLD),
    ("looks like an earlier bill", HOLD),
    ("price too high", HOLD),
    ("over what is left", HOLD),
    ("no clear order", HOLD),
    ("missing or wrong sums", SENT_BACK),
    ("price slightly high", NOTE),
    ("slightly over what is left", NOTE),
]
TOLERANCE = Decimal("2")      # percent. An assumption: each company would set its own
ROUNDING = Decimal("1")       # rupee. Sums may differ by this much because of rounding


def number(value):
    return None if value is None else Decimal(str(value))


def money(value):
    """150000 -> ₹1,50,000 (Indian commas; paise only when there are any)."""
    whole, paise = f"{value:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    return "₹" + tail + ("" if paise == "00" else "." + paise)


def count(value):
    """5000 -> 5,000"""
    return money(value)[1:]


def plain(words):
    """Lower case, letters and digits only, so 'PO 1042' equals 'po-1042'."""
    return re.sub(r"[^a-z0-9]", "", (words or "").lower())


def item_words(words):
    """'Office chairs' -> {'office', 'chair'}"""
    return {w.removesuffix("s") for w in re.findall(r"[a-z]+", (words or "").lower())}


def digits(invoice_number):
    """'INV-0012' and 'INV 12' both give '12'."""
    return re.sub(r"\D", "", invoice_number or "").lstrip("0")


def is_date(words):
    try:
        return bool(date.fromisoformat(words or ""))
    except ValueError:
        return False


def tidy(reading):
    """The AI's reading, with exact decimal numbers and the before-tax amount."""
    items = [{"description": i["description"], **{k: number(i[k]) for k in ("quantity", "unit_price", "amount")}}
             for i in reading["items"]]
    for item in items:
        if item["amount"] is None and None not in (item["quantity"], item["unit_price"]):
            item["amount"] = item["quantity"] * item["unit_price"]
        if item["unit_price"] is None and item["amount"] is not None and item["quantity"]:
            item["unit_price"] = item["amount"] / item["quantity"]
    net = number(reading["amount_before_tax"])
    if net is None and items and all(i["amount"] is not None for i in items):
        net = sum(i["amount"] for i in items)
    return {**reading, "items": items, "net": net, "tax": number(reading["tax"]), "total": number(reading["total"])}


def due_date(reading):
    """When the bill must be paid: the printed date, or the invoice date plus the printed days.

    None if neither is there.
    """
    if is_date(reading.get("due_date")):
        return date.fromisoformat(reading["due_date"])
    days = reading.get("payment_days")
    if days is not None and 0 <= days <= 365 and is_date(reading["invoice_date"]):
        return date.fromisoformat(reading["invoice_date"]) + timedelta(days=days)
    return None


def missing_details(bill):
    items = bill["items"] and all(i["quantity"] and i["unit_price"] and i["amount"] for i in bill["items"])
    return [name for name, ok in [
        ("invoice number", bill["invoice_number"]), ("invoice date", is_date(bill["invoice_date"])),
        ("total", bill["total"]), ("before-tax amount", bill["net"]),
        ("item details", items),
    ] if not ok]


def check_invoice(bill):
    """Step 3. Is anything missing? Do the sums add up?"""
    missing = missing_details(bill)
    if missing:
        return "Missing or unreadable: " + ", ".join(missing) + "."
    items = sum(i["amount"] for i in bill["items"])
    if any(abs(i["quantity"] * i["unit_price"] - i["amount"]) > ROUNDING for i in bill["items"]):
        return "On an item line, quantity times price does not equal the amount."
    if abs(items - bill["net"]) > ROUNDING:
        return f"The items add up to {money(items)}, but the before-tax amount says {money(bill['net'])}."
    expected = bill["net"] + (bill["tax"] or 0)
    if abs(expected - bill["total"]) > ROUNDING:
        return f"Items plus tax come to {money(expected)}, but the total says {money(bill['total'])}."
    if bill["total"] <= 0:
        return "The total is not above zero."
    return None


def find_order(bill, vendor_orders, tolerance):
    """Step 4. Returns (order or None, what was found, orders to show a person)."""
    if bill["po_number"]:
        for order in vendor_orders:
            if plain(order["po_number"]) == plain(bill["po_number"]):
                return order, f"The bill names {order['po_number']}, and it belongs to this vendor.", [order]
        return None, f"{bill['po_number']} is not an order we have with this vendor.", []
    words = set().union(*(item_words(i["description"]) for i in bill["items"]))
    price = bill["items"][0]["unit_price"] if len(bill["items"]) == 1 else None
    fits = [o for o in vendor_orders if words & item_words(o["item"]) and price is not None
            and abs(price - o["unit_price"]) <= o["unit_price"] * tolerance / 100]
    if len(fits) == 1:
        return fits[0], f"No order number on the bill, but only {fits[0]['po_number']} fits.", fits
    if not fits:
        return None, "The bill has no order number, and no open order fits.", []
    listed = " and ".join(f"{o['po_number']} ({o['quantity']:,} {o['item'].lower()} at {money(o['unit_price'])})"
                          for o in fits)
    return None, f"The bill has no order number, and {len(fits)} orders could fit: {listed}.", fits


def compare(bill, order, history, tolerance):
    """Step 5. Yields (row of the table, what was found)."""
    if not all(item_words(order["item"]) <= item_words(i["description"]) for i in bill["items"]):
        yield "no clear order", f"The items on the bill are not the {order['item'].lower()} on {order['po_number']}."
        return
    price = max(i["unit_price"] for i in bill["items"])
    state = over(price, order["unit_price"], tolerance)
    if state:
        percent = (price / order["unit_price"] - 1) * 100
        yield ("price too high" if state == "bad" else "price slightly high",
               f"The price is {money(price)}, which is {percent:.1f}% above the ordered {money(order['unit_price'])}. "
               f"The limit is {tolerance.normalize():f}%.")
    used, left, quantity_left = remaining(order, history)
    quantity = sum(i["quantity"] for i in bill["items"])
    states = over(bill["net"], left, tolerance), over(quantity, quantity_left, tolerance)
    row = "over what is left" if "bad" in states else "slightly over what is left"
    if states[0]:
        yield (row, f"This invoice is {money(bill['net'] - left)} more than what's left on the order. "
               f"{money(used)} of {money(order['amount'])} was already billed.")
    elif states[1]:
        yield (row, f"This invoice bills {count(quantity)} units, but only {count(quantity_left)} are left "
               f"of the {count(order['quantity'])} ordered.")


def remaining(order, history):
    """Only approved bills use up an order. Returns (amount billed, amount left, quantity left)."""
    billed = [h for h in history if h["po_number"] == order["po_number"] and h["decision"] in (APPROVED, NOTE)]
    used = sum(h["net"] for h in billed)
    return used, max(order["amount"] - used, 0), max(order["quantity"] - sum(h["quantity"] for h in billed), 0)


def over(value, limit, tolerance):
    """'' = within the limit, 'note' = over but inside the allowance, 'bad' = too much.

    The allowance is a share of the limit, so when nothing is left on an order it allows nothing more.
    """
    if value <= limit:
        return ""
    return "note" if value <= limit * (1 + tolerance / 100) else "bad"


def check_history(bill, history):
    """Step 6. Returns (row of the table, what was found, the earlier bill) or None.

    Bills that were sent back do not count, so a vendor can send a corrected one.
    Rejected bills do count, so sending the same one again does not get it through.
    """
    if bill["net"] is None:
        return None
    earlier = [h for h in history if h["decision"] != SENT_BACK
               and plain(h["vendor_name"]) == plain(bill["vendor_name"])]
    same_number = [h for h in earlier if plain(h["invoice_number"]) == plain(bill["invoice_number"]) != ""]
    same_amount = [h for h in earlier if h["net"] == bill["net"]]
    for old in same_number:
        if old in same_amount:
            return ("duplicate", f"{old['invoice_number']} for {money(old['net'])} was already received as "
                    f"{old['case_number']}.", old)
    for old in same_number:
        return ("number used before", f"{old['invoice_number']} was already received as {old['case_number']} for "
                f"{money(old['net'])}, but this one is for {money(bill['net'])}. "
                "It could be a mistake or a corrected bill.", old)
    # Same vendor, date and amount is enough, whatever the number: on a poor scan the AI can misread a digit.
    same_day = [h for h in same_amount if is_date(bill["invoice_date"]) and h["invoice_date"] == bill["invoice_date"]]
    if same_day:
        close = [h for h in same_day if digits(h["invoice_number"]) == digits(bill["invoice_number"]) != ""]
        old = (close or same_day)[0]
        state = {HOLD: "already on hold", REJECTED: "already rejected"}.get(old["decision"], "already approved")
        return ("looks like an earlier bill",
                f"Looks like {old['invoice_number'] or old['case_number']}, {state}: same vendor, date and amount, "
                f"with a {'slightly ' if close else ''}different number.", old)
    return None


def what_would_pass(bill, rows, order, shown, history, tolerance):
    """One line for the team: what would turn this bill into a yes. It never changes the decision.

    With several problems it lists every one, so it never promises a pass that another rule would stop.
    An exact duplicate gets no line, because nothing makes it pass.
    """
    decisions = [dict(TABLE)[row] for row in rows]
    if REJECTED in decisions or not {HOLD, SENT_BACK} & set(decisions):
        return None
    needs = []          # (the line when it is the only problem, the words when there are several)
    if "vendor not approved" in rows:
        needs.append(("Needs the vendor added to the approved list. The order is checked after that.",
                      "the vendor added to the approved list"))
    if "number used before" in rows:
        needs.append(("Can be released if the vendor confirms the right amount.",
                      "the vendor to confirm the right amount"))
    if "looks like an earlier bill" in rows:
        needs.append(("Can be released if the vendor confirms it's a separate bill.",
                      "the vendor to confirm it's a separate bill"))
    if "price too high" in rows or "over what is left" in rows:
        needs.append(passing_amount(bill, order, history, tolerance))
    if "no clear order" in rows:
        if len(shown) > 1:
            needs.append(("Pick the right order to continue.", "a person to pick the right order"))
        elif order:
            needs.append(("Needs the right order for these items.", "the right order for these items"))
        else:
            needs.append(("Needs the right order number from the vendor.", "the right order number from the vendor"))
    if "missing or wrong sums" in rows:
        missing = [name if name == "item details" else ("an " if name.startswith("invoice") else "a ") + name
                   for name in missing_details(bill)]
        words = (" and ".join(filter(None, [", ".join(missing[:-1]), missing[-1]])) + " from the vendor" if missing
                 else "a corrected invoice where the sums add up")
        needs.append((f"Needs {words}.", words))
    if len(needs) == 1:
        return needs[0][0]
    return "Needs all of these: " + "; ".join(words for _, words in needs) + "."


def passing_amount(bill, order, history, tolerance):
    """The most this bill could ask for and still pass the price, quantity and remaining-balance checks together."""
    def paise(value):
        return value.quantize(Decimal("0.01"), ROUND_DOWN)

    allowed = 1 + tolerance / 100
    _, left, quantity_left = remaining(order, history)
    price, amount = order["unit_price"] * allowed, left * allowed
    quantity, most = sum(i["quantity"] for i in bill["items"]), int(quantity_left * allowed)
    if not amount or not most:
        return (f"Nothing is left on {order['po_number']}, so it needs a new or larger order.",
                f"a new or larger order than {order['po_number']}")
    if quantity <= quantity_left * allowed:         # the quantity is fine, so one price settles it
        words = f"{money(paise(min(price, amount / quantity)))} per {one_of(order['item'])} or less"
        return f"Would pass at {words}.", f"a price of {words}"
    items = f"{count(most)} {order['item'].lower().split()[-1]}"
    words = f"{money(paise(min(amount, most * price)))} or less before tax, for up to {items}"
    if max(i["unit_price"] for i in bill["items"]) > price:
        words += f" at {money(paise(price))} each or less"
    return f"Would pass at {words}.", words


def one_of(item):
    """'Packaging boxes' -> 'box'"""
    word = item.lower().split()[-1]
    return word[:-2] if word.endswith("xes") else word.removesuffix("s")


def table(title, columns, rows):
    return {"title": title, "columns": columns,
            "rows": [{"label": label, "cells": [{"text": text, "state": state} for text, state in cells]}
                     for label, *cells in rows]}


def side_by_side(bill, orders, history, earlier, tolerance):
    """What the decision page shows: this invoice next to the earlier bill, and next to the order."""
    tables, items = [], bill["items"]
    if earlier:
        def pair(new, old):
            state = "" if plain(new) == plain(old) else "bad"
            return (new, state), (old, state)
        tables.append(table("Compared with the earlier bill", ["This invoice", earlier["case_number"]], [
            ("Invoice number", *pair(bill["invoice_number"], earlier["invoice_number"])),
            ("Invoice date", *pair(bill["invoice_date"], earlier["invoice_date"])),
            ("Before tax", *pair(money(bill["net"]), money(earlier["net"])))]))
    if not orders:
        return tables

    def row(label, value, show, limits):
        """`limits` has one (limit, words) for each order."""
        states = ["" if value is None else over(value, limit, tolerance) for limit, _ in limits]
        mine = "bad" if value is None else states[0] if len(limits) == 1 else ""
        return label, (None if value is None else show(value), mine), *[(w, s) for (_, w), s in zip(limits, states)]

    def left_of(left, full, show):
        return left, show(full) if left == full else f"{show(left)} left of {show(full)}"

    def item_state(order):
        exact = items and all(item_words(order["item"]) <= item_words(i["description"]) for i in items)
        return "" if exact else "note" if len(orders) > 1 else "bad"

    whole = all(i["quantity"] and i["unit_price"] for i in items) and items
    left = [remaining(o, history) for o in orders]
    names = ", ".join(i["description"] or "?" for i in items) or None
    tables.append(table("Compared with the order" + ("s that could fit" if len(orders) > 1 else ""),
                        ["This invoice"] + [o["po_number"] for o in orders], [
        ("Order number", (bill["po_number"], "" if bill["po_number"] else "note"),
         *[(o["po_number"], "") for o in orders]),
        ("Item", (names, item_state(orders[0]) if names else "bad"), *[(o["item"], item_state(o)) for o in orders]),
        row("Quantity", sum(i["quantity"] for i in items) if whole else None, count,
            [left_of(q, o["quantity"], count) for o, (_, _, q) in zip(orders, left)]),
        row("Price each", max(i["unit_price"] for i in items) if whole else None, money,
            [(o["unit_price"], money(o["unit_price"])) for o in orders]),
        row("Before tax", bill["net"], money, [left_of(a, o["amount"], money) for o, (_, a, _) in zip(orders, left)])]))
    return tables


def run(reading, vendors, orders, history, tolerance=TOLERANCE):
    """Runs steps 3 to 7. `history` is every earlier bill with its decision."""
    if not reading["is_invoice"]:
        reason = "This does not look like an invoice, so it goes back to the sender."
        return {"decision": SENT_BACK, "row": "not an invoice", "rows": ["not an invoice"],
                "reason": reason, "others": [], "to_pass": "Needs the invoice itself, as a PDF.",
                "steps": [{"number": 7, "state": "problem", "text": SENT_BACK}],
                "tables": [], "orders": [], "balance": None, "record": None}
    bill, findings, steps = tidy(reading), [], []

    def add(step, found, good, skipped=False):
        """Record one step: what it found, or the good news if it found nothing."""
        findings.extend(found)
        minor = all(dict(TABLE)[found_row] == NOTE for found_row, *_ in found)
        state = "skipped" if skipped else "ok" if not found else "note" if minor else "problem"
        steps.append({"number": step, "state": state, "text": " ".join(text for _, text, *_ in found) or good})

    problem = check_invoice(bill)
    add(3, [("missing or wrong sums", problem)] if problem else [],
        "Nothing is missing, and items plus tax equal the total.")

    order, shown = None, []
    if plain(bill["vendor_name"]) not in {plain(v["vendor_name"]) for v in vendors}:
        add(4, [("vendor not approved", f"{bill['vendor_name'] or 'The vendor'} is not on the approved list.")], "")
    else:
        own = [o for o in orders if plain(o["vendor_name"]) == plain(bill["vendor_name"])]
        order, text, shown = find_order(bill, own, tolerance)
        add(4, [] if order else [("no clear order", text)], "Approved vendor. " + text)

    can_compare = order and bill["net"] is not None and bill["items"] \
        and all(i["quantity"] and i["unit_price"] for i in bill["items"])
    if can_compare:
        add(5, list(compare(bill, order, history, tolerance)),
            "Item, quantity and price agree, and enough is left on the order.")
    else:
        why = "the bill's details are incomplete" if order else "there is no single order to compare with"
        add(5, [], f"Skipped: {why}.", skipped=True)

    earlier = check_history(bill, history)
    add(6, [earlier] if earlier else [], "Not seen before.")

    ranks = [row for row, _ in TABLE]
    findings.sort(key=lambda found: ranks.index(found[0]))
    if findings:
        decision, reason = dict(TABLE)[findings[0][0]], findings[0][1]
    else:
        decision, reason = APPROVED, f"The bill matches {order['po_number']}, and it has not been billed before."
    balance = None
    if order and bill["net"] is not None:
        balance = {"po_number": order["po_number"], "ordered": float(order["amount"]),
                   "billed": float(remaining(order, history)[0]), "this_bill": float(bill["net"])}
    steps.append({"number": 7, "state": {APPROVED: "ok", NOTE: "note"}.get(decision, "problem"), "text": decision})
    return {"decision": decision, "row": findings[0][0] if findings else "matches",
            "rows": [found[0] for found in findings], "reason": reason, "others": [found[1] for found in findings[1:]],
            "to_pass": what_would_pass(bill, [found[0] for found in findings], order, shown, history, tolerance),
            "orders": [o["po_number"] for o in shown], "balance": balance,
            "steps": steps, "tables": side_by_side(bill, shown, history, earlier[2] if earlier else None, tolerance),
            "record": {"vendor_name": bill["vendor_name"], "invoice_number": bill["invoice_number"],
                       "invoice_date": bill["invoice_date"], "po_number": order["po_number"] if order else None,
                       "net": str(bill["net"]) if bill["net"] is not None else None,
                       "quantity": str(sum(i["quantity"] or 0 for i in bill["items"]))}}
