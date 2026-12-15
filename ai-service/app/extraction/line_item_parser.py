"""Line-item table parser for PO, GRN, and Supplier Invoice OCR blocks."""

from dataclasses import dataclass, field
import re
from typing import Optional, Union

from app.extraction.bbox_utils import (
    average_confidence,
    build_source_location,
    group_blocks_into_lines,
    line_text,
    make_extracted_field,
)
from app.schemas.extraction import (
    DocumentType,
    ExtractedField,
    ExtractedLineItem,
    OCRBlock,
)

_CANONICAL_COLUMNS = frozenset(
    {"description", "product_ref", "unit", "quantity", "unit_price", "line_total"}
)
_NUMERIC_COLUMNS = frozenset({"quantity", "unit_price", "line_total"})

_HEADER_ALIASES: dict[str, str] = {
    # Description column
    "description": "description",
    "item description": "description",
    "product description": "description",
    "goods description": "description",
    "service description": "description",
    "item": "description",
    "items": "description",
    "item name": "description",
    "product": "description",
    "product name": "description",
    "particulars": "description",
    "details": "description",
    "item details": "description",
    "material": "description",
    "merchandise": "description",
    "specification": "description",
    "specifications": "description",
    "desc": "description",
    "service": "description",
    "services": "description",
    "goods": "description",
    # Product reference / SKU column
    "sku": "product_ref",
    "code": "product_ref",
    "item code": "product_ref",
    "product code": "product_ref",
    "part no": "product_ref",
    "part #": "product_ref",
    "part number": "product_ref",
    "item no": "product_ref",
    "item #": "product_ref",
    "item number": "product_ref",
    "item ref": "product_ref",
    "product ref": "product_ref",
    "ref": "product_ref",
    "ref no": "product_ref",
    "reference": "product_ref",
    "model": "product_ref",
    "model no": "product_ref",
    "catalog no": "product_ref",
    "catalogue no": "product_ref",
    "article": "product_ref",
    "article no": "product_ref",
    "sku code": "product_ref",
    "sku/code": "product_ref",
    "part code": "product_ref",
    "material code": "product_ref",
    # Unit of measure column
    "unit": "unit",
    "units": "unit",
    "uom": "unit",
    "u/m": "unit",
    "unit of measure": "unit",
    "measure": "unit",
    "pkg": "unit",
    "pack": "unit",
    "packing": "unit",
    # Quantity column (generic)
    "qty": "quantity",
    "quantity": "quantity",
    "qnty": "quantity",
    "invoiced qty": "quantity",
    "billed qty": "quantity",
    "qty invoiced": "quantity",
    "qty billed": "quantity",
    "count": "quantity",
    # Quantity column (ordered vs received, resolved by document_type)
    "ordered": "quantity_ordered",
    "ordered qty": "quantity_ordered",
    "qty ordered": "quantity_ordered",
    "order qty": "quantity_ordered",
    "po qty": "quantity_ordered",
    "ordered quantity": "quantity_ordered",
    "received": "quantity_received",
    "received qty": "quantity_received",
    "qty received": "quantity_received",
    "rec qty": "quantity_received",
    "rcvd": "quantity_received",
    "rcvd qty": "quantity_received",
    "received quantity": "quantity_received",
    "delivered": "quantity_received",
    "delivered qty": "quantity_received",
    "qty delivered": "quantity_received",
    "delivered quantity": "quantity_received",
    "accepted": "quantity_received",
    "accepted qty": "quantity_received",
    "qty accepted": "quantity_received",
    "shipped": "quantity_received",
    "shipped qty": "quantity_received",
    "qty shipped": "quantity_received",
    # Unit price column
    "unit price": "unit_price",
    "unit cost": "unit_price",
    "unit rate": "unit_price",
    "rate": "unit_price",
    "price": "unit_price",
    "price/unit": "unit_price",
    "price per unit": "unit_price",
    "cost": "unit_price",
    "cost/unit": "unit_price",
    "cost per unit": "unit_price",
    "u/price": "unit_price",
    "u price": "unit_price",
    "unit amt": "unit_price",
    "unit amount": "unit_price",
    "list price": "unit_price",
    "net price": "unit_price",
    # Line total column
    "line total": "line_total",
    "total": "line_total",
    "total price": "line_total",
    "total amount": "line_total",
    "total cost": "line_total",
    "amount": "line_total",
    "amt": "line_total",
    "ext price": "line_total",
    "extended price": "line_total",
    "extended": "line_total",
    "ext amount": "line_total",
    "extended amount": "line_total",
    "net amount": "line_total",
    "net total": "line_total",
    "line amount": "line_total",
    "value": "line_total",
    "subtotal": "line_total",
    "sub total": "line_total",
    "sub-total": "line_total",
    "sum": "line_total",
    # Auxiliary/ignored table columns (captured spatially so values do not bleed)
    "#": "ignored",
    "no": "ignored",
    "sl": "ignored",
    "sl no": "ignored",
    "sr": "ignored",
    "sr no": "ignored",
    "sno": "ignored",
    "s no": "ignored",
    "s/n": "ignored",
    "line": "ignored",
    "line no": "ignored",
    "line #": "ignored",
    "seq": "ignored",
    "tax": "ignored",
    "tax %": "ignored",
    "tax rate": "ignored",
    "vat": "ignored",
    "vat %": "ignored",
    "gst": "ignored",
    "gst %": "ignored",
    "discount": "ignored",
    "disc": "ignored",
    "disc %": "ignored",
    "remarks": "ignored",
    "notes": "ignored",
    "status": "ignored",
    "condition": "ignored",
    "damaged": "ignored",
    "damaged qty": "ignored",
    "rejected": "ignored",
    "rejected qty": "ignored",
    "backorder": "ignored",
    "variance": "ignored",
}

