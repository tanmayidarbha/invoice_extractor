"""Pydantic v2 schemas for InvoiceIQ data extraction and rule-based validation."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from enum import Enum
import re
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class ConfidenceLevel(str, Enum):
    """Advisory confidence level reported by the extraction model."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ValidationStatus(str, Enum):
    """Overall rule-based validation outcome for an invoice."""

    PASS = "PASS"
    WARNING = "WARNING"
    ERROR = "ERROR"


class ValidationSeverity(str, Enum):
    """Severity level of an individual validation finding."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


_NULL_STRINGS = {"", "null", "none", "n/a", "na", "nil", "-", "--", "—", "–"}

# Currency symbols and ISO/common codes that frequently appear inside extracted numeric strings.
_CURRENCY_PREFIX_SUFFIX_RE = re.compile(
    r"(?:US\$|CA\$|AU\$|NZ\$|HK\$|S\$|R\$|C\$|A\$|"
    r"USD|EUR|GBP|INR|CAD|AUD|JPY|CHF|CNY|RMB|SGD|HKD|NZD|SEK|NOK|DKK|ZAR|MXN|BRL|AED|SAR|"
    r"Rs\.?|INR|[$€£₹¥₩₽₺₫₱฿])",
    flags=re.IGNORECASE,
)


def _normalize_numeric_separators(num_str: str) -> str:
    """Normalize US, European, Indian, and Swiss thousand/decimal separators safely."""
    # Remove spaces or apostrophes used as thousands separators (e.g., "1 250.00", "1'250.00").
    cleaned = re.sub(r"(?<=\d)[\s'\u00a0\u202f](?=\d)", "", num_str)

    # Trailing Swiss/European zero-cents notation like "450.-" or "450,-".
    cleaned = re.sub(r"\.-$", ".00", cleaned)
    cleaned = re.sub(r",-$", ",00", cleaned)

    has_comma = "," in cleaned
    has_dot = "." in cleaned

    if has_comma and has_dot:
        if cleaned.rfind(".") > cleaned.rfind(","):
            # Format like 1,250.00 -> comma is thousands separator.
            cleaned = cleaned.replace(",", "")
        else:
            # Format like 1.250,00 -> dot is thousands separator, comma is decimal.
            cleaned = cleaned.replace(".", "").replace(",", ".")
    elif has_comma and not has_dot:
        # Check US thousands grouping (1,250 or 1,250,000) or Indian grouping (1,25,000).
        unsigned = cleaned.lstrip("+-")
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", unsigned) or re.fullmatch(
            r"\d{1,2}(?:,\d{2})*,\d{3}", unsigned
        ):
            cleaned = cleaned.replace(",", "")
        elif re.fullmatch(r"\d+,\d{1,4}", unsigned):
            # European decimal comma like "125,50" or "2,5".
            cleaned = cleaned.replace(",", ".")
        else:
            # Fallback if multiple comma groups exist.
            cleaned = cleaned.replace(",", "")
    elif has_dot and cleaned.count(".") > 1:
        # Multiple dots like "1.250.000" -> thousands separators.
        unsigned = cleaned.lstrip("+-")
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", unsigned):
            cleaned = cleaned.replace(".", "")

    return cleaned


def _parse_optional_decimal(value: Any) -> Optional[Decimal]:
    """Coerce valid numeric representations into Decimal without binary float drift."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        if value.is_nan() or value.is_infinite():
            raise ValueError("Decimal value must be finite.")
        return value
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid decimal amount.")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        # Convert via str() so IEEE-754 representation artifacts are minimized.
        text = str(value)
        dec = Decimal(text)
        if dec.is_nan() or dec.is_infinite():
            raise ValueError("Numeric value must be finite.")
        return dec
    if isinstance(value, str):
        raw = value.strip()
        if raw.lower() in _NULL_STRINGS:
            return None

        # Handle accounting parentheses negative format like "($125.00)" or "(125.00)".
        is_negative = False
        if raw.startswith("(") and raw.endswith(")"):
            inner = raw[1:-1].strip()
            if inner:
                is_negative = True
                raw = inner

        # Strip known currency symbols and codes around the amount.
        stripped = _CURRENCY_PREFIX_SUFFIX_RE.sub(" ", raw).strip()
        # Collapse whitespace between leading sign and digits, e.g. "- 15.00".
        stripped = re.sub(r"^([+-])\s+", r"\1", stripped)
        # Re-check null-like strings after stripping currency markers.
        if stripped.lower() in _NULL_STRINGS:
            return None

        normalized = _normalize_numeric_separators(stripped)
        if is_negative and not normalized.startswith(("+", "-")):
            normalized = f"-{normalized}"

        if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", normalized):
            raise ValueError(f"Invalid decimal string: {value!r}")
        try:
            return Decimal(normalized)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal value: {value!r}") from exc
    raise ValueError(f"Unsupported type for Decimal field: {type(value).__name__}")


