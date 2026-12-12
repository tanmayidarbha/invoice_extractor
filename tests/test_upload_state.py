"""Unit tests for unified invoice upload and session state management."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from document_processor import ProcessedDocument
from schemas import InvoiceData
from upload_state import (
    NONE_SAMPLE_OPTION,
    PendingUpload,
    clear_extracted_invoice_state,
    evaluate_extraction_readiness,
    init_app_state,
    remove_pending_upload,
    sync_bidi_upload_event,
    sync_pasted_text,
    sync_sample_selection,
    sync_upload_widget_state,
)
from validator import validate_invoice

ROOT_DIR = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT_DIR / "sample_invoices"


@dataclass
class _FakeUploadedFile:
    file_id: str
    name: str
    data: bytes
    type: Optional[str] = None

    @property
    def size(self) -> int:
        return len(self.data)

    def getvalue(self) -> bytes:
        return self.data


def _seed_loaded_invoice(state: dict) -> None:
    inv = InvoiceData(
        vendor="Test Vendor",
        invoice_number="INV-1",
        invoice_date="2025-01-01",
        currency="USD",
        total="100.00",
    )
    state["processed_doc"] = ProcessedDocument(text="Vendor INV-1 Total 100.00", source_type="image_ocr")
    state["raw_invoice"] = inv
    state["edited_invoice"] = inv
    state["validation_result"] = validate_invoice(inv)
    state["loaded_source_label"] = "old_invoice.jpg"


def test_upload_retained_across_tab_switches_and_control_interactions() -> None:
    state: dict = {}
    init_app_state(state)

    jpg_file = _FakeUploadedFile(
        file_id="f-1",
        name="external_receipt.JPG",
        data=b"\xff\xd8\xff\xe0fake-jpeg-bytes",
        type="image/jpeg",
    )
    sync_upload_widget_state(state, jpg_file, uploader_was_mounted=True)

    assert isinstance(state["pending_upload"], PendingUpload)
    assert state["pending_upload"].name == "external_receipt.JPG"
    assert state["pending_upload"].data == b"\xff\xd8\xff\xe0fake-jpeg-bytes"
    assert state["pending_upload"].resolved_ext == ".jpg"
    assert state["active_input_kind"] == "upload"

    can_extract, kind, _ = evaluate_extraction_readiness(state, SAMPLES_DIR)
    assert can_extract is True
    assert kind == "upload"

    # Simulate user switching to Tab 2 and back to Tab 1: widget remounts with None.
    sync_upload_widget_state(state, None, uploader_was_mounted=False)
    assert state["pending_upload"] is not None
    assert state["pending_upload"].data == b"\xff\xd8\xff\xe0fake-jpeg-bytes"
    can_extract_after, kind_after, _ = evaluate_extraction_readiness(state, SAMPLES_DIR)
    assert can_extract_after is True
    assert kind_after == "upload"


def test_removing_or_replacing_file_clears_stale_invoice_state() -> None:
    state: dict = {}
    init_app_state(state)

    first = _FakeUploadedFile(file_id="f-1", name="first.jpg", data=b"bytes-1", type="image/jpeg")
    sync_upload_widget_state(state, first, uploader_was_mounted=True)
    _seed_loaded_invoice(state)

    # Replace with a second PNG file -> stale invoice state cleared, new bytes synced.
    second = _FakeUploadedFile(file_id="f-2", name="second.PNG", data=b"bytes-2", type="image/png")
    sync_upload_widget_state(state, second, uploader_was_mounted=True)
    assert state["processed_doc"] is None
    assert state["edited_invoice"] is None
    assert state["pending_upload"].name == "second.PNG"
    assert state["pending_upload"].data == b"bytes-2"
    assert state["pending_upload"].resolved_ext == ".png"

    # Re-seed extracted state, then simulate clicking widget 'x' while staying on Upload tab.
    _seed_loaded_invoice(state)
    sync_upload_widget_state(state, None, uploader_was_mounted=True)
    assert state["pending_upload"] is None
    assert state["processed_doc"] is None
    assert state["edited_invoice"] is None
    can_extract, kind, _ = evaluate_extraction_readiness(state, SAMPLES_DIR)
    assert can_extract is False
    assert kind is None


def test_explicit_remove_button_clears_retained_upload_and_stale_state() -> None:
    state: dict = {}
    init_app_state(state)
    pdf_file = _FakeUploadedFile(file_id="f-pdf", name="BILL.PDF", data=b"%PDF-1.4...", type="application/pdf")
    sync_upload_widget_state(state, pdf_file, uploader_was_mounted=True)
    _seed_loaded_invoice(state)

    # Tab switch away & back: widget returns None, retained upload remains
    sync_upload_widget_state(state, None, uploader_was_mounted=False)
    assert state["pending_upload"] is not None

    # User clicks explicit Remove button
    prev_ver = state["uploader_widget_version"]
    remove_pending_upload(state, bump_widget=True)
    assert state["pending_upload"] is None
    assert state["processed_doc"] is None
    assert state["uploader_widget_version"] == prev_ver + 1
    can_extract, _, _ = evaluate_extraction_readiness(state, SAMPLES_DIR)
    assert can_extract is False


def test_switching_between_upload_sample_and_paste() -> None:
    state: dict = {}
    init_app_state(state)

    # 1. Upload JPEG
    jpg_file = _FakeUploadedFile(file_id="f-10", name="scan.jpeg", data=b"jpeg-data", type="image/jpeg")
    sync_upload_widget_state(state, jpg_file, uploader_was_mounted=True)
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[:2] == (True, "upload")

    # 2. Switch to sample invoice (upload bytes stay saved, active source switches cleanly)
    sync_sample_selection(state, "invoice_01.pdf")
    assert state["active_input_kind"] == "sample"
    assert state["pending_upload"] is not None
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[:2] == (True, "sample")

    # 3. Switch to pasted text
    sync_pasted_text(state, "Vendor: Acme\nInvoice #: 123\nTotal: $50.00")
    assert state["active_input_kind"] == "paste"
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[:2] == (True, "paste")

    # 4. Clear pasted text -> falls back to retained upload (since upload is present)
    sync_pasted_text(state, "   ")
    assert state["active_input_kind"] == "upload"
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[:2] == (True, "upload")

    # 5. Deselect sample back to None -> still uses retained upload
    sync_sample_selection(state, NONE_SAMPLE_OPTION)
    assert state["active_input_kind"] == "upload"


def test_unsupported_and_empty_uploads_block_extraction_without_stale_loaded_state() -> None:
    state: dict = {}
    init_app_state(state)
    _seed_loaded_invoice(state)

    bad_file = _FakeUploadedFile(file_id="f-bad", name="notes.txt", data=b"not an invoice", type="text/plain")
    sync_upload_widget_state(state, bad_file, uploader_was_mounted=True)

    assert state["processed_doc"] is None
    assert state["pending_upload"].is_valid is False
    assert "Unsupported file format" in state["pending_upload"].validation_error
    can_extract, _, reason = evaluate_extraction_readiness(state, SAMPLES_DIR)
    assert can_extract is False
    assert "Unsupported file format" in reason

    empty_jpg = _FakeUploadedFile(file_id="f-empty", name="empty.jpg", data=b"", type="image/jpeg")
    sync_upload_widget_state(state, empty_jpg, uploader_was_mounted=True)
    assert state["pending_upload"].is_valid is False
    assert "empty (0 bytes)" in state["pending_upload"].validation_error
    can_extract_empty, _, _ = evaluate_extraction_readiness(state, SAMPLES_DIR)
    assert can_extract_empty is False


def test_bidi_upload_event_handles_all_formats_replace_remove_and_dedup() -> None:
    state: dict = {}
    init_app_state(state)

    # None or unrelated payloads are ignored cleanly
    assert sync_bidi_upload_event(state, None) is False
    assert sync_bidi_upload_event(state, {"action": ""}) is False

    # Upload uppercase .JPG
    jpg_bytes = b"\xff\xd8\xff\xe0real-jpeg-content"
    evt1 = {
        "action": "upload",
        "eventId": "evt-1",
        "name": "INVOICE.JPG",
        "mimeType": "image/jpeg",
        "size": len(jpg_bytes),
        "dataBase64": base64.b64encode(jpg_bytes).decode("ascii"),
    }
    assert sync_bidi_upload_event(state, evt1) is True
    assert state["pending_upload"].name == "INVOICE.JPG"
    assert state["pending_upload"].data == jpg_bytes
    assert state["pending_upload"].resolved_ext == ".jpg"
    assert state["active_input_kind"] == "upload"
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[:2] == (True, "upload")

    # Duplicate eventId is ignored idempotently
    _seed_loaded_invoice(state)
    assert sync_bidi_upload_event(state, evt1) is False
    assert state["processed_doc"] is not None

    # Replacing with a PDF clears stale extracted state
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
    evt2 = {
        "action": "upload",
        "eventId": "evt-2",
        "name": "statement.pdf",
        "mimeType": "application/pdf",
        "size": len(pdf_bytes),
        "dataBase64": base64.b64encode(pdf_bytes).decode("ascii"),
    }
    assert sync_bidi_upload_event(state, evt2) is True
    assert state["processed_doc"] is None
    assert state["pending_upload"].name == "statement.pdf"
    assert state["pending_upload"].data == pdf_bytes
    assert state["pending_upload"].resolved_ext == ".pdf"

    # Removing clears upload and stale state
    _seed_loaded_invoice(state)
    assert sync_bidi_upload_event(state, {"action": "remove", "eventId": "evt-3"}) is True
    assert state["pending_upload"] is None
    assert state["processed_doc"] is None
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[0] is False


def test_bidi_upload_event_validation_errors_and_malformed_payloads() -> None:
    state: dict = {}
    init_app_state(state)
    _seed_loaded_invoice(state)

    # Unsupported extension (.txt)
    evt_txt = {
        "action": "upload",
        "eventId": "evt-txt",
        "name": "readme.txt",
        "mimeType": "text/plain",
        "size": 12,
        "dataBase64": base64.b64encode(b"plain text!!").decode("ascii"),
    }
    assert sync_bidi_upload_event(state, evt_txt) is True
    assert state["processed_doc"] is None
    assert state["pending_upload"].is_valid is False
    assert "Unsupported file format" in (state["input_error"] or "")
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[0] is False

    # Empty 0-byte PNG
    evt_empty = {
        "action": "upload",
        "eventId": "evt-empty",
        "name": "blank.png",
        "mimeType": "image/png",
        "size": 0,
        "dataBase64": "",
    }
    assert sync_bidi_upload_event(state, evt_empty) is True
    assert "empty (0 bytes)" in (state["input_error"] or "")
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[0] is False

    # Oversized file reported via upload_meta_error (avoids shipping huge base64)
    evt_big = {
        "action": "upload_meta_error",
        "eventId": "evt-big",
        "name": "huge_scan.jpeg",
        "mimeType": "image/jpeg",
        "size": 25 * 1024 * 1024,
    }
    assert sync_bidi_upload_event(state, evt_big, max_bytes=10 * 1024 * 1024) is True
    assert "exceeds the maximum allowed size" in (state["input_error"] or "")
    assert state["pending_upload"].resolved_ext == ".jpeg"
    assert evaluate_extraction_readiness(state, SAMPLES_DIR)[0] is False

    # Malformed base64 payload
    evt_bad_b64 = {
        "action": "upload",
        "eventId": "evt-bad-b64",
        "name": "invoice.png",
        "mimeType": "image/png",
        "size": 10,
        "dataBase64": "!!!not-base64!!!",
    }
    assert sync_bidi_upload_event(state, evt_bad_b64) is True
    assert "Failed to decode uploaded file bytes" in (state["input_error"] or "")

    # Browser read error
    evt_read_err = {
        "action": "read_error",
        "eventId": "evt-read-err",
        "name": "locked.jpg",
        "mimeType": "image/jpeg",
        "size": 100,
        "message": "NotReadableError",
    }
    assert sync_bidi_upload_event(state, evt_read_err) is True
    assert "NotReadableError" in (state["input_error"] or "")

