"""WebSocket-backed invoice file uploader built with Streamlit BidiComponent v2.

Avoids HTTP PUT/DELETE `/_stcore/upload_file` requests that external reverse proxies
or auth bridges may reject with 405 Method Not Allowed or CORS Network Errors.
All file bytes and metadata are transferred directly over Streamlit's active
WebSocket connection via `setTriggerValue`.
"""

from __future__ import annotations

import os
from typing import Any, Optional

import streamlit as st

from upload_state import PendingUpload

_UPLOADER_HTML = """
<div class="iq-uploader" data-testid="iq-uploader-root">
  <div class="iq-label-row">
    <span class="iq-label">Upload invoice document (PDF, JPG, JPEG, PNG)</span>
    <span class="iq-help" title="Supports PDF, JPG, JPEG, and PNG files (case-insensitive extensions; text PDFs, scanned PDFs via Tesseract OCR, and invoice images).">?</span>
  </div>

  <div class="iq-dropzone" tabindex="0" role="button" aria-label="Upload invoice document (PDF, JPG, JPEG, PNG)" data-testid="iq-dropzone">
    <input
      class="iq-file-input"
      data-testid="iq-file-input"
      type="file"
      accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
    />
    <div class="iq-dropzone-left">
      <div class="iq-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 16V4" />
          <path d="m7 9 5-5 5 5" />
          <path d="M20 16.5v2a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18.5v-2" />
        </svg>
      </div>
      <div class="iq-copy">
        <div class="iq-primary-text">Drag and drop file here</div>
        <div class="iq-secondary-text">Limit 10 MB per file &bull; PDF, JPG, JPEG, PNG</div>
      </div>
    </div>
    <button type="button" class="iq-browse-btn" data-testid="iq-browse-btn">Browse files</button>
  </div>

  <div class="iq-reading-status" hidden>Reading file&hellip;</div>

  <div class="iq-file-chip" data-testid="iq-file-chip" hidden>
    <div class="iq-chip-left">
      <span class="iq-chip-badge">FILE</span>
      <div class="iq-chip-meta">
        <span class="iq-chip-name"></span>
        <span class="iq-chip-details"></span>
      </div>
    </div>
    <button type="button" class="iq-chip-remove" data-testid="iq-remove-chip-btn" aria-label="Remove uploaded file" title="Remove uploaded file">&times;</button>
  </div>
</div>
"""

_UPLOADER_CSS = """
.iq-uploader {
  font-family: "Source Sans Pro", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  color: #29231D;
  width: 100%;
  box-sizing: border-box;
}

.iq-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.iq-label {
  font-size: 0.875rem;
  font-weight: 500;
  color: #29231D;
  line-height: 1.4;
}

.iq-help {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 17px;
  height: 17px;
  border-radius: 50%;
  border: 1px solid #9F917A;
  color: #5C5145;
  font-size: 0.72rem;
  font-weight: 700;
  cursor: help;
  flex-shrink: 0;
  user-select: none;
}

.iq-dropzone {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 14px 16px;
  background-color: #E6DBC4;
  border: 1.5px dashed #B9A98C;
  border-radius: 10px;
  cursor: pointer;
  transition: background-color 140ms ease, border-color 140ms ease, box-shadow 140ms ease;
  box-sizing: border-box;
}

.iq-dropzone:hover,
.iq-dropzone:focus-visible {
  background-color: #DFD2B6;
  border-color: #2B5B84;
  outline: none;
}

.iq-dropzone.is-dragover {
  background-color: #D7E2EB;
  border-color: #2B5B84;
  box-shadow: 0 0 0 2px rgba(43, 91, 132, 0.2);
}

.iq-file-input {
  position: fixed;
  left: -9999px;
  top: 0;
  width: 1px;
  height: 1px;
  opacity: 0;
  overflow: hidden;
  pointer-events: none;
}

.iq-dropzone-left {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.iq-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  border-radius: 8px;
  background: rgba(43, 91, 132, 0.12);
  color: #2B5B84;
  flex-shrink: 0;
}

.iq-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.iq-primary-text {
  font-size: 0.92rem;
  font-weight: 600;
  color: #1F1A14;
}

.iq-secondary-text {
  font-size: 0.78rem;
  color: #5C5145;
}

.iq-browse-btn {
  appearance: none;
  border: 1px solid #B7A789;
  background-color: #F6F0E4;
  color: #1F1A14;
  font-size: 0.85rem;
  font-weight: 600;
  padding: 7px 14px;
  border-radius: 7px;
  cursor: pointer;
  flex-shrink: 0;
  transition: background-color 120ms ease, border-color 120ms ease;
}

.iq-browse-btn:hover {
  background-color: #FFFFFF;
  border-color: #2B5B84;
  color: #2B5B84;
}

.iq-reading-status {
  margin-top: 8px;
  font-size: 0.82rem;
  color: #2B5B84;
  font-weight: 500;
}

.iq-file-chip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  background-color: #F6F0E4;
  border: 1px solid #D4C6AA;
}

.iq-file-chip[hidden],
.iq-reading-status[hidden] {
  display: none !important;
}

.iq-file-chip.is-error {
  background-color: #FBE2E2;
  border-color: #EAA6A6;
}

.iq-chip-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.iq-chip-badge {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 5px;
  background-color: rgba(43, 91, 132, 0.14);
  color: #1E4466;
  font-size: 0.7rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  flex-shrink: 0;
}

.iq-file-chip.is-error .iq-chip-badge {
  background-color: rgba(200, 30, 30, 0.14);
  color: #7F1D1D;
}

.iq-chip-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.iq-chip-name {
  font-size: 0.86rem;
  font-weight: 600;
  color: #1F1A14;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.iq-file-chip.is-error .iq-chip-name {
  color: #7F1D1D;
}

.iq-chip-details {
  font-size: 0.76rem;
  color: #5C5145;
}

.iq-file-chip.is-error .iq-chip-details {
  color: #991B1B;
}

.iq-chip-remove {
  appearance: none;
  border: none;
  background: transparent;
  color: #5C5145;
  font-size: 1.25rem;
  line-height: 1;
  width: 26px;
  height: 26px;
  border-radius: 6px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.iq-chip-remove:hover {
  background-color: rgba(31, 26, 20, 0.09);
  color: #1F1A14;
}

.iq-file-chip.is-error .iq-chip-remove {
  color: #7F1D1D;
}

@media (max-width: 520px) {
  .iq-dropzone {
    flex-direction: column;
    align-items: flex-start;
  }
  .iq-browse-btn {
    width: 100%;
    text-align: center;
  }
}
"""

