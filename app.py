"""Invoice Data Extractor (Streamlit Frontend)."""

from __future__ import annotations

from decimal import Decimal
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
import pandas as pd
from pydantic import ValidationError
import streamlit as st

from document_processor import (
    DocumentProcessingError,
    ProcessedDocument,
    get_max_upload_bytes,
    process_pasted_text,
    process_uploaded_file,
)
from extractor import ExtractionError, extract_invoice_data, get_configured_model
from uploader_component import mount_invoice_uploader
from upload_state import (
    NONE_SAMPLE_OPTION,
    PendingUpload,
    TAB_EXPORT,
    TAB_REVIEW,
    TAB_UPLOAD,
    TAB_VALIDATION,
    clear_errors,
    clear_extracted_invoice_state,
    evaluate_extraction_readiness,
    init_app_state,
    remove_pending_upload,
    sync_bidi_upload_event,
    sync_pasted_text,
    sync_sample_selection,
)
from schemas import (
    ConfidenceLevel,
    InvoiceData,
    LineItem,
    ValidationResult,
    ValidationSeverity,
    ValidationStatus,
)
from validator import (
    export_invoice_summary_csv,
    export_line_items_csv,
    get_validation_tolerance,
    invoice_summary_dataframe,
    line_items_dataframe,
    validate_invoice,
)

load_dotenv()

SAMPLE_DIR = Path(__file__).parent / "sample_invoices"

