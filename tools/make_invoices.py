"""Makes the sample invoice PDFs in ../samples. Every vendor and bill is made up.

Run from anywhere:  python -X utf8 make_invoices.py
Needs: reportlab, pillow, and pdftoppm (only for the scanned copy).
To change a bill, edit INVOICES below. The sums are worked out from it.
"""
import random
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent.parent / "samples"
W, H = A4
GST = Decimal("0.18")
BUYER = ["Malabar Learning Centre", "4 Example Road, Kochi, Kerala"]

# file name, layout, invoice number, date, PO number, item, quantity, unit price
INVOICES = [
    ("case-0-INV-0012", "nilgiri", "INV-0012", "10 Dec 2026", "PO-1042", "Office chairs", 20, "2000.00"),
    ("case-1-scan-INV-12", "nilgiri", "INV 12", "10 Dec 2026", "PO-1042", "Office chairs", 20, "2000.00"),
    ("case-2-INV-0019", "nilgiri", "INV-0019", "21 Dec 2026", "PO-1042", "Office chairs", 30, "2000.00"),
    ("case-3-no-PO-number", "deccan", "DPW/118", "17 Dec 2026", None, "Printed leaflets", 5000, "4.96"),
    ("case-4a-1-percent-over", "kaveri", "KP-407", "18 Dec 2026", "PO-1060", "Packaging boxes", 1000, "50.50"),
    ("case-4b-10-percent-over", "kaveri", "KP-408", "18 Dec 2026", "PO-1060", "Packaging boxes", 1000, "55.00"),
    ("case-5-payment-late", "kaveri", "KP-401", "10 Dec 2026", "PO-1070", "Courier bags", 2000, "6.00"),
    ("case-6-no-invoice-number", "nilgiri", None, "22 Dec 2026", "PO-1080", "Filing cabinets", 10, "6400.00"),
]

for name, file in {"Sans": "arial", "Sans-B": "arialbd", "Serif": "times", "Serif-B": "timesbd",
                   "Clean": "calibri", "Clean-B": "calibrib"}.items():
    pdfmetrics.registerFont(TTFont(name, f"C:/Windows/Fonts/{file}.ttf"))


def money(value):
    """47200 -> 47,200.00 and 150000 -> 1,50,000.00 (Indian commas)."""
    whole, paise = f"{value:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(groups + [tail]) + "." + paise


def text(c, x, y, words, font="Sans", size=10, color=black, align="left"):
    c.setFont(font, size)
    c.setFillColor(color)
    {"left": c.drawString, "right": c.drawRightString, "center": c.drawCentredString}[align](x, y, words)


def sample_marks(c):
    """Pale SAMPLE across the page (drawn first, so it sits behind) and a plain footer."""
    c.saveState()
    c.translate(W / 2, H / 2 - 60)
    c.rotate(40)
    text(c, 0, 0, "SAMPLE", "Sans-B", 120, HexColor("#F1F1F1"), "center")
    c.restoreState()
    text(c, W / 2, 28, "SAMPLE - made-up vendor and bill for a software demo. Not a real invoice.",
         "Sans", 8, HexColor("#777777"), "center")


