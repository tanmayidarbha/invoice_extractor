"""Field-level extraction accuracy evaluation suite for InvoiceIQ.

Evaluates Gemini structured extraction on sample_invoices/ against ground_truth/invoices.json
independently of rule-based arithmetic validation results.

Usage:
    python evaluation.py
    python evaluation.py --limit 5 --output-dir evaluation_results
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal
import json
from pathlib import Path
from typing import Optional, Sequence

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from document_processor import DocumentProcessingError, process_uploaded_file
from extractor import ExtractionError, extract_invoice_data
from schemas import InvoiceData, LineItem
from validator import parse_and_normalize_date, validate_invoice

DEFAULT_GROUND_TRUTH = Path(__file__).parent / "ground_truth" / "invoices.json"
DEFAULT_OUTPUT_DIR = Path(__file__).parent / "evaluation_results"
NUMERIC_TOLERANCE = Decimal("0.01")

EVALUATED_FIELDS = (
    "vendor",
    "invoice_number",
    "invoice_date",
    "line_item_descriptions",
    "quantities",
    "unit_prices",
    "line_item_amounts",
    "tax",
    "total",
)


@dataclass
class FieldCounter:
    correct: int = 0
    total: int = 0

    @property
    def accuracy_pct(self) -> float:
        if self.total == 0:
            return 0.0
        return (self.correct / self.total) * 100.0


def _normalize_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = " ".join(value.strip().split()).lower()
    return cleaned if cleaned else None


def _compare_text(pred: Optional[str], truth: Optional[str]) -> bool:
    return _normalize_text(pred) == _normalize_text(truth)


def _compare_decimal(
    pred: Optional[Decimal],
    truth: Optional[Decimal],
    tolerance: Decimal = NUMERIC_TOLERANCE,
) -> bool:
    if pred is None and truth is None:
        return True
    if pred is None or truth is None:
        return False
    return abs(pred - truth) <= tolerance


def _compare_date(pred: Optional[str], truth: Optional[str]) -> bool:
    if pred is None and truth is None:
        return True
    if pred is None or truth is None:
        return False
    pred_norm, pred_valid, _, _ = parse_and_normalize_date(pred)
    truth_norm, truth_valid, _, _ = parse_and_normalize_date(truth)
    if pred_valid and truth_valid and pred_norm and truth_norm:
        return pred_norm == truth_norm
    return _normalize_text(pred) == _normalize_text(truth)


def evaluate_predictions(
    pairs: Sequence[tuple[str, InvoiceData, Optional[InvoiceData]]],
    tolerance: Decimal = NUMERIC_TOLERANCE,
) -> tuple[pd.DataFrame, float, list[dict[str, object]]]:
    """Compute field-level and overall accuracy across (label, ground_truth, prediction) tuples."""
    counters: dict[str, FieldCounter] = {field: FieldCounter() for field in EVALUATED_FIELDS}
    per_doc_records: list[dict[str, object]] = []

    for label, truth, pred in pairs:
        if pred is None:
            # Count every ground-truth field as missed when extraction failed completely.
            counters["vendor"].total += 1
            counters["invoice_number"].total += 1
            counters["invoice_date"].total += 1
            counters["tax"].total += 1
            counters["total"].total += 1
            n_items = len(truth.line_items)
            counters["line_item_descriptions"].total += n_items
            counters["quantities"].total += n_items
            counters["unit_prices"].total += n_items
            counters["line_item_amounts"].total += n_items
            per_doc_records.append(
                {
                    "document": label,
                    "extraction_succeeded": False,
                    "validation_status": "EXTRACTION_ERROR",
                }
            )
            continue

        # Header & summary fields
        counters["vendor"].total += 1
        if _compare_text(pred.vendor, truth.vendor):
            counters["vendor"].correct += 1

        counters["invoice_number"].total += 1
        if _compare_text(pred.invoice_number, truth.invoice_number):
            counters["invoice_number"].correct += 1

        counters["invoice_date"].total += 1
        if _compare_date(pred.invoice_date, truth.invoice_date):
            counters["invoice_date"].correct += 1

        counters["tax"].total += 1
        if _compare_decimal(pred.tax, truth.tax, tolerance):
            counters["tax"].correct += 1

        counters["total"].total += 1
        if _compare_decimal(pred.total, truth.total, tolerance):
            counters["total"].correct += 1

        # Line items aligned by document order
        max_len = max(len(truth.line_items), len(pred.line_items))
        for idx in range(max_len):
            gt_item: Optional[LineItem] = truth.line_items[idx] if idx < len(truth.line_items) else None
            pr_item: Optional[LineItem] = pred.line_items[idx] if idx < len(pred.line_items) else None

            counters["line_item_descriptions"].total += 1
            counters["quantities"].total += 1
            counters["unit_prices"].total += 1
            counters["line_item_amounts"].total += 1

            if gt_item is not None and pr_item is not None:
                if _compare_text(pr_item.description, gt_item.description):
                    counters["line_item_descriptions"].correct += 1
                if _compare_decimal(pr_item.quantity, gt_item.quantity, tolerance):
                    counters["quantities"].correct += 1
                if _compare_decimal(pr_item.unit_price, gt_item.unit_price, tolerance):
                    counters["unit_prices"].correct += 1
                if _compare_decimal(pr_item.amount, gt_item.amount, tolerance):
                    counters["line_item_amounts"].correct += 1

        # Record validation status independently of extraction accuracy
        val_result = validate_invoice(pred, tolerance=tolerance)
        per_doc_records.append(
            {
                "document": label,
                "extraction_succeeded": True,
                "validation_status": val_result.status.value,
                "validation_issues": [i.code for i in val_result.issues],
            }
        )

    rows = []
    total_correct = 0
    total_evaluated = 0
    for field_name in EVALUATED_FIELDS:
        c = counters[field_name]
        total_correct += c.correct
        total_evaluated += c.total
        rows.append(
            {
                "Field": field_name,
                "Correct": c.correct,
                "Total Evaluated": c.total,
                "Accuracy (%)": round(c.accuracy_pct, 2),
            }
        )

    overall_accuracy = (total_correct / total_evaluated * 100.0) if total_evaluated else 0.0
    summary_df = pd.DataFrame(rows)
    return summary_df, round(overall_accuracy, 2), per_doc_records


def save_accuracy_chart(summary_df: pd.DataFrame, overall_accuracy: float, out_path: Path) -> None:
    """Render and save a clean horizontal bar chart of field-level accuracy."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(9, 5))
    fields = summary_df["Field"].tolist()[::-1]
    scores = summary_df["Accuracy (%)"].tolist()[::-1]

    bars = ax.barh(fields, scores, color="#1D4ED8", edgecolor="#1E3A8A", height=0.6)
    ax.set_xlim(0, 108)
    ax.set_xlabel("Field Accuracy (%)")
    ax.set_title(f"InvoiceIQ Field-Level Extraction Accuracy (Overall: {overall_accuracy:.2f}%)")
    ax.grid(axis="x", linestyle="--", alpha=0.4)

    for bar, score in zip(bars, scores):
        ax.text(
            min(score + 1.5, 101),
            bar.get_y() + bar.get_height() / 2,
            f"{score:.1f}%",
            va="center",
            fontsize=9,
        )

    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def run_evaluation(
    ground_truth_path: Path = DEFAULT_GROUND_TRUTH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    limit: Optional[int] = None,
) -> tuple[pd.DataFrame, float]:
    """Execute live extraction evaluation over the synthetic sample dataset."""
    root_dir = Path(__file__).parent
    records = json.loads(ground_truth_path.read_text(encoding="utf-8"))
    if limit is not None:
        records = records[:limit]

    pairs: list[tuple[str, InvoiceData, Optional[InvoiceData]]] = []
    for entry in records:
        rel_file = entry["file"]
        pdf_path = root_dir / rel_file
        truth = InvoiceData.model_validate(entry["expected"])
        try:
            doc = process_uploaded_file(pdf_path.read_bytes(), pdf_path.name)
            pred = extract_invoice_data(doc.text)
            pairs.append((pdf_path.name, truth, pred))
        except (DocumentProcessingError, ExtractionError) as exc:
            print(f"[WARN] Failed on {pdf_path.name}: {exc}")
            pairs.append((pdf_path.name, truth, None))

    summary_df, overall_acc, doc_logs = evaluate_predictions(pairs)

    output_dir.mkdir(parents=True, exist_ok=True)
    chart_path = output_dir / "field_accuracy.png"
    save_accuracy_chart(summary_df, overall_acc, chart_path)

    report_payload = {
        "overall_accuracy_pct": overall_acc,
        "field_results": summary_df.to_dict(orient="records"),
        "document_validation_summary": doc_logs,
    }
    (output_dir / "evaluation_report.json").write_text(
        json.dumps(report_payload, indent=2), encoding="utf-8"
    )

    print("\n=== InvoiceIQ Field-Level Extraction Evaluation ===")
    print(summary_df.to_string(index=False))
    print(f"\nOverall Field-Level Accuracy: {overall_acc:.2f}%")
    print(f"Saved chart to:  {chart_path}")
    print(f"Saved report to: {output_dir / 'evaluation_report.json'}")
    print("\nMethodology & Limitations:")
    print("- Text fields are normalized (trimmed, collapsed whitespace, case-insensitive).")
    print("- Numeric fields use Decimal comparison with +/- 0.01 tolerance; null == null matches.")
    print("- Dates are normalized to YYYY-MM-DD when unambiguous before comparison.")
    print("- Line items are aligned positionally; skipped or extra rows penalize all row fields.")
    print("- Synthetic PDFs do not cover handwritten receipts, severe skew, or multi-page tables.")
    return summary_df, overall_acc


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate InvoiceIQ extraction accuracy.")
    parser.add_argument("--ground-truth", type=Path, default=DEFAULT_GROUND_TRUTH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on number of invoices.")
    args = parser.parse_args()
    run_evaluation(
        ground_truth_path=args.ground_truth,
        output_dir=args.output_dir,
        limit=args.limit,
    )


if __name__ == "__main__":
    main()