st.set_page_config(
    page_title="Invoice Data Extractor",
    page_icon="🧾",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.5rem;
        padding-bottom: 2.5rem;
        max-width: 1380px;
    }
    .iq-header {
        background: linear-gradient(135deg, #F6F0E4 0%, #EBE1CD 100%);
        border: 1px solid #D4C6AA;
        border-top: 3px solid #2B5B84;
        border-radius: 12px;
        padding: 1.35rem 1.6rem;
        margin-bottom: 0.9rem;
        box-shadow: 0 3px 14px rgba(68, 52, 34, 0.08);
    }
    .iq-title {
        font-size: 1.75rem;
        font-weight: 700;
        color: #1F1A14;
        margin: 0 0 0.3rem 0;
        letter-spacing: -0.02em;
    }
    .iq-subtitle {
        font-size: 0.95rem;
        color: #5C5145;
        margin: 0;
        line-height: 1.5;
    }
    .iq-meta {
        margin-top: 0.65rem;
        font-size: 0.8rem;
        color: #5C5145;
    }
    .iq-meta code {
        background: rgba(43, 91, 132, 0.12);
        color: #1E4466;
        padding: 0.12rem 0.45rem;
        border-radius: 5px;
        border: 1px solid rgba(43, 91, 132, 0.25);
    }
    .iq-status-pass {
        background: #DFF2E6;
        border: 1px solid #9AD3B0;
        border-left: 5px solid #1E7E4E;
        padding: 0.9rem 1.1rem;
        border-radius: 8px;
        color: #14532D;
        margin-bottom: 0.9rem;
    }
    .iq-status-warning {
        background: #FBF0D4;
        border: 1px solid #E9C77B;
        border-left: 5px solid #C27803;
        padding: 0.9rem 1.1rem;
        border-radius: 8px;
        color: #78350F;
        margin-bottom: 0.9rem;
    }
    .iq-status-error {
        background: #FBE2E2;
        border: 1px solid #EAA6A6;
        border-left: 5px solid #C81E1E;
        padding: 0.9rem 1.1rem;
        border-radius: 8px;
        color: #7F1D1D;
        margin-bottom: 0.9rem;
    }
    .iq-conf-badge {
        display: inline-block;
        padding: 0.12rem 0.5rem;
        border-radius: 4px;
        font-size: 0.72rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.04em;
        margin-left: 0.35rem;
    }
    .iq-conf-high {
        background: #DFF2E6;
        color: #14532D;
        border: 1px solid #9AD3B0;
    }
    .iq-conf-medium {
        background: #FBF0D4;
        color: #78350F;
        border: 1px solid #E9C77B;
    }
    .iq-conf-low {
        background: #FBE2E2;
        color: #7F1D1D;
        border: 1px solid #EAA6A6;
    }
    .iq-conf-na {
        background: #E2D9C5;
        color: #5C5145;
        border: 1px solid #C9BD9F;
    }
    .iq-tab-divider {
        border-top: 1px solid #D4C6AA;
        margin-top: -0.35rem;
        margin-bottom: 1.25rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

def _init_session_state() -> None:
    init_app_state(st.session_state)


def _confidence_badge_html(level: Optional[ConfidenceLevel]) -> str:
    if level == ConfidenceLevel.HIGH:
        return '<span class="iq-conf-badge iq-conf-high">High</span>'
    if level == ConfidenceLevel.MEDIUM:
        return '<span class="iq-conf-badge iq-conf-medium">Medium</span>'
    if level == ConfidenceLevel.LOW:
        return '<span class="iq-conf-badge iq-conf-low">Low</span>'
    return '<span class="iq-conf-badge iq-conf-na">N/A</span>'


def _fmt_dec_input(val: Optional[Decimal]) -> str:
    return "" if val is None else str(val)


def _fmt_money_metric(val: Optional[Decimal], currency: Optional[str]) -> str:
    if val is None:
        return "N/A"
    prefix = f"{currency} " if currency else ""
    return f"{prefix}{val:,.2f}"


def _line_items_to_editor_df(invoice: InvoiceData) -> pd.DataFrame:
    rows = []
    for item in invoice.line_items:
        rows.append(
            {
                "Description": item.description or "",
                "Quantity": "" if item.quantity is None else str(item.quantity),
                "Unit Price": "" if item.unit_price is None else str(item.unit_price),
                "Amount": "" if item.amount is None else str(item.amount),
            }
        )
    if not rows:
        return pd.DataFrame(columns=["Description", "Quantity", "Unit Price", "Amount"])
    return pd.DataFrame(rows)


def _safe_cell_to_str(value: object) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    text = str(value).strip()
    if text.lower() in {"", "nan", "none", "null"}:
        return None
    return text


def _run_pipeline_from_document(doc: ProcessedDocument, source_label: str) -> None:
    """Execute Gemini extraction + Pydantic validation + rule-based validation."""
    clear_extracted_invoice_state(st.session_state)
    clear_errors(st.session_state)

    with st.spinner("Extracting structured invoice data with Gemini and validating..."):
        extracted = extract_invoice_data(doc.text)

    validation = validate_invoice(extracted)
    st.session_state.processed_doc = doc
    st.session_state.raw_invoice = extracted
    st.session_state.edited_invoice = extracted.model_copy(deep=True)
    st.session_state.validation_result = validation
    st.session_state.loaded_source_label = source_label
    st.session_state.edit_version += 1
    st.session_state.edits_saved_notice = False
    st.session_state.active_tab = TAB_REVIEW
    st.rerun()


def _render_header() -> None:
    max_mb = os.getenv("MAX_UPLOAD_MB", "10")
    model_id = get_configured_model()
    tol = get_validation_tolerance()

    st.markdown(
        f"""
        <div class="iq-header">
            <div class="iq-title">Invoice Data Extractor</div>
            <p class="iq-subtitle">
                Upload PDF or image invoices or paste raw text
            </p>
            <div class="iq-meta">
                Model: <code>{model_id}</code> &nbsp;|&nbsp; Tolerance: <code>±{tol}</code> &nbsp;|&nbsp; Max Upload: <code>{max_mb} MB</code>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_upload_section() -> None:
    st.subheader("1. Upload or Paste Invoice")

    input_col1, input_col2 = st.columns([1, 1], gap="large")

    with input_col1:
        max_bytes = get_max_upload_bytes()
        uploader_result = mount_invoice_uploader(
            pending=st.session_state.pending_upload,
            active_input_kind=st.session_state.active_input_kind,
            max_bytes=max_bytes,
            key=f"invoice_file_uploader_{st.session_state.uploader_widget_version}",
        )
        if sync_bidi_upload_event(
            st.session_state,
            uploader_result.get("file_event"),
            max_bytes=max_bytes,
        ):
            st.rerun()

        pending: Optional[PendingUpload] = st.session_state.pending_upload
        if pending is not None:
            if pending.validation_error:
                st.error(pending.validation_error)
                if st.button(
                    "Remove invalid file",
                    key="remove_invalid_upload_btn",
                    use_container_width=False,
                ):
                    remove_pending_upload(st.session_state, bump_widget=True)
                    st.rerun()
            else:
                fmt_label = (pending.resolved_ext or "").lstrip(".").upper() or "FILE"
                size_kb = pending.size_bytes / 1024.0
                if st.session_state.active_input_kind == "upload":
                    st.caption(f"Retained upload: `{pending.name}` ({fmt_label}, {size_kb:.1f} KB)")
                else:
                    st.caption(
                        f"Saved upload (inactive): `{pending.name}` ({fmt_label}, {size_kb:.1f} KB)"
                    )
                u_btn1, u_btn2 = st.columns([1, 1], gap="small")
                with u_btn1:
                    if st.session_state.active_input_kind != "upload":
                        if st.button("Use uploaded file", key="activate_upload_btn", use_container_width=True):
                            st.session_state.active_input_kind = "upload"
                            clear_extracted_invoice_state(st.session_state)
                            clear_errors(st.session_state)
                            st.rerun()
                with u_btn2:
                    if st.button("Remove uploaded file", key="remove_upload_btn", use_container_width=True):
                        remove_pending_upload(st.session_state, bump_widget=True)
                        st.rerun()

        sample_files = sorted(SAMPLE_DIR.glob("*.pdf")) if SAMPLE_DIR.exists() else []
        if sample_files:
            sample_names = [NONE_SAMPLE_OPTION] + [f.name for f in sample_files]
            current_sample = st.session_state.selected_sample_name
            sample_idx = sample_names.index(current_sample) if current_sample in sample_names else 0
            choice = st.selectbox(
                "Or load a synthetic sample invoice for testing",
                options=sample_names,
                index=sample_idx,
                key=f"sample_selector_{st.session_state.input_widget_version}",
            )
            sync_sample_selection(st.session_state, choice)

    with input_col2:
        pasted_text = st.text_area(
            "Alternatively, paste invoice text directly",
            value=st.session_state.pasted_text_value,
            height=185,
            key=f"pasted_text_area_{st.session_state.input_widget_version}",
            placeholder=(
                "Paste raw invoice or receipt text here...\n"
                "Example:\nNorthstar Cloud Services\nInvoice #: INV-2025-1042\nDate: 2025-03-14\n..."
            ),
        )
        sync_pasted_text(st.session_state, pasted_text)

    can_extract, active_kind, readiness_message = evaluate_extraction_readiness(
        st.session_state, SAMPLE_DIR
    )

    if can_extract:
        st.caption(f"Active input: {readiness_message}")
    elif not (pending is not None and pending.validation_error):
        st.caption(readiness_message)

    extract_clicked = st.button(
        "Extract Data",
        type="primary",
        disabled=not can_extract,
        use_container_width=False,
    )

    if extract_clicked and can_extract:
        clear_errors(st.session_state)
        try:
            if active_kind == "upload":
                current_pending: Optional[PendingUpload] = st.session_state.pending_upload
                if current_pending is None or not current_pending.data:
                    raise DocumentProcessingError(
                        "Uploaded file data is missing or empty. Please re-upload the invoice file."
                    )
                doc = process_uploaded_file(
                    current_pending.data,
                    current_pending.name,
                    mime_type=current_pending.mime_type,
                )
                _run_pipeline_from_document(doc, current_pending.name)
            elif active_kind == "sample":
                sample_name = st.session_state.selected_sample_name
                sample_path = SAMPLE_DIR / sample_name
                doc = process_uploaded_file(sample_path.read_bytes(), sample_path.name)
                _run_pipeline_from_document(doc, sample_path.name)
            elif active_kind == "paste":
                doc = process_pasted_text(st.session_state.pasted_text_value)
                _run_pipeline_from_document(doc, "Pasted invoice text")
        except DocumentProcessingError as exc:
            clear_extracted_invoice_state(st.session_state)
            st.session_state.input_error = str(exc)
        except ExtractionError as exc:
            clear_extracted_invoice_state(st.session_state)
            st.session_state.extraction_error = str(exc)
            st.session_state.extraction_error_details = exc.validation_errors
            st.session_state.extraction_retry_attempted = exc.retry_attempted

    if st.session_state.input_error:
        st.error(st.session_state.input_error)
    elif st.session_state.extraction_error:
        st.error(st.session_state.extraction_error)
        if st.session_state.extraction_error_details:
            with st.expander("Technical validation details", expanded=False):
                st.caption(
                    "Controlled AI formatting retry attempted: "
                    + ("Yes" if st.session_state.extraction_retry_attempted else "No")
                )
                details_df = pd.DataFrame(
                    [
                        {
                            "Field": item.get("field", "<unknown>"),
                            "Error Message": item.get("message", ""),
                            "Expected Data Type": item.get("expected_type", ""),
                        }
                        for item in st.session_state.extraction_error_details
                    ]
                )
                st.dataframe(details_df, use_container_width=True, hide_index=True)

    if (
        st.session_state.processed_doc is not None
        and st.session_state.edited_invoice is not None
        and not st.session_state.input_error
        and not st.session_state.extraction_error
    ):
        loaded_label = st.session_state.loaded_source_label or "current document"
        st.info(
            f"An invoice is currently loaded (**{loaded_label}**). Switch to **2. Side-by-Side Extraction**, "
            "**3. Validation**, or **4. Export Corrected Invoice** using the tabs above."
        )


def _render_validation_panel(invoice: InvoiceData, validation: ValidationResult) -> None:
    st.subheader("3. Validation Results & Reconciliation")

    if validation.status == ValidationStatus.PASS:
        st.markdown(
            f'<div class="iq-status-pass"><strong>Status: PASS</strong> — {validation.summary_explanation}</div>',
            unsafe_allow_html=True,
        )
    elif validation.status == ValidationStatus.WARNING:
        st.markdown(
            f'<div class="iq-status-warning"><strong>Status: WARNING (Review Recommended)</strong> — {validation.summary_explanation}</div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f'<div class="iq-status-error"><strong>Status: ERROR (Human Review Required)</strong> — {validation.summary_explanation}</div>',
            unsafe_allow_html=True,
        )

    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.metric("Extracted Total", _fmt_money_metric(validation.extracted_total, invoice.currency))
    with m2:
        calc_label = (
            _fmt_money_metric(validation.calculated_total, invoice.currency)
            if not validation.reconciliation_inconclusive
            else "Inconclusive"
        )
        st.metric("Calculated Total", calc_label)
    with m3:
        if validation.total_difference is not None:
            diff_str = f"{validation.total_difference:+,.2f}"
        else:
            diff_str = "N/A"
        st.metric("Total Difference", diff_str)
    with m4:
        norm_date = validation.normalized_date or (
            "Ambiguous" if validation.date_is_ambiguous else "Invalid / Missing"
        )
        st.metric("Normalized Date", norm_date)

    # Categorized findings
    error_issues = [i for i in validation.issues if i.severity == ValidationSeverity.ERROR]
    warning_issues = [i for i in validation.issues if i.severity == ValidationSeverity.WARNING]

    c_err, c_warn = st.columns(2, gap="medium")
    with c_err:
        st.markdown("**Errors & Arithmetic Mismatches**")
        if error_issues:
            for issue in error_issues:
                st.error(f"[{issue.code}] {issue.message}")
        else:
            st.success("No arithmetic mismatches or invalid date errors detected.")

    with c_warn:
        st.markdown("**Warnings, Missing & Low-Confidence Fields**")
        if warning_issues:
            for issue in warning_issues:
                st.warning(f"[{issue.code}] {issue.message}")
        else:
            st.success("No missing fields or low-confidence warnings.")

    if validation.line_item_checks:
        with st.expander("Line-Item Arithmetic Breakdown", expanded=any(not c.is_valid for c in validation.line_item_checks)):
            check_rows = [
                {
                    "Row": c.index + 1,
                    "Description": c.description or "(missing)",
                    "Expected (Qty x Price)": str(c.expected_amount) if c.expected_amount is not None else "N/A",
                    "Extracted Amount": str(c.extracted_amount) if c.extracted_amount is not None else "N/A",
                    "Difference": f"{c.difference:+}" if c.difference is not None else "N/A",
                    "Status": "OK" if c.is_valid else "MISMATCH",
                    "Details": c.message,
                }
                for c in validation.line_item_checks
            ]
            st.dataframe(pd.DataFrame(check_rows), use_container_width=True, hide_index=True)


def _render_review_and_edit_section() -> None:
    doc: Optional[ProcessedDocument] = st.session_state.processed_doc
    invoice: Optional[InvoiceData] = st.session_state.edited_invoice
    validation: Optional[ValidationResult] = st.session_state.validation_result

    if doc is None or invoice is None or validation is None:
        st.info(
            "No invoice extracted yet. Go to **1. Upload / Paste** to upload a file or paste invoice text first."
        )
        return

    st.subheader("2. Side-by-Side Extraction Review & Editing")

    if st.session_state.edits_saved_notice:
        st.success(
            f"Edits applied and re-validated. Current status: **{validation.status.value}**."
        )
        st.session_state.edits_saved_notice = False

    for w in doc.warnings:
        st.info(w)

    left_col, right_col = st.columns([1.0, 1.3], gap="large")

    # Left panel: Original invoice preview or pasted text
    with left_col:
        st.markdown("#### Original Source Document")
        meta_parts = [f"Source: `{doc.source_type}`", f"Pages: `{doc.page_count}`"]
        if doc.filename:
            meta_parts.insert(0, f"File: `{doc.filename}`")
        st.caption(" | ".join(meta_parts))

        if doc.preview_images:
            for page_idx, img_bytes in enumerate(doc.preview_images, start=1):
                caption = f"Page {page_idx} of {doc.page_count}" if doc.page_count > 1 else doc.filename
                st.image(img_bytes, caption=caption, use_container_width=True)
            with st.expander("View Extracted / OCR Text"):
                st.text_area(
                    "Extracted text",
                    value=doc.text,
                    height=260,
                    disabled=True,
                    label_visibility="collapsed",
                )
        else:
            st.text_area(
                "Original Pasted Invoice Text",
                value=doc.text,
                height=520,
                disabled=True,
            )

    # Right panel: Editable extracted fields + confidence + line-item editor
    with right_col:
        st.markdown("#### Extracted & Editable Invoice Fields")
        st.caption(
            "Advisory confidence badges reflect the model's self-reported certainty, not calibrated probabilities. "
            "Edit any field below and click **Apply Edits & Re-validate**."
        )

        conf = invoice.field_confidence
        version = st.session_state.edit_version

        with st.form(key=f"invoice_edit_form_{version}"):
            r1c1, r1c2 = st.columns(2)
            with r1c1:
                st.markdown(f"Vendor {_confidence_badge_html(conf.vendor)}", unsafe_allow_html=True)
                vendor_in = st.text_input(
                    "Vendor",
                    value=invoice.vendor or "",
                    label_visibility="collapsed",
                )
            with r1c2:
                st.markdown(
                    f"Invoice Number {_confidence_badge_html(conf.invoice_number)}",
                    unsafe_allow_html=True,
                )
                inv_num_in = st.text_input(
                    "Invoice Number",
                    value=invoice.invoice_number or "",
                    label_visibility="collapsed",
                )

            r2c1, r2c2 = st.columns(2)
            with r2c1:
                st.markdown(
                    f"Invoice Date {_confidence_badge_html(conf.invoice_date)}",
                    unsafe_allow_html=True,
                )
                inv_date_in = st.text_input(
                    "Invoice Date",
                    value=invoice.invoice_date or "",
                    label_visibility="collapsed",
                )
            with r2c2:
                st.markdown(
                    f"Currency {_confidence_badge_html(conf.currency)}",
                    unsafe_allow_html=True,
                )
                currency_in = st.text_input(
                    "Currency",
                    value=invoice.currency or "",
                    label_visibility="collapsed",
                )

            st.markdown(
                f"**Line Items** {_confidence_badge_html(conf.line_items)}",
                unsafe_allow_html=True,
            )
            line_df = _line_items_to_editor_df(invoice)
            edited_df = st.data_editor(
                line_df,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                key=f"line_items_editor_{version}",
                column_config={
                    "Description": st.column_config.TextColumn("Description", width="large"),
                    "Quantity": st.column_config.TextColumn("Quantity", width="small"),
                    "Unit Price": st.column_config.TextColumn("Unit Price", width="small"),
                    "Amount": st.column_config.TextColumn("Amount", width="small"),
                },
            )

            f1, f2, f3 = st.columns(3)
            with f1:
                st.markdown(f"Subtotal {_confidence_badge_html(conf.subtotal)}", unsafe_allow_html=True)
                subtotal_in = st.text_input(
                    "Subtotal",
                    value=_fmt_dec_input(invoice.subtotal),
                    placeholder="null",
                    label_visibility="collapsed",
                )
            with f2:
                st.markdown(f"Discount {_confidence_badge_html(conf.discount)}", unsafe_allow_html=True)
                discount_in = st.text_input(
                    "Discount",
                    value=_fmt_dec_input(invoice.discount),
                    placeholder="null",
                    label_visibility="collapsed",
                )
            with f3:
                st.markdown(f"Shipping {_confidence_badge_html(conf.shipping)}", unsafe_allow_html=True)
                shipping_in = st.text_input(
                    "Shipping",
                    value=_fmt_dec_input(invoice.shipping),
                    placeholder="null",
                    label_visibility="collapsed",
                )

            f4, f5 = st.columns(2)
            with f4:
                st.markdown(f"Tax {_confidence_badge_html(conf.tax)}", unsafe_allow_html=True)
                tax_in = st.text_input(
                    "Tax",
                    value=_fmt_dec_input(invoice.tax),
                    placeholder="null",
                    label_visibility="collapsed",
                )
            with f5:
                st.markdown(f"Final Total {_confidence_badge_html(conf.total)}", unsafe_allow_html=True)
                total_in = st.text_input(
                    "Final Total",
                    value=_fmt_dec_input(invoice.total),
                    placeholder="null",
                    label_visibility="collapsed",
                )

            submitted_edits = st.form_submit_button(
                "Apply Edits & Re-validate",
                type="primary",
                use_container_width=True,
            )

        if submitted_edits:
            try:
                new_items: list[LineItem] = []
                for _, row in edited_df.iterrows():
                    desc = _safe_cell_to_str(row.get("Description"))
                    qty = _safe_cell_to_str(row.get("Quantity"))
                    up = _safe_cell_to_str(row.get("Unit Price"))
                    amt = _safe_cell_to_str(row.get("Amount"))
                    if desc is None and qty is None and up is None and amt is None:
                        continue
                    new_items.append(
                        LineItem(
                            description=desc,
                            quantity=qty,
                            unit_price=up,
                            amount=amt,
                        )
                    )

                updated_invoice = InvoiceData(
                    vendor=vendor_in,
                    invoice_number=inv_num_in,
                    invoice_date=inv_date_in,
                    currency=currency_in,
                    line_items=new_items,
                    subtotal=subtotal_in,
                    discount=discount_in,
                    tax=tax_in,
                    shipping=shipping_in,
                    total=total_in,
                    field_confidence=invoice.field_confidence,
                    evidence_snippets=invoice.evidence_snippets,
                )
                updated_validation = validate_invoice(updated_invoice)
                st.session_state.edited_invoice = updated_invoice
                st.session_state.validation_result = updated_validation
                st.session_state.edit_version += 1
                st.session_state.edits_saved_notice = True
                st.session_state.active_tab = TAB_REVIEW
                st.rerun()
            except ValidationError as exc:
                st.error(
                    "Could not apply edits because one or more numeric values are invalid: "
                    + "; ".join(err["msg"] for err in exc.errors())
                )

        if invoice.evidence_snippets:
            with st.expander("Evidence Snippets from Source Document"):
                for snip in invoice.evidence_snippets:
                    st.markdown(f"- **{snip.field_name}**: `{snip.snippet}`")


def _render_validation_tab() -> None:
    invoice: Optional[InvoiceData] = st.session_state.edited_invoice
    validation: Optional[ValidationResult] = st.session_state.validation_result

    if invoice is None or validation is None:
        st.info(
            "No validation results available yet. Extract an invoice in **1. Upload / Paste** first."
        )
        return

    _render_validation_panel(invoice, validation)


def _render_export_tab() -> None:
    edited_inv: Optional[InvoiceData] = st.session_state.edited_invoice
    edited_val: Optional[ValidationResult] = st.session_state.validation_result

    if edited_inv is None or edited_val is None:
        st.info(
            "No invoice data ready to export. Extract an invoice in **1. Upload / Paste** first."
        )
        return

    st.subheader("4. Export Corrected Invoice Data (CSV)")
    st.caption(
        "Exports reflect your latest edited and re-validated invoice data, including invoice identifiers on every line-item row."
    )

    summary_csv = export_invoice_summary_csv(edited_inv, edited_val)
    items_csv = export_line_items_csv(edited_inv)
    safe_inv_id = (edited_inv.invoice_number or "invoice").replace("/", "-").replace(" ", "_")

    exp1, exp2 = st.columns(2)
    with exp1:
        st.download_button(
            label="Download Invoice Summary CSV",
            data=summary_csv,
            file_name=f"{safe_inv_id}_summary.csv",
            mime="text/csv",
            type="primary",
            use_container_width=True,
        )
    with exp2:
        st.download_button(
            label="Download Line Items CSV",
            data=items_csv,
            file_name=f"{safe_inv_id}_line_items.csv",
            mime="text/csv",
            type="primary",
            use_container_width=True,
        )

    st.markdown("**Invoice Summary Preview**")
    st.dataframe(invoice_summary_dataframe(edited_inv, edited_val), use_container_width=True, hide_index=True)

    st.markdown("**Line Items Preview**")
    st.dataframe(line_items_dataframe(edited_inv), use_container_width=True, hide_index=True)


def _render_tab_bar() -> None:
    val: Optional[ValidationResult] = st.session_state.validation_result
    val_label = f"3. Validation ({val.status.value})" if val is not None else "3. Validation"

    tabs = [
        (TAB_UPLOAD, "1. Upload / Paste"),
        (TAB_REVIEW, "2. Side-by-Side Extraction"),
        (TAB_VALIDATION, val_label),
        (TAB_EXPORT, "4. Export Corrected Invoice"),
    ]

    cols = st.columns(len(tabs), gap="small")
    for col, (tab_id, label) in zip(cols, tabs):
        with col:
            is_active = st.session_state.active_tab == tab_id
            if st.button(
                label,
                key=f"nav_tab_{tab_id}",
                type="primary" if is_active else "secondary",
                use_container_width=True,
            ):
                st.session_state.active_tab = tab_id
                st.rerun()

    st.markdown('<div class="iq-tab-divider"></div>', unsafe_allow_html=True)


def main() -> None:
    _init_session_state()
    _render_header()
    _render_tab_bar()

    active = st.session_state.active_tab
    if active == TAB_UPLOAD:
        _render_upload_section()
    elif active == TAB_REVIEW:
        _render_review_and_edit_section()
    elif active == TAB_VALIDATION:
        _render_validation_tab()
    elif active == TAB_EXPORT:
        _render_export_tab()

    st.session_state.last_rendered_tab = active


if __name__ == "__main__":
    main()