def nilgiri(c, inv):
    """Blue band on top, full grid table."""
    blue = HexColor("#1F4E79")
    c.setFillColor(blue)
    c.rect(0, H - 95, W, 95, stroke=0, fill=1)
    text(c, 45, H - 50, "Nilgiri Office Supplies", "Sans-B", 20, white)
    text(c, 45, H - 70, "12 Sample Street, Coimbatore, Tamil Nadu  |  billing@nilgiri-office.example", size=9, color=white)
    text(c, W - 45, H - 50, "TAX INVOICE", "Sans-B", 14, white, "right")
    text(c, 45, H - 130, "Bill to", "Sans-B", 10, blue)
    for i, line in enumerate(BUYER):
        text(c, 45, H - 146 - 14 * i, line)
    for i, (label, value) in enumerate([("Invoice no.", inv["number"] or ""), ("Invoice date", inv["date"]),
                                        ("PO number", inv["po"]), ("GSTIN", "SAMPLE ONLY")]):
        text(c, 350, H - 130 - 16 * i, label, "Sans-B", 10, blue)
        text(c, W - 45, H - 130 - 16 * i, value, align="right")
    top, cols = H - 225, [45, 80, 290, 350, 445, W - 45]
    c.setFillColor(blue)
    c.rect(45, top, W - 90, 24, stroke=0, fill=1)
    for x, words, align in [(52, "#", "left"), (88, "Description", "left"), (342, "Qty", "right"),
                            (437, "Rate (₹)", "right"), (W - 53, "Amount (₹)", "right")]:
        text(c, x, top + 8, words, "Sans-B", 10, white, align)
    for x, words, align in [(52, "1", "left"), (88, inv["item"], "left"), (342, str(inv["qty"]), "right"),
                            (437, money(inv["price"]), "right"), (W - 53, money(inv["net"]), "right")]:
        text(c, x, top - 19, words, align=align)
    c.setStrokeColor(HexColor("#9AA9B8"))
    c.grid(cols, [top + 24, top, top - 32])
    for i, (label, value) in enumerate([("Total before tax", inv["net"]), ("GST 18%", inv["tax"]),
                                        ("Total payable", inv["total"])]):
        font = "Sans-B" if i == 2 else "Sans"
        text(c, 350, top - 60 - 20 * i, label, font, 11)
        text(c, W - 53, top - 60 - 20 * i, "₹ " + money(value), font, 11, align="right")
    c.line(350, top - 86, W - 45, top - 86)
    text(c, 45, top - 170, "Payment due within 30 days of the invoice date.", size=9)
    text(c, W - 45, top - 170, "For Nilgiri Office Supplies", size=9, align="right")


def deccan(c, inv):
    """Old-style printed bill: serif, centred, boxed. It has no PO number."""
    c.setStrokeColor(black)
    c.rect(40, 330, W - 80, H - 375)
    c.rect(43, 333, W - 86, H - 381)
    text(c, W / 2, H - 85, "DECCAN PRINT WORKS", "Serif-B", 24, align="center")
    text(c, W / 2, H - 103, "Offset and Digital Printers", "Serif", 12, align="center")
    text(c, W / 2, H - 119, "Shed 7, Example Estate, Hyderabad, Telangana  -  accounts@deccan-print.example",
         "Serif", 10, align="center")
    text(c, W / 2, H - 133, "GSTIN: SAMPLE ONLY", "Serif", 10, align="center")
    c.line(43, H - 145, W - 43, H - 145)
    text(c, 58, H - 168, f"Bill No: {inv['number']}", "Serif-B", 12)
    text(c, W - 58, H - 168, f"Date: {inv['date']}", "Serif-B", 12, align="right")
    text(c, 58, H - 192, "To:  " + ", ".join(BUYER), "Serif", 12)
    c.line(43, H - 210, W - 43, H - 210)
    y = H - 228
    text(c, 58, y, "Particulars", "Serif-B", 12)
    text(c, W - 58, y, "Rs.", "Serif-B", 12, align="right")
    c.line(43, y - 8, W - 43, y - 8)
    text(c, 58, y - 32, f"{inv['qty']:,} {inv['item'].lower()}", "Serif", 13)
    text(c, 58, y - 49, f"@ Rs. {inv['price']} each", "Serif", 11)
    text(c, W - 58, y - 32, money(inv["net"]), "Serif", 13, align="right")
    c.line(43, y - 130, W - 43, y - 130)
    for i, (label, value) in enumerate([("Sub-total", inv["net"]), ("Add GST @ 18%", inv["tax"]),
                                        ("GRAND TOTAL", inv["total"])]):
        font = "Serif-B" if i == 2 else "Serif"
        text(c, 430, y - 150 - 20 * i, label, font, 12, align="right")
        text(c, W - 58, y - 150 - 20 * i, money(value), font, 12, align="right")
    c.line(43, y - 200, W - 43, y - 200)
    text(c, 58, 350, "Thank you for your business.", "Serif", 11)
    text(c, W - 58, 350, "Authorised signatory", "Serif", 11, align="right")