_SUBHEADER_TOKENS = frozenset(
    {
        "qty",
        "quantity",
        "price",
        "amount",
        "amt",
        "total",
        "rate",
        "no",
        "code",
        "ref",
        "unit",
        "uom",
        "usd",
        "eur",
        "gbp",
        "thb",
        "lkr",
        "inr",
        "$",
        "€",
        "£",
    }
)

_CURRENCY_SYMBOLS = frozenset({"$", "€", "£", "¥", "₹", "฿"})
_CURRENCY_CODES = frozenset(
    {
        "usd",
        "eur",
        "gbp",
        "thb",
        "inr",
        "lkr",
        "aud",
        "cad",
        "sgd",
        "jpy",
        "cny",
        "myr",
        "rs",
        "rm",
        "chf",
        "nzd",
        "hkd",
    }
)

_UNIT_TOKENS = frozenset(
    {
        "pc",
        "pcs",
        "ea",
        "each",
        "unit",
        "units",
        "box",
        "boxes",
        "set",
        "sets",
        "kg",
        "kgs",
        "g",
        "gm",
        "gms",
        "lb",
        "lbs",
        "l",
        "ltr",
        "ltrs",
        "ml",
        "m",
        "mtr",
        "mtrs",
        "cm",
        "mm",
        "ft",
        "pack",
        "packs",
        "pkt",
        "pkts",
        "ctn",
        "ctns",
        "carton",
        "cartons",
        "nos",
        "no",
        "hr",
        "hrs",
        "hour",
        "hours",
        "day",
        "days",
        "roll",
        "rolls",
        "pair",
        "pairs",
        "ream",
        "reams",
        "lot",
        "lots",
        "bag",
        "bags",
        "bottle",
        "bottles",
        "can",
        "cans",
    }
)

_STOP_PREFIX_RE = re.compile(
    r"^(?:"
    r"sub\s*[-]?\s*total"
    r"|grand\s+total"
    r"|total\s+due"
    r"|total\s+amount"
    r"|amount\s+due"
    r"|balance\s+due"
    r"|invoice\s+total"
    r"|order\s+total"
    r"|po\s+total"
    r"|total\s+payable"
    r"|net\s+total"
    r"|total\s+qty"
    r"|total\s+quantity"
    r"|total\s+items"
    r"|total\s+units"
    r"|authorized\s+signature"
    r"|authorised\s+signature"
    r"|approved\s+by"
    r"|received\s+by"
    r"|checked\s+by"
    r"|prepared\s+by"
    r"|thank\s+you\b"
    r"|terms\s+and\s+conditions"
    r"|terms\s*&\s*conditions"
    r"|payment\s+terms"
    r"|payment\s+instructions"
    r"|bank\s+details"
    r"|notes?\s*[-:]"
    r"|remarks?\s*[-:]"
    r"|terms\s*[-:]"
    r"|signature\s*:?"
    r")\b",
    re.IGNORECASE,
)

_STOP_INLINE_SUMMARY_RE = re.compile(
    r"\b(?:"
    r"sub\s*[-]?\s*total"
    r"|grand\s+total"
    r"|total\s+due"
    r"|total\s+amount"
    r"|amount\s+due"
    r"|balance\s+due"
    r"|invoice\s+total"
    r"|order\s+total"
    r"|po\s+total"
    r"|total\s+payable"
    r"|net\s+total"
    r"|sales\s+tax"
    r"|withholding\s+tax"
    r"|vat"
    r"|gst"
    r")\b\s*[:\-–—=]?\s*(?:[$€£¥₹฿]|(?:usd|eur|gbp|cad|aud|inr|jpy|sgd|hkd|nzd|chf|thb)\b)?\s*\d[\d,.]*",
    re.IGNORECASE,
)

