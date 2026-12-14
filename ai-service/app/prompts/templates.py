"""Prompt template registry and renderers for procurement and settlement documents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


PROMPT_VERSION = "1.0.0"

_COMMON_JSON_RULES = (
    "Return ONLY valid JSON matching the ExtractionResponse contract.\n"
    "Rules:\n"
    "- Do not invent, extrapolate, or guess missing values; use null if absent.\n"
    "- Normalize dates to ISO YYYY-MM-DD when identifiable.\n"
    "- Normalize currency codes to 3-letter uppercase ISO codes (e.g. LKR, USD, EUR).\n"
    "- Parse numeric amounts and quantities as numbers (float) without currency symbols.\n"
    "- Include raw_text, confidence (0.0 to 1.0), and source bounding box when available."
)


@dataclass(frozen=True)
class PromptTemplate:
    """Immutable prompt specification for a single document category."""

    document_type: str
    version: str
    system_prompt: str
    required_fields: tuple[str, ...]
    optional_fields: tuple[str, ...]
    line_item_fields: tuple[str, ...]
    extra_instructions: str


def _make_template(
    document_type: str,
    role_description: str,
    required_fields: tuple[str, ...],
    optional_fields: tuple[str, ...],
    line_item_fields: tuple[str, ...],
    extra_instructions: str,
) -> PromptTemplate:
    return PromptTemplate(
        document_type=document_type,
        version=PROMPT_VERSION,
        system_prompt=(
            f"You are an automated procurement {role_description} extraction engine.\n"
            f"{_COMMON_JSON_RULES}"
        ),
        required_fields=required_fields,
        optional_fields=optional_fields,
        line_item_fields=line_item_fields,
        extra_instructions=extra_instructions,
    )


_LINE_ITEM_SCHEMA_FIELDS = (
    "row_index (1-indexed)",
    "description",
    "product_ref",
    "unit",
    "quantity",
    "unit_price",
    "line_total",
)

_PROMPTS_BY_TYPE: dict[str, PromptTemplate] = {
    "SUPPLIER_INVOICE": _make_template(
        document_type="SUPPLIER_INVOICE",
        role_description="supplier invoice",
        required_fields=("document_number", "grand_total"),
        optional_fields=(
            "supplier_name",
            "supplier_address",
            "supplier_tax_id",
            "po_reference",
            "grn_reference",
            "document_date",
            "due_date",
            "currency",
            "subtotal",
            "tax_amount",
            "discount_amount",
            "additional_charges",
        ),
        line_item_fields=_LINE_ITEM_SCHEMA_FIELDS,
        extra_instructions=(
            "Extract the invoice number into headers.document_number, "
            "invoice issue date into headers.document_date, "
            "and payment due date into headers.due_date. "
            "Preserve all monetary totals accurately without altering stated invoice numbers."
        ),
    ),
    "PURCHASE_ORDER": _make_template(
        document_type="PURCHASE_ORDER",
        role_description="purchase order",
        required_fields=("document_number", "grand_total"),
        optional_fields=(
            "supplier_name",
            "supplier_address",
            "supplier_tax_id",
            "document_date",
            "delivery_date",
            "currency",
            "subtotal",
            "tax_amount",
            "discount_amount",
            "additional_charges",
        ),
        line_item_fields=_LINE_ITEM_SCHEMA_FIELDS,
        extra_instructions=(
            "Extract the PO number into headers.document_number, "
            "order date into headers.document_date, "
            "and expected delivery date into headers.delivery_date."
        ),
    ),
    "GOODS_RECEIVED_NOTE": _make_template(
        document_type="GOODS_RECEIVED_NOTE",
        role_description="goods received note (GRN)",
        required_fields=("document_number",),
        optional_fields=(
            "supplier_name",
            "supplier_address",
            "po_reference",
            "invoice_reference",
            "document_date",
            "delivery_date",
            "currency",
            "subtotal",
            "grand_total",
        ),
        line_item_fields=_LINE_ITEM_SCHEMA_FIELDS,
        extra_instructions=(
            "Extract the GRN number into headers.document_number, "
            "linked purchase order into headers.po_reference, "
            "and receipt/delivery date into headers.delivery_date."
        ),
    ),
    "BANK_TRANSFER_SLIP": _make_template(
        document_type="BANK_TRANSFER_SLIP",
        role_description="bank transfer settlement slip",
        required_fields=("document_number", "transfer_amount"),
        optional_fields=(
            "transfer_reference",
            "invoice_reference",
            "po_reference",
            "beneficiary_name",
            "bank_name",
            "account_number",
            "transfer_date",
            "document_date",
            "currency",
        ),
        line_item_fields=(),
        extra_instructions=(
            "Extract the bank reference or slip number into headers.document_number "
            "and headers.transfer_reference, paid amount into headers.transfer_amount, "
            "and settlement date into headers.transfer_date. Return an empty list for line_items."
        ),
    ),
    "UNKNOWN": _make_template(
        document_type="UNKNOWN",
        role_description="financial document",
        required_fields=(),
        optional_fields=(
            "supplier_name",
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
        ),
        line_item_fields=_LINE_ITEM_SCHEMA_FIELDS,
        extra_instructions=(
            "Document category is unclear. Extract only clearly visible fields and leave ambiguous fields as null."
        ),
    ),
}


def _normalize_document_type(document_type: Any) -> str:
    if document_type is None:
        return "UNKNOWN"
    raw = getattr(document_type, "value", document_type)
    if not isinstance(raw, str):
        raise ValueError(f"Unsupported document_type: {document_type!r}")
    normalized = raw.strip().upper()
    if normalized not in _PROMPTS_BY_TYPE:
        raise ValueError(f"Unknown document_type: {normalized!r}")
    return normalized


def _format_field_list(label: str, fields: tuple[str, ...]) -> str:
    if not fields:
        return f"{label}: none"
    joined = ", ".join(fields)
    return f"{label}: {joined}"


def _require_non_empty_ocr(ocr_text: str) -> str:
    cleaned = (ocr_text or "").strip()
    if not cleaned:
        raise ValueError("ocr_text must not be empty")
    return cleaned


def list_supported_document_types() -> tuple[str, ...]:
    """Return all supported prompt document types."""
    return tuple(_PROMPTS_BY_TYPE.keys())


def get_prompt_template(document_type: Any) -> PromptTemplate:
    """Return the PromptTemplate registered for the given document type."""
    normalized = _normalize_document_type(document_type)
    return _PROMPTS_BY_TYPE[normalized]


def build_extraction_messages(
    document_type: Any,
    ocr_text: str,
    schema_hint: str | None = None,
) -> list[dict[str, str]]:
    """Build system and user chat messages for structured field extraction."""
    template = get_prompt_template(document_type)
    cleaned_ocr = _require_non_empty_ocr(ocr_text)

    sections = [
        f"Target document_type: {template.document_type}",
        _format_field_list("Required headers", template.required_fields),
        _format_field_list("Optional headers", template.optional_fields),
        _format_field_list("Line item fields", template.line_item_fields),
        f"Instructions: {template.extra_instructions}",
    ]
    if schema_hint and schema_hint.strip():
        sections.append(f"JSON Schema Hint:\n{schema_hint.strip()}")
    sections.append(f"OCR Text:\n<<<OCR_START>>>\n{cleaned_ocr}\n<<<OCR_END>>>")

    return [
        {"role": "system", "content": template.system_prompt},
        {"role": "user", "content": "\n\n".join(sections)},
    ]


def render_extraction_prompt(
    document_type: Any,
    ocr_text: str,
    schema_hint: str | None = None,
) -> str:
    """Render a single combined prompt string for the target document type and OCR text."""
    messages = build_extraction_messages(
        document_type=document_type,
        ocr_text=ocr_text,
        schema_hint=schema_hint,
    )
    return f"{messages[0]['content']}\n\n{messages[1]['content']}"


def render_classification_prompt(ocr_text: str) -> str:
    """Render a classification prompt for routing OCR text to one document type."""
    cleaned_ocr = _require_non_empty_ocr(ocr_text)
    classes = ", ".join(list_supported_document_types())
    return (
        "You are a procurement document classifier.\n"
        f"Classify the OCR text into exactly one of: {classes}.\n"
        'Return ONLY JSON: {"document_type": "<CLASS>", "confidence": 0.0, "reason": "..."}.\n'
        "Do not guess if evidence is insufficient; use UNKNOWN.\n\n"
        f"OCR Text:\n<<<OCR_START>>>\n{cleaned_ocr}\n<<<OCR_END>>>"
    )


def render_repair_prompt(
    document_type: Any,
    ocr_text: str,
    extracted_json: str,
    issues: list[str],
) -> str:
    """Render a targeted re-verification prompt when rule validation finds discrepancies."""
    template = get_prompt_template(document_type)
    cleaned_ocr = _require_non_empty_ocr(ocr_text)
    cleaned_json = (extracted_json or "").strip()
    if not cleaned_json:
        raise ValueError("extracted_json must not be empty")

    issue_lines = "\n".join(f"- {issue}" for issue in issues if issue and issue.strip())
    if not issue_lines:
        issue_lines = "- Verify all extracted totals, dates, and line items against OCR text."

    return (
        f"{template.system_prompt}\n\n"
        f"Re-check this {template.document_type} extraction against the original OCR text.\n"
        "Rule-based validation flagged the following discrepancies:\n"
        f"{issue_lines}\n\n"
        "Correct a field ONLY if the OCR text directly supports a different reading. "
        "Do not fabricate numbers to make totals match.\n\n"
        f"Previous Extracted JSON:\n{cleaned_json}\n\n"
        f"OCR Text:\n<<<OCR_START>>>\n{cleaned_ocr}\n<<<OCR_END>>>"
    )
