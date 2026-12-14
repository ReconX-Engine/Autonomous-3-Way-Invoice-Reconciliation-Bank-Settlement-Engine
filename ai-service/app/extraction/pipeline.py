"""End-to-end document classification, header, and line-item extraction pipeline."""

from __future__ import annotations

from app.extraction.bbox_utils import group_blocks_into_lines, line_text
from app.extraction.classifier import classify_document
from app.extraction.header_parser import extract_headers
from app.extraction.line_item_parser import extract_line_items
from app.schemas.extraction import (
    DocumentType,
    ExtractedField,
    ExtractedHeaders,
    ExtractionResponse,
    OCRBlock,
)
from app.validation import apply_validation

REVIEW_CONFIDENCE_THRESHOLD = 0.75

_HEADER_FIELD_NAMES: tuple[str, ...] = (
    "supplier_name",
    "supplier_address",
    "supplier_tax_id",
    "document_number",
    "po_reference",
    "grn_reference",
    "invoice_reference",
    "transfer_reference",
    "document_date",
    "due_date",
    "delivery_date",
    "transfer_date",
    "currency",
    "subtotal",
    "tax_amount",
    "discount_amount",
    "additional_charges",
    "grand_total",
    "beneficiary_name",
    "bank_name",
    "account_number",
    "transfer_amount",
)

_REQUIRED_FIELDS_BY_TYPE: dict[DocumentType, tuple[str, ...]] = {
    DocumentType.PURCHASE_ORDER: ("document_number", "grand_total"),
    DocumentType.GOODS_RECEIVED_NOTE: ("document_number",),
    DocumentType.SUPPLIER_INVOICE: ("document_number", "grand_total"),
    DocumentType.BANK_TRANSFER_SLIP: ("document_number", "transfer_amount"),
    DocumentType.UNKNOWN: (),
}

_CRITICAL_CONFIDENCE_FIELDS_BY_TYPE: dict[DocumentType, tuple[str, ...]] = {
    DocumentType.PURCHASE_ORDER: (
        "document_number",
        "grand_total",
        "supplier_name",
        "document_date",
    ),
    DocumentType.GOODS_RECEIVED_NOTE: (
        "document_number",
        "supplier_name",
        "po_reference",
        "delivery_date",
        "document_date",
    ),
    DocumentType.SUPPLIER_INVOICE: (
        "document_number",
        "grand_total",
        "supplier_name",
        "document_date",
        "po_reference",
    ),
    DocumentType.BANK_TRANSFER_SLIP: (
        "document_number",
        "transfer_amount",
        "transfer_reference",
        "beneficiary_name",
        "transfer_date",
    ),
    DocumentType.UNKNOWN: (
        "document_number",
        "grand_total",
        "transfer_amount",
    ),
}

_LINE_ITEM_DOCUMENT_TYPES: frozenset[DocumentType] = frozenset(
    {
        DocumentType.PURCHASE_ORDER,
        DocumentType.GOODS_RECEIVED_NOTE,
        DocumentType.SUPPLIER_INVOICE,
    }
)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _append_unique(reasons: list[str], reason: str) -> None:
    if reason and reason not in reasons:
        reasons.append(reason)


def _build_raw_text(blocks: list[OCRBlock]) -> str:
    lines = group_blocks_into_lines(blocks)
    rendered_lines = [text for line in lines if (text := line_text(line))]
    return "\n".join(rendered_lines)


def _compute_overall_confidence(
    doc_type_confidence: float,
    headers: ExtractedHeaders,
    line_item_confidences: list[float],
) -> float:
    scores: list[float] = []

    for field_name in _HEADER_FIELD_NAMES:
        extracted: ExtractedField | None = getattr(headers, field_name, None)
        if extracted is not None:
            scores.append(float(extracted.confidence))

    scores.extend(float(conf) for conf in line_item_confidences)

    if not scores:
        return round(_clamp(float(doc_type_confidence)), 4)

    return round(_clamp(sum(scores) / len(scores)), 4)


def extract_document(blocks: list[OCRBlock]) -> ExtractionResponse:
    """Classify OCR blocks and extract structured headers, line items, and review flags."""
    document_type, document_type_confidence, classifier_reasons = classify_document(blocks)
    headers = extract_headers(blocks, document_type)
    line_items = extract_line_items(blocks, document_type)
    raw_text = _build_raw_text(blocks)

    overall_confidence = _compute_overall_confidence(
        doc_type_confidence=document_type_confidence,
        headers=headers,
        line_item_confidences=[item.row_confidence for item in line_items],
    )

    review_reasons: list[str] = []
    for reason in classifier_reasons:
        _append_unique(review_reasons, reason)

    if document_type == DocumentType.UNKNOWN:
        _append_unique(
            review_reasons,
            "Document type is UNKNOWN and requires manual classification.",
        )

    if document_type_confidence < REVIEW_CONFIDENCE_THRESHOLD:
        _append_unique(
            review_reasons,
            (
                f"Low document type confidence "
                f"({document_type_confidence:.2f} < {REVIEW_CONFIDENCE_THRESHOLD:.2f})."
            ),
        )

    for required_field in _REQUIRED_FIELDS_BY_TYPE.get(document_type, ()):
        extracted: ExtractedField | None = getattr(headers, required_field, None)
        if extracted is None or extracted.value is None:
            _append_unique(
                review_reasons,
                f"Missing critical field '{required_field}' for {document_type.value}.",
            )

    if document_type in _LINE_ITEM_DOCUMENT_TYPES and not line_items:
        _append_unique(
            review_reasons,
            f"No line items extracted for {document_type.value}.",
        )

    for critical_field in _CRITICAL_CONFIDENCE_FIELDS_BY_TYPE.get(document_type, ()):
        extracted = getattr(headers, critical_field, None)
        if (
            extracted is not None
            and extracted.value is not None
            and extracted.confidence < REVIEW_CONFIDENCE_THRESHOLD
        ):
            _append_unique(
                review_reasons,
                (
                    f"Low confidence on critical field '{critical_field}' "
                    f"({extracted.confidence:.2f} < {REVIEW_CONFIDENCE_THRESHOLD:.2f})."
                ),
            )

    needs_review = bool(review_reasons) or document_type == DocumentType.UNKNOWN

    response = ExtractionResponse(
        document_type=document_type,
        document_type_confidence=round(_clamp(float(document_type_confidence)), 4),
        headers=headers,
        line_items=line_items,
        overall_confidence=overall_confidence,
        needs_review=needs_review,
        review_reasons=review_reasons,
        raw_text=raw_text,
    )
    validated_response, _ = apply_validation(response)
    return validated_response


__all__ = ["REVIEW_CONFIDENCE_THRESHOLD", "extract_document"]
