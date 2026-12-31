"""Checks steps 1 and 2 without calling the real AI."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from types import SimpleNamespace

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import dashboard, main, people, reader, store

ANSWER = {"is_invoice": True, "vendor_name": "Deccan Print Works", "invoice_number": "DPW/118",
          "invoice_date": "2026-12-17", "po_number": None, "due_date": None, "payment_days": None,
          "items": [{"description": "printed leaflets", "quantity": 5000, "unit_price": 4.96, "amount": 24800}],
          "amount_before_tax": 24800, "tax": 4464, "total": 29264}

ARYAN = {"username": "aryan", "password": "demo-bills"}         # the demo account shown on the sign-in box


@pytest.fixture
def web(tmp_path, monkeypatch):
    """A fresh, empty app. Set TEST_DATABASE_URL to run the same tests on Postgres. It wipes that database."""
    monkeypatch.setattr(store, "STORAGE", tmp_path / "storage")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    if url := os.getenv("TEST_DATABASE_URL"):
        monkeypatch.setenv("DATABASE_URL", url)
        store.reset()
    monkeypatch.setattr(reader, "WAIT_SECONDS", 0)
    browser = TestClient(main.app)
    assert browser.post("/api/sign-in", json=ARYAN).json() == {"name": "Aryan Agarwal"}
    return browser


def fake_ai(monkeypatch, text):
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    models = SimpleNamespace(generate_content=lambda **_: SimpleNamespace(text=text))
    monkeypatch.setattr(reader.genai, "Client", lambda **_: SimpleNamespace(models=models))


def test_sample_is_saved_and_read(web, monkeypatch):
    fake_ai(monkeypatch, json.dumps(ANSWER))
    case = web.post("/api/samples/case-3-no-PO-number").json()
    assert case["case_number"] == "CASE-0001"
    reading = web.post(f"/api/invoices/{case['id']}/read").json()["reading"]
    assert reading["po_number"] is None and reading["total"] == 29264
    assert web.get(f"/api/invoices/{case['id']}/pdf").content.startswith(b"%PDF")


def test_every_sample_file_exists(web):
    assert all(web.post(f"/api/samples/{name}").status_code == 200 for name in main.SAMPLES)


def test_bad_files_are_refused(web, monkeypatch):
    assert web.post("/api/invoices", content=b"hello").status_code == 400
    monkeypatch.setattr(main, "MAX_BYTES", 10)
    assert web.post("/api/invoices", content=b"%PDF" + b"x" * 20).status_code == 413


@pytest.mark.parametrize("text", ["", '{"is_invoice": true}'])
def test_incomplete_ai_answer_is_an_error_not_a_guess(web, monkeypatch, text):
    fake_ai(monkeypatch, text)
    case = web.post("/api/samples/case-0-INV-0012").json()
    assert web.post(f"/api/invoices/{case['id']}/read").status_code == 502
    assert store.get(case["id"])["reading"] is None


def test_missing_key_gives_a_clear_message(web, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    case = web.post("/api/samples/case-0-INV-0012").json()
    assert "key is missing" in web.post(f"/api/invoices/{case['id']}/read").json()["detail"]


BUSY = reader.errors.ServerError(503, {"error": {"message": "busy"}})
SLOW = httpx2.ReadTimeout("too slow")   # the network library Google's package uses


@pytest.mark.parametrize("problem", [BUSY, SLOW])
@pytest.mark.parametrize("busy, models", [(1, ["main", "backup"]), (2, ["main", "backup", "main"])])
def test_busy_or_slow_models_are_tried_in_turn(web, monkeypatch, problem, busy, models):
    asked = []

    def answer(model, **_):
        asked.append(model)
        if len(asked) <= busy:
            raise problem
        return SimpleNamespace(text=json.dumps(ANSWER))

    fake_ai(monkeypatch, "")
    monkeypatch.setattr(reader.genai, "Client",
                        lambda **_: SimpleNamespace(models=SimpleNamespace(generate_content=answer)))
    case = web.post("/api/samples/case-3-no-PO-number").json()
    assert web.post(f"/api/invoices/{case['id']}/read").json()["reading"]["total"] == 29264
    assert ["backup" if model == reader.BACKUP_MODEL else "main" for model in asked] == models


def test_decision_history_and_reset(web, monkeypatch):
    clean = {**ANSWER, "vendor_name": "Nilgiri Office Supplies", "invoice_number": "INV-0012", "po_number": "PO-1042",
             "items": [{"description": "Office chairs", "quantity": 20, "unit_price": 2000, "amount": 40000}],
             "amount_before_tax": 40000, "tax": 7200, "total": 47200}
    fake_ai(monkeypatch, json.dumps(clean))

    def run_case():
        case = web.post("/api/samples/case-0-INV-0012").json()
        assert web.post(f"/api/invoices/{case['id']}/check").status_code == 409  # not read yet
        web.post(f"/api/invoices/{case['id']}/read")
        first = web.post(f"/api/invoices/{case['id']}/check").json()
        assert web.post(f"/api/invoices/{case['id']}/check").json() == first  # asking twice changes nothing
        return first["result"]["decision"]

    assert run_case() == "Approved"
    assert run_case() == "Rejected"
    numbers = web.get("/api/dashboard").json()
    assert (numbers["bills"], numbers["approved"], numbers["duplicates_rejected"], numbers["no_person_percent"]) == (2, 1, 1, 50)
    assert numbers["runs"][0]["case_number"] == "CASE-0002"
    web.post("/api/reset")
    assert web.get("/api/dashboard").json()["no_person_percent"] is None
    assert web.get("/api/invoices/1/pdf").status_code == 404
    assert run_case() == "Approved"


def test_the_allowance_setting_changes_the_decision(web, monkeypatch):
    dearer = {**ANSWER, "vendor_name": "Kaveri Packaging", "invoice_number": "KP-407", "po_number": "PO-1060",
              "items": [{"description": "Packaging boxes", "quantity": 1000, "unit_price": 50.5, "amount": 50500}],
              "amount_before_tax": 50500, "tax": 9090, "total": 59590}
    fake_ai(monkeypatch, json.dumps(dearer))

    def decide():
        case = web.post("/api/samples/case-4a-1-percent-over").json()
        web.post(f"/api/invoices/{case['id']}/read")
        result = web.post(f"/api/invoices/{case['id']}/check").json()["result"]
        assert result["steps"][-1]["number"] == 8 and result["email"]["body"]
        return result["decision"]

    assert decide() == "Approved with a note"
    web.post("/api/reset")
    assert web.put("/api/tolerance", json={"percent": 0.5}).json() == {"percent": 0.5}
    assert decide() == "On hold"
    assert web.put("/api/tolerance", json={"percent": -1}).status_code == 422
    web.post("/api/reset")
    assert web.get("/api/tolerance").json() == {"percent": 2.0}


NILGIRI = {**ANSWER, "vendor_name": "Nilgiri Office Supplies", "invoice_number": "INV-0019", "po_number": "PO-1042",
           "items": [{"description": "Office chairs", "quantity": 30, "unit_price": 2000, "amount": 60000}],
           "amount_before_tax": 60000, "tax": 10800, "total": 70800}


@pytest.fixture
def run_bill(web, monkeypatch):
    def run(reading):
        fake_ai(monkeypatch, json.dumps(reading))
        case = web.post("/api/samples/case-0-INV-0012").json()
        web.post(f"/api/invoices/{case['id']}/read")
        return web.post(f"/api/invoices/{case['id']}/check").json()
    return run


def test_a_person_picks_the_order_and_it_is_used_up(web, run_bill):
    case = run_bill(ANSWER)
    url = f"/api/invoices/{case['id']}/review"
    assert web.post(url, json={"decision": "Approved"}).status_code == 400               # must pick an order
    assert web.post(url, json={"decision": "Approved", "po_number": "PO-1042"}).status_code == 400
    done = web.post(url, json={"decision": "Approved", "po_number": "PO-1051"}).json()
    assert done["review"]["po_number"] == "PO-1051" and done["review"]["at"]
    assert done["result"]["decision"] == "On hold"                                       # what the rules said is kept
    assert "has been approved" in done["review"]["email"]["body"]
    assert web.post(url, json={"decision": "Rejected"}).status_code == 409               # only once
    numbers = web.get("/api/dashboard").json()
    assert (numbers["held"], numbers["held_amount"], numbers["no_person_percent"]) == (0, 0, 0)
    flyers = {**ANSWER, "invoice_number": "DPW/119", "po_number": "PO-1051",
              "items": [{"description": "Printed flyers", "quantity": 100, "unit_price": 4.9, "amount": 490}],
              "amount_before_tax": 490, "tax": 88.2, "total": 578.2}
    assert "more than what's left" in run_bill(flyers)["result"]["reason"]


def test_a_rejected_bill_cannot_be_sent_again(web, run_bill):
    first = run_bill({**NILGIRI, "vendor_name": "Unknown Traders"})
    web.post(f"/api/invoices/{first['id']}/review", json={"decision": "Approved"})
    run_bill({**NILGIRI, "invoice_number": "INV-0001"})                                  # uses 60,000 of 80,000
    held = run_bill(NILGIRI)
    done = web.post(f"/api/invoices/{held['id']}/review", json={"decision": "Rejected"}).json()
    assert "cannot accept it" in done["review"]["email"]["body"]
    again = run_bill(NILGIRI)["result"]
    assert again["decision"] == "Rejected" and held["case_number"] in again["reason"]


def test_only_bills_on_hold_can_be_reviewed(web, run_bill):
    case = run_bill(NILGIRI)
    assert case["result"]["decision"] == "Approved"
    assert web.post(f"/api/invoices/{case['id']}/review", json={"decision": "Rejected"}).status_code == 409


def test_unpaid_bills_are_listed_until_a_person_marks_them(web, run_bill):
    soon = run_bill({**NILGIRI, "invoice_date": "2026-12-10", "payment_days": 30})
    held = run_bill(ANSWER)
    pay = f"/api/invoices/{held['id']}/paid"
    assert web.post(pay).status_code == 409                                              # still on hold
    web.post(f"/api/invoices/{held['id']}/review", json={"decision": "Approved", "po_number": "PO-1051"})
    bills = dashboard.summary(store.decided(), date(2027, 1, 11))["unpaid"]
    assert [(b["id"], b["due"], b["days_left"]) for b in bills] == [(soon["id"], "2027-01-09", -2), (held["id"], None, None)]
    assert web.post(pay).json()["paid_at"]
    assert web.post(pay).status_code == 409                                              # only once
    assert [b["id"] for b in web.get("/api/dashboard").json()["unpaid"]] == [soon["id"]]


def test_the_dashboard_says_where_every_bill_is_now(web, run_bill):
    paid, copy = run_bill(NILGIRI), run_bill(NILGIRI)
    held = run_bill(ANSWER)
    back = run_bill({**NILGIRI, "invoice_number": None, "invoice_date": "2026-12-20", "po_number": "PO-1080",
                     "items": [{"description": "Filing cabinets", "quantity": 10, "unit_price": 6400, "amount": 64000}],
                     "amount_before_tax": 64000, "tax": 11520, "total": 75520})

    def now():
        return {run["id"]: run["status"] for run in web.get("/api/dashboard").json()["runs"]}
    assert now() == {paid["id"]: "To be paid", copy["id"]: "Rejected", held["id"]: "On hold", back["id"]: "Sent back"}
    web.post(f"/api/invoices/{paid['id']}/paid")
    web.post(f"/api/invoices/{held['id']}/review", json={"decision": "Rejected"})
    assert (now()[paid["id"]], now()[held["id"]]) == ("Paid", "Rejected")
    assert [run["paid_at"] is not None for run in web.get("/api/dashboard").json()["runs"]].count(True) == 1
    track = [(event["case_number"], event["by"], event["what"]) for event in web.get("/api/dashboard").json()["track"]]
    assert sorted(track) == sorted([
        ("CASE-0001", "Rules", "Approved"), ("CASE-0001", "Aryan Agarwal", "Marked as paid"), ("CASE-0002", "Rules", "Rejected"),
        ("CASE-0003", "Rules", "On hold"), ("CASE-0003", "Aryan Agarwal", "Rejected"), ("CASE-0004", "Rules", "Sent back")])
    assert track.index(("CASE-0001", "Aryan Agarwal", "Marked as paid")) < track.index(("CASE-0001", "Rules", "Approved"))


def test_a_rejected_bill_is_never_listed_as_unpaid(web, run_bill):
    run_bill(NILGIRI), run_bill(NILGIRI)
    assert len(web.get("/api/dashboard").json()["unpaid"]) == 1


def test_online_without_a_database_says_so(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    answer = web.get("/api/dashboard")
    assert answer.status_code == 500 and "database is not connected" in answer.json()["detail"]


def test_two_bills_at_once_cannot_both_use_the_same_balance(web, monkeypatch):
    ids = []
    for number in ("INV-0019", "INV-0020"):                    # 60,000 each, but the order is for 80,000
        case = web.post("/api/samples/case-2-INV-0019").json()
        store.save_reading(case["id"], {**NILGIRI, "invoice_number": number, "invoice_date": f"2026-12-{number[-2:]}"})
        ids.append(case["id"])
    with ThreadPoolExecutor(2) as pool:
        decisions = list(pool.map(lambda i: web.post(f"/api/invoices/{i}/check").json()["result"]["decision"], ids))
    assert decisions.count("Approved") == 1


def test_without_signing_in_a_visitor_can_look_but_not_decide(web, run_bill):
    held, good = run_bill(ANSWER), run_bill(NILGIRI)
    visitor = TestClient(main.app)
    assert visitor.get("/api/me").json() == {"name": None}
    assert visitor.post("/api/samples/case-0-INV-0012").status_code == 200
    assert visitor.get("/api/dashboard").json()["held"] == 1
    choice = {"decision": "Approved", "po_number": "PO-1051", "by": "Somebody else"}
    assert visitor.post(f"/api/invoices/{held['id']}/review", json=choice).status_code == 401
    assert visitor.post(f"/api/invoices/{good['id']}/paid").status_code == 401
    assert visitor.put("/api/tolerance", json={"percent": 50}).status_code == 401
    visitor.cookies.set(people.COOKIE, "made-up")
    assert visitor.post(f"/api/invoices/{good['id']}/paid").status_code == 401
    assert store.get(held["id"])["review"] is None and store.get(good["id"])["paid_at"] is None
    done = web.post(f"/api/invoices/{held['id']}/review", json=choice).json()
    assert done["review"]["by"] == "Aryan Agarwal"                                          # never the name the browser sends


def test_wrong_passwords_sign_out_and_old_sessions(web, monkeypatch):
    for wrong in ({**ARYAN, "password": "guess"}, {**ARYAN, "username": "nobody"}):
        assert web.post("/api/sign-in", json=wrong).status_code == 401
    secret = web.cookies[people.COOKIE]
    web.post("/api/reset")
    assert web.get("/api/me").json() == {"name": "Aryan Agarwal"}                           # a reset does not sign you out
    web.post("/api/sign-out")
    web.cookies.set(people.COOKIE, secret)
    assert web.get("/api/me").json() == {"name": None}                                   # the old cookie is dead
    monkeypatch.setattr(people, "HOURS", -1)
    web.cookies.clear()
    web.post("/api/sign-in", json=ARYAN)
    assert web.get("/api/me").json() == {"name": None}                                   # it ran out


def test_a_database_from_before_sign_in_still_works(web, run_bill):
    if os.getenv("DATABASE_URL"):
        store.ready.clear()
    case = run_bill(NILGIRI)
    with store.connect() as run:
        run("ALTER TABLE invoices DROP COLUMN paid_by")
    store.ready.clear()
    assert web.post(f"/api/invoices/{case['id']}/paid").json()["paid_by"] == "Aryan Agarwal"


def test_the_orders_page_shows_what_is_billed_and_left(web, run_bill):
    def order(number):
        return next(o for o in web.get("/api/orders").json() if o["po_number"] == number)
    assert (order("PO-1042")["billed"], order("PO-1042")["left"], order("PO-1042")["bills"]) == (0, 80000, [])
    good, held = run_bill(NILGIRI), run_bill({**NILGIRI, "invoice_number": "INV-0030", "invoice_date": "2026-12-22"})
    assert held["result"]["decision"] == "On hold"                                       # a held bill uses up nothing
    assert (order("PO-1042")["billed"], order("PO-1042")["left"]) == (60000, 20000)
    assert order("PO-1042")["bills"] == [{"id": good["id"], "case_number": "CASE-0001"}]
    flyers = run_bill(ANSWER)
    web.post(f"/api/invoices/{flyers['id']}/review", json={"decision": "Approved", "po_number": "PO-1051"})
    assert order("PO-1051")["bills"][0]["id"] == flyers["id"] and order("PO-1050")["billed"] == 0


CUPBOARDS = {"po_number": "PO-1090", "vendor_name": "Nilgiri Office Supplies", "item": "Steel cupboards", "quantity": 5, "unit_price": "9000.50"}


def test_an_added_order_is_used_for_the_next_bill_and_goes_on_reset(web, run_bill):
    bill = {**NILGIRI, "po_number": "PO-1090", "amount_before_tax": 45002.5, "tax": 8100.45, "total": 53102.95,
            "items": [{"description": "Steel cupboards", "quantity": 5, "unit_price": 9000.5, "amount": 45002.5}]}
    assert run_bill(bill)["result"]["decision"] == "On hold"                             # nobody ordered this yet
    web.post("/api/reset")
    added = web.post("/api/orders", json={**CUPBOARDS, "added_by": "Somebody else"}).json()[-1]
    assert (added["amount"], added["left"], added["added_by"]) == (45002.5, 45002.5, "Aryan Agarwal")
    assert run_bill(bill)["result"]["decision"] == "Approved"
    assert web.get("/api/orders").json()[-1]["left"] == 0
    web.post("/api/reset")
    assert len(web.get("/api/orders").json()) == 6


def test_wrong_orders_are_refused(web):
    assert TestClient(main.app).post("/api/orders", json=CUPBOARDS).status_code == 401
    for change in ({"po_number": "1090"}, {"po_number": "<b>PO-1090</b>"}, {"item": "  "}, {"quantity": 0}, {"quantity": 1.5},
                   {"unit_price": 0}, {"unit_price": "1.005"}, {"unit_price": "NaN"}):
        assert web.post("/api/orders", json={**CUPBOARDS, **change}).status_code == 422, change
    assert web.post("/api/orders", json={**CUPBOARDS, "vendor_name": "Unknown Traders"}).status_code == 400
    assert web.post("/api/orders", json={**CUPBOARDS, "po_number": "PO-1042"}).status_code == 409
    assert web.post("/api/orders", json=CUPBOARDS).status_code == 200
    assert web.post("/api/orders", json=CUPBOARDS).status_code == 409
    assert web.get("/api/vendors").json()[0] == "Nilgiri Office Supplies"
