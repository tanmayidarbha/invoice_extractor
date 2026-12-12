"""Google Gemini AI extraction engine using the official google-genai Python SDK."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import ValidationError

from schemas import (
    InvoiceData,
    format_pydantic_validation_errors,
    normalize_invoice_payload,
)

load_dotenv()

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"

SYSTEM_INSTRUCTION = """You are a professional, high-precision invoice and receipt data extraction engine.

Your task is to read and understand the entire invoice or receipt document and extract structured data matching the required JSON schema.

FIELDS TO EXTRACT:
- vendor: The seller/vendor/merchant name exactly as printed.
- invoice_number: The invoice, bill, or receipt identifier exactly as printed.
- invoice_date: The invoice/receipt issue date string as printed (or YYYY-MM-DD if clearly formatted that way).
- currency: The currency code (e.g., USD, EUR, GBP, INR, CAD, AUD) or symbol printed on the document.
- line_items: Every billed item or service row, each with:
  - description: Item or service description as printed.
  - quantity: Numeric quantity, or null if not explicitly stated.
  - unit_price: Unit price, or null if not explicitly stated.
  - amount: Line total amount as printed.
- subtotal: Printed subtotal before tax, shipping, and discount, or null if absent.
- discount: Printed discount amount as a positive magnitude (e.g., 15.00), or null if absent.
- tax: Printed tax/VAT/GST amount, or null if absent.
- shipping: Printed shipping/freight/delivery charge, or null if absent.
- total: Printed final invoice total / amount due, or null if absent.
- field_confidence: Advisory rating ("high", "medium", or "low") for each extracted field.
- evidence_snippets: Short verbatim text excerpts from the document supporting uncertain or key fields.

CRITICAL EXTRACTION RULES:
1. Never invent, guess, or fabricate missing information.
2. Return null for any field that cannot be identified in the document.
3. Do NOT calculate, recompute, or silently correct invoice arithmetic values.
4. Preserve the exact original amounts printed on the invoice, even if totals appear mathematically inconsistent.
5. Do NOT assume a missing tax value is zero; if no tax is printed, return null.
6. Do NOT modify, reformat, or normalize invoice numbers or vendor names.
7. Preserve ALL line items without skipping, merging, or summarizing rows.
8. Do NOT confuse subtotal, tax, discount, shipping, and total.
9. Return valid structured JSON conforming strictly to the predefined schema.
10. For numeric fields (quantity, unit_price, amount, subtotal, discount, tax, shipping, total), output plain numeric values or numeric strings without descriptive words.
11. Include concise verbatim evidence_snippets where practical so uncertain extractions can be reviewed by a human.
"""


class ExtractionError(Exception):
    """Raised when Gemini extraction fails or returns invalid structured output."""

    def __init__(
        self,
        message: str,
        validation_errors: Optional[list[dict[str, str]]] = None,
        retry_attempted: bool = False,
    ) -> None:
        super().__init__(message)
        self.validation_errors: list[dict[str, str]] = validation_errors or []
        self.retry_attempted: bool = retry_attempted


def get_configured_model(override: Optional[str] = None) -> str:
    """Resolve the Gemini model identifier from override or environment variable."""
    if override and override.strip():
        return override.strip()
    env_model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip()
    return env_model or DEFAULT_GEMINI_MODEL


def _create_client(api_key: Optional[str] = None) -> genai.Client:
    """Create an authenticated Google GenAI SDK client from environment secrets."""
    resolved_key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not resolved_key or resolved_key == "MY_GEMINI_API_KEY":
        raise ExtractionError(
            "GEMINI_API_KEY is not configured. Set it in your environment, .env file, "
            "or Streamlit Secrets before extracting invoice data."
        )
    return genai.Client(
        api_key=resolved_key,
        http_options=types.HttpOptions(headers={"User-Agent": "aistudio-build"}),
    )


def _strip_markdown_fences(raw_text: str) -> str:
    """Remove optional Markdown JSON code fences if present."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def parse_gemini_json_response(raw_text: Optional[str]) -> InvoiceData:
    """Parse, normalize, and strictly validate Gemini's JSON response using Pydantic v2."""
    if not raw_text or not raw_text.strip():
        raise ExtractionError(
            "Gemini returned an empty response instead of invoice JSON.",
            validation_errors=[
                {
                    "field": "<root>",
                    "message": "Empty response returned by AI model.",
                    "expected_type": "JSON object matching InvoiceData schema",
                }
            ],
        )

    cleaned = _strip_markdown_fences(raw_text)
    try:
        parsed_obj = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ExtractionError(
            f"Malformed JSON response from AI model: {exc.msg} (line {exc.lineno}).",
            validation_errors=[
                {
                    "field": "<json>",
                    "message": f"JSON syntax error: {exc.msg} at line {exc.lineno}, column {exc.colno}.",
                    "expected_type": "Valid JSON object matching InvoiceData schema",
                }
            ],
        ) from exc

    normalized_obj = normalize_invoice_payload(parsed_obj)

    try:
        return InvoiceData.model_validate(normalized_obj)
    except ValidationError as exc:
        details = format_pydantic_validation_errors(exc)
        first = details[0] if details else {"field": "<root>", "message": "Schema validation error"}
        raise ExtractionError(
            f"AI response failed Pydantic schema validation ({exc.error_count()} issue(s)) "
            f"on field '{first['field']}': {first['message']}",
            validation_errors=details,
        ) from exc


