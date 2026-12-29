"""Every row of the decision table, using the real sample orders. No AI."""
from decimal import Decimal

import pytest

from app import emails, rules, store


def bill(number, vendor, date, po, item, quantity, price, **changes):
    net = quantity * price
    return {"is_invoice": True, "vendor_name": vendor, "invoice_number": number, "invoice_date": date, "po_number": po,
            "items": [{"description": item, "quantity": quantity, "unit_price": price, "amount": net}],
            "amount_before_tax": net, "tax": round(net * 0.18, 2), "total": round(net * 1.18, 2), **changes}


def chairs(number="INV-0012", quantity=20, price=2000.0, date="2026-12-10", **changes):
    return bill(number, "Nilgiri Office Supplies", date, "PO-1042", "Office chairs", quantity, price, **changes)


def boxes(number, price, quantity=1000, **changes):
    return bill(number, "Kaveri Packaging", "2026-12-18", "PO-1060", "Packaging boxes", quantity, price, **changes)


LEAFLETS = bill("DPW/118", "DECCAN PRINT WORKS", "2026-12-17", None, "printed leaflets", 5000, 4.96)


def run_all(*bills, tolerance=rules.TOLERANCE):
    """Runs bills one after another, each seeing the ones before it. Returns the last result."""
    history = []
    for i, reading in enumerate(bills, 1):
        result = rules.run(reading, store.vendors(), store.orders(), history, tolerance)
        record = result["record"]
        if record and record["net"]:
            history.append({**record, "net": Decimal(record["net"]), "quantity": Decimal(record["quantity"]),
                            "decision": result["decision"], "case_number": f"CASE-{i:04d}"})
    return result


SCAN = chairs("INV 12")
SECOND = chairs("INV-0019", 30, date="2026-12-21")


@pytest.mark.parametrize("bills, decision, words", [
    ([chairs()], "Approved", "matches PO-1042"),                                                          # case 0
    ([chairs(), SCAN], "On hold", "Looks like INV-0012, already approved"),                               # case 1
    ([chairs(), SCAN, SECOND], "On hold", "₹20,000 more than what's left on the order. ₹40,000 of ₹80,000"),  # case 2
    ([LEAFLETS], "On hold", "PO-1050 (5,000 printed brochures at ₹5) and PO-1051 (5,000 printed flyers at ₹4.90)"),
    ([boxes("KP-407", 50.5)], "Approved with a note", "1.0% above"),                                      # case 4a
    ([boxes("KP-408", 55.0)], "On hold", "10.0% above"),                                                  # case 4b
])
def test_demo_cases(bills, decision, words):
    result = run_all(*bills)
    assert result["decision"] == decision and words in result["reason"]
    assert [s["number"] for s in result["steps"]] == [3, 4, 5, 6, 7]


@pytest.mark.parametrize("bills, decision, words", [
    ([chairs(), chairs()], "Rejected", "already received as CASE-0001"),
    ([chairs(vendor_name="Unknown Traders")], "On hold", "not on the approved list"),
    ([chairs(vendor_name=None)], "On hold", "not on the approved list"),
    ([chairs(po_number="PO-9999")], "On hold", "not an order we have"),
    ([chairs(po_number="PO-1060")], "On hold", "not an order we have"),                 # another vendor's order
    ([chairs(), chairs(quantity=10)], "On hold", "already received as CASE-0001 for ₹40,000, but this one is for ₹20,000"),
    ([chairs(), chairs(quantity=60)], "On hold", "already received"),                   # above "over what is left"
    ([chairs(), chairs(quantity=10), chairs()], "Rejected", "CASE-0001"),               # an exact copy still wins
    ([chairs(invoice_number=None)], "Sent back", "invoice number"),
    ([chairs(invoice_date="10 Dec")], "Sent back", "invoice date"),
    ([chairs(total=None)], "Sent back", "total"),
    ([chairs(total=48000.0)], "Sent back", "Items plus tax come to ₹47,200"),
    ([chairs(items=[])], "Sent back", "item details"),
    ([chairs(quantity=50, price=1600.0)], "On hold", "only 40 are left"),               # too many, though cheaper
    ([bill("N-1", "Nilgiri Office Supplies", "2026-12-10", "PO-1042", "Office desks", 5, 2000.0)], "On hold", "not the office chairs"),
    ([chairs(is_invoice=False)], "Sent back", "does not look like an invoice"),
])
def test_other_rows(bills, decision, words):
    result = run_all(*bills)
    assert result["decision"] == decision and words in result["reason"]