_STOP_EXACT_LABELS = frozenset(
    {
        "subtotal",
        "sub total",
        "sub-total",
        "tax",
        "sales tax",
        "vat",
        "gst",
        "withholding tax",
        "discount",
        "less discount",
        "shipping",
        "freight",
        "handling",
        "additional charges",
        "other charges",
        "grand total",
        "total",
        "total due",
        "total amount",
        "amount due",
        "balance due",
        "net total",
        "invoice total",
        "order total",
        "po total",
        "total payable",
        "total qty",
        "total quantity",
        "total items",
        "total units",
        "notes",
        "note",
        "remarks",
        "terms",
        "terms and conditions",
        "terms & conditions",
        "authorized signature",
        "authorised signature",
        "signature",
    }
)

_PAGE_FOOTER_RE = re.compile(r"^page\s+\d+(?:\s*(?:of|/)\s*\d+)?$", re.IGNORECASE)
_DECORATIVE_RE = re.compile(r"^[\s\-_=|+.*~•]+$")
_COLON_WITH_VALUE_RE = re.compile(r":\s*\S")
_HAS_DIGIT_RE = re.compile(r"\d")
_HAS_ALPHA_RE = re.compile(r"[A-Za-z]")
_QTY_WITH_UNIT_RE = re.compile(r"^(\d[\d,]*(?:\.\d+)?)\s*([A-Za-z]+)\.?$")

_PRICE_PATTERN = (
    r"(?:[$€£¥₹฿]\s*|(?:USD|EUR|GBP|THB|INR|LKR|AUD|CAD|SGD|RS\.?)\s+)?"
    r"\d[\d,]*(?:\.\d{1,4})?"
    r"(?:\s*(?:USD|EUR|GBP|THB|INR|LKR))?"
)
_FALLBACK_PRICED_ROW_RE = re.compile(
    r"^(?P<desc>.+?)\s+"
    r"(?P<qty>\d[\d,]*(?:\.\d+)?)"
    r"(?:\s+(?P<unit>pcs|pc|ea|each|units?|box(?:es)?|sets?|kgs?|g|ltrs?|l|m|packs?|nos|hrs?|days?))?"
    r"(?:\s*[@xX×]\s*|\s+)"
    r"(?P<unit_price>" + _PRICE_PATTERN + r")"
    r"(?:\s*=\s*|\s+)"
    r"(?P<line_total>" + _PRICE_PATTERN + r")$",
    re.IGNORECASE,
)


@dataclass
class _ColumnSpec:
    """Detected table column geometry derived from a table header row."""

    name: str
    x_min: float
    x_max: float
    x_center: float
    header_text: str


@dataclass
class _ParsedRow:
    """Intermediate mutable representation of a parsed table row."""

    page: int
    row_blocks: list[OCRBlock] = field(default_factory=list)
    col_blocks: dict[str, list[OCRBlock]] = field(default_factory=dict)
    values: dict[str, Union[str, float]] = field(default_factory=dict)
    raw_texts: dict[str, str] = field(default_factory=dict)


def _is_decorative(text: str) -> bool:
    stripped = text.strip()
    return not stripped or bool(_DECORATIVE_RE.match(stripped))