def _clean_optional_str(value: Any) -> Optional[str]:
    """Normalize blank or null-like strings to None while preserving exact text."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid text value.")
    if not isinstance(value, str):
        value = str(value)
    stripped = value.strip()
    if not stripped or stripped.lower() in {"null", "none", "n/a", "na"}:
        return None
    return stripped


class LineItem(BaseModel):
    """Single line item extracted from an invoice or receipt."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    description: Optional[str] = Field(
        default=None,
        description="Item or service description exactly as printed on the invoice.",
    )
    quantity: Optional[Decimal] = Field(
        default=None,
        description="Quantity of units billed, or null if not printed.",
    )
    unit_price: Optional[Decimal] = Field(
        default=None,
        description="Price per unit, or null if not printed.",
    )
    amount: Optional[Decimal] = Field(
        default=None,
        description="Total line-item amount as printed on the invoice.",
    )

    @field_validator("description", mode="before")
    @classmethod
    def _clean_description(cls, v: Any) -> Optional[str]:
        return _clean_optional_str(v)

    @field_validator("quantity", "unit_price", "amount", mode="before")
    @classmethod
    def _validate_decimal_fields(cls, v: Any) -> Optional[Decimal]:
        return _parse_optional_decimal(v)


class FieldConfidence(BaseModel):
    """Advisory confidence ratings per extracted invoice field."""

    model_config = ConfigDict(extra="ignore")

    vendor: Optional[ConfidenceLevel] = None
    invoice_number: Optional[ConfidenceLevel] = None
    invoice_date: Optional[ConfidenceLevel] = None
    currency: Optional[ConfidenceLevel] = None
    line_items: Optional[ConfidenceLevel] = None
    subtotal: Optional[ConfidenceLevel] = None
    discount: Optional[ConfidenceLevel] = None
    tax: Optional[ConfidenceLevel] = None
    shipping: Optional[ConfidenceLevel] = None
    total: Optional[ConfidenceLevel] = None

    @field_validator("*", mode="before")
    @classmethod
    def _normalize_confidence(cls, v: Any) -> Optional[ConfidenceLevel]:
        if v is None or isinstance(v, ConfidenceLevel):
            return v
        if isinstance(v, str):
            cleaned = v.strip().lower()
            if cleaned in _NULL_STRINGS:
                return None
            return ConfidenceLevel(cleaned)
        return v

    def low_confidence_fields(self) -> list[str]:
        """Return field names flagged with low advisory confidence."""
        flagged: list[str] = []
        for field_name in type(self).model_fields:
            rating = getattr(self, field_name)
            if rating == ConfidenceLevel.LOW:
                flagged.append(field_name)
        return flagged


class EvidenceSnippet(BaseModel):
    """Short verbatim text snippet supporting an extracted or uncertain field."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    field_name: str = Field(description="Name of the invoice field supported by this snippet.")
    snippet: str = Field(description="Verbatim text excerpt from the source document.")


class InvoiceData(BaseModel):
    """Structured invoice payload validated by Pydantic v2."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    vendor: Optional[str] = Field(
        default=None,
        description="Vendor or supplier business name exactly as printed.",
    )
    invoice_number: Optional[str] = Field(
        default=None,
        description="Invoice or receipt identifier exactly as printed.",
    )
    invoice_date: Optional[str] = Field(
        default=None,
        description="Invoice date string as printed or ISO YYYY-MM-DD if unambiguous.",
    )
    currency: Optional[str] = Field(
        default=None,
        description="Currency code or symbol (e.g., USD, EUR, GBP, INR, $), or null.",
    )
    line_items: list[LineItem] = Field(
        default_factory=list,
        description="All extracted line items in document order.",
    )
    subtotal: Optional[Decimal] = Field(
        default=None,
        description="Printed subtotal before tax/shipping/discount, or null.",
    )
    discount: Optional[Decimal] = Field(
        default=None,
        description="Printed discount amount as a positive magnitude if present, or null.",
    )
    tax: Optional[Decimal] = Field(
        default=None,
        description="Printed tax amount (never assumed zero if absent), or null.",
    )
    shipping: Optional[Decimal] = Field(
        default=None,
        description="Printed shipping/freight charge if present, or null.",
    )
    total: Optional[Decimal] = Field(
        default=None,
        description="Printed final invoice total, or null.",
    )
    field_confidence: FieldConfidence = Field(
        default_factory=FieldConfidence,
        description="Advisory high/medium/low confidence indicators for each field.",
    )
    evidence_snippets: list[EvidenceSnippet] = Field(
        default_factory=list,
        description="Optional verbatim snippets from the source invoice for review.",
    )

    @field_validator("vendor", "invoice_number", "invoice_date", "currency", mode="before")
    @classmethod
    def _clean_text_fields(cls, v: Any) -> Optional[str]:
        return _clean_optional_str(v)

    @field_validator("subtotal", "discount", "tax", "shipping", "total", mode="before")
    @classmethod
    def _validate_money_fields(cls, v: Any) -> Optional[Decimal]:
        return _parse_optional_decimal(v)

    @field_validator("line_items", mode="before")
    @classmethod
    def _normalize_line_items(cls, v: Any) -> Any:
        if v is None:
            return []
        if isinstance(v, list):
            return [item for item in v if item is not None]
        return v

    @field_validator("field_confidence", mode="before")
    @classmethod
    def _normalize_field_confidence(cls, v: Any) -> Any:
        if v is None:
            return {}
        return v

    @field_validator("evidence_snippets", mode="before")
    @classmethod
    def _normalize_evidence_snippets(cls, v: Any) -> Any:
        if v is None:
            return []
        if isinstance(v, list):
            normalized: list[Any] = []
            for item in v:
                if item is None:
                    continue
                if isinstance(item, dict):
                    fname = _clean_optional_str(item.get("field_name") or item.get("field"))
                    snip = _clean_optional_str(item.get("snippet") or item.get("text"))
                    if fname and snip:
                        normalized.append({"field_name": fname, "snippet": snip})
                else:
                    normalized.append(item)
            return normalized
        return v