def kaveri(c, inv):
    """Modern: green side strip, big total on top, no table lines."""
    green, grey = HexColor("#2E6B4F"), HexColor("#666666")
    c.setFillColor(green)
    c.rect(0, 0, 14, H, stroke=0, fill=1)
    text(c, 50, H - 70, "Kaveri Packaging", "Clean-B", 22, green)
    text(c, 50, H - 87, "Plot 9, Sample Layout, Mysuru, Karnataka", "Clean", 10, grey)
    text(c, 50, H - 100, "billing@kaveri-packaging.example   GSTIN: SAMPLE ONLY", "Clean", 10, grey)
    text(c, W - 50, H - 66, "Amount due", "Clean", 11, grey, "right")
    text(c, W - 50, H - 92, "₹" + money(inv["total"]), "Clean-B", 24, align="right")
    for x, label, value in [(50, "Invoice", inv["number"]), (170, "Issued", inv["date"]),
                            (290, "Your order", inv["po"]), (400, "Billed to", BUYER[0])]:
        text(c, x, H - 150, label, "Clean", 10, grey)
        text(c, x, H - 166, value, "Clean-B", 12)
    y = H - 225
    for x, label, align in [(50, "Item", "left"), (320, "Units", "right"), (420, "Price per unit", "right"),
                            (W - 50, "Amount", "right")]:
        text(c, x, y, label, "Clean", 10, grey, align)
    c.setStrokeColor(green)
    c.line(50, y - 8, W - 50, y - 8)
    for x, value, align in [(50, inv["item"], "left"), (320, f"{inv['qty']:,}", "right"),
                            (420, "₹" + money(inv["price"]), "right"), (W - 50, "₹" + money(inv["net"]), "right")]:
        text(c, x, y - 28, value, "Clean", 12, align=align)
    c.line(50, y - 42, W - 50, y - 42)
    for i, (label, value) in enumerate([("Before tax", inv["net"]), ("GST (18%)", inv["tax"]),
                                        ("Total", inv["total"])]):
        font = "Clean-B" if i == 2 else "Clean"
        text(c, 420, y - 68 - 20 * i, label, font, 12, align="right")
        text(c, W - 50, y - 68 - 20 * i, "₹" + money(value), font, 12, align="right")
    text(c, 50, y - 170, "Please pay by bank transfer within 15 days.", "Clean", 10, grey)


def make_pdf(path, layout, inv):
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    c.setTitle(f"SAMPLE invoice {inv['number'] or ''}".strip())
    sample_marks(c)
    {"nilgiri": nilgiri, "deccan": deccan, "kaveri": kaveri}[layout](c, inv)
    c.save()


def make_scan(clean_pdf, path):
    """Turn a clean PDF into a picture of the page: grey, slightly tilted, soft and speckled."""
    picture = clean_pdf.with_suffix("")
    subprocess.run(["pdftoppm", "-r", "150", "-png", "-singlefile", str(clean_pdf), str(picture)], check=True)
    page = Image.open(f"{picture}.png").convert("L")
    page = page.rotate(1.2, resample=Image.Resampling.BICUBIC, fillcolor=235).filter(ImageFilter.GaussianBlur(0.8))
    speckle = Image.frombytes("L", page.size, random.Random(12).randbytes(page.width * page.height))
    page = Image.blend(ImageChops.multiply(page, Image.new("L", page.size, 243)), speckle, 0.09)
    page.save(path, "PDF", resolution=150, quality=70, title="SAMPLE scan")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name, layout, number, date, po, item, qty, price in INVOICES:
        net = qty * Decimal(price)
        inv = dict(number=number, date=date, po=po, item=item, qty=qty, price=Decimal(price),
                   net=net, tax=net * GST, total=net * (1 + GST))
        target = OUT / f"{name}.pdf"
        if "scan" in name:
            with tempfile.TemporaryDirectory() as folder:
                clean = Path(folder) / "clean.pdf"
                make_pdf(clean, layout, inv)
                make_scan(clean, target)
        else:
            make_pdf(target, layout, inv)
        print(f"{target.name}: {money(net)} before tax, {money(inv['total'])} with GST")