def test_highest_row_wins_and_the_rest_are_listed():
    result = run_all(chairs(quantity=60, total=1.0))
    assert result["decision"] == "On hold" and "more than what's left" in result["reason"]
    assert any("the total says" in other for other in result["others"])


def test_two_per_cent_is_the_edge():
    assert run_all(boxes("A-1", 51.0))["decision"] == "Approved with a note"
    assert run_all(boxes("A-1", 51.01))["decision"] == "On hold"
    assert run_all(boxes("A-1", 50.5), tolerance=Decimal("0.5"))["decision"] == "On hold"


def test_going_slightly_over_what_is_left_is_noted_but_only_once():
    first = run_all(boxes("A-1", 50.0, quantity=1010))
    assert first["decision"] == "Approved with a note" and "₹500 more than what's left" in first["reason"]
    assert run_all(boxes("A-1", 50.0, quantity=1021))["decision"] == "On hold"
    assert run_all(boxes("A-1", 50.0, quantity=1010), boxes("A-2", 50.0, quantity=1))["decision"] == "On hold"


def test_held_bills_do_not_use_up_the_order():
    assert run_all(chairs(), SECOND, chairs("INV-0020", 20, date="2026-12-22"))["decision"] == "Approved"


def test_a_bill_that_was_sent_back_can_be_sent_again():
    assert run_all(chairs(total=1.0), chairs())["decision"] == "Approved"


def test_a_corrected_amount_is_fine_after_a_bill_was_sent_back():
    assert run_all(chairs(total=1.0), chairs(quantity=10))["decision"] == "Approved"


def marked(table):
    return {(row["label"], cell["text"]) for row in table["rows"] for cell in row["cells"] if cell["state"] == "bad"}


def test_differences_are_marked():
    over = run_all(chairs(), SECOND)["tables"]
    assert marked(over[0]) == {("Quantity", "30"), ("Quantity", "20 left of 40"),
                               ("Before tax", "₹60,000"), ("Before tax", "₹40,000 left of ₹80,000")}
    assert run_all(chairs(), SECOND)["balance"] == {"po_number": "PO-1042", "ordered": 80000, "billed": 40000, "this_bill": 60000}
    earlier, order = run_all(chairs(), SCAN)["tables"]
    assert marked(earlier) == {("Invoice number", "INV 12"), ("Invoice number", "INV-0012")} and not marked(order)
    assert run_all(LEAFLETS)["tables"][0]["columns"] == ["This invoice", "PO-1050", "PO-1051"]


@pytest.mark.parametrize("reading, to, words", [
    (chairs(), "billing@nilgiri-office.example", "has been approved"),
    (LEAFLETS, "accounts@deccan-print.example", "order (PO) number"),
    (chairs(total=None), "billing@nilgiri-office.example", "send a corrected invoice"),
    (chairs(vendor_name="Unknown Traders"), emails.PURCHASING, "Did anyone order from them?"),
    (chairs(is_invoice=False), "", "send the invoice as a PDF"),
])
def test_drafted_email(reading, to, words):
    email = emails.draft(run_all(reading), reading, store.vendors())
    assert email["to"] == to and words in email["body"]


def test_every_row_that_stops_a_bill_has_a_request():
    stops = {row for row, decision in rules.TABLE if decision != rules.NOTE}
    assert stops == set(emails.ASK) | {"vendor not approved"}


NO_NUMBER = chairs(invoice_number=None)


