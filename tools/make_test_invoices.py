"""Makes the 30 test bills and, next to them, the right answers. Every vendor and bill is made up.

Run:  python -X utf8 tools/make_test_invoices.py     then     python -X utf8 tools/run_test.py
The answers come from the decision table in the plan, worked out by hand below, before the app sees a bill.
"""
import csv
import random
import subprocess
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from make_invoices import BUYER, H, W, money, sample_marks, text
from PIL import Image, ImageChops, ImageFilter
from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent.parent / "test-invoices"
OK, NOTE, HOLD, BACK, NO = "Approved", "Approved with a note", "On hold", "Sent back", "Rejected"
pdfmetrics.registerFont(TTFont("Hand", "C:/Windows/Fonts/segoepr.ttf"))
pdfmetrics.registerFont(TTFont("Hand-B", "C:/Windows/Fonts/segoeprb.ttf"))
pdfmetrics.registerFont(TTFont("Type", "C:/Windows/Fonts/cour.ttf"))
pdfmetrics.registerFont(TTFont("Type-B", "C:/Windows/Fonts/courbd.ttf"))

ORDERS = [  # order, vendor, item, quantity, price
    ("PO-2001", "Sahyadri Stationers", "A4 paper reams", 500, "240"), ("PO-2002", "Sahyadri Stationers", "Whiteboard markers", 1000, "18"),
    ("PO-2003", "Godavari Electricals", "LED tube lights", 200, "350"), ("PO-2004", "Godavari Electricals", "Ceiling fans", 50, "1800"),
    ("PO-2005", "Malwa Furniture House", "Steel cupboards", 10, "8500"), ("PO-2006", "Malwa Furniture House", "Study tables", 40, "3200"),
    ("PO-2007", "Nilgiri Office Supplies", "Office chairs", 60, "2100"), ("PO-2008", "Nilgiri Office Supplies", "Filing cabinets", 12, "6400"),
    ("PO-2009", "Deccan Print Works", "Exam booklets", 10000, "3.25"), ("PO-2010", "Deccan Print Works", "Answer sheets", 20000, "1.60"),
    ("PO-2011", "Kaveri Packaging", "Courier bags", 3000, "6"), ("PO-2012", "Kaveri Packaging", "Packing tape rolls", 400, "45"),
    ("PO-2013", "Nilgiri Office Supplies", "Visitor chairs", 40, "2080"),
]
# Each vendor's own look: font, colour, words for number / date / order, date format, currency sign, table lines, tax in two halves
LOOK = {
    "Sahyadri Stationers": ("Type", "#222222", "Bill No", "Dt.", "Your P.O.", "%d.%m.%Y", "Rs. ", False, True),
    "Godavari Electricals": ("Sans", "#8A2B1D", "Invoice #", "Date of issue", "Ref. order", "%d-%b-%y", "₹ ", True, True),
    "Malwa Furniture House": ("Hand", "#1B3A8A", "No.", "Date", "Order no.", "%d/%m/%Y", "", True, False),
    "Nilgiri Office Supplies": ("Clean", "#1F4E79", "Invoice no.", "Invoice date", "PO number", "%d %b %Y", "₹", True, True),
    "Deccan Print Works": ("Serif", "#000000", "Bill No", "Date", "Against order", "%d %B %Y", "Rs. ", True, False),
    "Kaveri Packaging": ("Sans", "#2E6B4F", "Invoice", "Issued", "Your order", "%d/%m/%Y", "INR ", False, False),
    "Coromandel Traders": ("Serif", "#6A3D9A", "Invoice No.", "Date", "PO", "%d %b %Y", "₹", True, False),
}
S, G, M, N, D, K = list(LOOK)[:6]


def bill(answer, why, vendor, number, day, po, *items, page="clean", terms="", days=None, due="", title="TAX INVOICE", total_off=0):
    return dict(answer=answer, why=why, vendor=vendor, number=number, date=f"2026-12-{day:02d}" if day else "", po=po, page=page, terms=terms,
                items=[(name, qty, Decimal(price)) for name, qty, price in items], title=title, total_off=total_off,
                due=due or (str(date(2026, 12, day) + timedelta(days=days)) if days else ""))