def normalize_invoice_payload(payload: Any) -> Any:
    """Normalize top-level JSON structure quirks prior to Pydantic validation."""
    if isinstance(payload, list) and len(payload) == 1 and isinstance(payload[0], dict):
        return payload[0]
    if isinstance(payload, dict) and set(payload.keys()) == {"invoice"} and isinstance(payload["invoice"], dict):
        return payload["invoice"]
    return payload


_EXPECTED_TYPES_BY_FIELD = {
    "vendor": "Optional[str] (string or null)",
    "invoice_number": "Optional[str] (string or null)",
    "invoice_date": "Optional[str] (string or null)",
    "currency": "Optional[str] (string or null)",
    "line_items": "list[LineItem]",
    "description": "Optional[str] (string or null)",
    "quantity": "Optional[Decimal] (numeric value or null)",
    "unit_price": "Optional[Decimal] (numeric value or null)",
    "amount": "Optional[Decimal] (numeric value or null)",
    "subtotal": "Optional[Decimal] (numeric value or null)",
    "discount": "Optional[Decimal] (numeric value or null)",
    "tax": "Optional[Decimal] (numeric value or null)",
    "shipping": "Optional[Decimal] (numeric value or null)",
    "total": "Optional[Decimal] (numeric value or null)",
    "field_confidence": "FieldConfidence object (high | medium | low | null per field)",
    "evidence_snippets": "list[EvidenceSnippet]",
    "field_name": "str",
    "snippet": "str",
}


def format_pydantic_validation_errors(exc: ValidationError) -> list[dict[str, str]]:
    """Extract structured field, message, and expected-type details from ValidationError."""
    details: list[dict[str, str]] = []
    for err in exc.errors():
        loc_parts = err.get("loc", ())
        formatted_parts: list[str] = []
        last_key = ""
        for part in loc_parts:
            if isinstance(part, int):
                if formatted_parts:
                    formatted_parts[-1] = f"{formatted_parts[-1]}[{part}]"
                else:
                    formatted_parts.append(f"[{part}]")
            else:
                last_key = str(part)
                formatted_parts.append(last_key)

        field_path = ".".join(formatted_parts) if formatted_parts else "<root>"
        if loc_parts and loc_parts[0] == "field_confidence" and len(loc_parts) > 1:
            expected_type = "Optional[ConfidenceLevel] ('high', 'medium', 'low', or null)"
        else:
            expected_type = _EXPECTED_TYPES_BY_FIELD.get(last_key, str(err.get("type", "valid value")))

        details.append(
            {
                "field": field_path,
                "message": str(err.get("msg", "Validation error")),
                "expected_type": expected_type,
            }
        )
    return details


class ValidationIssue(BaseModel):
    """Single rule-based validation finding with explanation."""

    code: str
    severity: ValidationSeverity
    field: Optional[str] = None
    message: str


class LineItemCheck(BaseModel):
    """Validation result for an individual line item."""

    index: int
    description: Optional[str] = None
    expected_amount: Optional[Decimal] = None
    extracted_amount: Optional[Decimal] = None
    difference: Optional[Decimal] = None
    is_valid: bool = True
    message: str = "OK"


class ValidationResult(BaseModel):
    """Complete rule-based validation report for an InvoiceData object."""

    status: ValidationStatus
    requires_human_review: bool
    normalized_date: Optional[str] = None
    date_is_valid: bool = False
    date_is_ambiguous: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    low_confidence_fields: list[str] = Field(default_factory=list)
    line_item_checks: list[LineItemCheck] = Field(default_factory=list)
    line_items_sum: Optional[Decimal] = None
    subtotal_difference: Optional[Decimal] = None
    calculated_total: Optional[Decimal] = None
    extracted_total: Optional[Decimal] = None
    total_difference: Optional[Decimal] = None
    reconciliation_inconclusive: bool = False
    issues: list[ValidationIssue] = Field(default_factory=list)
    summary_explanation: str = ""
