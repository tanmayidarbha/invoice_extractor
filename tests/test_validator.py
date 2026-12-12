"""Unit tests for rule-based Decimal validation, date checks, and CSV export."""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from evaluation import evaluate_predictions
from schemas import (
    ConfidenceLevel,
    FieldConfidence,
    InvoiceData,
    LineItem,
    ValidationStatus,
)
from validator import (
    export_invoice_summary_csv,
    export_line_items_csv,
    parse_and_normalize_date,
    validate_invoice,
)


def _sample_valid_invoice() -> InvoiceData:
    return InvoiceData(
        vendor="Northstar Cloud Infrastructure Ltd.",
        invoice_number="INV-2025-001",
        invoice_date="2025-01-15",
        currency="USD",
        line_items=[
            LineItem(description="Compute Cluster", quantity="2", unit_price="450.00", amount="900.00"),
            LineItem(description="Managed DB", quantity="1", unit_price="350.00", amount="350.00"),
        ],
        subtotal="1250.00",
        discount="50.00",
        shipping="25.00",
        tax="100.00",
        total="1325.00",
        field_confidence=FieldConfidence(
            vendor=ConfidenceLevel.HIGH,
            invoice_number=ConfidenceLevel.HIGH,
            invoice_date=ConfidenceLevel.HIGH,
            total=ConfidenceLevel.HIGH,
        ),
    )


def test_valid_invoice_passes() -> None:
    inv = _sample_valid_invoice()
    res = validate_invoice(inv)
    assert res.status == ValidationStatus.PASS
    assert res.requires_human_review is False
    assert res.normalized_date == "2025-01-15"
    assert res.calculated_total == Decimal("1325.00")
    assert res.total_difference == Decimal("0.00")


def test_missing_fields_and_missing_tax_inconclusive() -> None:
    inv = InvoiceData(
        vendor=None,
        invoice_number=None,
        invoice_date=None,
        line_items=[],
        subtotal="100.00",
        tax=None,
        total="100.00",
    )
    res = validate_invoice(inv)
    assert res.status == ValidationStatus.WARNING
    assert res.requires_human_review is True
    assert set(res.missing_fields) == {
        "vendor",
        "invoice_number",
        "invoice_date",
        "line_items",
        "tax",
    }
    # Must NOT assume missing tax is 0 and report a clean PASS.
    assert res.reconciliation_inconclusive is True
    assert res.calculated_total is None


def test_date_validation_and_ambiguity() -> None:
    norm, valid, ambig, _ = parse_and_normalize_date("18/02/2025")
    assert (norm, valid, ambig) == ("2025-02-18", True, False)

    norm, valid, ambig, _ = parse_and_normalize_date("Feb 24, 2025")
    assert (norm, valid, ambig) == ("2025-02-24", True, False)

    norm, valid, ambig, _ = parse_and_normalize_date("03/04/2025")
    assert valid is True and ambig is True and norm is None

    norm, valid, ambig, _ = parse_and_normalize_date("2025-02-30")
    assert valid is False and norm is None

    inv = _sample_valid_invoice()
    inv.invoice_date = "2025-02-30"
    res = validate_invoice(inv)
    assert res.status == ValidationStatus.ERROR
    assert any(i.code == "INVALID_DATE" for i in res.issues)


def test_incorrect_invoice_total_detected_and_never_altered() -> None:
    inv = _sample_valid_invoice()
    inv.total = Decimal("1400.00")  # Actual calculated = 1325.00
    res = validate_invoice(inv)
    assert res.status == ValidationStatus.ERROR
    assert res.requires_human_review is True
    assert res.calculated_total == Decimal("1325.00")
    assert res.extracted_total == Decimal("1400.00")
    assert res.total_difference == Decimal("75.00")
    # Original value on model must remain untouched
    assert inv.total == Decimal("1400.00")


def test_line_item_calculation_mismatch_detected() -> None:
    inv = _sample_valid_invoice()
    inv.line_items[0].amount = Decimal("950.00")  # 2 * 450 = 900
    res = validate_invoice(inv)
    assert res.status == ValidationStatus.ERROR
    assert any(i.code == "LINE_ITEM_MISMATCH" for i in res.issues)
    assert res.line_item_checks[0].is_valid is False
    assert res.line_item_checks[0].expected_amount == Decimal("900.00")
    assert res.line_item_checks[0].difference == Decimal("50.00")


def test_decimal_arithmetic_avoids_float_precision_errors() -> None:
    # Classic binary float failure: 0.10 + 0.20 != 0.30 in IEEE-754 float
    inv = InvoiceData(
        vendor="Precision Co",
        invoice_number="DEC-01",
        invoice_date="2025-06-01",
        currency="USD",
        line_items=[
            LineItem(description="Part A", quantity="1", unit_price="0.10", amount="0.10"),
            LineItem(description="Part B", quantity="1", unit_price="0.20", amount="0.20"),
        ],
        subtotal="0.30",
        tax="0.03",
        total="0.33",
    )
    res = validate_invoice(inv, tolerance=Decimal("0.00"))
    assert res.status == ValidationStatus.PASS
    assert res.line_items_sum == Decimal("0.30")
    assert res.calculated_total == Decimal("0.33")
    assert res.total_difference == Decimal("0.00")


def test_low_confidence_triggers_warning() -> None:
    inv = _sample_valid_invoice()
    inv.field_confidence.vendor = ConfidenceLevel.LOW
    res = validate_invoice(inv)
    assert res.status == ValidationStatus.WARNING
    assert "vendor" in res.low_confidence_fields


def test_csv_exports_use_edited_data_and_preserve_identifiers() -> None:
    inv = _sample_valid_invoice()
    # Simulate user editing vendor & total before export
    inv.vendor = "Northstar Cloud Edited"
    inv.total = Decimal("1325.00")
    res = validate_invoice(inv)

    summary_csv = export_invoice_summary_csv(inv, res)
    items_csv = export_line_items_csv(inv)

    summary_df = pd.read_csv(pd.io.common.StringIO(summary_csv))
    items_df = pd.read_csv(pd.io.common.StringIO(items_csv))

    assert summary_df.loc[0, "vendor"] == "Northstar Cloud Edited"
    assert summary_df.loc[0, "validation_status"] == "PASS"
    assert len(items_df) == 2
    assert list(items_df["invoice_number"]) == ["INV-2025-001", "INV-2025-001"]
    assert list(items_df["vendor"]) == ["Northstar Cloud Edited", "Northstar Cloud Edited"]


def test_ground_truth_dataset_has_15_entries_and_3_deliberate_errors() -> None:
    gt_path = Path(__file__).resolve().parent.parent / "ground_truth" / "invoices.json"
    records = json.loads(gt_path.read_text(encoding="utf-8"))
    assert len(records) == 15

    error_count = 0
    for rec in records:
        inv = InvoiceData.model_validate(rec["expected"])
        val = validate_invoice(inv)
        if val.status == ValidationStatus.ERROR:
            error_count += 1
    assert error_count == 3


def test_evaluation_metrics_calculation() -> None:
    inv = _sample_valid_invoice()
    summary_df, overall_acc, _ = evaluate_predictions([("sample.pdf", inv, inv)])
    assert overall_acc == 100.0
    assert (summary_df["Accuracy (%)"] == 100.0).all()
