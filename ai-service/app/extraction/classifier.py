"""Rule-based procurement and settlement document classifier for OCR blocks."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Pattern

from app.extraction.bbox_utils import group_blocks_into_lines, line_text
from app.schemas.extraction import DocumentType, OCRBlock

__all__ = ["classify_document"]

_CLASSIFIABLE_TYPES: tuple[DocumentType, ...] = (
    DocumentType.PURCHASE_ORDER,
    DocumentType.GOODS_RECEIVED_NOTE,
    DocumentType.SUPPLIER_INVOICE,
    DocumentType.BANK_TRANSFER_SLIP,
)

# Minimum score and margin thresholds for a decisive classification.
_MIN_CLASSIFICATION_SCORE = 2.5
_MIN_SCORE_MARGIN = 1.0
_MIN_MARGIN_RATIO = 0.20
_LOW_CONFIDENCE_REVIEW_THRESHOLD = 0.60
_FULL_STRENGTH_SCORE = 9.5

# Patterns used to filter out cross-references when matching titles or document numbers.
_REF_PREFIX_RE = re.compile(
    r"(?:^|\b)(?:ref(?:erence)?|your|customer|buyer|supplier|vendor|for|against|"
    r"per|related|original|linked|previous|associated|settlement\s+of|payment\s+for)"
    r"\s*(?::|#|-)?$"
)
_TITLE_FIELD_SUFFIX_RE = re.compile(
    r"^(?::|#|(?:\s*(?:ref(?:erence)?|no\.?|number|num|id|code|date|amount|total)\b))"
)
_FIELD_REF_SUFFIX_RE = re.compile(r"^\s*ref(?:erence)?\b")


@dataclass(frozen=True)
class _TitleRule:
    name: str
    pattern: Pattern[str]
    top_weight: float
    body_weight: float
    prose_weight: float = 0.7


@dataclass(frozen=True)
class _FieldRule:
    name: str
    pattern: Pattern[str]
    weight: float
    skip_if_ref_context: bool = False


_TITLE_RULES: dict[DocumentType, tuple[_TitleRule, ...]] = {
    DocumentType.PURCHASE_ORDER: (
        _TitleRule(
            name="purchase_order_title",
            pattern=re.compile(
                r"\b(?:local\s+|standard\s+|blanket\s+)?purchase\s+order\b"
            ),
            top_weight=5.5,
            body_weight=2.4,
        ),
        _TitleRule(
            name="po_standalone_title",
            pattern=re.compile(r"^p\.?\s*o\.?$"),
            top_weight=4.0,
            body_weight=1.2,
            prose_weight=0.0,
        ),
    ),
    DocumentType.GOODS_RECEIVED_NOTE: (
        _TitleRule(
            name="grn_full_title",
            pattern=re.compile(
                r"\b(?:goods\s+received\s+note|goods\s+receipt\s+note|"
                r"goods\s+receipt|material\s+receipt\s+note|receiving\s+report)\b"
            ),
            top_weight=5.5,
            body_weight=2.5,
        ),
        _TitleRule(
            name="delivery_note_title",
            pattern=re.compile(r"\b(?:delivery\s+note|delivery\s+receipt)\b"),
            top_weight=5.0,
            body_weight=2.2,
        ),
        _TitleRule(
            name="grn_abbrev_title",
            pattern=re.compile(r"(?<!\w)g\.?\s*r\.?\s*n\.?(?!\w)"),
            top_weight=4.5,
            body_weight=1.5,
            prose_weight=0.4,
        ),
    ),
    DocumentType.SUPPLIER_INVOICE: (
        _TitleRule(
            name="qualified_invoice_title",
            pattern=re.compile(
                r"\b(?:tax|commercial|supplier|vendor|vat|sales|billing|"
                r"pro-?forma)\s+invoice\b"
            ),
            top_weight=5.5,
            body_weight=2.5,
        ),
        _TitleRule(
            name="invoice_title",
            pattern=re.compile(r"\binvoice\b"),
            top_weight=4.5,
            body_weight=1.5,
            prose_weight=0.4,
        ),
    ),
    DocumentType.BANK_TRANSFER_SLIP: (
        _TitleRule(
            name="bank_transfer_title",
            pattern=re.compile(
                r"\b(?:bank\s+transfer\s+slip|bank\s+transfer|transfer\s+slip|"
                r"wire\s+transfer|funds?\s+transfer|electronic\s+funds\s+transfer|"
                r"telegraphic\s+transfer|bank\s+payment\s+slip|pay-?in\s+slip|"
                r"e-?slip)\b"
            ),
            top_weight=5.5,
            body_weight=2.5,
        ),
        _TitleRule(
            name="payment_advice_receipt_title",
            pattern=re.compile(
                r"\b(?:payment\s+advice|remittance\s+advice|transfer\s+receipt|"
                r"payment\s+receipt|transfer\s+confirmation|payment\s+confirmation)\b"
            ),
            top_weight=5.5,
            body_weight=2.5,
        ),
    ),
}

_FIELD_RULES: dict[DocumentType, tuple[_FieldRule, ...]] = {
    DocumentType.PURCHASE_ORDER: (
        _FieldRule(
            name="po_number",
            pattern=re.compile(
                r"\b(?:p\.?\s*o\.?|purchase\s+order)\s*"
                r"(?:(?:no|number|num|id)\b|no\.|[#:])"
            ),
            weight=0.9,
            skip_if_ref_context=True,
        ),
        _FieldRule(
            name="order_number",
            pattern=re.compile(
                r"\border\s*(?:(?:no|number|num)\b|no\.|#)"
            ),
            weight=1.0,
            skip_if_ref_context=True,
        ),
        _FieldRule(
            name="order_date",
            pattern=re.compile(
                r"\b(?:order\s+date|p\.?\s*o\.?\s+date|date\s+ordered)\b"
            ),
            weight=1.6,
        ),
        _FieldRule(
            name="ordered_qty",
            pattern=re.compile(
                r"\b(?:ordered\s+qty|qty\s+ordered|quantity\s+ordered|"
                r"order\s+qty|order\s+quantity)\b"
            ),
            weight=1.8,
        ),
        _FieldRule(
            name="ship_to",
            pattern=re.compile(
                r"\b(?:ship\s+to|deliver\s+to|shipping\s+address|delivery\s+address)\b"
            ),
            weight=1.3,
        ),
        _FieldRule(
            name="expected_delivery",
            pattern=re.compile(
                r"\b(?:expected\s+delivery|required\s+delivery|requested\s+delivery|"
                r"delivery\s+required|required\s+by\s+date|req(?:uested)?\s+date)\b"
            ),
            weight=1.4,
        ),
        _FieldRule(
            name="requisition",
            pattern=re.compile(
                r"\b(?:requisition|purchase\s+req)\b|"
                r"\bp\.?\s*r\.?\s*(?:(?:no|number|ref)\b|no\.|#)"
            ),
            weight=1.4,
        ),
        _FieldRule(
            name="buyer_purchaser",
            pattern=re.compile(
                r"\b(?:buyer|purchaser|purchasing\s+(?:dept|department|officer|manager)|"
                r"authorized\s+by|approved\s+by)\b"
            ),
            weight=1.1,
        ),
        _FieldRule(
            name="delivery_terms",
            pattern=re.compile(
                r"(?<!\w)(?:incoterms|f\.?o\.?b\.?|shipping\s+terms|delivery\s+terms|"
                r"freight\s+terms)(?!\w)"
            ),
            weight=1.0,
        ),
    ),
    DocumentType.GOODS_RECEIVED_NOTE: (
        _FieldRule(
            name="grn_number",
            pattern=re.compile(
                r"\b(?:g\.?\s*r\.?\s*n\.?|goods\s+received\s+note|goods\s+receipt)"
                r"\s*(?:(?:no|number|num|id)\b|no\.|[#:])"
            ),
            weight=1.8,
            skip_if_ref_context=True,
        ),
        _FieldRule(
            name="delivery_note_field",
            pattern=re.compile(
                r"\b(?:delivery\s+note|packing\s+slip|dispatch\s+note|waybill|challan)\b"
            ),
            weight=1.3,
            skip_if_ref_context=True,
        ),
        _FieldRule(
            name="received_qty",
            pattern=re.compile(
                r"\b(?:received\s+qty|qty\s+received|quantity\s+received|"
                r"received\s+quantity|rec(?:'d|d)?\s*qty|delivered\s+qty|"
                r"qty\s+delivered)\b"
            ),
            weight=2.0,
        ),
        _FieldRule(
            name="accepted_rejected_qty",
            pattern=re.compile(
                r"\b(?:accepted\s+qty|qty\s+accepted|rejected\s+qty|qty\s+rejected|"
                r"damaged\s+qty|short\s+qty|variance\s+qty)\b"
            ),
            weight=1.4,
        ),
        _FieldRule(
            name="warehouse",
            pattern=re.compile(
                r"\b(?:warehouse|receiving\s+bay|receiving\s+dock|receiving\s+location|"
                r"storage\s+location|store\s+room|stock\s+location|bin\s+location)\b"
            ),
            weight=1.5,
        ),
        _FieldRule(
            name="received_by",
            pattern=re.compile(
                r"\b(?:received\s+by|inspected\s+by|checked\s+by|verified\s+by|"
                r"receiver\s+name|receiver\s+signature|storekeeper)\b"
            ),
            weight=1.5,
        ),
        _FieldRule(
            name="delivery_received_date",
            pattern=re.compile(
                r"\b(?:delivery\s+date|date\s+received|received\s+date|receipt\s+date|"
                r"grn\s+date|goods\s+received\s+date)\b"
            ),
            weight=1.5,
        ),
        _FieldRule(
            name="condition_inspection",
            pattern=re.compile(
                r"\b(?:condition\s+of\s+goods|goods\s+condition|inspection\s+status|"
                r"quality\s+check|qc\s+status|received\s+in\s+good\s+order)\b"
            ),
            weight=1.4,
        ),
        _FieldRule(
            name="carrier_vehicle",
            pattern=re.compile(
                r"\b(?:carrier|driver\s+name|consignment)\b|"
                r"\b(?:vehicle|truck)\s*(?:(?:no|number)\b|no\.|#)"
            ),
            weight=1.0,
        ),
    ),
    DocumentType.SUPPLIER_INVOICE: (
        _FieldRule(
            name="invoice_number",
            pattern=re.compile(
                r"\b(?:tax\s+)?(?:invoice|inv\.?)\s*"
                r"(?:(?:no|number|num|id)\b|no\.|[#:])"
            ),
            weight=1.8,
            skip_if_ref_context=True,
        ),
        _FieldRule(
            name="invoice_date",
            pattern=re.compile(
                r"\b(?:invoice\s+date|inv\.?\s+date|billing\s+date|bill\s+date)\b"
            ),
            weight=1.5,
        ),
        _FieldRule(
            name="due_date",
            pattern=re.compile(
                r"\b(?:due\s+date|payment\s+due|pay\s+by|maturity\s+date)\b"
            ),
            weight=1.6,
        ),
        _FieldRule(
            name="payment_terms",
            pattern=re.compile(
                r"\b(?:payment\s+terms|credit\s+terms|net\s+\d+\s*days?|"
                r"terms\s*:\s*net)\b"
            ),
            weight=1.0,
        ),
        _FieldRule(
            name="bill_to",
            pattern=re.compile(r"\b(?:bill\s+to|billed\s+to|invoice\s+to|sold\s+to)\b"),
            weight=1.2,
        ),
        _FieldRule(
            name="subtotal",
            pattern=re.compile(
                r"\b(?:sub\s*-?\s*total|net\s+amount|taxable\s+amount|"
                r"total\s+before\s+tax)\b"
            ),
            weight=0.8,
        ),
        _FieldRule(
            name="vat_tax",
            pattern=re.compile(
                r"(?<!\w)(?:v\.?a\.?t\.?|gst|sales\s+tax|value\s+added\s+tax|"
                r"withholding\s+tax|wht|tax\s+amount|tax\s+id|tin)(?!\w)"
            ),
            weight=1.1,
        ),
        _FieldRule(
            name="amount_due",
            pattern=re.compile(
                r"\b(?:amount\s+due|balance\s+due|total\s+due|total\s+payable|"
                r"net\s+payable|amount\s+payable)\b"
            ),
            weight=1.8,
        ),
        _FieldRule(
            name="grand_total",
            pattern=re.compile(r"\b(?:grand\s+total|invoice\s+total|total\s+invoice)\b"),
            weight=0.7,
        ),
        _FieldRule(
            name="remit_to",
            pattern=re.compile(r"\b(?:remit\s+to|please\s+pay\s+to|make\s+payment\s+to)\b"),
            weight=0.8,
        ),
    ),
    DocumentType.BANK_TRANSFER_SLIP: (
        _FieldRule(
            name="transaction_ref",
            pattern=re.compile(
                r"\b(?:transaction|transfer)\s*"
                r"(?:(?:ref|reference|id|no|number)\b|no\.|#)|"
                r"\btx(?:n)?\s*(?:(?:ref|id|no)\b|no\.|#)|"
                r"\b(?:bank|payment)\s+ref(?:erence)?\b|"
                r"\butr(?:\s*(?:(?:no|number|ref)\b|no\.))?(?!\w)|"
                r"\btrace\s*(?:(?:no|number)\b|no\.|#)"
            ),
            weight=1.8,
        ),
        _FieldRule(
            name="swift_iban",
            pattern=re.compile(
                r"\b(?:swift(?:\s+code)?|bic(?:\s+code)?|iban|aba\s+routing|"
                r"sort\s+code|ifsc)\b|"
                r"\brouting\s*(?:(?:no|number)\b|no\.|#)"
            ),
            weight=1.5,
        ),
        _FieldRule(
            name="beneficiary",
            pattern=re.compile(
                r"\b(?:beneficiary(?:\s+name|\s+account|\s+bank)?|"
                r"payee(?:\s+name|\s+account)?|recipient\s+account)\b"
            ),
            weight=1.7,
        ),
        _FieldRule(
            name="transferred_amount",
            pattern=re.compile(
                r"\b(?:transferred\s+amount|transfer\s+amount|amount\s+transferred|"
                r"remittance\s+amount|payment\s+amount|amount\s+paid|paid\s+amount|"
                r"settlement\s+amount|debit\s+amount|credit\s+amount)\b"
            ),
            weight=1.9,
        ),
        _FieldRule(
            name="transfer_date",
            pattern=re.compile(
                r"\b(?:transfer\s+date|value\s+date|transaction\s+date|"
                r"payment\s+date|settlement\s+date|execution\s+date|"
                r"date\s+of\s+transfer)\b"
            ),
            weight=1.6,
        ),
        _FieldRule(
            name="bank_account",
            pattern=re.compile(
                r"\b(?:from\s+account|to\s+account|debit\s+account|credit\s+account|"
                r"source\s+account|destination\s+account)\b|"
                r"\b(?:account|a/c)\s*(?:(?:no|number)\b|no\.|#)"
            ),
            weight=1.2,
        ),
        _FieldRule(
            name="bank_name_branch",
            pattern=re.compile(
                r"\b(?:bank\s+name|issuing\s+bank|receiving\s+bank|remitting\s+bank|"
                r"correspondent\s+bank|bank\s+branch|branch\s+code)\b"
            ),
            weight=1.1,
        ),
        _FieldRule(
            name="transfer_status_fee",
            pattern=re.compile(
                r"\b(?:transfer\s+successful|payment\s+successful|"
                r"transaction\s+successful|completed\s+transfer|transfer\s+fee|"
                r"bank\s+fee|bank\s+charges|wire\s+fee|promptpay|bahtnet|"
                r"ach\s+transfer|sepa)\b"
            ),
            weight=1.4,
        ),
    ),
}


def _normalize_text(text: str) -> str:
    """Lowercase and collapse consecutive whitespace."""
    return " ".join(text.lower().split())


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _page1_top_quarter_y(blocks: list[OCRBlock]) -> float:
    """Determine the Y coordinate marking the bottom of the top 25% of page 1."""
    page1_blocks = [block for block in blocks if block.page == 1]
    if not page1_blocks:
        return 0.0

    explicit_heights = [
        block.page_height
        for block in page1_blocks
        if block.page_height is not None and block.page_height > 0
    ]
    if explicit_heights:
        return 0.25 * max(explicit_heights)

    min_top = min(block.bbox[1] for block in page1_blocks)
    max_bottom = max(block.bbox[1] + max(block.bbox[3], 0.0) for block in page1_blocks)

    if max_bottom <= 1.5:
        return 0.25
    if max_bottom > 800.0 or min_top <= 0.25 * max_bottom:
        return 0.25 * max_bottom
    return 0.25 * 800.0


def _line_center_y(line: list[OCRBlock]) -> float:
    return sum(block.bbox[1] + max(block.bbox[3], 0.0) / 2.0 for block in line) / len(
        line
    )


def _is_ref_context(text: str, start: int, end: int, check_title_suffix: bool) -> bool:
    """Return True if a match sits in a cross-reference or key-value label context."""
    prefix = text[:start].strip()
    suffix = text[end:].strip()

    if _REF_PREFIX_RE.search(prefix):
        return True
    if check_title_suffix and _TITLE_FIELD_SUFFIX_RE.match(suffix):
        return True
    if not check_title_suffix and _FIELD_REF_SUFFIX_RE.match(suffix):
        return True
    return False


def _score_title_candidates(
    candidates: list[tuple[str, bool, float]],
) -> dict[DocumentType, float]:
    """Compute the strongest non-reference title score per document type.

    Each candidate is ``(normalized_line_text, is_top_quarter_page1, avg_ocr_confidence)``.
    Evaluating visual lines preserves cross-reference context across horizontally
    adjacent blocks (for example ``["Purchase Order", ": PO-1001"]``), while taking
    the maximum title hit per document type avoids double-counting overlapping title
    patterns (e.g. ``tax invoice`` and ``invoice`` on the same header).
    """
    best_title: dict[DocumentType, float] = {
        doc_type: 0.0 for doc_type in _CLASSIFIABLE_TYPES
    }

    for text, is_top_quarter, _ in candidates:
        if not text:
            continue
        is_short_banner = len(text) <= 48

        for doc_type in _CLASSIFIABLE_TYPES:
            for rule in _TITLE_RULES[doc_type]:
                for match in rule.pattern.finditer(text):
                    if _is_ref_context(
                        text, match.start(), match.end(), check_title_suffix=True
                    ):
                        continue

                    if is_top_quarter:
                        weight = rule.top_weight if len(text) <= 100 else rule.body_weight
                    elif is_short_banner:
                        weight = rule.body_weight
                    else:
                        weight = rule.prose_weight

                    if weight > best_title[doc_type]:
                        best_title[doc_type] = weight
                    break

    return best_title


def _score_supporting_fields(
    lines_with_text: list[tuple[str, float]],
) -> dict[DocumentType, float]:
    """Score distinct supporting field keyword matches per document type."""
    scores: dict[DocumentType, float] = {doc_type: 0.0 for doc_type in _CLASSIFIABLE_TYPES}

    for doc_type in _CLASSIFIABLE_TYPES:
        matched_rules: set[str] = set()
        for text, _ in lines_with_text:
            if not text:
                continue
            for rule in _FIELD_RULES[doc_type]:
                if rule.name in matched_rules:
                    continue
                for match in rule.pattern.finditer(text):
                    if rule.skip_if_ref_context and _is_ref_context(
                        text, match.start(), match.end(), check_title_suffix=False
                    ):
                        continue
                    matched_rules.add(rule.name)
                    scores[doc_type] += rule.weight
                    break

    return scores


def classify_document(blocks: list[OCRBlock]) -> tuple[DocumentType, float, list[str]]:
    """Classify OCR blocks into a procurement/settlement DocumentType.

    Uses visual line grouping with elevated title weights in the top 25% of page 1
    and supporting field keyword scoring across the full document. Cross-reference
    mentions (such as ``PO Number: PO-1001`` or ``PO Ref: PO-1001`` on an invoice)
    are suppressed from title matching so they do not override the true document type.

    Returns:
        ``(document_type, confidence, review_reasons)`` where ``confidence`` is
        normalized to ``[0.0, 1.0]``.
    """
    if not blocks:
        return (
            DocumentType.UNKNOWN,
            0.0,
            ["No OCR blocks provided for document classification."],
        )

    lines = group_blocks_into_lines(blocks)
    if not lines:
        return (
            DocumentType.UNKNOWN,
            0.0,
            ["Document contains no non-empty OCR text for classification."],
        )

    top_quarter_y = _page1_top_quarter_y(blocks)

    title_candidates: list[tuple[str, bool, float]] = []
    lines_with_text: list[tuple[str, float]] = []
    ocr_confidences: list[float] = []

    for line in lines:
        raw_line = line_text(line)
        norm_line = _normalize_text(raw_line)
        if not norm_line:
            continue

        line_conf = sum(block.confidence for block in line) / len(line)
        ocr_confidences.append(line_conf)
        lines_with_text.append((norm_line, line_conf))

        is_page1 = line[0].page == 1
        is_line_top = is_page1 and (_line_center_y(line) <= top_quarter_y)
        title_candidates.append((norm_line, is_line_top, line_conf))

    title_scores = _score_title_candidates(title_candidates)
    field_scores = _score_supporting_fields(lines_with_text)

    total_scores: dict[DocumentType, float] = {
        doc_type: round(title_scores[doc_type] + field_scores[doc_type], 4)
        for doc_type in _CLASSIFIABLE_TYPES
    }

    ranked = sorted(
        total_scores.items(),
        key=lambda item: item[1],
        reverse=True,
    )
    best_type, best_score = ranked[0]
    second_type, second_score = ranked[1]

    if best_score <= 0.0:
        return (
            DocumentType.UNKNOWN,
            0.0,
            ["No recognizable document title or field keywords matched."],
        )

    if best_score < _MIN_CLASSIFICATION_SCORE:
        low_conf = round(
            _clamp(0.35 * (best_score / _MIN_CLASSIFICATION_SCORE), 0.0, 0.35),
            4,
        )
        return (
            DocumentType.UNKNOWN,
            low_conf,
            [
                f"Insufficient classification evidence: top candidate "
                f"{best_type.value} scored {best_score:.2f} "
                f"(minimum required: {_MIN_CLASSIFICATION_SCORE:.2f})."
            ],
        )

    margin = best_score - second_score
    margin_ratio = margin / best_score if best_score > 0.0 else 0.0

    if second_score > 0.0 and (
        margin < _MIN_SCORE_MARGIN or margin_ratio < _MIN_MARGIN_RATIO
    ):
        ambiguous_conf = round(_clamp(0.25 + 0.20 * margin_ratio, 0.0, 0.45), 4)
        return (
            DocumentType.UNKNOWN,
            ambiguous_conf,
            [
                f"Ambiguous document classification between {best_type.value} "
                f"({best_score:.2f}) and {second_type.value} ({second_score:.2f})."
            ],
        )

    strength = min(1.0, best_score / _FULL_STRENGTH_SCORE)
    avg_ocr_conf = (
        sum(ocr_confidences) / len(ocr_confidences) if ocr_confidences else 1.0
    )
    ocr_factor = 0.85 + 0.15 * _clamp(avg_ocr_conf)

    raw_confidence = (0.55 * strength + 0.45 * margin_ratio) * ocr_factor
    confidence = round(_clamp(raw_confidence, 0.0, 0.99), 4)

    review_reasons: list[str] = []
    if confidence < _LOW_CONFIDENCE_REVIEW_THRESHOLD:
        review_reasons.append(
            f"Low document classification confidence ({confidence:.2f}) for "
            f"{best_type.value}."
        )

    return best_type, confidence, review_reasons