def _build_retry_prompt(
    document_text: str,
    validation_errors: list[dict[str, str]],
) -> str:
    """Construct a controlled formatting-repair prompt for one retry attempt."""
    schema_json = json.dumps(InvoiceData.model_json_schema(), indent=2)
    errors_json = json.dumps(validation_errors, indent=2)

    return (
        "Your previous JSON extraction failed schema validation. "
        "Re-extract the invoice data from the original document and fix ONLY the formatting/type issues listed below.\n\n"
        "STRICT RULES FOR CORRECTION:\n"
        "- Do NOT invent, guess, or fabricate missing invoice information.\n"
        "- Do NOT alter or recompute printed financial values.\n"
        "- Return null for any field that is absent or cannot be identified.\n"
        "- Numeric fields must be valid numbers (or numeric strings without descriptive text) or null.\n"
        "- Return ONLY valid JSON conforming strictly to the schema.\n\n"
        "VALIDATION ERRORS TO FIX:\n"
        f"{errors_json}\n\n"
        "REQUIRED JSON SCHEMA:\n"
        f"{schema_json}\n\n"
        "--- BEGIN ORIGINAL INVOICE DOCUMENT ---\n"
        f"{document_text.strip()}\n"
        "--- END ORIGINAL INVOICE DOCUMENT ---"
    )


def _call_gemini_with_backoff(
    active_client: Any,
    model_name: str,
    prompt: str,
    config: types.GenerateContentConfig,
    max_transient_retries: int = 2,
) -> Optional[str]:
    """Invoke Gemini generate_content with exponential backoff for transient API errors."""
    last_error: Optional[Exception] = None
    for attempt in range(max_transient_retries + 1):
        try:
            response = active_client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=config,
            )
            return getattr(response, "text", None)
        except Exception as exc:
            last_error = exc
            lower_err = str(exc).lower()
            is_transient = any(
                token in lower_err
                for token in ("429", "503", "resource_exhausted", "unavailable", "timeout")
            )
            if is_transient and attempt < max_transient_retries:
                time.sleep(1.0 * (2**attempt))
                continue

            if "api_key_invalid" in lower_err or "permission_denied" in lower_err or "403" in lower_err:
                raise ExtractionError(
                    "Gemini API authentication failed. Please verify your GEMINI_API_KEY configuration."
                ) from exc
            if "not_found" in lower_err or "404" in lower_err:
                raise ExtractionError(
                    f"Configured Gemini model '{model_name}' was not found or is unsupported."
                ) from exc
            raise ExtractionError(
                f"Gemini extraction request failed: {type(exc).__name__}"
            ) from exc

    raise ExtractionError(
        f"Gemini extraction failed after retries: {type(last_error).__name__ if last_error else 'UnknownError'}"
    )


def extract_invoice_data(
    document_text: str,
    model_name: Optional[str] = None,
    api_key: Optional[str] = None,
    client: Optional[Any] = None,
    max_retries: int = 2,
) -> InvoiceData:
    """Send extracted document text to Gemini and validate output with InvoiceData.

    Includes one controlled formatting retry if the initial AI response fails
    JSON parsing or Pydantic schema validation.
    """
    if not document_text or not document_text.strip():
        raise ExtractionError("Cannot extract invoice data from empty document text.")

    active_client = client if client is not None else _create_client(api_key=api_key)
    resolved_model = get_configured_model(model_name)

    prompt = (
        "Extract all structured invoice fields from the following document text. "
        "Follow every critical extraction rule strictly.\n\n"
        "--- BEGIN INVOICE DOCUMENT ---\n"
        f"{document_text.strip()}\n"
        "--- END INVOICE DOCUMENT ---"
    )

    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=InvoiceData,
    )

    response_text = _call_gemini_with_backoff(
        active_client=active_client,
        model_name=resolved_model,
        prompt=prompt,
        config=config,
        max_transient_retries=max_retries,
    )

    try:
        return parse_gemini_json_response(response_text)
    except ExtractionError as first_err:
        if not first_err.validation_errors:
            raise

        # One controlled retry to ask Gemini to fix formatting/type mismatches only.
        retry_prompt = _build_retry_prompt(document_text, first_err.validation_errors)
        retry_text = _call_gemini_with_backoff(
            active_client=active_client,
            model_name=resolved_model,
            prompt=retry_prompt,
            config=config,
            max_transient_retries=max_retries,
        )
        try:
            return parse_gemini_json_response(retry_text)
        except ExtractionError as retry_err:
            raise ExtractionError(
                f"{retry_err} (after 1 controlled formatting retry)",
                validation_errors=retry_err.validation_errors or first_err.validation_errors,
                retry_attempted=True,
            ) from retry_err
