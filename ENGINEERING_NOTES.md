# Engineering Notes — InvoiceIQ

## 1. Architecture Flowchart

```mermaid
flowchart TD
    A[User Input: Upload PDF/JPG/PNG or Paste Text] --> B[document_processor.py]
    B --> C{Input Valid & Under Size Limit?}
    C -- No --> C1[Display Clear Error Message]
    C -- Yes --> D{Source Type}
    D -- Native PDF --> E[PyMuPDF Text Extraction + Page PNG Preview]
    D -- Scanned PDF / Image --> F[PyMuPDF Rasterize / Pillow + Tesseract OCR]
    D -- Pasted Text --> G[Direct Text Normalization]
    E --> H{Sufficient Text?}
    E -- Insufficient Text --> F
    F --> H
    G --> H
    H -- No --> C1
    H -- Yes --> I[extractor.py: Gemini API via google-genai SDK]
    I --> J[schemas.py: Pydantic v2 InvoiceData Validation]
    J -- Malformed / Invalid --> J1[ExtractionError Displayed]
    J -- Validated Model --> K[validator.py: Independent Decimal Rule Engine]
    K --> L[Status: PASS / WARNING / ERROR]
    L --> M[app.py: Side-by-Side Review & Editable Fields]
    M -- User Edits Values --> K
    M --> N[CSV Export: Summary & Line Items]
```

## 2. Technology Choices

### Why Python?
Python 3.11+ is the primary ecosystem for document intelligence, OCR wrappers, data validation, and generative AI SDKs. It provides mature bindings for PyMuPDF, Tesseract (`pytesseract`), Pillow, Pandas, Pydantic v2, and the official `google-genai` SDK in a unified, readable codebase.

### Why Streamlit?
Streamlit enables rapid construction of interactive, data-centric Python web applications without maintaining a separate JavaScript frontend and REST API layer. Features such as `st.file_uploader`, `st.data_editor`, `st.form`, `st.metric`, and `st.download_button` map directly onto an invoice human-in-the-loop review workflow.

### Why Google Gemini?
Invoices vary widely across vendors, layouts, table columns, currencies, and date formats. Gemini's multimodal and long-context language understanding extracts fields across unseen layouts without brittle per-vendor regex templates, and its native `response_schema` support enforces structured JSON output. Making the model configurable via `GEMINI_MODEL` allows switching between speed/cost profiles without changing application code.

### Why Pydantic v2?
LLM outputs are probabilistic and can occasionally violate types, omit keys, or return formatted numbers. Pydantic v2 provides fast Rust-backed schema validation (`InvoiceData`, `LineItem`, `FieldConfidence`) that coerces valid numeric strings to `Decimal`, normalizes blank strings to `None`, enforces enum values (`high`, `medium`, `low`), and rejects malformed payloads before downstream processing.

### Why PyMuPDF and Tesseract OCR?
- **PyMuPDF (`pymupdf`)** extracts native selectable text from digital PDFs in milliseconds and renders high-DPI PNG images both for UI previews and OCR rasterization without requiring external Ghostscript binaries.
- **Tesseract OCR (`pytesseract`)** handles scanned PDFs (detected automatically via character-count fallback) and uploaded JPG/JPEG/PNG images, ensuring both digital and photographed invoices are supported.

### Why `Decimal` Instead of `float`?
IEEE-754 binary floating-point arithmetic introduces representation errors on base-10 currency fractions (for example, `0.10 + 0.20 != 0.30` in binary float). Using Python's `decimal.Decimal` with explicit `ROUND_HALF_UP` quantization ensures exact financial calculations and reliable `±0.01` tolerance checks.

## 3. Extraction Pipeline Walkthrough

