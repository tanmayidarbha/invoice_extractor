"""Single-source-of-truth upload and input state management for InvoiceIQ."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any, MutableMapping, Optional

from document_processor import (
    DocumentProcessingError,
    resolve_file_extension,
    validate_upload_metadata,
)

TAB_UPLOAD = "upload"
TAB_REVIEW = "review"
TAB_VALIDATION = "validation"
TAB_EXPORT = "export"

NONE_SAMPLE_OPTION = "-- None --"


@dataclass
class PendingUpload:
    """Synchronized metadata, raw bytes, and validation status for an uploaded file."""

    file_id: str
    name: str
    data: bytes
    size_bytes: int
    content_hash: str
    mime_type: Optional[str] = None
    resolved_ext: Optional[str] = None
    validation_error: Optional[str] = None

    @property
    def is_valid(self) -> bool:
        return self.validation_error is None and self.size_bytes > 0 and len(self.data) > 0


def init_app_state(state: MutableMapping[str, Any]) -> None:
    """Initialize all application session state keys with deterministic defaults."""
    defaults: dict[str, Any] = {
        "active_tab": TAB_UPLOAD,
        "last_rendered_tab": None,
        # Single source of truth for pending invoice input
        "active_input_kind": None,  # "upload" | "sample" | "paste" | None
        "pending_upload": None,
        "selected_sample_name": NONE_SAMPLE_OPTION,
        "pasted_text_value": "",
        "uploader_widget_version": 0,
        "uploader_widget_has_file": False,
        "last_upload_event_id": None,
        "input_widget_version": 0,
        # Extracted / reviewed invoice state
        "processed_doc": None,
        "raw_invoice": None,
        "edited_invoice": None,
        "validation_result": None,
        "loaded_source_label": None,
        "edit_version": 0,
        "edits_saved_notice": False,
        # Distinct, non-overlapping error channels
        "input_error": None,
        "extraction_error": None,
        "extraction_error_details": [],
        "extraction_retry_attempted": False,
    }
    for key, val in defaults.items():
        if key not in state:
            state[key] = val


def clear_extracted_invoice_state(state: MutableMapping[str, Any]) -> None:
    """Clear previously extracted document, invoice, and validation results."""
    state["processed_doc"] = None
    state["raw_invoice"] = None
    state["edited_invoice"] = None
    state["validation_result"] = None
    state["loaded_source_label"] = None
    state["edits_saved_notice"] = False


def clear_errors(state: MutableMapping[str, Any]) -> None:
    """Clear both input/upload errors and AI extraction errors."""
    state["input_error"] = None
    state["extraction_error"] = None
    state["extraction_error_details"] = []
    state["extraction_retry_attempted"] = False


def build_pending_upload(
    file_id: str,
    name: str,
    data: bytes,
    mime_type: Optional[str] = None,
    max_bytes: Optional[int] = None,
) -> PendingUpload:
    """Validate uploaded file bytes & metadata and construct a synchronized PendingUpload."""
    raw_bytes = bytes(data) if data is not None else b""
    size_bytes = len(raw_bytes)
    content_hash = hashlib.sha256(raw_bytes).hexdigest()

    resolved_ext: Optional[str] = None
    validation_error: Optional[str] = None
    try:
        resolved_ext = validate_upload_metadata(
            filename=name,
            size_bytes=size_bytes,
            mime_type=mime_type,
            max_bytes=max_bytes,
        )
    except DocumentProcessingError as exc:
        validation_error = str(exc)

    return PendingUpload(
        file_id=file_id,
        name=name.strip() if name else "",
        data=raw_bytes,
        size_bytes=size_bytes,
        content_hash=content_hash,
        mime_type=mime_type,
        resolved_ext=resolved_ext,
        validation_error=validation_error,
    )


def _fallback_input_kind(state: MutableMapping[str, Any]) -> Optional[str]:
    if state.get("pending_upload") is not None:
        return "upload"
    if state.get("selected_sample_name", NONE_SAMPLE_OPTION) != NONE_SAMPLE_OPTION:
        return "sample"
    if (state.get("pasted_text_value") or "").strip():
        return "paste"
    return None


def remove_pending_upload(state: MutableMapping[str, Any], bump_widget: bool = True) -> None:
    """Explicitly remove the retained uploaded file and clear stale invoice state."""
    state["pending_upload"] = None
    state["uploader_widget_has_file"] = False
    if bump_widget:
        state["uploader_widget_version"] = int(state.get("uploader_widget_version", 0)) + 1
    clear_extracted_invoice_state(state)
    clear_errors(state)
    if state.get("active_input_kind") == "upload":
        state["active_input_kind"] = _fallback_input_kind(state)


def sync_upload_widget_state(
    state: MutableMapping[str, Any],
    uploaded_file: Any,
    uploader_was_mounted: bool,
) -> None:
    """Synchronize Streamlit file_uploader output with retained session upload state.

    When switching away from and back to the Upload tab, Streamlit unmounts the
    uploader widget and returns ``None`` on re-mount. Checking
    ``uploader_was_mounted`` prevents tab navigation from erasing retained bytes.
    """
    existing: Optional[PendingUpload] = state.get("pending_upload")

    if uploaded_file is not None:
        try:
            file_bytes = uploaded_file.getvalue()
        except Exception as exc:
            state["pending_upload"] = PendingUpload(
                file_id=str(getattr(uploaded_file, "file_id", "")),
                name=str(getattr(uploaded_file, "name", "")),
                data=b"",
                size_bytes=0,
                content_hash="",
                mime_type=getattr(uploaded_file, "type", None),
                validation_error=f"Failed to read uploaded file bytes: {type(exc).__name__}",
            )
            state["active_input_kind"] = "upload"
            state["uploader_widget_has_file"] = True
            clear_extracted_invoice_state(state)
            state["extraction_error"] = None
            state["extraction_error_details"] = []
            state["input_error"] = state["pending_upload"].validation_error
            return

        name = str(getattr(uploaded_file, "name", "") or "")
        mime_type = getattr(uploaded_file, "type", None)
        widget_file_id = str(getattr(uploaded_file, "file_id", "") or f"{name}:{len(file_bytes)}")
        content_hash = hashlib.sha256(file_bytes).hexdigest()

        is_changed = (
            existing is None
            or existing.file_id != widget_file_id
            or existing.content_hash != content_hash
            or existing.name != name
        )

        if is_changed:
            new_pending = build_pending_upload(
                file_id=widget_file_id,
                name=name,
                data=file_bytes,
                mime_type=mime_type,
            )
            state["pending_upload"] = new_pending
            state["active_input_kind"] = "upload"
            clear_extracted_invoice_state(state)
            clear_errors(state)
            if new_pending.validation_error:
                state["input_error"] = new_pending.validation_error

        state["uploader_widget_has_file"] = True
        return

    # uploaded_file is None
    if uploader_was_mounted and state.get("uploader_widget_has_file"):
        # User stayed on the Upload tab and explicitly clicked the widget's Remove ('x') button.
        remove_pending_upload(state, bump_widget=False)
    else:
        # Widget was freshly mounted after a tab switch or initial load; keep retained pending_upload.
        state["uploader_widget_has_file"] = False


def sync_bidi_upload_event(
    state: MutableMapping[str, Any],
    event: Any,
    max_bytes: Optional[int] = None,
) -> bool:
    """Process a trigger event from the WebSocket-backed BidiComponent uploader.

    Returns ``True`` when application upload state changed and requires a rerun,
    or ``False`` when no new event was received.
    """
    if not isinstance(event, dict):
        return False

    action = event.get("action")
    if not isinstance(action, str) or not action:
        return False

    event_id = event.get("eventId")
    event_id_str = str(event_id) if event_id is not None else ""
    if event_id_str and state.get("last_upload_event_id") == event_id_str:
        return False
    if event_id_str:
        state["last_upload_event_id"] = event_id_str

    if action == "remove":
        had_upload = state.get("pending_upload") is not None
        remove_pending_upload(state, bump_widget=False)
        return had_upload or state.get("active_input_kind") == "upload"

    name = str(event.get("name") or "")
    mime_type = event.get("mimeType")
    mime_str = str(mime_type) if isinstance(mime_type, str) and mime_type.strip() else None

    if action == "read_error":
        err_detail = str(event.get("message") or "Could not read selected file bytes.")
        msg = f"Failed to read uploaded file '{name}': {err_detail}" if name else f"Failed to read uploaded file: {err_detail}"
        state["pending_upload"] = PendingUpload(
            file_id=event_id_str or name,
            name=name.strip(),
            data=b"",
            size_bytes=0,
            content_hash="",
            mime_type=mime_str,
            resolved_ext=None,
            validation_error=msg,
        )
        state["active_input_kind"] = "upload"
        state["uploader_widget_has_file"] = True
        clear_extracted_invoice_state(state)
        clear_errors(state)
        state["input_error"] = msg
        return True

    if action == "upload_meta_error":
        raw_size = event.get("size", 0)
        try:
            size_bytes = max(0, int(raw_size))
        except (TypeError, ValueError):
            size_bytes = 0

        resolved_ext: Optional[str] = None
        validation_error = "Uploaded file is invalid."
        try:
            resolved_ext = resolve_file_extension(name, mime_type=mime_str)
        except DocumentProcessingError:
            resolved_ext = None

        try:
            resolved_ext = validate_upload_metadata(
                filename=name,
                size_bytes=size_bytes,
                mime_type=mime_str,
                max_bytes=max_bytes,
            )
        except DocumentProcessingError as exc:
            validation_error = str(exc)

        state["pending_upload"] = PendingUpload(
            file_id=event_id_str or f"{name}:{size_bytes}",
            name=name.strip(),
            data=b"",
            size_bytes=size_bytes,
            content_hash="",
            mime_type=mime_str,
            resolved_ext=resolved_ext,
            validation_error=validation_error,
        )
        state["active_input_kind"] = "upload"
        state["uploader_widget_has_file"] = True
        clear_extracted_invoice_state(state)
        clear_errors(state)
        state["input_error"] = validation_error
        return True

    if action == "upload":
        data_b64 = event.get("dataBase64")
        if not isinstance(data_b64, str):
            msg = f"Upload payload for '{name or 'file'}' was missing file bytes. Please upload again."
            state["pending_upload"] = PendingUpload(
                file_id=event_id_str or name,
                name=name.strip(),
                data=b"",
                size_bytes=0,
                content_hash="",
                mime_type=mime_str,
                validation_error=msg,
            )
            state["active_input_kind"] = "upload"
            state["uploader_widget_has_file"] = True
            clear_extracted_invoice_state(state)
            clear_errors(state)
            state["input_error"] = msg
            return True

        try:
            file_bytes = base64.b64decode(data_b64, validate=True)
        except (binascii.Error, ValueError):
            msg = f"Failed to decode uploaded file bytes for '{name or 'file'}'. Please upload again."
            state["pending_upload"] = PendingUpload(
                file_id=event_id_str or name,
                name=name.strip(),
                data=b"",
                size_bytes=0,
                content_hash="",
                mime_type=mime_str,
                validation_error=msg,
            )
            state["active_input_kind"] = "upload"
            state["uploader_widget_has_file"] = True
            clear_extracted_invoice_state(state)
            clear_errors(state)
            state["input_error"] = msg
            return True

        new_pending = build_pending_upload(
            file_id=event_id_str or f"{name}:{len(file_bytes)}",
            name=name,
            data=file_bytes,
            mime_type=mime_str,
            max_bytes=max_bytes,
        )
        state["pending_upload"] = new_pending
        state["active_input_kind"] = "upload"
        state["uploader_widget_has_file"] = True
        clear_extracted_invoice_state(state)
        clear_errors(state)
        if new_pending.validation_error:
            state["input_error"] = new_pending.validation_error
        return True

    return False


def sync_sample_selection(state: MutableMapping[str, Any], choice: str) -> None:
    """Update sample invoice selection and synchronize active input & stale state."""
    prev_choice = state.get("selected_sample_name", NONE_SAMPLE_OPTION)
    if choice == prev_choice:
        return

    state["selected_sample_name"] = choice
    clear_extracted_invoice_state(state)
    clear_errors(state)

    if choice != NONE_SAMPLE_OPTION:
        state["active_input_kind"] = "sample"
    elif state.get("active_input_kind") == "sample":
        state["active_input_kind"] = _fallback_input_kind(state)


def sync_pasted_text(state: MutableMapping[str, Any], new_text: str) -> None:
    """Update pasted invoice text and synchronize active input & stale state."""
    prev_text = state.get("pasted_text_value", "")
    if new_text == prev_text:
        return

    state["pasted_text_value"] = new_text
    clear_extracted_invoice_state(state)
    clear_errors(state)

    if new_text.strip():
        state["active_input_kind"] = "paste"
    elif state.get("active_input_kind") == "paste":
        state["active_input_kind"] = _fallback_input_kind(state)


def evaluate_extraction_readiness(
    state: MutableMapping[str, Any],
    sample_dir: Path,
) -> tuple[bool, Optional[str], str]:
    """Return (can_extract, active_kind, user_facing_status_or_reason)."""
    kind = state.get("active_input_kind")
    pending: Optional[PendingUpload] = state.get("pending_upload")
    sample_name: str = state.get("selected_sample_name", NONE_SAMPLE_OPTION)
    pasted_text: str = state.get("pasted_text_value", "")

    if kind == "upload":
        if pending is None:
            return (
                False,
                None,
                "Please upload a PDF, JPG, JPEG, or PNG invoice, choose a sample invoice, or paste invoice text.",
            )
        if not pending.is_valid:
            return (
                False,
                "upload",
                pending.validation_error or "Uploaded file is invalid or empty.",
            )
        fmt = (pending.resolved_ext or "").lstrip(".").upper() or "FILE"
        size_kb = pending.size_bytes / 1024.0
        return (
            True,
            "upload",
            f"Uploaded file `{pending.name}` ({fmt}, {size_kb:.1f} KB) is ready for extraction.",
        )

    if kind == "sample":
        if sample_name != NONE_SAMPLE_OPTION:
            sample_path = sample_dir / sample_name
            if sample_path.is_file():
                size_kb = sample_path.stat().st_size / 1024.0
                return (
                    True,
                    "sample",
                    f"Sample invoice `{sample_name}` (PDF, {size_kb:.1f} KB) is ready for extraction.",
                )
            return (False, "sample", f"Selected sample invoice '{sample_name}' could not be found.")

    if kind == "paste":
        if pasted_text and pasted_text.strip():
            return (
                True,
                "paste",
                f"Pasted invoice text ({len(pasted_text.strip())} characters) is ready for extraction.",
            )

    return (
        False,
        None,
        "No invoice input selected. Upload a PDF, JPG, JPEG, or PNG file, choose a sample invoice, or paste invoice text.",
    )
