"""Independent rule-based validation and CSV export for InvoiceIQ."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import io
import os
import re
from typing import Optional

import pandas as pd

from schemas import (
    InvoiceData,
    LineItemCheck,
    ValidationIssue,
    ValidationResult,
    ValidationSeverity,
    ValidationStatus,
)

DEFAULT_TOLERANCE = Decimal("0.01")

_TEXT_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y.%m.%d",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b %d %Y",
    "%B %d %Y",
    "%d %b %Y",
    "%d %B %Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%d %b, %Y",
    "%d %B, %Y",
)


def get_validation_tolerance(override: Optional[Decimal] = None) -> Decimal:
    """Resolve Decimal tolerance from argument or environment variable."""
    if override is not None:
        return abs(override)
    raw = os.getenv("VALIDATION_TOLERANCE", str(DEFAULT_TOLERANCE)).strip()
    try:
        return abs(Decimal(raw))
    except (InvalidOperation, ValueError):
        return DEFAULT_TOLERANCE


def parse_and_normalize_date(
    raw_date: Optional[str],
) -> tuple[Optional[str], bool, bool, Optional[str]]:
    """Validate and normalize a date string into YYYY-MM-DD.

    Returns:
        (normalized_date, is_valid, is_ambiguous, explanation)
    """
    if raw_date is None or not raw_date.strip():
        return None, False, False, "Invoice date is missing."

    cleaned = re.sub(r"\s+", " ", raw_date.strip())
    # Strip ordinal suffixes like 1st, 2nd, 3rd, 4th inside dates.
    cleaned_no_ord = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", cleaned, flags=re.IGNORECASE)

    # 1. Explicit unambiguous ISO or named-month formats.
    for fmt in _TEXT_DATE_FORMATS:
        try:
            parsed = datetime.strptime(cleaned_no_ord, fmt).date()
            return parsed.strftime("%Y-%m-%d"), True, False, None
        except ValueError:
            continue

    # 2. Numeric 2-part/3-part dates with '/', '-', or '.' where year is 4 digits at end.
    numeric_match = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", cleaned_no_ord)
    if numeric_match:
        first, second, year = (int(numeric_match.group(1)), int(numeric_match.group(2)), int(numeric_match.group(3)))

        if first > 12 and second <= 12:
            # Unambiguously DD/MM/YYYY
            try:
                parsed = date(year, second, first)
                return parsed.strftime("%Y-%m-%d"), True, False, None
            except ValueError:
                return None, False, False, f"Invalid calendar date '{raw_date}'."

        if second > 12 and first <= 12:
            # Unambiguously MM/DD/YYYY
            try:
                parsed = date(year, first, second)
                return parsed.strftime("%Y-%m-%d"), True, False, None
            except ValueError:
                return None, False, False, f"Invalid calendar date '{raw_date}'."

        if first <= 12 and second <= 12:
            if first == second:
                try:
                    parsed = date(year, first, second)
                    return parsed.strftime("%Y-%m-%d"), True, False, None
                except ValueError:
                    return None, False, False, f"Invalid calendar date '{raw_date}'."
            # Both DD/MM and MM/DD are valid calendar dates -> ambiguous.
            return (
                None,
                True,
                True,
                f"Date '{raw_date}' is ambiguous between DD/MM/YYYY and MM/DD/YYYY.",
            )

        return None, False, False, f"Invalid calendar date '{raw_date}'."

    return None, False, False, f"Unrecognized or invalid invoice date '{raw_date}'."


def _format_dec(value: Optional[Decimal]) -> str:
    if value is None:
        return ""
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def validate_invoice(
    invoice: InvoiceData,
    tolerance: Optional[Decimal] = None,
) -> ValidationResult:
    """Run independent rule-based checks on an extracted InvoiceData instance."""
    tol = get_validation_tolerance(tolerance)
    issues: list[ValidationIssue] = []
    missing_fields: list[str] = []

    # A. Missing required fields
    if not invoice.vendor:
        missing_fields.append("vendor")
        issues.append(
            ValidationIssue(
                code="MISSING_FIELD",
                severity=ValidationSeverity.WARNING,
                field="vendor",
                message="Vendor name is missing.",
            )
        )

    if not invoice.invoice_number:
        missing_fields.append("invoice_number")
        issues.append(
            ValidationIssue(
                code="MISSING_FIELD",
                severity=ValidationSeverity.WARNING,
                field="invoice_number",
                message="Invoice number is missing.",
            )
        )

    if not invoice.invoice_date:
        missing_fields.append("invoice_date")
        issues.append(
            ValidationIssue(
                code="MISSING_FIELD",
                severity=ValidationSeverity.WARNING,
                field="invoice_date",
                message="Invoice date is missing.",
            )
        )

    if not invoice.line_items:
        missing_fields.append("line_items")
        issues.append(
            ValidationIssue(
                code="MISSING_FIELD",
                severity=ValidationSeverity.WARNING,
                field="line_items",
                message="No line items were extracted from the invoice.",
            )
        )

    if invoice.tax is None:
        missing_fields.append("tax")
        issues.append(
            ValidationIssue(
                code="MISSING_FIELD",
                severity=ValidationSeverity.WARNING,
                field="tax",
                message="Tax amount is missing (not assumed zero).",
            )
        )

    if invoice.total is None:
        missing_fields.append("total")
        issues.append(
            ValidationIssue(
                code="MISSING_FIELD",
                severity=ValidationSeverity.WARNING,
                field="total",
                message="Final invoice total is missing.",
            )
        )

    # B. Date validation
    normalized_date: Optional[str] = None
    date_is_valid = False
    date_is_ambiguous = False
    if invoice.invoice_date:
        normalized_date, date_is_valid, date_is_ambiguous, date_msg = parse_and_normalize_date(
            invoice.invoice_date
        )
        if not date_is_valid:
            issues.append(
                ValidationIssue(
                    code="INVALID_DATE",
                    severity=ValidationSeverity.ERROR,
                    field="invoice_date",
                    message=date_msg or f"Invalid invoice date '{invoice.invoice_date}'.",
                )
            )
        elif date_is_ambiguous:
            issues.append(
                ValidationIssue(
                    code="AMBIGUOUS_DATE",
                    severity=ValidationSeverity.WARNING,
                    field="invoice_date",
                    message=date_msg or f"Ambiguous invoice date '{invoice.invoice_date}'.",
                )
            )

    # C. Line-item validation
    line_item_checks: list[LineItemCheck] = []
    line_amounts: list[Decimal] = []
    all_lines_have_amounts = bool(invoice.line_items)

    for idx, item in enumerate(invoice.line_items):
        row_num = idx + 1
        row_valid = True
        row_messages: list[str] = []

        if not item.description:
            row_valid = False
            msg = f"Line item {row_num} is missing a description."
            row_messages.append(msg)
            issues.append(
                ValidationIssue(
                    code="MISSING_LINE_ITEM_DESCRIPTION",
                    severity=ValidationSeverity.WARNING,
                    field=f"line_items[{idx}].description",
                    message=msg,
                )
            )

        if item.amount is None:
            all_lines_have_amounts = False
            row_valid = False
            msg = f"Line item {row_num} is missing an amount."
            row_messages.append(msg)
            issues.append(
                ValidationIssue(
                    code="MISSING_LINE_ITEM_AMOUNT",
                    severity=ValidationSeverity.WARNING,
                    field=f"line_items[{idx}].amount",
                    message=msg,
                )
            )
        else:
            line_amounts.append(item.amount)

        if item.quantity is not None and item.quantity < Decimal("0"):
            issues.append(
                ValidationIssue(
                    code="NEGATIVE_QUANTITY",
                    severity=ValidationSeverity.WARNING,
                    field=f"line_items[{idx}].quantity",
                    message=f"Line item {row_num} has a negative quantity ({item.quantity}).",
                )
            )

        expected_amount: Optional[Decimal] = None
        diff: Optional[Decimal] = None
        if item.quantity is not None and item.unit_price is not None and item.amount is not None:
            expected_amount = (item.quantity * item.unit_price).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            raw_expected = item.quantity * item.unit_price
            diff = (item.amount - raw_expected).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if abs(item.amount - raw_expected) > tol:
                row_valid = False
                msg = (
                    f"Line item {row_num} math mismatch: {item.quantity} x {item.unit_price} = "
                    f"{expected_amount}, but printed amount is {item.amount} (diff {diff:+})."
                )
                row_messages.append(msg)
                issues.append(
                    ValidationIssue(
                        code="LINE_ITEM_MISMATCH",
                        severity=ValidationSeverity.ERROR,
                        field=f"line_items[{idx}].amount",
                        message=msg,
                    )
                )

        line_item_checks.append(
            LineItemCheck(
                index=idx,
                description=item.description,
                expected_amount=expected_amount,
                extracted_amount=item.amount,
                difference=diff,
                is_valid=row_valid,
                message="; ".join(row_messages) if row_messages else "OK",
            )
        )

    # D. Arithmetic validation
    line_items_sum: Optional[Decimal] = (
        sum(line_amounts, Decimal("0.00")) if line_amounts else None
    )

    subtotal_difference: Optional[Decimal] = None
    if invoice.subtotal is not None and line_items_sum is not None and all_lines_have_amounts:
        subtotal_difference = invoice.subtotal - line_items_sum
        if abs(subtotal_difference) > tol:
            issues.append(
                ValidationIssue(
                    code="SUBTOTAL_MISMATCH",
                    severity=ValidationSeverity.ERROR,
                    field="subtotal",
                    message=(
                        f"Printed subtotal ({_format_dec(invoice.subtotal)}) does not match sum of "
                        f"line items ({_format_dec(line_items_sum)}), difference "
                        f"{subtotal_difference:+}."
                    ),
                )
            )

    # Determine base subtotal for total reconciliation without assuming missing tax is zero.
    base_subtotal: Optional[Decimal] = None
    if invoice.subtotal is not None:
        base_subtotal = invoice.subtotal
    elif line_items_sum is not None and all_lines_have_amounts:
        base_subtotal = line_items_sum

    calculated_total: Optional[Decimal] = None
    extracted_total: Optional[Decimal] = invoice.total
    total_difference: Optional[Decimal] = None
    reconciliation_inconclusive = False

    if base_subtotal is None or invoice.tax is None or extracted_total is None:
        reconciliation_inconclusive = True
        missing_parts: list[str] = []
        if base_subtotal is None:
            missing_parts.append("subtotal/line-item amounts")
        if invoice.tax is None:
            missing_parts.append("tax")
        if extracted_total is None:
            missing_parts.append("total")
        issues.append(
            ValidationIssue(
                code="RECONCILIATION_INCONCLUSIVE",
                severity=ValidationSeverity.WARNING,
                field="total",
                message=(
                    "Total reconciliation is inconclusive because required value(s) are missing: "
                    + ", ".join(missing_parts)
                    + "."
                ),
            )
        )
    else:
        discount_val = abs(invoice.discount) if invoice.discount is not None else Decimal("0.00")
        shipping_val = invoice.shipping if invoice.shipping is not None else Decimal("0.00")
        calculated_total = (base_subtotal - discount_val + shipping_val + invoice.tax).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        total_difference = (extracted_total - calculated_total).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if abs(extracted_total - calculated_total) > tol:
            issues.append(
                ValidationIssue(
                    code="TOTAL_MISMATCH",
                    severity=ValidationSeverity.ERROR,
                    field="total",
                    message=(
                        f"Extracted total ({_format_dec(extracted_total)}) does not match "
                        f"calculated total ({_format_dec(calculated_total)}), difference "
                        f"{total_difference:+}."
                    ),
                )
            )

    # F. Confidence assessment (advisory only)
    low_conf_fields = invoice.field_confidence.low_confidence_fields()
    for fname in low_conf_fields:
        issues.append(
            ValidationIssue(
                code="LOW_CONFIDENCE",
                severity=ValidationSeverity.WARNING,
                field=fname,
                message=f"Field '{fname}' was extracted with low advisory confidence; please verify.",
            )
        )

    # G. Final validation status
    has_error = any(issue.severity == ValidationSeverity.ERROR for issue in issues)
    has_warning = any(issue.severity == ValidationSeverity.WARNING for issue in issues)

    if has_error:
        status = ValidationStatus.ERROR
        requires_human_review = True
        summary = "Validation failed with arithmetic or structural inconsistencies; human review required."
    elif has_warning:
        status = ValidationStatus.WARNING
        requires_human_review = True
        summary = "Validation completed with warnings (missing, ambiguous, or low-confidence fields)."
    else:
        status = ValidationStatus.PASS
        requires_human_review = False
        summary = "All structural, date, line-item, and total reconciliation checks passed."

    return ValidationResult(
        status=status,
        requires_human_review=requires_human_review,
        normalized_date=normalized_date,
        date_is_valid=date_is_valid,
        date_is_ambiguous=date_is_ambiguous,
        missing_fields=missing_fields,
        low_confidence_fields=low_conf_fields,
        line_item_checks=line_item_checks,
        line_items_sum=line_items_sum,
        subtotal_difference=subtotal_difference,
        calculated_total=calculated_total,
        extracted_total=extracted_total,
        total_difference=total_difference,
        reconciliation_inconclusive=reconciliation_inconclusive,
        issues=issues,
        summary_explanation=summary,
    )


def invoice_summary_dataframe(invoice: InvoiceData, validation: ValidationResult) -> pd.DataFrame:
    """Build an invoice-level summary DataFrame from edited and validated data."""
    row = {
        "vendor": invoice.vendor or "",
        "invoice_number": invoice.invoice_number or "",
        "invoice_date_raw": invoice.invoice_date or "",
        "invoice_date_normalized": validation.normalized_date or "",
        "currency": invoice.currency or "",
        "line_item_count": len(invoice.line_items),
        "line_items_sum": _format_dec(validation.line_items_sum),
        "subtotal": _format_dec(invoice.subtotal),
        "discount": _format_dec(invoice.discount),
        "tax": _format_dec(invoice.tax),
        "shipping": _format_dec(invoice.shipping),
        "extracted_total": _format_dec(invoice.total),
        "calculated_total": _format_dec(validation.calculated_total),
        "total_difference": _format_dec(validation.total_difference),
        "validation_status": validation.status.value,
        "requires_human_review": validation.requires_human_review,
        "missing_fields": ", ".join(validation.missing_fields),
        "low_confidence_fields": ", ".join(validation.low_confidence_fields),
    }
    return pd.DataFrame([row])


def line_items_dataframe(invoice: InvoiceData) -> pd.DataFrame:
    """Build a line-item-level DataFrame preserving vendor and invoice identifiers."""
    rows: list[dict[str, object]] = []
    for idx, item in enumerate(invoice.line_items, start=1):
        rows.append(
            {
                "vendor": invoice.vendor or "",
                "invoice_number": invoice.invoice_number or "",
                "invoice_date": invoice.invoice_date or "",
                "currency": invoice.currency or "",
                "line_number": idx,
                "description": item.description or "",
                "quantity": str(item.quantity) if item.quantity is not None else "",
                "unit_price": _format_dec(item.unit_price),
                "amount": _format_dec(item.amount),
            }
        )
    if not rows:
        return pd.DataFrame(
            columns=[
                "vendor",
                "invoice_number",
                "invoice_date",
                "currency",
                "line_number",
                "description",
                "quantity",
                "unit_price",
                "amount",
            ]
        )
    return pd.DataFrame(rows)


def export_invoice_summary_csv(invoice: InvoiceData, validation: ValidationResult) -> str:
    """Serialize invoice summary DataFrame to CSV string."""
    df = invoice_summary_dataframe(invoice, validation)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue()


def export_line_items_csv(invoice: InvoiceData) -> str:
    """Serialize line-item DataFrame to CSV string."""
    df = line_items_dataframe(invoice)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue()