1. **Ingestion (`document_processor.py`)**: Checks extension (`.pdf`, `.jpg`, `.jpeg`, `.png`), non-empty bytes, and size limits (`MAX_UPLOAD_MB`). Corrupted files, unreadable images, and password-protected PDFs raise descriptive domain exceptions.
2. **Text & Preview Extraction**: Digital PDFs yield native text plus 150-DPI PNG previews. If native text contains fewer than 50 non-whitespace characters, pages are rendered at 250 DPI and passed through Tesseract OCR.
3. **Structured AI Extraction (`extractor.py`)**: Sends the text and a strict `SYSTEM_INSTRUCTION` to Gemini with `response_mime_type="application/json"` and `response_schema=InvoiceData`. The system prompt explicitly forbids inventing missing fields, assuming missing tax is zero, or modifying printed numbers.
4. **Schema Validation (`schemas.py`)**: `InvoiceData.model_validate_json(...)` parses numbers into `Decimal`, validates confidence enums, and guarantees consistent `None` representation for absent fields.
5. **Rule-Based Validation (`validator.py`)**: Independently audits the structured data and produces a `ValidationResult` with `PASS`, `WARNING`, or `ERROR`.
6. **Human Review & Export (`app.py`)**: Displays original pages beside editable fields and a dynamic line-item table. Applying edits creates a fresh validated `InvoiceData` object, re-runs `validate_invoice()`, and feeds the corrected data directly to the CSV download buttons.

## 4. Schema Validation vs. Rule-Based Validation

- **Schema Validation (`schemas.py`)** verifies *structural and syntactic validity*: Are field types correct? Are amounts parseable as `Decimal`? Is confidence one of `high`, `medium`, or `low`?
- **Rule-Based Validation (`validator.py`)** verifies *business and arithmetic semantics*: Are mandatory invoice fields present? Is `2025-02-30` a real calendar date? Is `03/04/2025` ambiguous? Does `quantity * unit_price == amount`? Does `Subtotal - Discount + Shipping + Tax == Total` within `±0.01`? Separating these layers guarantees deterministic financial auditing that does not depend on LLM reasoning.

## 5. Confidence Indicators

The `field_confidence` ratings (`high`, `medium`, `low`) are self-reported advisory cues generated by Gemini alongside extracted fields and optional verbatim `evidence_snippets`. They are **not** calibrated statistical probabilities. The validator surfaces any `low` field as a `WARNING` so reviewers inspect uncertain extractions first, while arithmetic errors remain strictly enforced by Python rules regardless of confidence.

## 6. Error Handling Strategy

- **Document Errors**: Typed exceptions (`EmptyDocumentError`, `UnsupportedFormatError`, `FileTooLargeError`, `PasswordProtectedPDFError`, `CorruptedDocumentError`, `InsufficientTextError`) prevent stack traces from leaking to the UI and guide the user toward a fix.
- **AI & Parsing Errors**: Transient API errors (`429`, `503`) use bounded exponential backoff; authentication errors, unsupported model names, empty responses, malformed JSON, and Pydantic `ValidationError`s raise `ExtractionError` with concise explanations.
- **Form Edit Errors**: Invalid numeric edits inside the Streamlit editor catch Pydantic `ValidationError` inline without discarding the current valid session state.

## 7. Security Measures

- API keys (`GEMINI_API_KEY`) are read exclusively from environment variables / Streamlit Secrets via `python-dotenv`, never hardcoded or exposed in client UIs.
- `.gitignore` excludes `.env*` (except `.env.example`), virtual environments, and `.streamlit/secrets.toml`.
- Uploaded files are validated by extension and byte size and processed in memory without persistent disk storage.
- Document contents and API keys are never written to application logs.
- A privacy notice informs users before submission that extracted text is sent to the Gemini API.

## 8. Limitations & Future Improvements

- **Limitations**:
  - Image preprocessing currently relies on EXIF orientation normalization; heavily rotated, shadowed, or handwritten documents can reduce Tesseract accuracy.
  - Line-item evaluation matches rows positionally; an inserted or skipped line item shifts subsequent row comparisons.
  - Numeric dates where both day and month are `<= 12` (e.g., `03/04/2025`) are inherently ambiguous without vendor locale context.
- **Future Improvements**:
  - Add image deskewing, contrast enhancement, and multimodal direct-to-Gemini image/PDF input as a selectable mode.
  - Support fuzzy/bipartite line-item matching in `evaluation.py`.
  - Add multi-invoice batch upload and persistent database integration when audit logging is required.
