"""Unit tests for Pydantic v2 schemas and AI JSON response parsing."""

from __future__ import annotations

from decimal import Decimal
import json

from types import SimpleNamespace

from pydantic import ValidationError
import pytest

from extractor import ExtractionError, extract_invoice_data, parse_gemini_json_response
from schemas import ConfidenceLevel, FieldConfidence, InvoiceData, LineItem


def test_valid_invoice_schema_parsing() -> None:
    payload = {
        "vendor": "Northstar Cloud Infrastructure Ltd.",
        "invoice_number": "INV-2025-001",
        "invoice_date": "2025-01-15",
        "currency": "USD",
        "line_items": [
            {
                "description": "Compute Cluster",
                "quantity": "2",
                "unit_price": "450.00",
                "amount": "900.00",
            }
        ],
        "subtotal": "900.00",
        "discount": None,
        "tax": "72.00",
        "shipping": None,
        "total": "972.00",
        "field_confidence": {
            "vendor": "high",
            "invoice_number": "high",
            "total": "medium",
        },
        "evidence_snippets": [
            {"field_name": "total", "snippet": "TOTAL: $972.00"}
        ],
    }

    invoice = InvoiceData.model_validate(payload)
    assert invoice.vendor == "Northstar Cloud Infrastructure Ltd."
    assert invoice.total == Decimal("972.00")
    assert isinstance(invoice.total, Decimal)
    assert invoice.line_items[0].quantity == Decimal("2")
    assert invoice.field_confidence.vendor == ConfidenceLevel.HIGH
    assert invoice.field_confidence.total == ConfidenceLevel.MEDIUM
    assert invoice.discount is None


def test_decimal_parsing_handles_commas_and_blank_strings() -> None:
    item = LineItem(
        description="Server Rack",
        quantity="1",
        unit_price="1,250.50",
        amount="1,250.50",
    )
    assert item.unit_price == Decimal("1250.50")
    assert item.amount == Decimal("1250.50")

    inv = InvoiceData(
        vendor="  ",
        subtotal="",
        tax="N/A",
        total="1,250.50",
    )
    assert inv.vendor is None
    assert inv.subtotal is None
    assert inv.tax is None
    assert inv.total == Decimal("1250.50")


def test_real_world_currency_and_european_number_normalization() -> None:
    payload = json.dumps(
        {
            "vendor": "Helvetia & Euro Trade AG",
            "invoice_number": "CH-2025-88",
            "invoice_date": "18/02/2025",
            "currency": "EUR",
            "line_items": [
                {
                    "description": "Precision Milling",
                    "quantity": "2",
                    "unit_price": "€ 1.250,00",
                    "amount": "EUR 2.500,00",
                },
                {
                    "description": "Mounting Bracket",
                    "quantity": "1",
                    "unit_price": "CHF 450.-",
                    "amount": "CHF 1'450.00",
                },
                None,
            ],
            "subtotal": "$3,950.00",
            "discount": "($50.00)",
            "tax": "₹1,250.50",
            "shipping": None,
            "total": "USD 5,150.50",
            "field_confidence": {
                "vendor": "HIGH",
                "invoice_number": "Medium",
                "tax": "n/a",
                "shipping": "",
            },
            "evidence_snippets": [
                {"field": "total", "snippet": "TOTAL: USD 5,150.50"},
                {"field_name": "tax", "snippet": None},
            ],
        }
    )

    inv = parse_gemini_json_response(payload)
    assert len(inv.line_items) == 2
    assert inv.line_items[0].unit_price == Decimal("1250.00")
    assert inv.line_items[0].amount == Decimal("2500.00")
    assert inv.line_items[1].unit_price == Decimal("450.00")
    assert inv.line_items[1].amount == Decimal("1450.00")
    assert inv.subtotal == Decimal("3950.00")
    assert inv.discount == Decimal("-50.00")
    assert inv.tax == Decimal("1250.50")
    assert inv.total == Decimal("5150.50")
    assert inv.field_confidence.vendor == ConfidenceLevel.HIGH
    assert inv.field_confidence.invoice_number == ConfidenceLevel.MEDIUM
    assert inv.field_confidence.tax is None
    assert len(inv.evidence_snippets) == 1
    assert inv.evidence_snippets[0].field_name == "total"


