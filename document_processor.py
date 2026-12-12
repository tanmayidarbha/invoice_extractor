"""Document ingestion, PDF/image text extraction, and OCR fallback for InvoiceIQ."""

from __future__ import annotations

from dataclasses import dataclass, field
import io
import os
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps, UnidentifiedImageError
import pymupdf
import pytesseract

SUPPORTED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
SUPPORTED_MIME_TO_EXT = {
    "application/pdf": ".pdf",
    "application/x-pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/pjpeg": ".jpg",
    "image/png": ".png",
    "image/x-png": ".png",
}
DEFAULT_MAX_UPLOAD_MB = 10
MIN_PDF_NATIVE_CHARS = 50
MIN_MEANINGFUL_CHARS = 20
PDF_OCR_DPI = 250
PDF_PREVIEW_DPI = 150
MAX_PREVIEW_PAGES = 10


class DocumentProcessingError(Exception):
    """Base exception for user-facing document ingestion and OCR errors."""


class EmptyDocumentError(DocumentProcessingError):
    """Raised when the uploaded file or pasted text is empty."""


class UnsupportedFormatError(DocumentProcessingError):
    """Raised when the file extension or format is not supported."""


class FileTooLargeError(DocumentProcessingError):
    """Raised when an uploaded file exceeds the configured maximum size."""


class PasswordProtectedPDFError(DocumentProcessingError):
    """Raised when an uploaded PDF requires a password to open."""


class CorruptedDocumentError(DocumentProcessingError):
    """Raised when a PDF or image cannot be parsed or decoded."""


class InsufficientTextError(DocumentProcessingError):
    """Raised when extracted text is too sparse to represent an invoice."""


@dataclass
class ProcessedDocument:
    """Normalized document text and preview artifacts ready for AI extraction."""

    text: str
    source_type: str
    filename: Optional[str] = None
    page_count: int = 1
    preview_images: list[bytes] = field(default_factory=list)
    ocr_used: bool = False
    warnings: list[str] = field(default_factory=list)


def get_max_upload_bytes() -> int:
    """Return configured upload size limit in bytes."""
    raw_mb = os.getenv("MAX_UPLOAD_MB", str(DEFAULT_MAX_UPLOAD_MB)).strip()
    try:
        mb = float(raw_mb)
        if mb <= 0:
            mb = float(DEFAULT_MAX_UPLOAD_MB)
    except ValueError:
        mb = float(DEFAULT_MAX_UPLOAD_MB)
    return int(mb * 1024 * 1024)


def _count_non_whitespace(text: str) -> int:
    return len("".join(text.split()))


def _prepare_ocr_image(image: Image.Image) -> Image.Image:
    """Normalize EXIF orientation and flatten alpha transparency onto a white canvas."""
    normalized = ImageOps.exif_transpose(image)
    if normalized.mode in ("RGBA", "LA") or (
        normalized.mode == "P" and "transparency" in normalized.info
    ):
        rgba = normalized.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        composited = Image.alpha_composite(background, rgba)
        return composited.convert("RGB")
    if normalized.mode not in ("RGB", "L"):
        return normalized.convert("RGB")
    return normalized


def _run_ocr_on_image(image: Image.Image) -> str:
    """Normalize orientation and extract text from a PIL Image using Tesseract OCR."""
    prepared = _prepare_ocr_image(image)
    try:
        text = pytesseract.image_to_string(prepared)
        if _count_non_whitespace(text) < MIN_MEANINGFUL_CHARS:
            # Retry with grayscale autocontrast and 2x upscaling for low-DPI external images.
            gray = ImageOps.autocontrast(prepared.convert("L"))
            min_dim = min(gray.size)
            if min_dim > 0 and min_dim < 1200:
                gray = gray.resize(
                    (gray.width * 2, gray.height * 2),
                    resample=Image.Resampling.LANCZOS,
                )
            retry_text = pytesseract.image_to_string(gray)
            if _count_non_whitespace(retry_text) > _count_non_whitespace(text):
                return retry_text
        return text
    except pytesseract.TesseractNotFoundError as exc:
        raise DocumentProcessingError(
            "Tesseract OCR binary is not installed or not available on PATH."
        ) from exc
    except Exception as exc:
        raise CorruptedDocumentError(
            f"OCR failed while reading the image: {type(exc).__name__}"
        ) from exc


def _image_to_png_bytes(image: Image.Image) -> bytes:
    """Encode a PIL image as PNG bytes for side-by-side UI preview."""
    normalized = _prepare_ocr_image(image)
    buffer = io.BytesIO()
    normalized.save(buffer, format="PNG")
    return buffer.getvalue()