# In the order they arrive. The history matters: approved bills use up their order.
BILLS = [
    bill(OK, "matches", S, "S-501", 2, "PO-2001", ("A4 paper reams", 100, "240"), terms="Payment within 30 days", days=30),
    bill(OK, "matches, uses all of PO-2003", G, "GE/26/071", 2, "PO-2003", ("LED tube lights", 200, "350"), terms="Terms: Net 45", days=45),
    bill(OK, "matches, handwritten style", M, "88", 3, "PO-2005", ("Steel cupboards", 4, "8500"), page="scan"),
    bill(OK, "matches, scan", N, "INV-0031", 3, "PO-2007", ("Office chairs", 30, "2100"), page="scan", terms="Due date: 15 Jan 2027", due="2027-01-15"),
    bill(OK, "matches", D, "DPW/131", 4, "PO-2009", ("Exam booklets", 10000, "3.25")),
    bill(OK, "matches, day/month date", K, "KP-420", 5, "PO-2011", ("Courier bags", 1000, "6"), terms="Kindly pay in 15 days", days=15),
    bill(NO, "exact copy of S-501", S, "S-501", 2, "PO-2001", ("A4 paper reams", 100, "240"), page="poor"),
    bill(HOLD, "S-501 again with another number", S, "S/0501", 2, "PO-2001", ("A4 paper reams", 100, "240")),
    bill(HOLD, "nothing is left on PO-2003", G, "GE/26/072", 8, "PO-2003", ("LED tube lights", 5, "350")),
    bill(HOLD, "price 4.7% too high", M, "89", 8, "PO-2005", ("Steel cupboards", 6, "8900"), page="photo"),
    bill(NOTE, "price 1.6% high", M, "90", 9, "PO-2006", ("Study tables", 40, "3250")),
    bill(OK, "no order number, but only PO-2004 fits", G, "GE/26/075", 9, "", ("Ceiling fans", 20, "1800")),
    bill(HOLD, "no order number, two chair orders fit", N, "INV-0033", 9, "", ("Chairs", 10, "2090")),
    bill(BACK, "invoice number missing", K, "", 10, "PO-2011", ("Courier bags", 500, "6")),
    bill(BACK, "total is ₹900 too high", S, "S-507", 10, "PO-2002", ("Whiteboard markers", 500, "18"), total_off=900),
    bill(BACK, "date missing", D, "DPW/134", None, "PO-2010", ("Answer sheets", 20000, "1.60"), page="scan"),
    bill(HOLD, "vendor not on the approved list", "Coromandel Traders", "CT-19", 11, "PO-2001", ("A4 paper reams", 50, "240")),
    bill(BACK, "a quotation, not a bill", M, "Q-14", 11, "", ("Study tables", 10, "3200"), title="QUOTATION"),
    bill(HOLD, "another vendor's order number", K, "KP-424", 11, "PO-2009", ("Courier bags", 500, "6")),
    bill(HOLD, "INV-0031 used again for another amount", N, "INV-0031", 12, "PO-2007", ("Office chairs", 25, "2100")),
    bill(OK, "matches, the rest of PO-2007", N, "INV-0035", 14, "PO-2007", ("Office chairs", 30, "2100"), page="photo"),
    bill(NOTE, "price 1.7% high", K, "KP-427", 14, "PO-2011", ("Courier bags", 2000, "6.10"), page="scan"),
    bill(NOTE, "exactly 2% over the order", K, "KP-428", 15, "PO-2012", ("Packing tape rolls", 408, "45")),
    bill(OK, "same goods, worded differently", S, "S-519", 15, "PO-2001", ("A4 copier paper, 75 gsm", 50, "240")),
    bill(HOLD, "item is not on the order", M, "93", 16, "PO-2005", ("Wooden stools", 5, "900")),
    bill(OK, "a real second bill for the same amount", S, "S-512", 16, "PO-2001", ("A4 paper reams", 100, "240"), page="sideways"),
    bill(OK, "matches, two lines", N, "INV-0038", 17, "PO-2008", ("Filing cabinets, grey", 6, "6400"), ("Filing cabinets, black", 4, "6400")),
    bill(OK, "matches, very poor scan", G, "GE/26/081", 17, "PO-2004", ("Ceiling fans", 10, "1800"), page="poor"),
    bill(HOLD, "one of two items is not on the order", S, "S-522", 18, "PO-2001", ("A4 paper reams", 20, "240"), ("Staplers", 10, "150")),
    bill(BACK, "a delivery note, not a bill", D, "DC-77", 18, "PO-2010", ("Answer sheets", 20000, "1.60"), title="DELIVERY CHALLAN"),
]


def sums(b):
    net = sum(qty * price for _, qty, price in b["items"])
    tax = net * Decimal("0.18")
    return net, tax, net + tax + b["total_off"]