def test_null_optional_collections_and_single_element_list_wrapper() -> None:
    wrapped = json.dumps(
        [
            {
                "vendor": "Corner Coffee Shop",
                "invoice_number": None,
                "invoice_date": "May 04, 2025",
                "currency": "$",
                "line_items": None,
                "subtotal": None,
                "discount": None,
                "tax": None,
                "shipping": None,
                "total": "$18.75",
                "field_confidence": None,
                "evidence_snippets": None,
            }
        ]
    )

    inv = parse_gemini_json_response(wrapped)
    assert inv.vendor == "Corner Coffee Shop"
    assert inv.line_items == []
    assert inv.total == Decimal("18.75")
    assert inv.field_confidence.vendor is None
    assert inv.evidence_snippets == []


def test_invalid_decimal_and_confidence_rejected() -> None:
    with pytest.raises(ValidationError):
        LineItem(description="Test", quantity="abc", unit_price="10.00", amount="10.00")

    with pytest.raises(ValidationError):
        LineItem(description="Test", quantity=True, unit_price="10.00", amount="10.00")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        FieldConfidence(vendor="certain")  # type: ignore[arg-type]


def test_parse_gemini_json_response_valid_and_fenced() -> None:
    raw_json = json.dumps(
        {
            "vendor": "Acme Corp",
            "invoice_number": "A-100",
            "invoice_date": "2025-02-01",
            "currency": "USD",
            "line_items": [],
            "subtotal": "100.00",
            "tax": "10.00",
            "total": "110.00",
        }
    )
    fenced = f"```json\n{raw_json}\n```"
    parsed = parse_gemini_json_response(fenced)
    assert parsed.vendor == "Acme Corp"
    assert parsed.total == Decimal("110.00")


def test_parse_gemini_json_response_rejects_malformed_ai_outputs_with_details() -> None:
    with pytest.raises(ExtractionError, match="empty response") as empty_exc:
        parse_gemini_json_response("   ")
    assert empty_exc.value.validation_errors[0]["field"] == "<root>"

    with pytest.raises(ExtractionError, match="Malformed JSON") as json_exc:
        parse_gemini_json_response("{vendor: 'broken json'")
    assert json_exc.value.validation_errors[0]["field"] == "<json>"

    with pytest.raises(ExtractionError, match="Pydantic schema validation") as val_exc:
        parse_gemini_json_response('{"vendor": "Acme", "total": "not-a-number"}')
    assert val_exc.value.validation_errors
    assert val_exc.value.validation_errors[0]["field"] == "total"
    assert "Decimal" in val_exc.value.validation_errors[0]["expected_type"]


def test_controlled_retry_recovers_on_second_attempt() -> None:
    calls: list[str] = []

    class _FakeModels:
        def generate_content(self, model: str, contents: str, config: object) -> object:
            calls.append(contents)
            if len(calls) == 1:
                return SimpleNamespace(
                    text=json.dumps({"vendor": "Acme Corp", "total": "invalid-amount"})
                )
            return SimpleNamespace(
                text=json.dumps(
                    {
                        "vendor": "Acme Corp",
                        "invoice_number": "INV-9",
                        "invoice_date": "2025-05-01",
                        "currency": "USD",
                        "line_items": [],
                        "subtotal": "100.00",
                        "tax": "8.00",
                        "total": "108.00",
                    }
                )
            )

    fake_client = SimpleNamespace(models=_FakeModels())
    result = extract_invoice_data("Acme Corp\nINV-9\nTotal: $108.00", client=fake_client)
    assert len(calls) == 2
    assert "VALIDATION ERRORS TO FIX" in calls[1]
    assert "Acme Corp" in calls[1]
    assert result.total == Decimal("108.00")


def test_controlled_retry_reports_technical_details_when_retry_also_fails() -> None:
    calls: list[str] = []

    class _AlwaysInvalidModels:
        def generate_content(self, model: str, contents: str, config: object) -> object:
            calls.append(contents)
            return SimpleNamespace(
                text=json.dumps(
                    {
                        "vendor": "Acme Corp",
                        "line_items": [{"description": "Item", "amount": "bad-value"}],
                        "total": "100.00",
                    }
                )
            )

    fake_client = SimpleNamespace(models=_AlwaysInvalidModels())
    with pytest.raises(ExtractionError) as exc_info:
        extract_invoice_data("Acme Corp\nItem bad-value\nTotal 100.00", client=fake_client)

    assert len(calls) == 2
    assert exc_info.value.retry_attempted is True
    assert exc_info.value.validation_errors
    assert exc_info.value.validation_errors[0]["field"] == "line_items[0].amount"