def _process_pdf(file_bytes: bytes, filename: str) -> ProcessedDocument:
    """Extract text from a PDF via PyMuPDF, falling back to Tesseract OCR for scans."""
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        raise CorruptedDocumentError(
            f"Could not open PDF '{filename}'. The file may be corrupted or invalid."
        ) from exc

    try:
        if doc.needs_pass:
            raise PasswordProtectedPDFError(
                f"PDF '{filename}' is password-protected. Please unlock it and upload again."
            )

        page_count = len(doc)
        if page_count == 0:
            raise EmptyDocumentError(f"PDF '{filename}' contains no pages.")

        native_pages: list[str] = []
        preview_images: list[bytes] = []

        for idx, page in enumerate(doc):
            page_text = page.get_text("text") or ""
            native_pages.append(page_text.strip())
            if idx < MAX_PREVIEW_PAGES:
                pix = page.get_pixmap(dpi=PDF_PREVIEW_DPI)
                preview_images.append(pix.tobytes("png"))

        combined_native = "\n\n".join(p for p in native_pages if p).strip()
        warnings: list[str] = []
        ocr_used = False

        if _count_non_whitespace(combined_native) >= MIN_PDF_NATIVE_CHARS:
            final_text = combined_native
            source_type = "pdf_text"
        else:
            # Fallback to OCR for scanned or image-only PDFs.
            ocr_used = True
            ocr_pages: list[str] = []
            for page in doc:
                pix = page.get_pixmap(dpi=PDF_OCR_DPI)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                page_ocr = _run_ocr_on_image(img).strip()
                if page_ocr:
                    ocr_pages.append(page_ocr)

            ocr_text = "\n\n".join(ocr_pages).strip()
            if _count_non_whitespace(ocr_text) > _count_non_whitespace(combined_native):
                final_text = ocr_text
                source_type = "pdf_ocr"
                warnings.append(
                    "PDF contained little or no selectable text; Tesseract OCR fallback was applied."
                )
            else:
                final_text = combined_native or ocr_text
                source_type = "pdf_text"

        if _count_non_whitespace(final_text) < MIN_MEANINGFUL_CHARS:
            raise InsufficientTextError(
                f"Insufficient readable text extracted from '{filename}'. "
                "Please verify the document is legible and not blank."
            )

        if page_count > MAX_PREVIEW_PAGES:
            warnings.append(
                f"Preview displays the first {MAX_PREVIEW_PAGES} of {page_count} pages."
            )

        return ProcessedDocument(
            text=final_text,
            source_type=source_type,
            filename=filename,
            page_count=page_count,
            preview_images=preview_images,
            ocr_used=ocr_used,
            warnings=warnings,
        )
    finally:
        doc.close()


def _process_image(file_bytes: bytes, filename: str) -> ProcessedDocument:
    """Load an uploaded image with Pillow and extract text via Tesseract OCR."""
    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            img.load()
            preview_bytes = _image_to_png_bytes(img)
            extracted_text = _run_ocr_on_image(img).strip()
    except DocumentProcessingError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise CorruptedDocumentError(
            f"Could not read image '{filename}'. The file may be corrupted or not a valid image."
        ) from exc

    if _count_non_whitespace(extracted_text) < MIN_MEANINGFUL_CHARS:
        raise InsufficientTextError(
            f"Insufficient text detected in image '{filename}'. "
            "Ensure the invoice image is clear, upright, and legible."
        )

    return ProcessedDocument(
        text=extracted_text,
        source_type="image_ocr",
        filename=filename,
        page_count=1,
        preview_images=[preview_bytes],
        ocr_used=True,
        warnings=[],
    )


def resolve_file_extension(filename: str, mime_type: Optional[str] = None) -> str:
    """Resolve and validate the normalized file extension for an upload."""
    if not filename or not filename.strip():
        raise UnsupportedFormatError("Missing filename for uploaded document.")

    clean_name = filename.strip()
    ext = Path(clean_name).suffix.lower()

    if ext:
        if ext not in SUPPORTED_EXTENSIONS:
            raise UnsupportedFormatError(
                f"Unsupported file format '{ext}'. "
                "Please upload a PDF, JPG, JPEG, or PNG file."
            )
        return ext

    normalized_mime = (mime_type or "").split(";")[0].strip().lower()
    if normalized_mime in SUPPORTED_MIME_TO_EXT:
        return SUPPORTED_MIME_TO_EXT[normalized_mime]

    raise UnsupportedFormatError(
        "Unsupported or unknown file format. "
        "Please upload a PDF, JPG, JPEG, or PNG file."
    )


def validate_upload_metadata(
    filename: str,
    size_bytes: int,
    mime_type: Optional[str] = None,
    max_bytes: Optional[int] = None,
) -> str:
    """Validate upload format and byte size before heavy parsing or OCR."""
    ext = resolve_file_extension(filename, mime_type=mime_type)

    if size_bytes <= 0:
        raise EmptyDocumentError(f"Uploaded file '{filename}' is empty (0 bytes).")

    limit = max_bytes if max_bytes is not None else get_max_upload_bytes()
    if size_bytes > limit:
        max_mb = limit / (1024 * 1024)
        raise FileTooLargeError(
            f"File '{filename}' exceeds the maximum allowed size of {max_mb:.1f} MB."
        )

    return ext


def process_uploaded_file(
    file_bytes: bytes,
    filename: str,
    max_bytes: Optional[int] = None,
    mime_type: Optional[str] = None,
) -> ProcessedDocument:
    """Validate and extract text from an uploaded PDF, JPG, JPEG, or PNG file."""
    size_bytes = len(file_bytes) if file_bytes else 0
    ext = validate_upload_metadata(
        filename=filename,
        size_bytes=size_bytes,
        mime_type=mime_type,
        max_bytes=max_bytes,
    )

    if ext == ".pdf":
        return _process_pdf(file_bytes, filename.strip())
    return _process_image(file_bytes, filename.strip())


def process_pasted_text(text: str) -> ProcessedDocument:
    """Validate and wrap manually pasted invoice text."""
    if text is None or not text.strip():
        raise EmptyDocumentError("Pasted invoice text is empty. Please enter invoice content.")

    cleaned = text.strip()
    if _count_non_whitespace(cleaned) < MIN_MEANINGFUL_CHARS:
        raise InsufficientTextError(
            "Pasted invoice text is too short to extract structured invoice fields."
        )

    return ProcessedDocument(
        text=cleaned,
        source_type="pasted_text",
        filename=None,
        page_count=1,
        preview_images=[],
        ocr_used=False,
        warnings=[],
    )
