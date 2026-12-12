"""Generate 15 synthetic sample PDF invoices and matching ground-truth JSON."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
import pymupdf

ROOT_DIR = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT_DIR / "sample_invoices"
GROUND_TRUTH_PATH = ROOT_DIR / "ground_truth" / "invoices.json"


SAMPLE_SPECS: list[dict[str, Any]] = [
    {
        "filename": "invoice_01.pdf",
        "layout": "classic",
        "currency_symbol": "$",
        "ground_truth": {
            "vendor": "Northstar Cloud Infrastructure Ltd.",
            "invoice_number": "INV-2025-001",
            "invoice_date": "2025-01-15",
            "currency": "USD",
            "line_items": [
                {"description": "Dedicated Compute Cluster (m6i.4xlarge)", "quantity": "2", "unit_price": "450.00", "amount": "900.00"},
                {"description": "Managed PostgreSQL Storage (1 TB)", "quantity": "1", "unit_price": "350.00", "amount": "350.00"},
                {"description": "24/7 Enterprise Support Plan", "quantity": "1", "unit_price": "200.00", "amount": "200.00"},
            ],
            "subtotal": "1450.00",
            "discount": None,
            "tax": "116.00",
            "shipping": None,
            "total": "1566.00",
        },
        "notes": "Standard clean corporate layout; valid arithmetic.",
    },
    {
        "filename": "invoice_02.pdf",
        "layout": "right_header",
        "currency_symbol": "EUR ",
        "ground_truth": {
            "vendor": "Alpine Precision Manufacturing GmbH",
            "invoice_number": "RE-88412-DE",
            "invoice_date": "18/02/2025",
            "currency": "EUR",
            "line_items": [
                {"description": "CNC Aluminum Housing Type-B", "quantity": "10", "unit_price": "120.00", "amount": "1200.00"},
                {"description": "Stainless Fastener Kit M6", "quantity": "25", "unit_price": "14.00", "amount": "350.00"},
                {"description": "Anodized Surface Coating", "quantity": "10", "unit_price": "35.50", "amount": "355.00"},
                {"description": "Quality Calibration Certificate", "quantity": "1", "unit_price": "180.00", "amount": "180.00"},
            ],
            "subtotal": "2085.00",
            "discount": "50.00",
            "tax": "396.15",
            "shipping": "35.00",
            "total": "2466.15",
        },
        "notes": "European DD/MM/YYYY date with discount and shipping adjustments.",
    },
    {
        "filename": "invoice_03.pdf",
        "layout": "classic",
        "currency_symbol": "$",
        "ground_truth": {
            "vendor": "BrightLeaf Office Supplies",
            "invoice_number": "BL-2025/093",
            "invoice_date": "Feb 24, 2025",
            "currency": "USD",
            "line_items": [
                {"description": "Ergonomic Mesh Task Chair", "quantity": "2", "unit_price": "95.00", "amount": "190.00"},
                {"description": "Recycled Copy Paper (Case of 10)", "quantity": "1", "unit_price": "40.00", "amount": "40.00"},
            ],
            "subtotal": "230.00",
            "discount": None,
            "tax": "19.60",
            "shipping": None,
            "total": "240.00",
        },
        "notes": "Deliberate arithmetic error #1: printed total 240.00 instead of 249.60.",
    },
    {
        "filename": "invoice_04.pdf",
        "layout": "banner",
        "currency_symbol": "£",
        "ground_truth": {
            "vendor": "Thameside Legal Advisory LLP",
            "invoice_number": "TL-4409",
            "invoice_date": "05 March 2025",
            "currency": "GBP",
            "line_items": [
                {"description": "Commercial Contract Review (Hours)", "quantity": "6", "unit_price": "350.00", "amount": "2100.00"},
                {"description": "IP Trademark Filing Fee", "quantity": "2", "unit_price": "400.00", "amount": "800.00"},
                {"description": "Compliance Advisory Memo", "quantity": "1", "unit_price": "300.00", "amount": "300.00"},
            ],
            "subtotal": "3200.00",
            "discount": None,
            "tax": "640.00",
            "shipping": None,
            "total": "3840.00",
        },
        "notes": "UK GBP invoice with dark header banner and named-month date.",
    },
    {
        "filename": "invoice_05.pdf",
        "layout": "compact",
        "currency_symbol": "$",
        "ground_truth": {
            "vendor": "Pacific Rim Freight & Logistics",
            "invoice_number": "PRF-25-7710",
            "invoice_date": "03/04/2025",
            "currency": "USD",
            "line_items": [
                {"description": "Ocean Container FCL Handling", "quantity": "1", "unit_price": "1250.00", "amount": "1250.00"},
                {"description": "Customs Brokerage Clearance", "quantity": "1", "unit_price": "350.00", "amount": "350.00"},
                {"description": "Pallet Shrink-Wrap & Inspection", "quantity": "4", "unit_price": "50.00", "amount": "200.00"},
            ],
            "subtotal": "1800.00",
            "discount": None,
            "tax": "144.00",
            "shipping": "120.00",
            "total": "2064.00",
        },
        "notes": "Contains ambiguous numeric date 03/04/2025 (Mar 4 vs Apr 3).",
    },
    {
        "filename": "invoice_06.pdf",
        "layout": "right_header",
        "currency_symbol": "INR ",
        "ground_truth": {
            "vendor": "Deccan Hardware & Tools Pvt Ltd",
            "invoice_number": "DHT/24-25/318",
            "invoice_date": "2025-03-19",
            "currency": "INR",
            "line_items": [
                {"description": "Industrial Torque Wrench Set", "quantity": "5", "unit_price": "1500.00", "amount": "7500.00"},
                {"description": "Heavy Duty Steel Workbench", "quantity": "1", "unit_price": "3200.00", "amount": "3200.00"},
                {"description": "Safety Goggles Pack (12 pcs)", "quantity": "3", "unit_price": "400.00", "amount": "1200.00"},
                {"description": "Insulated Screwdriver Kit", "quantity": "2", "unit_price": "300.00", "amount": "600.00"},
            ],
            "subtotal": "12500.00",
            "discount": None,
            "tax": "2250.00",
            "shipping": None,
            "total": "14750.00",
        },
        "notes": "INR currency with 18% GST and slash-separated invoice ID.",
    },
    {
        "filename": "invoice_07.pdf",
        "layout": "receipt",
        "currency_symbol": "$",
        "ground_truth": {
            "vendor": "Harborview Bistro & Catering",
            "invoice_number": "RCPT-9021",
            "invoice_date": "03-22-2025",
            "currency": "USD",
            "line_items": [
                {"description": "Executive Lunch Platter", "quantity": "5", "unit_price": "22.00", "amount": "110.00"},
                {"description": "Sparkling Water Carafe", "quantity": "4", "unit_price": "5.00", "amount": "20.00"},
                {"description": "Artisan Pastry Assortment", "quantity": "1", "unit_price": "15.00", "amount": "15.00"},
            ],
            "subtotal": "145.00",
            "discount": None,
            "tax": None,
            "shipping": None,
            "total": "145.00",
        },
        "notes": "Receipt-style layout with missing tax field (should remain null, not 0).",
    },
    {
        "filename": "invoice_08.pdf",
        "layout": "classic",
        "currency_symbol": "CAD $",
        "ground_truth": {
            "vendor": "Solstice Creative Studio",
            "invoice_number": "SCS-118",
            "invoice_date": "2025-04-02",
            "currency": "CAD",
            "line_items": [
                {"description": "Brand Identity Sprint (Days)", "quantity": "4", "unit_price": "150.00", "amount": "650.00"},
                {"description": "Interactive Prototype Delivery", "quantity": "1", "unit_price": "500.00", "amount": "500.00"},
            ],
            "subtotal": "1150.00",
            "discount": None,
            "tax": "149.50",
            "shipping": None,
            "total": "1299.50",
        },
        "notes": "Deliberate arithmetic error #2: line 1 printed 650.00 instead of 4 x 150.00 = 600.00.",
    },
    {
        "filename": "invoice_09.pdf",
        "layout": "banner",
        "currency_symbol": "€",
        "ground_truth": {
            "vendor": "Nordic Timber & Millwork AB",
            "invoice_number": "NT-2025-604",
            "invoice_date": "2025.04.10",
            "currency": "EUR",
            "line_items": [
                {"description": "Kiln-Dried Birch Planks (m3)", "quantity": "4", "unit_price": "620.00", "amount": "2480.00"},
                {"description": "Oak Veneer Panels", "quantity": "8", "unit_price": "110.00", "amount": "880.00"},
                {"description": "Marine Grade Wood Adhesive", "quantity": "6", "unit_price": "45.00", "amount": "270.00"},
                {"description": "Precision Cross-Cut Milling", "quantity": "3", "unit_price": "130.00", "amount": "390.00"},
                {"description": "Eco Packaging Crate", "quantity": "2", "unit_price": "50.00", "amount": "100.00"},
            ],
            "subtotal": "4120.00",
            "discount": "120.00",
            "tax": "800.00",
            "shipping": None,
            "total": "4800.00",
        },
        "notes": "5 line items, dot-separated ISO date, discount applied before tax.",
    },
    {
        "filename": "invoice_10.pdf",
        "layout": "compact",
        "currency_symbol": "$",
        "ground_truth": {
            "vendor": "Metro Courier Express",
            "invoice_number": None,
            "invoice_date": "April 14, 2025",
            "currency": "USD",
            "line_items": [
                {"description": "Same-Day Downtown Document Delivery", "quantity": "3", "unit_price": "25.00", "amount": "75.00"},
                {"description": "Priority Evening Surcharge", "quantity": "1", "unit_price": "20.00", "amount": "20.00"},
            ],
            "subtotal": "95.00",
            "discount": None,
            "tax": "7.60",
            "shipping": None,
            "total": "102.60",
        },
        "notes": "Missing invoice_number field to test missing-field warning.",
    },
    {
        "filename": "invoice_11.pdf",
        "layout": "right_header",
        "currency_symbol": "$",
        "ground_truth": {
            "vendor": "Crestline Medical Equipment Co.",
            "invoice_number": "CME-77821",
            "invoice_date": "25/04/2025",
            "currency": "USD",
            "line_items": [
                {"description": "Digital Blood Pressure Monitor", "quantity": "6", "unit_price": "180.00", "amount": "1080.00"},
                {"description": "Pulse Oximeter Clinical Pro", "quantity": "12", "unit_price": "85.00", "amount": "1020.00"},
                {"description": "Disposable Sensor Probe Box", "quantity": "4", "unit_price": "75.00", "amount": "300.00"},
            ],
            "subtotal": "2400.00",
            "discount": None,
            "tax": "192.00",
            "shipping": "45.00",
            "total": "2697.00",
        },
        "notes": "Deliberate arithmetic error #3: printed total 2697.00 instead of 2637.00 (+60.00).",
    },
    {
        "filename": "invoice_12.pdf",
        "layout": "scanned_image",
        "currency_symbol": "$",
        "ground_truth": {
            "vendor": "Kobe Robotics Components KK",
            "invoice_number": "KR-2025-883",
            "invoice_date": "2025-05-01",
            "currency": "USD",
            "line_items": [
                {"description": "Brushless Servo Actuator 400W", "quantity": "4", "unit_price": "650.00", "amount": "2600.00"},
                {"description": "Optical Rotary Encoder 2048 PPR", "quantity": "5", "unit_price": "140.00", "amount": "700.00"},
                {"description": "Shielded CAN-Bus Harness (5m)", "quantity": "6", "unit_price": "50.00", "amount": "300.00"},
            ],
            "subtotal": "3600.00",
            "discount": None,
            "tax": "360.00",
            "shipping": None,
            "total": "3960.00",
        },
        "notes": "Image-only scanned PDF with no text layer; exercises Tesseract OCR fallback.",
    },
    {
        "filename": "invoice_13.pdf",
        "layout": "compact",
        "currency_symbol": "CAD ",
        "ground_truth": {
            "vendor": "Maple Ridge Landscaping",
            "invoice_number": "MRL-512",
            "invoice_date": "05/19/2025",
            "currency": "CAD",
            "line_items": [
                {"description": "Spring Grounds Cleanup & Mulching", "quantity": None, "unit_price": None, "amount": "450.00"},
                {"description": "Irrigation Line Pressure Check", "quantity": None, "unit_price": None, "amount": "300.00"},
            ],
            "subtotal": "750.00",
            "discount": None,
            "tax": "97.50",
            "shipping": None,
            "total": "847.50",
        },
        "notes": "Lump-sum service lines without quantity or unit price columns.",
    },
    {
        "filename": "invoice_14.pdf",
        "layout": "banner",
        "currency_symbol": "£",
        "ground_truth": {
            "vendor": "Vanguard Cybersecurity Audits",
            "invoice_number": "VCA-2025-19",
            "invoice_date": "29-05-2025",
            "currency": "GBP",
            "line_items": [
                {"description": "External Penetration Testing", "quantity": "1", "unit_price": "3500.00", "amount": "3500.00"},
                {"description": "Cloud IAM Configuration Review", "quantity": "1", "unit_price": "2000.00", "amount": "2000.00"},
            ],
            "subtotal": "5500.00",
            "discount": "500.00",
            "tax": "1000.00",
            "shipping": None,
            "total": "6000.00",
        },
        "notes": "Executive banner layout with DD-MM-YYYY date and discount.",
    },
    {
        "filename": "invoice_15.pdf",
        "layout": "classic",
        "currency_symbol": "$",
        "ground_truth": {
            "vendor": "Sunbelt Solar Maintenance",
            "invoice_number": "SSM-3094",
            "invoice_date": "Jun 03, 2025",
            "currency": "USD",
            "line_items": [
                {"description": "Inverter Diagnostics & Firmware Update", "quantity": "2", "unit_price": "190.00", "amount": "380.00"},
                {"description": "Photovoltaic Array Cleaning", "quantity": "4", "unit_price": "90.00", "amount": "360.00"},
                {"description": "DC Combiner Fuse Replacement", "quantity": "4", "unit_price": "35.00", "amount": "140.00"},
                {"description": "Thermal Hotspot Inspection", "quantity": "1", "unit_price": "100.00", "amount": "100.00"},
            ],
            "subtotal": "980.00",
            "discount": None,
            "tax": "80.00",
            "shipping": "20.00",
            "total": "1080.00",
        },
        "notes": "Four-item field maintenance invoice with shipping fee.",
    },
]


def _money(symbol: str, value: str | None) -> str:
    if value is None:
        return "N/A"
    return f"{symbol}{value}"


def _draw_vector_invoice_pdf(spec: dict[str, Any], out_path: Path) -> None:
    """Render a crisp vector PDF invoice using PyMuPDF."""
    gt = spec["ground_truth"]
    layout = spec["layout"]
    sym = spec["currency_symbol"]

    doc = pymupdf.open()
    if layout == "receipt":
        page = doc.new_page(width=360, height=580)
    else:
        page = doc.new_page(width=595, height=842)

    width = page.rect.width

    if layout == "banner":
        page.draw_rect(pymupdf.Rect(0, 0, width, 110), color=(0.06, 0.09, 0.16), fill=(0.06, 0.09, 0.16))
        page.insert_text((45, 48), gt["vendor"], fontsize=18, fontname="helv", color=(1, 1, 1))
        page.insert_text((45, 72), "TAX INVOICE", fontsize=11, fontname="helv", color=(0.75, 0.82, 0.94))
        y = 140
        if gt["invoice_number"]:
            page.insert_text((45, y), f"Invoice No: {gt['invoice_number']}", fontsize=11, fontname="helv")
        page.insert_text((45, y + 18), f"Invoice Date: {gt['invoice_date']}", fontsize=11, fontname="helv")
        page.insert_text((45, y + 36), f"Currency: {gt['currency']}", fontsize=11, fontname="helv")
        y += 70
    elif layout == "right_header":
        page.insert_text((45, 55), "INVOICE", fontsize=22, fontname="helv", color=(0.11, 0.30, 0.85))
        page.insert_text((310, 52), gt["vendor"], fontsize=13, fontname="helv", color=(0.06, 0.09, 0.16))
        page.insert_text((310, 72), "Billing Department", fontsize=9.5, fontname="helv", color=(0.4, 0.45, 0.52))
        if gt["invoice_number"]:
            page.insert_text((45, 95), f"Invoice #: {gt['invoice_number']}", fontsize=11, fontname="helv")
        page.insert_text((45, 113), f"Date: {gt['invoice_date']}", fontsize=11, fontname="helv")
        page.insert_text((45, 131), f"Currency: {gt['currency']}", fontsize=11, fontname="helv")
        page.draw_line((45, 148), (width - 45, 148), color=(0.8, 0.84, 0.9), width=1)
        y = 175
    elif layout == "receipt":
        page.insert_text((28, 42), gt["vendor"], fontsize=14, fontname="helv")
        page.insert_text((28, 62), "SALES RECEIPT", fontsize=10, fontname="cour")
        page.insert_text((28, 84), f"Receipt #: {gt['invoice_number']}", fontsize=9.5, fontname="cour")
        page.insert_text((28, 100), f"Date: {gt['invoice_date']}", fontsize=9.5, fontname="cour")
        page.insert_text((28, 116), f"Currency: {gt['currency']}", fontsize=9.5, fontname="cour")
        page.draw_line((28, 130), (width - 28, 130), color=(0.3, 0.3, 0.3), width=0.8)
        y = 150
    else:
        # classic or compact
        page.insert_text((45, 55), gt["vendor"], fontsize=17, fontname="helv", color=(0.06, 0.09, 0.16))
        page.insert_text((45, 76), "Commercial Invoice", fontsize=10.5, fontname="helv", color=(0.4, 0.45, 0.52))
        if gt["invoice_number"]:
            page.insert_text((370, 55), f"Invoice Number: {gt['invoice_number']}", fontsize=10.5, fontname="helv")
        page.insert_text((370, 73), f"Invoice Date: {gt['invoice_date']}", fontsize=10.5, fontname="helv")
        page.insert_text((370, 91), f"Currency: {gt['currency']}", fontsize=10.5, fontname="helv")
        page.draw_line((45, 112), (width - 45, 112), color=(0.75, 0.8, 0.88), width=1.2)
        y = 140

    # Line items table
    if layout == "receipt":
        page.insert_text((28, y), "ITEM", fontsize=9, fontname="cour")
        page.insert_text((175, y), "QTY", fontsize=9, fontname="cour")
        page.insert_text((215, y), "PRICE", fontsize=9, fontname="cour")
        page.insert_text((275, y), "AMT", fontsize=9, fontname="cour")
        y += 14
        page.draw_line((28, y), (width - 28, y), color=(0.5, 0.5, 0.5), width=0.6)
        y += 16
        for item in gt["line_items"]:
            desc = (item["description"] or "")[:24]
            page.insert_text((28, y), desc, fontsize=8.5, fontname="cour")
            page.insert_text((178, y), str(item["quantity"] or ""), fontsize=8.5, fontname="cour")
            page.insert_text((215, y), _money(sym, item["unit_price"]) if item["unit_price"] else "", fontsize=8.5, fontname="cour")
            page.insert_text((275, y), _money(sym, item["amount"]), fontsize=8.5, fontname="cour")
            y += 20
        page.draw_line((28, y), (width - 28, y), color=(0.5, 0.5, 0.5), width=0.6)
        y += 22
        page.insert_text((160, y), f"Subtotal: {_money(sym, gt['subtotal'])}", fontsize=9.5, fontname="cour")
        y += 18
        page.insert_text((160, y), f"TOTAL:    {_money(sym, gt['total'])}", fontsize=11, fontname="cour")
    else:
        has_qty_col = any(item["quantity"] is not None for item in gt["line_items"])
        page.draw_rect(pymupdf.Rect(45, y - 14, width - 45, y + 8), color=(0.94, 0.96, 0.98), fill=(0.94, 0.96, 0.98))
        page.insert_text((52, y), "Description", fontsize=10, fontname="helv", color=(0.15, 0.2, 0.3))
        if has_qty_col:
            page.insert_text((320, y), "Qty", fontsize=10, fontname="helv", color=(0.15, 0.2, 0.3))
            page.insert_text((385, y), "Unit Price", fontsize=10, fontname="helv", color=(0.15, 0.2, 0.3))
        page.insert_text((480, y), "Amount", fontsize=10, fontname="helv", color=(0.15, 0.2, 0.3))
        y += 26

        for item in gt["line_items"]:
            page.insert_text((52, y), item["description"] or "", fontsize=10, fontname="helv")
            if has_qty_col:
                page.insert_text((320, y), str(item["quantity"] or ""), fontsize=10, fontname="helv")
                if item["unit_price"] is not None:
                    page.insert_text((385, y), _money(sym, item["unit_price"]), fontsize=10, fontname="helv")
            page.insert_text((480, y), _money(sym, item["amount"]), fontsize=10, fontname="helv")
            y += 10
            page.draw_line((45, y), (width - 45, y), color=(0.9, 0.92, 0.95), width=0.6)
            y += 18

        y += 16
        totals_x = 355
        if gt["subtotal"] is not None:
            page.insert_text((totals_x, y), "Subtotal:", fontsize=10.5, fontname="helv")
            page.insert_text((480, y), _money(sym, gt["subtotal"]), fontsize=10.5, fontname="helv")
            y += 18
        if gt["discount"] is not None:
            page.insert_text((totals_x, y), "Discount:", fontsize=10.5, fontname="helv")
            page.insert_text((480, y), f"-{_money(sym, gt['discount'])}", fontsize=10.5, fontname="helv")
            y += 18
        if gt["shipping"] is not None:
            page.insert_text((totals_x, y), "Shipping:", fontsize=10.5, fontname="helv")
            page.insert_text((480, y), _money(sym, gt["shipping"]), fontsize=10.5, fontname="helv")
            y += 18
        if gt["tax"] is not None:
            page.insert_text((totals_x, y), "Tax:", fontsize=10.5, fontname="helv")
            page.insert_text((480, y), _money(sym, gt["tax"]), fontsize=10.5, fontname="helv")
            y += 18

        page.draw_line((totals_x, y - 4), (width - 45, y - 4), color=(0.2, 0.25, 0.35), width=1.0)
        y += 14
        page.insert_text((totals_x, y), "TOTAL:", fontsize=12, fontname="helv", color=(0.06, 0.09, 0.16))
        page.insert_text((480, y), _money(sym, gt["total"]), fontsize=12, fontname="helv", color=(0.06, 0.09, 0.16))

    doc.save(str(out_path))
    doc.close()


def _draw_scanned_image_pdf(spec: dict[str, Any], out_path: Path) -> None:
    """Render an invoice as a raster image inside a PDF (no text layer) to exercise OCR."""
    gt = spec["ground_truth"]
    sym = spec["currency_symbol"]

    img = Image.new("RGB", (1240, 1754), color=(252, 252, 250))
    draw = ImageDraw.Draw(img)

    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    bold_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    try:
        title_font = ImageFont.truetype(bold_path, 36)
        header_font = ImageFont.truetype(bold_path, 24)
        body_font = ImageFont.truetype(font_path, 22)
    except OSError:
        title_font = ImageFont.load_default()
        header_font = ImageFont.load_default()
        body_font = ImageFont.load_default()

    draw.text((80, 90), gt["vendor"], fill=(15, 23, 42), font=title_font)
    draw.text((80, 150), f"Invoice Number: {gt['invoice_number']}", fill=(30, 41, 59), font=body_font)
    draw.text((80, 188), f"Invoice Date: {gt['invoice_date']}", fill=(30, 41, 59), font=body_font)
    draw.text((80, 226), f"Currency: {gt['currency']}", fill=(30, 41, 59), font=body_font)
    draw.line([(80, 275), (1160, 275)], fill=(100, 116, 139), width=3)

    y = 310
    draw.text((80, y), "Description", fill=(15, 23, 42), font=header_font)
    draw.text((680, y), "Qty", fill=(15, 23, 42), font=header_font)
    draw.text((800, y), "Unit Price", fill=(15, 23, 42), font=header_font)
    draw.text((1000, y), "Amount", fill=(15, 23, 42), font=header_font)
    y += 50

    for item in gt["line_items"]:
        draw.text((80, y), item["description"] or "", fill=(30, 41, 59), font=body_font)
        draw.text((680, y), str(item["quantity"] or ""), fill=(30, 41, 59), font=body_font)
        draw.text((800, y), _money(sym, item["unit_price"]), fill=(30, 41, 59), font=body_font)
        draw.text((1000, y), _money(sym, item["amount"]), fill=(30, 41, 59), font=body_font)
        y += 48

    draw.line([(720, y + 20), (1160, y + 20)], fill=(100, 116, 139), width=2)
    y += 45
    draw.text((740, y), f"Subtotal: {_money(sym, gt['subtotal'])}", fill=(30, 41, 59), font=body_font)
    y += 42
    draw.text((740, y), f"Tax:      {_money(sym, gt['tax'])}", fill=(30, 41, 59), font=body_font)
    y += 48
    draw.text((740, y), f"Total:    {_money(sym, gt['total'])}", fill=(15, 23, 42), font=header_font)

    img_bytes = io.BytesIO()
    img.save(img_bytes, format="PNG")
    img_bytes.seek(0)

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=img_bytes.getvalue())
    doc.save(str(out_path))
    doc.close()


def generate_all() -> None:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    GROUND_TRUTH_PATH.parent.mkdir(parents=True, exist_ok=True)

    ground_truth_records: list[dict[str, Any]] = []
    for spec in SAMPLE_SPECS:
        out_pdf = SAMPLES_DIR / spec["filename"]
        if spec["layout"] == "scanned_image":
            _draw_scanned_image_pdf(spec, out_pdf)
        else:
            _draw_vector_invoice_pdf(spec, out_pdf)

        ground_truth_records.append(
            {
                "file": f"sample_invoices/{spec['filename']}",
                "notes": spec["notes"],
                "expected": spec["ground_truth"],
            }
        )

    GROUND_TRUTH_PATH.write_text(json.dumps(ground_truth_records, indent=2), encoding="utf-8")
    print(f"Generated {len(SAMPLE_SPECS)} sample invoices in {SAMPLES_DIR}")
    print(f"Wrote ground truth dataset to {GROUND_TRUTH_PATH}")


if __name__ == "__main__":
    generate_all()
