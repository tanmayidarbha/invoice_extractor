# InvoiceIQ – AI Invoice Data Extractor

## 1. Problem Statement

Manual entry of vendor invoices and receipts into accounting or ERP workflows is slow, error-prone, and brittle when handling varied layouts, currencies, date conventions, and scanned documents. Purely regex-based templates break across unfamiliar vendors, while unconstrained LLM outputs risk hallucinating missing values, silently altering totals, or introducing floating-point rounding drift.

## 2. Project Objectives

- Extract structured financial and line-item data from diverse PDFs, scanned documents, images, and pasted text.
- Enforce strict JSON structure and type safety using Pydantic v2 schemas.
- Separate AI extraction from deterministic Python rule-based validation using exact `Decimal` arithmetic.
- Preserve printed totals verbatim, surface arithmetic mismatches and missing fields for human review, and export edited records cleanly to CSV.

## 3. Features

- **Multi-Format Ingestion**: Supports native text PDFs, scanned/image-only PDFs (automatic Tesseract OCR fallback), JPG/JPEG/PNG images, and pasted invoice text.
- **Resilient Error Handling**: Detects empty files, unsupported extensions, oversized uploads, corrupted PDFs/images, password-protected PDFs, and insufficient OCR text.
- **Gemini Structured Extraction**: Uses the official `google-genai` Python SDK with Pydantic v2 schema binding and verbatim evidence snippets.
- **Rule-Based Validation Engine**: Independently checks missing fields, calendar date validity and `YYYY-MM-DD` normalization (including ambiguous numeric date detection), line-item multiplication, subtotal summation, and `Subtotal - Discount + Shipping + Tax = Total` reconciliation.
- **Side-by-Side Review & Live Editing**: Displays original document page previews alongside editable header fields and a dynamic line-item table, re-validating on every edit.
- **CSV Export**: Generates downloadable invoice-level summary CSV and line-item-level CSV from edited, validated data while preserving vendor and invoice identifiers.
- **Evaluation & Testing**: Includes 15 synthetic sample invoices, matching ground-truth JSON, a field-level accuracy evaluation script, and a `pytest` unit test suite.

## 4. Technology Stack

- **Language**: Python 3.11+
- **Frontend**: Streamlit
- **AI Extraction**: Google Gemini API via `google-genai` Python SDK
- **Schema Validation**: Pydantic v2
- **PDF & Image Processing**: PyMuPDF (`pymupdf`), Pillow
- **OCR**: Tesseract OCR (`pytesseract`)
- **Data Processing & Export**: Pandas
- **Configuration**: `python-dotenv`
- **Testing & Evaluation**: `pytest`, `matplotlib`

## 5. Architecture Explanation

InvoiceIQ separates responsibilities into focused Python modules:

- `document_processor.py`: Validates file metadata/size, extracts native PDF text via PyMuPDF, renders page previews, and invokes Tesseract OCR for images or scanned PDFs lacking selectable text.
- `schemas.py`: Defines `InvoiceData`, `LineItem`, `FieldConfidence`, `EvidenceSnippet`, and validation result models using Pydantic v2 and `Decimal`.
- `extractor.py`: Sends normalized document text to Gemini with a strict extraction system instruction and `response_schema=InvoiceData`, validating responses via `InvoiceData.model_validate_json`.
- `validator.py`: Executes deterministic Python validation rules (missing fields, date normalization, line-item math, subtotal/total reconciliation, confidence warnings) and builds CSV exports.
- `app.py`: Provides the Streamlit dashboard for upload/paste, side-by-side review, inline editing, validation display, and CSV downloads.
- `evaluation.py`: Benchmarks extraction accuracy against `ground_truth/invoices.json`.

## 6. Data Flow

1. User uploads a PDF/JPG/PNG invoice or pastes raw text in `app.py`.
2. `document_processor.py` validates size/format, extracts text (with Tesseract OCR fallback for scanned PDFs), and creates PNG previews.
3. `extractor.py` calls Gemini (`GEMINI_MODEL`, default `gemini-4-hydrogen`) using `GEMINI_API_KEY` and validates the returned JSON against `InvoiceData` in `schemas.py`.
4. `validator.py` runs independent `Decimal` arithmetic, date, missing-field, and confidence checks, assigning `PASS`, `WARNING`, or `ERROR`.
5. User reviews the original document beside extracted fields, edits any values if needed, triggers instant re-validation, and downloads summary or line-item CSVs.