def draw(path, b):
    font, colour, no, dated, order, day_format, sign, lines, halves = LOOK[b["vendor"]]
    bold, colour = font + "-B", HexColor(colour)
    slip = b["title"] == "DELIVERY CHALLAN"     # a delivery note shows quantities, not money
    net, tax, total = sums(b)
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    c.setTitle("SAMPLE test bill")
    sample_marks(c)
    text(c, 50, H - 70, b["vendor"], bold, 20, colour)
    text(c, 50, H - 88, "Example Road, India   GSTIN: SAMPLE ONLY", font, 9)
    text(c, W - 50, H - 118, b["title"], bold, 13, colour, "right")
    details = [(no, b["number"]), (dated, date.fromisoformat(b["date"]).strftime(day_format) if b["date"] else ""), (order, b["po"])]
    y = H - 145
    for label, value in details:
        if value:                               # a missing detail is simply not printed
            text(c, 50, y, f"{label}: {value}", font, 11)
            y -= 19
    text(c, W - 50, H - 145, "To: " + BUYER[0], font, 11, align="right")
    text(c, W - 50, H - 163, BUYER[1], font, 10, align="right")
    y = H - 235
    heads = [(50, "Particulars", "left"), (345, "Qty", "right")] + ([] if slip else [(435, "Rate", "right"), (W - 50, "Amount", "right")])
    for x, words, align in heads:
        text(c, x, y, words, bold, 11, colour, align)
    c.setStrokeColor(colour if lines else HexColor("#BBBBBB"))
    c.line(50, y - 8, W - 50, y - 8)
    for name, qty, price in b["items"]:
        y -= 28
        cells = [(50, name, "left"), (345, f"{qty:,}", "right")] + ([] if slip else [(435, money(price), "right"), (W - 50, money(qty * price), "right")])
        for x, words, align in cells:
            text(c, x, y, words, font, 11, align=align)
        if lines:
            c.line(50, y - 9, W - 50, y - 9)
    y -= 45
    taxes = [("CGST 9%", tax / 2), ("SGST 9%", tax / 2)] if halves else [("GST 18%", tax)]
    for label, value in [] if slip else [("Taxable value", net), *taxes, ("TOTAL", total)]:
        face = bold if label == "TOTAL" else font
        text(c, 435, y, label, face, 11, align="right")
        text(c, W - 50, y, sign + money(value), face, 11, align="right")
        y -= 20
    text(c, 50, y - 30, "Goods received by: ____________" if slip else b["terms"], font, 10, black)
    c.save()


def photograph(clean, path, how, seed):
    """Turns a clean page into a picture: a scan, a very poor scan, a sideways scan or a phone photo."""
    picture = clean.with_suffix("")
    subprocess.run(["pdftoppm", "-r", "70" if how == "poor" else "130", "-png", "-singlefile", str(clean), str(picture)], check=True)
    page = Image.open(f"{picture}.png").convert("L")
    tilt, blur, noise = {"scan": (1.5, .7, .08), "poor": (-3, .8, .2), "sideways": (91, .7, .1), "photo": (4, .8, .06)}[how]
    page = page.rotate(tilt, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=200).filter(ImageFilter.GaussianBlur(blur))
    if how == "photo":                          # one side of the page is in shadow
        shade = Image.linear_gradient("L").rotate(90).resize(page.size).point(lambda v: 110 + v * 145 // 255)
        page = ImageChops.multiply(page, shade)
    speckle = Image.frombytes("L", page.size, random.Random(seed).randbytes(page.width * page.height))
    Image.blend(page, speckle, noise).save(path, "PDF", resolution=130, quality=35 if how == "poor" else 65, title="SAMPLE scan")


def write(name, head, rows):
    with open(OUT / name, "w", encoding="utf-8-sig", newline="") as file:
        csv.writer(file).writerows([head, *rows])


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    write("purchase_orders.csv", ["po_number", "vendor_name", "item", "quantity", "unit_price", "amount_before_tax"],
          [(po, vendor, item, qty, price, qty * Decimal(price)) for po, vendor, item, qty, price in ORDERS])
    answers = []
    for i, b in enumerate(BILLS, 1):
        name = f"test-{i:02d}.pdf"
        net, tax, total = sums(b)
        answers.append([name, b["answer"], b["why"], b["page"], b["vendor"], b["number"], b["date"], b["po"], net, total, b["due"]])
        with tempfile.TemporaryDirectory() as folder:
            clean = Path(folder) / "clean.pdf"
            draw(OUT / name if b["page"] == "clean" else clean, b)
            if b["page"] != "clean":
                photograph(clean, OUT / name, b["page"], i)
    write("answers.csv", ["file", "right_decision", "why", "page", "vendor", "number", "date", "po", "before_tax", "total", "due"], answers)
    print(f"{len(BILLS)} bills. Should pass: {sum(b['answer'] in (OK, NOTE) for b in BILLS)}. "
          f"Should be stopped: {sum(b['answer'] not in (OK, NOTE) for b in BILLS)}.")
