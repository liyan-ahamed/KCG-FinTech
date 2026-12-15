"""Create reproducible synthetic PDF and image documents for the demo."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1] / "data/demo/documents"
ROOT.mkdir(parents=True, exist_ok=True)

DOCUMENTS = {
    "invoice_clean": ["INVOICE", "Invoice No: INV-1024", "Invoice Date: 2025-06-01",
                      "Due Date: 2025-07-01", "Supplier: Kaveri Components Pvt Ltd",
                      "Customer: Tara Retail", "GSTIN: 27ABCDE1234F1Z5",
                      "PO Reference: PO-71", "Item: Steel Bracket | Qty: 10 | Unit: 1000.00",
                      "Subtotal: 10000.00", "CGST: 900.00", "SGST: 900.00",
                      "Total Tax: 1800.00", "Grand Total: 11800.00"],
    "invoice_near_duplicate": ["INVOICE", "Invoice No: INV1024", "Invoice Date: 2025-06-01",
                               "Supplier: Kaveri Components Pvt. Ltd.", "Customer: Tara Retail",
                               "GSTIN: 27ABCDE1234F1Z5", "Subtotal: 10000.00",
                               "Total Tax: 1800.00", "Grand Total: 11800.00"],
    "invoice_scanned": ["INVOICE", "Invoice No: INV-2048", "Invoice Date: 2025-06-05",
                        "Supplier: Neel Packaging", "Customer: Tara Retail",
                        "GSTIN: 27ABCDE1234F1Z5", "Grand Total: 5900.00"],
    "purchase_order": ["PURCHASE ORDER", "PO Reference: PO-71", "Supplier: Kaveri Components Pvt Ltd",
                       "Customer: Tara Retail", "Item: Steel Bracket | Qty: 100 | Unit: 1000.00"],
    "delivery_receipt": ["DELIVERY RECEIPT", "PO Reference: PO-71",
                         "Item: Steel Bracket | Qty: 90 | Unit: 1000.00"],
    "supplier_invoice": ["INVOICE", "Invoice No: INV-PO71", "Invoice Date: 2025-06-10",
                         "Supplier: Kaveri Components Pvt Ltd", "Customer: Tara Retail",
                         "PO Reference: PO-71", "Item: Steel Bracket | Qty: 100 | Unit: 1000.00",
                         "Subtotal: 100000.00", "Grand Total: 100000.00"],
    "credit_note": ["CREDIT NOTE", "Invoice No: CN-12", "Invoice Date: 2025-06-12",
                    "Supplier: Kaveri Components Pvt Ltd", "Customer: Tara Retail",
                    "Grand Total: 1000.00"],
}

for name, lines in DOCUMENTS.items():
    if name == "invoice_scanned":
        continue
    path = ROOT / f"{name}.pdf"
    page = canvas.Canvas(str(path), pagesize=(595, 842), invariant=1)
    page.setFont("Helvetica-Bold", 16)
    page.drawString(48, 790, lines[0])
    page.setFont("Helvetica", 11 if name != "invoice_near_duplicate" else 12)
    for index, line in enumerate(lines[1:]):
        page.drawString(48 if name != "invoice_near_duplicate" else 72, 745-index*32, line)
    page.save()

font_path = "/System/Library/Fonts/Supplemental/Arial.ttf"
font = ImageFont.truetype(font_path, 32)
image = Image.new("RGB", (1500, 1100), "white")
draw = ImageDraw.Draw(image)
for index, line in enumerate(DOCUMENTS["invoice_scanned"]):
    draw.text((80, 75+index*115), line, font=font, fill="#222222")
image = image.filter(ImageFilter.GaussianBlur(radius=.35))
image.save(ROOT / "invoice_scanned.png")
image.save(ROOT / "invoice_scanned.jpg", quality=83)
image.save(ROOT / "invoice_scanned.pdf", resolution=150)
print(f"Generated {len(list(ROOT.iterdir()))} synthetic documents in {ROOT}")