## 7. Project Directory Structure

```text
invoice-extractor/
├── app.py
├── extractor.py
├── schemas.py
├── validator.py
├── document_processor.py
├── evaluation.py
├── pytest.ini
├── requirements.txt
├── packages.txt
├── .env.example
├── .gitignore
├── README.md
├── ENGINEERING_NOTES.md
├── .streamlit/
│   └── config.toml
├── sample_invoices/
│   ├── invoice_01.pdf
│   └── ... invoice_15.pdf
├── ground_truth/
│   └── invoices.json
├── tests/
│   ├── test_schemas.py
│   ├── test_validator.py
│   └── test_document_processor.py
└── scripts/
    └── generate_samples.py
```

## 8. Installation Requirements

- Python 3.11 or higher
- Tesseract OCR system binary (`tesseract-ocr` on Debian/Ubuntu, `tesseract` via Homebrew on macOS, or Windows installer)
- A Google Gemini API key

## 9. Virtual Environment Setup

```bash
python3 -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
```

## 10. Dependency Installation

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

## 11. Gemini API Key Configuration

Copy `.env.example` to `.env` and populate your key and preferred model:

```bash
cp .env.example .env
```

Edit `.env`:

```env
GEMINI_API_KEY="your-actual-gemini-api-key"
GEMINI_MODEL="gemini-4-hydrogen"
VALIDATION_TOLERANCE="0.01"
MAX_UPLOAD_MB="10"
```

Never commit `.env` to version control.

## 12. How to Run the Application

```bash
streamlit run app.py
```

## 13. How to Run Unit Tests

The unit test suite validates schemas, rule-based `Decimal` arithmetic, date normalization, document ingestion/OCR fallback, malformed AI responses, and CSV generation offline without requiring Gemini API calls:

```bash
pytest -v
```

## 14. How to Run Sample Evaluations

To regenerate the 15 synthetic sample PDFs and ground-truth JSON:

```bash
python scripts/generate_samples.py
```

To run field-level extraction accuracy evaluation against `ground_truth/invoices.json` (requires `GEMINI_API_KEY`):

```bash
python evaluation.py
```

This writes a detailed JSON report and `field_accuracy.png` chart to `evaluation_results/`.

## 15. Deploying on Streamlit Community Cloud

1. Push the repository to GitHub (ensuring `.env` and `.venv/` remain excluded via `.gitignore`).
2. Create a new app in Streamlit Community Cloud pointing to `app.py` on your branch.
3. Streamlit Cloud automatically installs Python dependencies from `requirements.txt` and OS packages (`tesseract-ocr`, `tesseract-ocr-eng`, `libgl1`) from `packages.txt`.
4. Open **App Settings → Secrets** in Streamlit Community Cloud and add:
   ```toml
   GEMINI_API_KEY = "your-actual-gemini-api-key"
   GEMINI_MODEL = "gemini-4-hydrogen"
   VALIDATION_TOLERANCE = "0.01"
   MAX_UPLOAD_MB = "10"
   ```
5. Deploy and verify OCR and extraction using a sample invoice.

## 16. Privacy Notice

Uploaded invoice files are processed in memory for text extraction and preview rendering; extracted document text is sent to the configured Google Gemini API endpoint for structured parsing and is not persisted by the application.

## 17. Limitations and Future Improvements

- **Limitations**:
  - Tesseract OCR accuracy degrades on heavily skewed, low-resolution, or handwritten receipts.
  - Multi-page invoices with tables split across pages may require page-aware table stitching.
  - Ambiguous numeric dates (`03/04/2025`) cannot be resolved automatically without locale metadata and are flagged for human review.
  - Model-reported confidence (`high`/`medium`/`low`) is advisory rather than a calibrated statistical probability.
- **Future Improvements**:
  - Add OpenCV deskewing and adaptive thresholding prior to Tesseract OCR.
  - Support direct multimodal PDF/image Gemini Vision fallback alongside OCR.
  - Add batch folder processing and direct accounting webhook/ERP connectors.
