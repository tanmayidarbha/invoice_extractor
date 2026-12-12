"""Unit tests for document ingestion, PDF extraction, OCR fallback, and error handling."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import pymupdf
import pytest

from document_processor import (
    CorruptedDocumentError,
    EmptyDocumentError,
    FileTooLargeError,
    InsufficientTextError,
    PasswordProtectedPDFError,
    UnsupportedFormatError,
    process_pasted_text,
    process_uploaded_file,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT_DIR / "sample_invoices"


def test_empty_and_insufficient_pasted_text() -> None:
    with pytest.raises(EmptyDocumentError):
        process_pasted_text("   \n\t  ")

    with pytest.raises(InsufficientTextError):
        process_pasted_text("Invoice #1")


def test_valid_pasted_text() -> None:
    text = (
        "Acme Logistics Inc.\n"
        "Invoice Number: INV-9001\n"
        "Date: 2025-05-10\n"
        "Freight Shipping x 1 = $250.00\n"
        "Total: $250.00"
    )
    doc = process_pasted_text(text)
    assert doc.source_type == "pasted_text"
    assert doc.ocr_used is False
    assert "INV-9001" in doc.text


def test_unsupported_format_empty_and_oversized_files() -> None:
    with pytest.raises(UnsupportedFormatError):
        process_uploaded_file(b"hello", "invoice.docx")

    with pytest.raises(EmptyDocumentError):
        process_uploaded_file(b"", "invoice.pdf")

    with pytest.raises(FileTooLargeError):
        process_uploaded_file(b"x" * 2048, "invoice.pdf", max_bytes=1024)


def test_corrupted_pdf_and_corrupted_image() -> None:
    with pytest.raises(CorruptedDocumentError):
        process_uploaded_file(b"%PDF-not-actually-valid-bytes", "broken.pdf")

    with pytest.raises(CorruptedDocumentError):
        process_uploaded_file(b"not-a-valid-png-image", "broken.png")


def test_password_protected_pdf_rejected_gracefully() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Confidential Invoice Total: $500.00")
    pdf_bytes = doc.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner123",
        user_pw="secret123",
    )
    doc.close()

    with pytest.raises(PasswordProtectedPDFError):
        process_uploaded_file(pdf_bytes, "locked.pdf")


def test_native_pdf_and_scanned_pdf_ocr_fallback() -> None:
    native_pdf = SAMPLES_DIR / "invoice_01.pdf"
    native_doc = process_uploaded_file(native_pdf.read_bytes(), native_pdf.name)
    assert native_doc.source_type == "pdf_text"
    assert native_doc.ocr_used is False
    assert "Northstar Cloud Infrastructure" in native_doc.text
    assert len(native_doc.preview_images) == 1

    scanned_pdf = SAMPLES_DIR / "invoice_12.pdf"
    scanned_doc = process_uploaded_file(scanned_pdf.read_bytes(), scanned_pdf.name)
    assert scanned_doc.source_type == "pdf_ocr"
    assert scanned_doc.ocr_used is True
    assert "KR-2025-883" in scanned_doc.text


def test_png_image_ocr_extraction() -> None:
    img = Image.new("RGB", (900, 420), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
    except OSError:
        font = ImageFont.load_default()

    draw.text((40, 40), "Summit Hardware Co.", fill=(0, 0, 0), font=font)
    draw.text((40, 95), "Invoice Number: SH-7721", fill=(0, 0, 0), font=font)
    draw.text((40, 150), "Date: 2025-05-12", fill=(0, 0, 0), font=font)
    draw.text((40, 205), "Steel Bolts x 10 = $120.00", fill=(0, 0, 0), font=font)
    draw.text((40, 260), "Total: $120.00", fill=(0, 0, 0), font=font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")

    processed = process_uploaded_file(buf.getvalue(), "receipt.png")
    assert processed.source_type == "image_ocr"
    assert processed.ocr_used is True
    assert "SH-7721" in processed.text
    assert len(processed.preview_images) == 1


def test_jpg_jpeg_uppercase_and_mime_fallback() -> None:
    img = Image.new("RGB", (900, 420), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
    except OSError:
        font = ImageFont.load_default()

    draw.text((40, 40), "Northridge Supply Ltd.", fill=(0, 0, 0), font=font)
    draw.text((40, 95), "Invoice Number: NR-4402", fill=(0, 0, 0), font=font)
    draw.text((40, 150), "Date: 2025-06-01", fill=(0, 0, 0), font=font)
    draw.text((40, 205), "Total: $340.00", fill=(0, 0, 0), font=font)

    jpg_buf = io.BytesIO()
    img.save(jpg_buf, format="JPEG", quality=95)
    jpg_bytes = jpg_buf.getvalue()

    for fname in ("receipt.jpg", "RECEIPT.JPG", "invoice.jpeg", "INVOICE.JPEG"):
        doc = process_uploaded_file(jpg_bytes, fname)
        assert doc.source_type == "image_ocr"
        assert "NR-4402" in doc.text

    # Extensionless upload resolved via MIME type
    mime_doc = process_uploaded_file(jpg_bytes, "upload_blob", mime_type="image/jpeg")
    assert mime_doc.source_type == "image_ocr"
    assert "NR-4402" in mime_doc.text


def test_transparent_rgba_png_ocr_extraction() -> None:
    img = Image.new("RGBA", (900, 420), color=(255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
    except OSError:
        font = ImageFont.load_default()

    draw.text((40, 40), "ClearAlpha Logistics", fill=(0, 0, 0, 255), font=font)
    draw.text((40, 95), "Invoice Number: CA-9104", fill=(0, 0, 0, 255), font=font)
    draw.text((40, 150), "Date: 2025-07-15", fill=(0, 0, 0, 255), font=font)
    draw.text((40, 205), "Total: $580.00", fill=(0, 0, 0, 255), font=font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    doc = process_uploaded_file(buf.getvalue(), "transparent_invoice.PNG", mime_type="image/png")
    assert doc.source_type == "image_ocr"
    assert "CA-9104" in doc.text