_UPLOADER_JS = """
function uint8ToBase64(bytes) {
  const chunkSize = 0x8000;
  const parts = [];
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, i + chunkSize);
    parts.push(String.fromCharCode.apply(null, chunk));
  }
  return btoa(parts.join(""));
}

function makeEventId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function formatSize(bytes) {
  if (typeof bytes !== "number" || Number.isNaN(bytes) || bytes < 0) {
    return "0.0 KB";
  }
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  return `${(bytes / 1024).toFixed(1)} KB`;
}

function renderState(root, data) {
  const secondary = root.querySelector(".iq-secondary-text");
  const chip = root.querySelector(".iq-file-chip");
  const badge = root.querySelector(".iq-chip-badge");
  const chipName = root.querySelector(".iq-chip-name");
  const chipDetails = root.querySelector(".iq-chip-details");
  const reading = root.querySelector(".iq-reading-status");

  if (reading) {
    reading.hidden = true;
  }

  const maxMb = data?.maxUploadMb || "10";
  if (secondary) {
    secondary.textContent = `Limit ${maxMb} MB per file \u2022 PDF, JPG, JPEG, PNG`;
  }

  const file = data?.retainedFile || null;
  if (!chip) return;

  if (!file || !file.name) {
    chip.hidden = true;
    chip.classList.remove("is-error");
    return;
  }

  chip.hidden = false;
  if (file.isError) {
    chip.classList.add("is-error");
  } else {
    chip.classList.remove("is-error");
  }

  if (badge) {
    badge.textContent = file.formatLabel || "FILE";
  }
  if (chipName) {
    chipName.textContent = file.name;
  }
  if (chipDetails) {
    const sizeLabel = formatSize(file.sizeBytes);
    if (file.isError) {
      chipDetails.textContent = `${sizeLabel} \u2022 Validation failed`;
    } else if (file.isActive) {
      chipDetails.textContent = `${sizeLabel} \u2022 Ready`;
    } else {
      chipDetails.textContent = `${sizeLabel} \u2022 Saved`;
    }
  }
}

export default function (component) {
  const { parentElement, data } = component;
  const root = parentElement.querySelector(".iq-uploader");
  if (!root) return;

  root._iqComponent = component;
  renderState(root, data);

  if (root.dataset.iqBound === "1") {
    return;
  }
  root.dataset.iqBound = "1";

  const dropzone = root.querySelector(".iq-dropzone");
  const fileInput = root.querySelector(".iq-file-input");
  const browseBtn = root.querySelector(".iq-browse-btn");
  const removeBtn = root.querySelector(".iq-chip-remove");
  const reading = root.querySelector(".iq-reading-status");

  async function processSelectedFile(file) {
    if (!file) return;
    const activeComp = root._iqComponent;
    if (!activeComp) return;

    const maxBytes = Number(activeComp.data?.maxUploadBytes || 10 * 1024 * 1024);
    const eventId = makeEventId();

    if (file.size > maxBytes) {
      activeComp.setTriggerValue("file_event", {
        action: "upload_meta_error",
        eventId,
        name: file.name || "",
        mimeType: file.type || "",
        size: file.size || 0,
      });
      if (fileInput) fileInput.value = "";
      return;
    }

    if (reading) {
      reading.hidden = false;
    }
    try {
      const buffer = await file.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      const dataBase64 = uint8ToBase64(bytes);
      activeComp.setTriggerValue("file_event", {
        action: "upload",
        eventId,
        name: file.name || "",
        mimeType: file.type || "",
        size: bytes.byteLength,
        dataBase64,
      });
    } catch (err) {
      if (reading) {
        reading.hidden = true;
      }
      activeComp.setTriggerValue("file_event", {
        action: "read_error",
        eventId,
        name: file.name || "",
        mimeType: file.type || "",
        size: file.size || 0,
        message: err && err.message ? String(err.message) : "Could not read selected file.",
      });
    } finally {
      if (fileInput) {
        fileInput.value = "";
      }
    }
  }

  if (browseBtn && fileInput) {
    browseBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      fileInput.value = "";
      fileInput.click();
    });
  }

  if (dropzone && fileInput) {
    dropzone.addEventListener("click", (e) => {
      if (e.target === fileInput || e.target === browseBtn) return;
      fileInput.value = "";
      fileInput.click();
    });

    dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        fileInput.value = "";
        fileInput.click();
      }
    });

    dropzone.addEventListener("dragover", (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.add("is-dragover");
    });

    dropzone.addEventListener("dragleave", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (!dropzone.contains(e.relatedTarget)) {
        dropzone.classList.remove("is-dragover");
      }
    });

    dropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.remove("is-dragover");
      const files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length > 0) {
        void processSelectedFile(files[0]);
      }
    });
  }

  if (fileInput) {
    fileInput.addEventListener("change", () => {
      const files = fileInput.files;
      if (files && files.length > 0) {
        void processSelectedFile(files[0]);
      }
    });
  }

  if (removeBtn) {
    removeBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const activeComp = root._iqComponent;
      if (!activeComp) return;
      activeComp.setTriggerValue("file_event", {
        action: "remove",
        eventId: makeEventId(),
      });
    });
  }
}
"""