@pytest.mark.parametrize("bills, tolerance, line", [
    ([chairs()], 2, None),
    ([boxes("KP-407", 50.5)], 2, None),                                                 # approved with a note
    ([chairs(), chairs()], 2, None),                                                    # an exact duplicate never passes
    ([chairs(), SCAN], 2, "Can be released if the vendor confirms it's a separate bill."),
    ([chairs(), SECOND], 2, "Would pass at ₹40,800 or less before tax, for up to 20 chairs."),
    ([chairs(), SECOND], 5, "Would pass at ₹42,000 or less before tax, for up to 21 chairs."),
    ([LEAFLETS], 2, "Pick the right order to continue."),
    ([boxes("KP-408", 55.0)], 2, "Would pass at ₹51 per box or less."),
    ([NO_NUMBER], 2, "Needs an invoice number from the vendor."),
    ([chairs(total=1.0)], 2, "Needs a corrected invoice where the sums add up."),
    ([chairs(quantity=40), SECOND], 2, "Nothing is left on PO-1042, so it needs a new or larger order."),
    ([chairs(), chairs(quantity=30)], 2, "Needs all of these: the vendor to confirm the right amount; "
                                         "₹40,800 or less before tax, for up to 20 chairs."),
    ([boxes("KP-408", 55.0, total=1.0)], 2, "Needs all of these: a price of ₹51 per box or less; "
                                            "a corrected invoice where the sums add up."),
])
def test_what_would_make_it_pass(bills, tolerance, line):
    assert run_all(*bills, tolerance=Decimal(tolerance))["to_pass"] == line


@pytest.mark.parametrize("tolerance", [0, 2, 5])
def test_the_stated_amount_passes_and_one_paisa_more_does_not(tolerance):
    allowed, limit = 1 + tolerance / 100, Decimal(tolerance)

    def passes(*bills):
        return run_all(*bills, tolerance=limit)["decision"].startswith("Approved")

    price = round(50 * allowed, 2)
    assert f"{rules.money(price)} per box" in run_all(boxes("K", 55.0), tolerance=limit)["to_pass"]
    assert passes(boxes("K", price)) and not passes(boxes("K", round(price + 0.01, 2)))

    amount, most = 40000 * allowed, int(20 * allowed)
    assert f"{rules.money(amount)} or less before tax, for up to {most} chairs" in run_all(chairs(), SECOND, tolerance=limit)["to_pass"]
    at_limit = chairs("INV-0019", most, amount / most, date="2026-12-21")
    assert passes(chairs(), at_limit)
    assert not passes(chairs(), chairs("INV-0019", most, (amount + 0.01) / most, date="2026-12-21"))
    assert not passes(chairs(), chairs("INV-0019", most + 1, 1000.0, date="2026-12-21"))   # one chair too many


@pytest.mark.parametrize("bills", [[chairs(), SECOND], [boxes("KP-408", 55.0)], [chairs(), SCAN], [LEAFLETS], [NO_NUMBER]])
def test_vendor_emails_never_show_the_allowance(bills):
    result, reading, vendors = run_all(*bills), bills[-1], store.vendors()
    drafts = [emails.draft(result, reading, vendors), *(emails.after_review(d, result, reading, vendors) for d in ("Approved", "Rejected"))]
    for words in (email["subject"] + email["body"] for email in drafts):
        assert result["to_pass"] not in words
        assert not any(secret in words for secret in ("40,800", "₹51", "limit", "2%", "Would pass"))


@pytest.mark.parametrize("terms, due", [
    ({"due_date": "2027-01-05", "payment_days": 30}, "2027-01-05"), ({"payment_days": 30}, "2027-01-09"),
    ({}, None), ({"due_date": "soon"}, None), ({"payment_days": 30, "invoice_date": None}, None)])
def test_due_date(terms, due):
    assert str(rules.due_date(chairs(**terms))) == str(due)


def test_same_vendor_date_and_amount_is_held_whatever_the_number():
    result = run_all(chairs("S-501"), chairs("S-101"))               # one digit misread on a poor scan
    assert result["decision"] == "On hold" and "Looks like S-501, already approved" in result["reason"]
    assert result["to_pass"] == "Can be released if the vendor confirms it's a separate bill."
    assert run_all(chairs("S-501"), chairs("S-101", date="2026-12-11"))["decision"] == "Approved"
    assert run_all(chairs("S-501", vendor_name="Unknown Traders"), chairs("S-101"))["decision"] == "Approved"