def _normalize_header_text(text: str) -> str:
    cleaned = re.sub(r"\([^)]*\)", "", text.lower())
    cleaned = cleaned.replace(".", "").replace(":", "").replace("*", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _is_currency_token(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if stripped in _CURRENCY_SYMBOLS:
        return True
    normalized = stripped.lower().rstrip(".")
    return normalized in _CURRENCY_CODES


def _is_unit_token(text: str) -> bool:
    normalized = text.strip().lower().rstrip(".")
    return normalized in _UNIT_TOKENS


def _parse_numeric(text: str, allow_unit_suffix: bool = False) -> Optional[float]:
    """Parse a numeric or currency string into a float, returning None if invalid."""
    raw = text.strip()
    if not raw:
        return None

    negative = False
    if raw.startswith("(") and raw.endswith(")"):
        negative = True
        raw = raw[1:-1].strip()

    # Strip leading sign
    if raw.startswith("-"):
        negative = not negative
        raw = raw[1:].strip()
    elif raw.startswith("+"):
        raw = raw[1:].strip()

    # Strip leading currency symbol or ISO code
    changed = True
    while changed and raw:
        changed = False
        for sym in _CURRENCY_SYMBOLS:
            if raw.startswith(sym):
                raw = raw[len(sym) :].strip()
                changed = True
            elif raw.endswith(sym):
                raw = raw[: -len(sym)].strip()
                changed = True
        lead_match = re.match(r"^([A-Za-z]{2,4})\.?\s+(.*)$", raw)
        if lead_match and lead_match.group(1).lower() in _CURRENCY_CODES:
            raw = lead_match.group(2).strip()
            changed = True
        trail_match = re.match(r"^(.*?)\s+([A-Za-z]{2,4})\.?$", raw)
        if trail_match and trail_match.group(2).lower() in _CURRENCY_CODES:
            raw = trail_match.group(1).strip()
            changed = True

    if raw.startswith("-"):
        negative = not negative
        raw = raw[1:].strip()

    if allow_unit_suffix:
        qty_unit_match = _QTY_WITH_UNIT_RE.match(raw)
        if qty_unit_match and qty_unit_match.group(2).lower() in _UNIT_TOKENS:
            raw = qty_unit_match.group(1)

    if not raw or not _HAS_DIGIT_RE.search(raw):
        return None

    # Disallow any leftover letters or unexpected characters
    if not re.fullmatch(r"\d[\d,.]*", raw):
        return None

    # Handle European vs standard thousand/decimal separators
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):
            # European: 1.050,00
            normalized = raw.replace(".", "").replace(",", ".")
        else:
            # Standard: 1,050.00
            normalized = raw.replace(",", "")
    elif "," in raw:
        parts = raw.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            normalized = raw.replace(",", ".")
        elif all(len(part) == 3 for part in parts[1:]):
            normalized = raw.replace(",", "")
        else:
            return None
    else:
        if raw.count(".") > 1:
            return None
        normalized = raw

    try:
        value = float(normalized)
    except ValueError:
        return None

    return -value if negative else value


def _is_numeric_like(text: str) -> bool:
    return _is_currency_token(text) or _parse_numeric(text, allow_unit_suffix=True) is not None


def _is_stop_line(line: list[OCRBlock]) -> bool:
    """Return True if a visual line marks the end of the line-item table."""
    text = line_text(line).strip()
    if not text:
        return False

    lower = text.lower()
    if _STOP_PREFIX_RE.match(lower) or _STOP_INLINE_SUMMARY_RE.search(lower):
        return True

    # Strip numeric amounts, percentages, currency symbols/codes, and punctuation
    # to check if the line consists only of a summary label + optional figure.
    stripped = re.sub(r"\([^)]*\)", " ", lower)
    stripped = re.sub(r"[$€£¥₹฿]", " ", stripped)
    stripped = re.sub(r"\b\d[\d,.]*%?\b", " ", stripped)
    stripped = re.sub(r"[:\-–—=/]+", " ", stripped)
    tokens = [
        tok for tok in stripped.split() if tok not in _CURRENCY_CODES
    ]
    cleaned_label = " ".join(tokens).strip()
    if cleaned_label in _STOP_EXACT_LABELS:
        return True

    return False


def _resolve_header_roles(
    matched: list[tuple[str, list[OCRBlock], str]],
    document_type: DocumentType,
) -> list[_ColumnSpec]:
    """Resolve ordered/received quantity and item/description collisions into ColumnSpecs."""
    roles = [role for role, _, _ in matched]
    has_plain_qty = "quantity" in roles
    has_ordered = "quantity_ordered" in roles
    has_received = "quantity_received" in roles

    # Check if both generic "item" and an explicit description header appear
    has_explicit_desc = any(
        role == "description" and norm_text not in ("item", "items")
        for role, _, norm_text in matched
    )
    has_product_ref = "product_ref" in roles

    resolved: list[_ColumnSpec] = []
    seen_canonical: set[str] = set()

    for role, col_blocks, norm_text in matched:
        final_role = role
        if role == "quantity_ordered":
            if has_plain_qty:
                final_role = "ignored"
            elif has_received and document_type != DocumentType.PURCHASE_ORDER:
                final_role = "ignored"
            else:
                final_role = "quantity"
        elif role == "quantity_received":
            if has_plain_qty:
                final_role = "ignored"
            elif has_ordered and document_type == DocumentType.PURCHASE_ORDER:
                final_role = "ignored"
            else:
                final_role = "quantity"
        elif role == "description" and norm_text in ("item", "items") and has_explicit_desc:
            if not has_product_ref:
                final_role = "product_ref"
                has_product_ref = True
            else:
                final_role = "ignored"

        if final_role in _CANONICAL_COLUMNS:
            if final_role in seen_canonical:
                final_role = "ignored"
            else:
                seen_canonical.add(final_role)

        x_min = min(b.bbox[0] for b in col_blocks)
        x_max = max(b.bbox[0] + max(b.bbox[2], 0.0) for b in col_blocks)
        resolved.append(
            _ColumnSpec(
                name=final_role,
                x_min=x_min,
                x_max=x_max,
                x_center=(x_min + x_max) / 2.0,
                header_text=line_text(col_blocks),
            )
        )

    resolved.sort(key=lambda col: col.x_center)
    return resolved


def _detect_header_columns(
    line: list[OCRBlock],
    document_type: DocumentType,
) -> Optional[list[_ColumnSpec]]:
    """Detect whether a visual line is a table header row and extract column geometry."""
    active_blocks = [b for b in line if not _is_decorative(b.text)]
    if len(active_blocks) < 2:
        return None

    # Reject metadata lines like "PO Number: PO-1001" or "Subtotal: $50,000.00"
    if any(_COLON_WITH_VALUE_RE.search(b.text) for b in active_blocks):
        return None

    matched: list[tuple[str, list[OCRBlock], str]] = []
    matched_block_count = 0
    idx = 0
    n = len(active_blocks)

    while idx < n:
        found = False
        # Try 3-word, 2-word, then 1-block header phrases
        for span in (3, 2, 1):
            if idx + span > n:
                continue
            window = active_blocks[idx : idx + span]
            if any(_HAS_DIGIT_RE.search(b.text) for b in window):
                continue

            if span > 1:
                gaps_ok = True
                for left_b, right_b in zip(window, window[1:]):
                    avg_h = (max(left_b.bbox[3], 0.0) + max(right_b.bbox[3], 0.0)) / 2.0
                    max_gap = max(10.0, 1.5 * (avg_h if avg_h > 0 else 12.0))
                    gap = right_b.bbox[0] - (left_b.bbox[0] + max(left_b.bbox[2], 0.0))
                    if gap > max_gap:
                        gaps_ok = False
                        break
                if not gaps_ok:
                    continue

            norm_text = _normalize_header_text(line_text(window))
            role = _HEADER_ALIASES.get(norm_text)
            if role is not None:
                matched.append((role, window, norm_text))
                matched_block_count += span
                idx += span
                found = True
                break

        if not found:
            idx += 1

    if not matched:
        return None

    columns = _resolve_header_roles(matched, document_type)
    canonical_count = sum(1 for col in columns if col.name in _CANONICAL_COLUMNS)
    unmatched_count = n - matched_block_count

    if canonical_count < 2:
        return None
    if matched_block_count < n * 0.5 or unmatched_count > 2:
        return None

    return columns


def _is_subheader_continuation(
    line: list[OCRBlock],
    header_line: list[OCRBlock],
) -> bool:
    """Detect a second line of a stacked table header (e.g. 'Qty' or '(USD)' under column)."""
    active = [b for b in line if not _is_decorative(b.text)]
    if not active:
        return False
    if any(_HAS_DIGIT_RE.search(b.text) for b in active):
        return False

    header_bottom = max(b.bbox[1] + max(b.bbox[3], 0.0) for b in header_line)
    header_avg_h = sum(max(b.bbox[3], 12.0) for b in header_line) / len(header_line)
    line_top = min(b.bbox[1] for b in active)
    if line_top - header_bottom > max(20.0, 2.0 * header_avg_h):
        return False

    for block in active:
        norm = _normalize_header_text(block.text)
        raw_clean = block.text.strip().strip("()").lower()
        if norm not in _SUBHEADER_TOKENS and raw_clean not in _SUBHEADER_TOKENS:
            return False

    return True


def _assign_block_to_column(
    block: OCRBlock,
    columns: list[_ColumnSpec],
) -> _ColumnSpec:
    """Assign an OCR block to its overlapping or spatially nearest table column."""
    b_x1 = block.bbox[0]
    b_x2 = block.bbox[0] + max(block.bbox[2], 0.0)
    b_cx = (b_x1 + b_x2) / 2.0

    is_currency = _is_currency_token(block.text)
    is_num = _is_numeric_like(block.text)
    is_unit = _is_unit_token(block.text)

    # 1. Check horizontal overlap with header column spans
    overlapping: list[tuple[float, _ColumnSpec]] = []
    for col in columns:
        overlap = min(b_x2, col.x_max) - max(b_x1, col.x_min)
        if overlap > 0:
            overlapping.append((overlap, col))

    if overlapping:
        # If a wide non-numeric block overlaps description and brushes a numeric column,
        # prefer description.
        if not is_num:
            for overlap, col in overlapping:
                if col.name == "description" and overlap > 0:
                    return col

        def _overlap_score(item: tuple[float, _ColumnSpec]) -> tuple[int, float, float]:
            overlap_w, col = item
            if col.name in _NUMERIC_COLUMNS:
                compat = 1 if is_num else 0
            elif col.name == "ignored":
                compat = 1
            else:
                compat = 0 if is_currency else 1
            return (compat, overlap_w, -abs(b_cx - col.x_center))

        best_col = max(overlapping, key=_overlap_score)[1]

        # Guard against a long description word extending slightly into a numeric column
        if best_col.name in _NUMERIC_COLUMNS and not is_num:
            desc_cols = [c for c in columns if c.name == "description" and c.x_center < best_col.x_center]
            if desc_cols:
                return desc_cols[-1]

        return best_col

    # 2. No direct overlap: find nearest left and right neighbor columns
    left_col: Optional[_ColumnSpec] = None
    right_col: Optional[_ColumnSpec] = None
    for col in columns:
        if col.x_max <= b_x1:
            left_col = col
        elif col.x_min >= b_x2 and right_col is None:
            right_col = col

    if left_col is None:
        return right_col if right_col is not None else columns[0]
    if right_col is None:
        return left_col

    dist_left = b_x1 - left_col.x_max
    dist_right = right_col.x_min - b_x2

    if is_currency:
        if right_col.name in _NUMERIC_COLUMNS:
            return right_col
        if left_col.name in _NUMERIC_COLUMNS:
            return left_col

    if not is_num:
        if left_col.name == "description" and right_col.name in _NUMERIC_COLUMNS:
            return left_col
        if left_col.name == "description" and right_col.name == "unit":
            if is_unit and dist_right <= dist_left:
                return right_col
            return left_col
        if left_col.name in _NUMERIC_COLUMNS and right_col.name == "description":
            return right_col
    else:
        if right_col.name in _NUMERIC_COLUMNS and left_col.name not in _NUMERIC_COLUMNS:
            if dist_right <= dist_left or dist_right <= 45.0:
                return right_col
            return left_col
        if left_col.name in _NUMERIC_COLUMNS and right_col.name not in _NUMERIC_COLUMNS:
            if dist_left <= dist_right or dist_left <= 30.0:
                return left_col
            return right_col

    return left_col if dist_left <= dist_right else right_col


def _can_merge_continuation(
    prev_row: _ParsedRow,
    line: list[OCRBlock],
    col_buckets: dict[str, list[OCRBlock]],
    parsed_values: dict[str, Union[str, float]],
) -> bool:
    """Return True if this line is a wrapped continuation of the previous item's description."""
    if not line or line[0].page != prev_row.page:
        return False
    if "description" not in col_buckets or not col_buckets["description"]:
        return False

    # Must have NO other canonical columns and NO numeric values
    other_cols = set(col_buckets.keys()) - {"description", "ignored"}
    if other_cols:
        return False
    if any(col in parsed_values for col in _NUMERIC_COLUMNS):
        return False

    cont_text = line_text(col_buckets["description"]).strip()
    if not cont_text or _PAGE_FOOTER_RE.match(cont_text):
        return False
    if not _HAS_ALPHA_RE.search(cont_text):
        return False

    # Ensure vertical proximity so distant page footers do not merge
    prev_bottom = max(b.bbox[1] + max(b.bbox[3], 0.0) for b in prev_row.row_blocks)
    prev_avg_h = sum(max(b.bbox[3], 12.0) for b in prev_row.row_blocks) / len(prev_row.row_blocks)
    curr_top = min(b.bbox[1] for b in line)
    if curr_top - prev_bottom > max(35.0, 3.0 * prev_avg_h):
        return False

    return True


def _finalize_rows(parsed_rows: list[_ParsedRow]) -> list[ExtractedLineItem]:
    """Convert intermediate parsed rows into 1-indexed ExtractedLineItem models."""
    items: list[ExtractedLineItem] = []

    for row_index, row in enumerate(parsed_rows, start=1):
        fields: dict[str, Optional[ExtractedField]] = {}
        populated: list[ExtractedField] = []

        for col_name in (
            "description",
            "product_ref",
            "unit",
            "quantity",
            "unit_price",
            "line_total",
        ):
            if col_name in row.values and col_name in row.col_blocks and row.col_blocks[col_name]:
                extracted = make_extracted_field(
                    value=row.values[col_name],
                    blocks=row.col_blocks[col_name],
                    raw_text=row.raw_texts.get(col_name),
                )
                fields[col_name] = extracted
                populated.append(extracted)
            else:
                fields[col_name] = None

        if populated:
            row_conf = round(sum(f.confidence for f in populated) / len(populated), 4)
        else:
            row_conf = average_confidence(row.row_blocks)

        items.append(
            ExtractedLineItem(
                row_index=row_index,
                description=fields["description"],
                product_ref=fields["product_ref"],
                unit=fields["unit"],
                quantity=fields["quantity"],
                unit_price=fields["unit_price"],
                line_total=fields["line_total"],
                row_confidence=row_conf,
                source=build_source_location(row.row_blocks),
            )
        )

    return items


def _extract_table_rows(
    lines: list[list[OCRBlock]],
    document_type: DocumentType,
) -> tuple[bool, list[ExtractedLineItem]]:
    """Detect table header(s) and parse aligned line-item rows below them."""
    header_found = False
    columns: Optional[list[_ColumnSpec]] = None
    in_table = False
    parsed_rows: list[_ParsedRow] = []

    idx = 0
    total_lines = len(lines)

    while idx < total_lines:
        line = lines[idx]
        active_blocks = [b for b in line if not _is_decorative(b.text)]
        if not active_blocks:
            idx += 1
            continue

        # Check for a table header row (initial or repeated on a subsequent page)
        detected = _detect_header_columns(active_blocks, document_type)
        if detected is not None:
            header_found = True
            columns = detected
            in_table = True
            # Skip optional stacked sub-header row immediately underneath
            if idx + 1 < total_lines and _is_subheader_continuation(lines[idx + 1], active_blocks):
                idx += 2
            else:
                idx += 1
            continue

        if not in_table or columns is None:
            idx += 1
            continue

        if _is_stop_line(active_blocks):
            in_table = False
            idx += 1
            continue

        # Assign blocks to columns
        col_buckets: dict[str, list[OCRBlock]] = {}
        for block in active_blocks:
            col = _assign_block_to_column(block, columns)
            col_buckets.setdefault(col.name, []).append(block)

        # Parse cell values
        parsed_values: dict[str, Union[str, float]] = {}
        for col_name, col_blocks in col_buckets.items():
            if col_name == "ignored":
                continue
            cell_text = line_text(col_blocks).strip()
            if not cell_text:
                continue
            if col_name in _NUMERIC_COLUMNS:
                num_val = _parse_numeric(
                    cell_text,
                    allow_unit_suffix=(col_name == "quantity"),
                )
                if num_val is not None:
                    parsed_values[col_name] = num_val
            else:
                parsed_values[col_name] = cell_text

        # Multi-line description continuation check
        if parsed_rows and _can_merge_continuation(
            parsed_rows[-1], active_blocks, col_buckets, parsed_values
        ):
            prev = parsed_rows[-1]
            cont_blocks = col_buckets["description"]
            cont_text = str(parsed_values["description"])
            existing_desc = str(prev.values.get("description", "")).strip()
            prev.values["description"] = (
                f"{existing_desc} {cont_text}".strip() if existing_desc else cont_text
            )
            prev.col_blocks.setdefault("description", []).extend(cont_blocks)
            prev.row_blocks.extend(active_blocks)
            idx += 1
            continue

        # Validate whether this line is a genuine line item row:
        # Must have at least one numeric field (quantity, unit_price, or line_total)
        # AND either a text identifier (description/product_ref) or >= 2 numeric fields.
        numeric_present = [c for c in _NUMERIC_COLUMNS if c in parsed_values]
        has_text_id = "description" in parsed_values or "product_ref" in parsed_values

        if numeric_present and (has_text_id or len(numeric_present) >= 2):
            # Include all blocks belonging to canonical columns (and row_blocks covering the row)
            parsed_rows.append(
                _ParsedRow(
                    page=active_blocks[0].page,
                    row_blocks=list(active_blocks),
                    col_blocks={
                        k: list(v)
                        for k, v in col_buckets.items()
                        if k in parsed_values
                    },
                    values=parsed_values,
                )
            )

        idx += 1

    return header_found, _finalize_rows(parsed_rows)


def _group_fallback_tokens(
    blocks: list[OCRBlock],
) -> list[tuple[str, list[OCRBlock]]]:
    """Group adjacent currency-symbol + number blocks into logical tokens."""
    tokens: list[tuple[str, list[OCRBlock]]] = []
    idx = 0
    n = len(blocks)
    while idx < n:
        blk = blocks[idx]
        if (
            _is_currency_token(blk.text)
            and idx + 1 < n
            and _parse_numeric(blocks[idx + 1].text) is not None
        ):
            merged_blocks = [blk, blocks[idx + 1]]
            tokens.append((line_text(merged_blocks), merged_blocks))
            idx += 2
        else:
            tokens.append((blk.text.strip(), [blk]))
            idx += 1
    return tokens


def _parse_fallback_multi_block_line(
    active_blocks: list[OCRBlock],
) -> Optional[_ParsedRow]:
    """Parse a headerless multi-block row matching '<description> <qty> [unit] <unit_price> <line_total>'."""
    tokens = _group_fallback_tokens(active_blocks)
    # Remove decorative separator tokens like '@', 'x', '='
    cleaned: list[tuple[str, list[OCRBlock]]] = [
        (txt, blks) for txt, blks in tokens if txt.lower() not in {"@", "x", "×", "="}
    ]
    if len(cleaned) < 4:
        return None

    # Last two tokens must be unit_price and line_total
    total_text, total_blocks = cleaned[-1]
    price_text, price_blocks = cleaned[-2]
    total_val = _parse_numeric(total_text)
    price_val = _parse_numeric(price_text)
    if total_val is None or price_val is None or price_val < 0 or total_val < 0:
        return None

    # Token before unit_price may be an optional unit, preceded by quantity
    unit_text: Optional[str] = None
    unit_blocks: list[OCRBlock] = []
    qty_idx = len(cleaned) - 3

    if qty_idx >= 1 and _is_unit_token(cleaned[qty_idx][0]):
        unit_text, unit_blocks = cleaned[qty_idx]
        qty_idx -= 1

    if qty_idx < 1:
        return None

    qty_text, qty_blocks = cleaned[qty_idx]
    qty_val = _parse_numeric(qty_text, allow_unit_suffix=True)
    if qty_val is None or qty_val <= 0:
        return None

    desc_tokens = cleaned[:qty_idx]
    desc_blocks = [blk for _, blks in desc_tokens for blk in blks]
    desc_text = line_text(desc_blocks).strip()
    if not desc_text or not _HAS_ALPHA_RE.search(desc_text):
        return None
    if _COLON_WITH_VALUE_RE.search(desc_text):
        return None

    col_blocks: dict[str, list[OCRBlock]] = {
        "description": desc_blocks,
        "quantity": qty_blocks,
        "unit_price": price_blocks,
        "line_total": total_blocks,
    }
    values: dict[str, Union[str, float]] = {
        "description": desc_text,
        "quantity": qty_val,
        "unit_price": price_val,
        "line_total": total_val,
    }
    if unit_text and unit_blocks:
        col_blocks["unit"] = unit_blocks
        values["unit"] = unit_text

    return _ParsedRow(
        page=active_blocks[0].page,
        row_blocks=list(active_blocks),
        col_blocks=col_blocks,
        values=values,
    )


def _parse_fallback_regex_line(
    active_blocks: list[OCRBlock],
) -> Optional[_ParsedRow]:
    """Parse a headerless row using regex over the full line text."""
    full_text = line_text(active_blocks).strip()
    if not full_text or _COLON_WITH_VALUE_RE.search(full_text):
        return None

    match = _FALLBACK_PRICED_ROW_RE.match(full_text)
    if not match:
        return None

    desc = match.group("desc").strip()
    if not desc or not _HAS_ALPHA_RE.search(desc):
        return None

    qty_raw = match.group("qty").strip()
    unit_raw = match.group("unit")
    price_raw = match.group("unit_price").strip()
    total_raw = match.group("line_total").strip()

    qty_val = _parse_numeric(qty_raw)
    price_val = _parse_numeric(price_raw)
    total_val = _parse_numeric(total_raw)
    if qty_val is None or price_val is None or total_val is None:
        return None
    if qty_val <= 0 or price_val < 0 or total_val < 0:
        return None

    col_blocks: dict[str, list[OCRBlock]] = {
        "description": list(active_blocks),
        "quantity": list(active_blocks),
        "unit_price": list(active_blocks),
        "line_total": list(active_blocks),
    }
    values: dict[str, Union[str, float]] = {
        "description": desc,
        "quantity": qty_val,
        "unit_price": price_val,
        "line_total": total_val,
    }
    raw_texts: dict[str, str] = {
        "description": desc,
        "quantity": qty_raw,
        "unit_price": price_raw,
        "line_total": total_raw,
    }
    if unit_raw:
        unit_clean = unit_raw.strip()
        col_blocks["unit"] = list(active_blocks)
        values["unit"] = unit_clean
        raw_texts["unit"] = unit_clean

    return _ParsedRow(
        page=active_blocks[0].page,
        row_blocks=list(active_blocks),
        col_blocks=col_blocks,
        values=values,
        raw_texts=raw_texts,
    )


def _extract_fallback_rows(lines: list[list[OCRBlock]]) -> list[ExtractedLineItem]:
    """Fallback parser for headerless tables matching '<description> <qty> <unit_price> <line_total>'."""
    parsed_rows: list[_ParsedRow] = []

    for line in lines:
        active_blocks = [b for b in line if not _is_decorative(b.text)]
        if not active_blocks:
            continue

        if _is_stop_line(active_blocks):
            if parsed_rows:
                break
            continue

        row = _parse_fallback_multi_block_line(active_blocks)
        if row is None:
            row = _parse_fallback_regex_line(active_blocks)

        if row is not None:
            parsed_rows.append(row)
        elif parsed_rows:
            # Support multi-line description continuation in fallback mode
            prev = parsed_rows[-1]
            if (
                active_blocks[0].page == prev.page
                and all(not _is_numeric_like(b.text) for b in active_blocks)
                and not _COLON_WITH_VALUE_RE.search(line_text(active_blocks))
            ):
                cont_text = line_text(active_blocks).strip()
                prev_bottom = max(
                    b.bbox[1] + max(b.bbox[3], 0.0) for b in prev.row_blocks
                )
                prev_avg_h = sum(
                    max(b.bbox[3], 12.0) for b in prev.row_blocks
                ) / len(prev.row_blocks)
                curr_top = min(b.bbox[1] for b in active_blocks)
                if (
                    cont_text
                    and _HAS_ALPHA_RE.search(cont_text)
                    and not _PAGE_FOOTER_RE.match(cont_text)
                    and curr_top - prev_bottom <= max(35.0, 3.0 * prev_avg_h)
                ):
                    prev_desc = str(prev.values.get("description", "")).strip()
                    merged_desc = f"{prev_desc} {cont_text}".strip()
                    prev.values["description"] = merged_desc
                    if "description" in prev.raw_texts:
                        prev.raw_texts["description"] = merged_desc
                    prev.col_blocks.setdefault("description", []).extend(active_blocks)
                    prev.row_blocks.extend(active_blocks)

    return _finalize_rows(parsed_rows)


def extract_line_items(
    blocks: list[OCRBlock],
    document_type: DocumentType,
) -> list[ExtractedLineItem]:
    """Extract structured tabular line items with per-cell and full-row bounding boxes."""
    if document_type == DocumentType.BANK_TRANSFER_SLIP or not blocks:
        return []

    lines = group_blocks_into_lines(blocks)
    if not lines:
        return []

    header_found, items = _extract_table_rows(lines, document_type)
    if header_found and items:
        return items

    # Fall back to pattern-based line extraction when no table header row was detected
    if not header_found:
        return _extract_fallback_rows(lines)

    return items
