"""The web app: receive an invoice, read it with AI, then decide with fixed rules."""
import os
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import dashboard, emails, people, reader, rules, store

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
MAX_BYTES = 4 * 1024 * 1024         # the online host refuses anything over 4.5 MB
SAMPLES = {
    "case-0-INV-0012": {"case": "0", "title": "Clean bill, 20 chairs", "vendor": "Nilgiri Office Supplies"},
    "case-1-scan-INV-12": {"case": "1", "title": "Same bill, scanned", "vendor": "Nilgiri Office Supplies"},
    "case-2-INV-0019": {"case": "2", "title": "30 more chairs", "vendor": "Nilgiri Office Supplies"},
    "case-3-no-PO-number": {"case": "3", "title": "No order number", "vendor": "Deccan Print Works"},
    "case-4a-1-percent-over": {"case": "4a", "title": "Price 1% higher", "vendor": "Kaveri Packaging"},
    "case-4b-10-percent-over": {"case": "4b", "title": "Price 10% higher", "vendor": "Kaveri Packaging"},
    "case-5-payment-late": {"case": "5", "title": "Unpaid bill, now late", "vendor": "Kaveri Packaging"},
    "case-6-no-invoice-number": {"case": "6", "title": "No invoice number", "vendor": "Nilgiri Office Supplies"},
}
app = FastAPI(title="Invoice check", description="The screens use this API for every action. Made-up data only.",
              openapi_tags=[{"name": name} for name in ("Bills", "Orders", "Dashboard and settings", "People")])
app.mount("/static", StaticFiles(directory=ROOT / "app/static"))


@app.exception_handler(store.NoDatabase)
def no_database(request, error):
    return JSONResponse({"detail": str(error)}, 500)


def find(invoice_id):
    invoice = store.get(invoice_id)
    if invoice is None:
        raise HTTPException(404, "No such case.")
    return invoice


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(ROOT / "app/static/index.html")


class SignIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=100)


@app.post("/api/sign-in", tags=["People"], summary="Sign in")
def sign_in(form: SignIn, response: Response):
    person = people.sign_in(form.username, form.password)
    if not person:
        raise HTTPException(401, "Wrong username or password.")
    name, token = person
    response.set_cookie(people.COOKIE, token, max_age=people.HOURS * 3600, httponly=True, samesite="strict",
                        secure=bool(os.getenv("VERCEL")))       # pages cannot read it, and other sites cannot use it
    return {"name": name}


@app.post("/api/sign-out", tags=["People"], summary="Sign out")
def sign_out(request: Request, response: Response):
    people.sign_out(request)
    response.delete_cookie(people.COOKIE)
    return {"name": None}


@app.get("/api/me", tags=["People"], summary="Who is signed in")
def me(request: Request):
    return {"name": people.who(request)}


@app.get("/api/samples", tags=["Bills"], summary="List the sample bills")
def samples():
    return SAMPLES


@app.post("/api/samples/{name}", tags=["Bills"], summary="Receive a sample bill")
def receive_sample(name: str):
    if name not in SAMPLES:
        raise HTTPException(404, "No such sample.")
    return store.receive(f"{name}.pdf", (ROOT / "samples" / f"{name}.pdf").read_bytes())


@app.post("/api/invoices", tags=["Bills"], summary="Receive a bill (PDF)")
async def receive_upload(request: Request, file_name: str = "invoice.pdf"):
    pdf = b""
    async for chunk in request.stream():
        pdf += chunk
        if len(pdf) > MAX_BYTES:
            raise HTTPException(413, "That file is over 4 MB. Please upload a smaller PDF.")
    if not pdf.startswith(b"%PDF"):
        raise HTTPException(400, "That file is not a PDF. Please upload the invoice as a PDF.")
    return store.receive(file_name[:200], pdf)


@app.post("/api/invoices/{invoice_id}/read", tags=["Bills"], summary="AI reads the bill")
def read(invoice_id: int):
    if find(invoice_id)["reading"]:
        return find(invoice_id)
    try:
        reading = reader.read_invoice(store.pdf(invoice_id))
    except reader.ReadError as error:
        raise HTTPException(502, str(error))
    store.save_reading(invoice_id, reading)
    return find(invoice_id)


@app.post("/api/invoices/{invoice_id}/check", tags=["Bills"], summary="Fixed rules decide")
def check(invoice_id: int):
    with store.one_at_a_time():
        invoice = find(invoice_id)
        if not invoice["reading"]:
            raise HTTPException(409, "This invoice has not been read yet.")
        if not invoice["result"]:
            vendors = store.vendors()
            result = rules.run(invoice["reading"], vendors, store.orders(),
                               store.history(invoice_id), store.tolerance())
            result["email"] = email = emails.draft(result, invoice["reading"], vendors)
            to = f" to {email['to']}" if email["to"] else ""
            result["steps"].append({"number": 8, "state": "ok",
                                    "text": f"Email drafted{to}. A person checks and sends it."})
            store.save_result(invoice_id, result)
    return find(invoice_id)