_invoice_uploader_component = st.components.v2.component(
    "invoice_uploader_v2",
    html=_UPLOADER_HTML,
    css=_UPLOADER_CSS,
    js=_UPLOADER_JS,
    isolate_styles=True,
)


def _on_file_event_change() -> None:
    """No-op callback required by BidiComponent v2 to surface trigger payloads."""
    return None


def _serialize_retained_file(
    pending: Optional[PendingUpload],
    active_input_kind: Optional[str],
) -> Optional[dict[str, Any]]:
    if pending is None:
        return None
    ext_label = (pending.resolved_ext or "").lstrip(".").upper()
    if not ext_label and "." in pending.name:
        ext_label = pending.name.rsplit(".", 1)[-1].upper()[:6]
    return {
        "name": pending.name,
        "sizeBytes": pending.size_bytes,
        "formatLabel": ext_label or "FILE",
        "isError": bool(pending.validation_error),
        "isActive": active_input_kind == "upload",
    }


def mount_invoice_uploader(
    *,
    pending: Optional[PendingUpload],
    active_input_kind: Optional[str],
    max_bytes: int,
    key: str,
) -> Any:
    """Mount the WebSocket-backed invoice file uploader and return its result."""
    max_mb = os.getenv("MAX_UPLOAD_MB", f"{max_bytes / (1024 * 1024):g}").strip() or "10"
    payload = {
        "maxUploadBytes": max_bytes,
        "maxUploadMb": max_mb,
        "retainedFile": _serialize_retained_file(pending, active_input_kind),
    }
    return _invoice_uploader_component(
        key=key,
        data=payload,
        width="stretch",
        height="content",
        on_file_event_change=_on_file_event_change,
    )