class Choice(BaseModel):
    decision: Literal["Approved", "Rejected"]
    po_number: str | None = None


@app.post("/api/invoices/{invoice_id}/review", tags=["Bills"], summary="A person approves or rejects")
def review(invoice_id: int, choice: Choice, name: str = Depends(people.signed_in)):
    """A signed-in person decides a bill the rules put on hold."""
    with store.one_at_a_time():
        invoice = find(invoice_id)
        result = invoice["result"]
        if not result or result["decision"] != rules.HOLD:
            raise HTTPException(409, "Only a bill on hold can be reviewed.")
        if invoice["review"]:
            raise HTTPException(409, "This bill was already reviewed.")
        order = result["record"]["po_number"]
        if choice.decision == rules.APPROVED and not order and result["orders"]:
            if choice.po_number not in result["orders"]:
                raise HTTPException(400, "Pick which order this bill is for.")
            order = choice.po_number
        email = emails.after_review(choice.decision, result, invoice["reading"], store.vendors())
        store.save_review(invoice_id, choice.decision, order, email, name)
    return find(invoice_id)


@app.post("/api/invoices/{invoice_id}/paid", tags=["Bills"], summary="Mark a bill as paid")
def paid(invoice_id: int, name: str = Depends(people.signed_in)):
    """A signed-in person marks an approved bill as paid."""
    with store.one_at_a_time():
        invoice = find(invoice_id)
        if not dashboard.is_approved(invoice):
            raise HTTPException(409, "Only an approved bill can be marked as paid.")
        if invoice["paid_at"]:
            raise HTTPException(409, "This bill is already marked as paid.")
        store.save_paid(invoice_id, name)
    return find(invoice_id)


@app.get("/api/invoices/{invoice_id}", tags=["Bills"], summary="Get a bill and its decision")
def show(invoice_id: int):
    return find(invoice_id)


@app.get("/api/orders", tags=["Orders"], summary="List the orders")
def show_orders():
    return dashboard.order_list(store.orders(), store.history(None), store.decided())


class NewOrder(BaseModel):
    po_number: str = Field(pattern=r"^PO-[0-9]{3,6}$")
    vendor_name: str
    item: str = Field(min_length=2, max_length=60, pattern=r"[A-Za-z]{2}")
    quantity: int = Field(ge=1, le=100_000)
    unit_price: Decimal = Field(gt=0, le=1_000_000, decimal_places=2)


@app.post("/api/orders", tags=["Orders"], summary="Add an order")
def add_order(new: NewOrder, name: str = Depends(people.signed_in)):
    """A signed-in person adds an order. The next bill is compared with it too."""
    with store.one_at_a_time():
        if new.vendor_name not in [vendor["vendor_name"] for vendor in store.vendors()]:
            raise HTTPException(400, "That vendor is not on the approved list.")
        if new.po_number in [order["po_number"] for order in store.orders()]:
            raise HTTPException(409, f"{new.po_number} is already used. Pick another order number.")
        today = datetime.now(dashboard.INDIA).date().isoformat()
        store.add_order({**new.model_dump(), "item": new.item.strip(), "order_date": today}, name)
    return show_orders()


@app.get("/api/vendors", tags=["Orders"], summary="List the approved vendors")
def show_vendors():
    """The approved vendors. Only they can have an order."""
    return [vendor["vendor_name"] for vendor in store.vendors()]


@app.get("/api/dashboard", tags=["Dashboard and settings"], summary="Get the dashboard numbers")
def show_dashboard():
    return dashboard.summary(store.decided())


class Setting(BaseModel):
    percent: Decimal = Field(ge=0, le=50, decimal_places=2)


@app.get("/api/tolerance", tags=["Dashboard and settings"], summary="Get the price limit")
def get_tolerance():
    return {"percent": float(store.tolerance())}


@app.put("/api/tolerance", tags=["Dashboard and settings"], summary="Change the price limit",
         dependencies=[Depends(people.signed_in)])
def set_tolerance(setting: Setting):
    with store.one_at_a_time():
        store.set_tolerance(setting.percent)
    return get_tolerance()


@app.post("/api/reset", tags=["Dashboard and settings"], summary="Reset the demo")
def reset():
    with store.one_at_a_time():
        store.reset()
    return {"ok": True}


@app.get("/api/invoices/{invoice_id}/pdf", tags=["Bills"], summary="Get the PDF of a bill")
def pdf(invoice_id: int):
    find(invoice_id)
    return Response(store.pdf(invoice_id), media_type="application/pdf", headers={"Cache-Control": "no-store"})
