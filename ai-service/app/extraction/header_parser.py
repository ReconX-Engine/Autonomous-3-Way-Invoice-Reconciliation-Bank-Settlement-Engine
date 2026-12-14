"""Header, reference, date, monetary total, and banking field extraction from OCR blocks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import re
from statistics import median
from typing import Callable, Optional, Union

from app.extraction.bbox_utils import (
    average_confidence,
    group_blocks_into_lines,
    line_text,
    make_extracted_field,
)
from app.schemas.extraction import (
    DocumentType,
    ExtractedField,
    ExtractedHeaders,
    OCRBlock,
)

# ---------------------------------------------------------------------------
# Constants & Normalization Tables
# ---------------------------------------------------------------------------

_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_CURRENCY_MAP: dict[str, str] = {
    "$": "USD",
    "us$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "rs.": "LKR",
    "rs": "LKR",
    "lkr": "LKR",
    "slr": "LKR",
    "slrs": "LKR",
    "₹": "INR",
    "inr": "INR",
    "฿": "THB",
    "thb": "THB",
    "baht": "THB",
    "¥": "JPY",
    "jpy": "JPY",
    "cny": "CNY",
    "rmb": "CNY",
    "a$": "AUD",
    "au$": "AUD",
    "aud": "AUD",
    "c$": "CAD",
    "ca$": "CAD",
    "cad": "CAD",
    "s$": "SGD",
    "sg$": "SGD",
    "sgd": "SGD",
    "hk$": "HKD",
    "hkd": "HKD",
    "nz$": "NZD",
    "nzd": "NZD",
    "chf": "CHF",
    "aed": "AED",
    "myr": "MYR",
}

_CURRENCY_TOKEN_RE = re.compile(
    r"(?<![A-Za-z])"
    r"(US\$|AU\$|CA\$|SG\$|HK\$|NZ\$|A\$|C\$|S\$|Rs\.?|SLRs?|"
    r"USD|EUR|GBP|LKR|INR|THB|JPY|CNY|RMB|AUD|CAD|SGD|HKD|NZD|CHF|AED|MYR|"
    r"[$€£₹฿¥])"
    r"(?![A-Za-z])",
    re.IGNORECASE,
)

# Document titles excluded from supplier fallback and bank name fallback
_DOCUMENT_TITLE_RE = re.compile(
    r"^(?:"
    r"(?:tax\s+|commercial\s+|proforma\s+|supplier\s+|vat\s+|sales\s+)?invoice|"
    r"purchase\s+order|p\.?\s*o\.?|"
    r"goods\s+received\s+note|goods\s+receipt\s+note|goods\s+receipt|grn|"
    r"delivery\s+(?:note|order|receipt)|"
    r"(?:bank\s+|wire\s+|fund(?:s)?\s+|electronic\s+)?transfer\s+(?:slip|receipt|advice|confirmation)|"
    r"payment\s+(?:slip|receipt|advice|voucher|confirmation)|"
    r"remittance\s+advice|official\s+receipt|"
    r"original|duplicate|copy|customer\s+copy|bank\s+copy|"
    r"page\s+\d+(?:\s+of\s+\d+)?"
    r")[\s:.\-#]*$",
    re.IGNORECASE,
)

_BUYER_SECTION_RE = re.compile(
    r"^(?:bill\s+to|billed\s+to|ship\s+to|shipped\s+to|sold\s+to|deliver\s+to|"
    r"invoice\s+to|buyer(?:\s+details|\s+info(?:rmation)?)?|"
    r"customer(?:\s+details|\s+info(?:rmation)?)?|client|consignee)\b",
    re.IGNORECASE,
)

_TABLE_HEADER_KEYWORDS = (
    "description",
    "item",
    "qty",
    "quantity",
    "unit price",
    "rate",
    "uom",
    "sku",
    "product",
    "line total",
    "part no",
)

# Any known label prefix used to stop value absorption across columns or multi-pair lines
_KNOWN_LABEL_STOP_RE = re.compile(
    r"(?:"
    r"supplier(?:\s+(?:name|address|tax\s*id|vat|code|ref))?|"
    r"vendor(?:\s+(?:name|address|tax\s*id|vat|code|ref))?|"
    r"seller(?:\s+(?:name|address))?|"
    r"tax\s*(?:id|no\.?|number|reg(?:istration)?(?:\s*no\.?)?|amount)|"
    r"vat\s*(?:no\.?|number|id|reg(?:istration)?(?:\s*no\.?)?|amount)|"
    r"gst(?:in|\s*(?:no\.?|number|amount))?|"
    r"tin(?:\s*no\.?)?|"
    r"(?:tax\s+)?inv(?:oice)?\s*(?:no\.?|number|ref(?:erence)?|date|#|total)|"
    r"(?:purchase\s+order|p\.?\s*o\.?)\s*(?:no\.?|number|ref(?:erence)?|date|#|total)|"
    r"(?:goods\s+received\s+note|goods\s+receipt|grn)\s*(?:no\.?|number|ref(?:erence)?|date|#)|"
    r"(?:order|document|doc|bill|slip|receipt|delivery\s+note)\s*(?:no\.?|number|ref(?:erence)?|date|#)|"
    r"(?:transfer|transaction|txn|payment|wire|bank|ft|utr)\s*(?:ref(?:erence)?|no\.?|number|id|date|amount)|"
    r"ref(?:erence)?\s*(?:no\.?|number|#)|"
    r"(?:due|payment\s+due|delivery|expected\s+delivery|received|receipt|issue|value|settlement|remittance)\s+date|"
    r"date|"
    r"currency|curr\.?|ccy|"
    r"sub[\s-]*total|grand\s+total|total\s+(?:amount|due|payable|tax|discount)|"
    r"amount\s+(?:due|payable|transferred|paid)|balance\s+due|"
    r"discount(?:\s+amount)?|shipping(?:\s+(?:&|and)\s+handling|\s+charges?|\s+fee)?|"
    r"freight(?:\s+charges?)?|additional\s+charges?|other\s+charges?|handling(?:\s+charges?|\s+fee)?|"
    r"beneficiary(?:\s+(?:name|bank|account(?:\s*(?:no\.?|number))?|a/c))?|"
    r"payee(?:\s+(?:name|bank))?|"
    r"(?:receiving|destination|issuing)?\s*bank(?:\s+name)?|"
    r"(?:credit|to|bank)?\s*(?:account|acct|acc|a/c)\s*(?:no\.?|number|#)?|iban|"
    r"bill\s+to|ship\s+to|sold\s+to|deliver\s+to|buyer|customer|"
    r"tel(?:ephone)?|phone|fax|email|web(?:site)?|remarks|narration|purpose|payment\s+terms|terms"
    r")\s*(?:[:#]|(?=\s|$))",
    re.IGNORECASE,
)

# Stricter regex for checking whether a block itself starts with a field label
_BLOCK_STARTS_WITH_LABEL_RE = re.compile(
    r"^\s*(?:"
    r"supplier(?:\s+(?:name|address|tax\s*id|vat|code|ref))?|"
    r"vendor(?:\s+(?:name|address|tax\s*id|vat|code|ref))?|"
    r"seller(?:\s+(?:name|address))?|"
    r"tax\s*(?:id|no\.?|number|reg(?:istration)?(?:\s*no\.?)?|amount)|"
    r"vat\s*(?:no\.?|number|id|reg(?:istration)?(?:\s*no\.?)?|amount|\s*\d+%)|"
    r"gst(?:in|\s*(?:no\.?|number|amount|\d+%))?|"
    r"tin(?:\s*no\.?)?|"
    r"(?:tax\s+)?inv(?:oice)?\s*(?:no\.?|number|ref(?:erence)?|date|#|total)|"
    r"(?:purchase\s+order|p\.?\s*o\.?)\s*(?:no\.?|number|ref(?:erence)?|date|#|total)|"
    r"(?:goods\s+received\s+note|goods\s+receipt|grn)\s*(?:no\.?|number|ref(?:erence)?|date|#)|"
    r"(?:order|document|doc|bill|slip|receipt|delivery\s+note)\s*(?:no\.?|number|ref(?:erence)?|date|#)|"
    r"(?:transfer|transaction|txn|payment|wire|bank|ft|utr)\s*(?:ref(?:erence)?|no\.?|number|id|date|amount)|"
    r"ref(?:erence)?\s*(?:no\.?|number|#)|"
    r"(?:due|payment\s+due|delivery|expected\s+delivery|received|receipt|issue|value|settlement|remittance)\s+date|"
    r"date(?:\s+of\s+\w+)?|"
    r"currency|curr\.?|ccy|"
    r"sub[\s-]*total|grand\s+total|total\s+(?:amount|due|payable|tax|discount)|"
    r"amount\s+(?:due|payable|transferred|paid)|balance\s+due|"
    r"discount(?:\s+amount)?|shipping(?:\s+(?:&|and)\s+handling|\s+charges?|\s+fee)?|"
    r"freight(?:\s+charges?)?|additional\s+charges?|other\s+charges?|handling(?:\s+charges?|\s+fee)?|"
    r"beneficiary(?:\s+(?:name|bank|account(?:\s*(?:no\.?|number))?|a/c))?|"
    r"payee(?:\s+(?:name|bank))?|"
    r"(?:receiving|destination|issuing)\s+bank(?:\s+name)?|bank\s+name|"
    r"(?:credit|to|bank)?\s*(?:account|acct|acc|a/c)\s*(?:no\.?|number|#)|iban|"
    r"bill\s+to|ship\s+to|sold\s+to|deliver\s+to|buyer|customer|"
    r"tel(?:ephone)?|phone|fax|email|web(?:site)?|remarks|narration|purpose|payment\s+terms"
    r")\b",
    re.IGNORECASE,
)

_CONTACT_LINE_RE = re.compile(
    r"^\s*(?:tel(?:ephone)?|phone|mob(?:ile)?|fax|e-?mail|web(?:site)?|www\.|https?://)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Internal Data Structures
# ---------------------------------------------------------------------------


@dataclass
class _LineMeta:
    """Visual line paired with its page geometry and block character spans."""

    index: int
    page: int
    blocks: list[OCRBlock]
    text: str
    spans: list[tuple[int, int, OCRBlock]]
    y_top: float
    y_bottom: float
    height: float
    is_table_header: bool


@dataclass
class _Candidate:
    """Ranked extraction candidate for a single ExtractedHeaders field."""

    priority: int
    strategy_rank: int  # 3=inline, 2=right-of-label, 1=below-label, 0=fallback
    page: int
    y: float
    field: ExtractedField
    prefer_bottom: bool = False

    def sort_key(self) -> tuple[int, int, float, float]:
        if self.prefer_bottom:
            return (self.priority, self.strategy_rank, float(self.page), self.y)
        return (self.priority, self.strategy_rank, float(-self.page), -self.y)


@dataclass(frozen=True)
class _FieldSpec:
    """Declarative extraction specification for a single header field."""

    field_name: str
    patterns: tuple[tuple[str, int], ...]  # (regex_pattern_for_label, priority)
    kind: str  # "text", "ref", "date", "amount", "discount", "currency", "tax_id", "account"
    prefer_bottom: bool = False
    allow_percentage_in_label: bool = False
    require_delimiter_for_inline: bool = False


# ---------------------------------------------------------------------------
# Geometry & Line Helpers
# ---------------------------------------------------------------------------


def _block_x0(block: OCRBlock) -> float:
    return float(block.bbox[0])


def _block_y0(block: OCRBlock) -> float:
    return float(block.bbox[1])


def _block_x1(block: OCRBlock) -> float:
    return float(block.bbox[0] + max(block.bbox[2], 0.0))


def _block_y1(block: OCRBlock) -> float:
    return float(block.bbox[1] + max(block.bbox[3], 0.0))


def _block_h(block: OCRBlock) -> float:
    return float(max(block.bbox[3], 1.0))


def _is_table_header_line(blocks: list[OCRBlock]) -> bool:
    joined = line_text(blocks).lower()
    hits = sum(1 for kw in _TABLE_HEADER_KEYWORDS if re.search(rf"\b{re.escape(kw)}\b", joined))
    if hits >= 2:
        return True
    if hits >= 1 and re.search(r"\b(?:total|amount|price)\b", joined):
        return True
    return False


def _build_line_metas(blocks: list[OCRBlock]) -> list[_LineMeta]:
    visual_lines = group_blocks_into_lines(blocks)
    metas: list[_LineMeta] = []

    for idx, line_blocks in enumerate(visual_lines):
        if not line_blocks:
            continue
        parts: list[str] = []
        spans: list[tuple[int, int, OCRBlock]] = []
        cursor = 0
        for block in line_blocks:
            snippet = block.text.strip()
            if not snippet:
                continue
            if parts:
                parts.append(" ")
                cursor += 1
            start = cursor
            parts.append(snippet)
            cursor += len(snippet)
            spans.append((start, cursor, block))

        if not spans:
            continue

        y_top = min(_block_y0(b) for b in line_blocks)
        y_bottom = max(_block_y1(b) for b in line_blocks)
        metas.append(
            _LineMeta(
                index=idx,
                page=line_blocks[0].page,
                blocks=[s[2] for s in spans],
                text="".join(parts),
                spans=spans,
                y_top=y_top,
                y_bottom=y_bottom,
                height=max(1.0, y_bottom - y_top),
                is_table_header=_is_table_header_line(line_blocks),
            )
        )

    return metas


def _blocks_for_char_span(
    spans: list[tuple[int, int, OCRBlock]],
    start: int,
    end: int,
) -> list[OCRBlock]:
    """Return all OCRBlocks whose character span intersects [start, end)."""
    matched = [blk for s, e, blk in spans if e > start and s < end]
    if matched:
        return matched
    # Fallback to nearest block if span fell on whitespace
    for s, e, blk in spans:
        if s >= start:
            return [blk]
    return [spans[-1][2]] if spans else []


def _estimate_page_dimensions(blocks: list[OCRBlock]) -> tuple[dict[int, float], dict[int, float], float]:
    widths: dict[int, float] = {}
    heights: dict[int, float] = {}
    block_heights: list[float] = []

    for blk in blocks:
        if blk.bbox[3] > 0:
            block_heights.append(float(blk.bbox[3]))
        p = blk.page
        if blk.page_width is not None and blk.page_width > 0:
            widths[p] = float(blk.page_width)
        else:
            widths[p] = max(widths.get(p, 0.0), _block_x1(blk))
        if blk.page_height is not None and blk.page_height > 0:
            heights[p] = float(blk.page_height)
        else:
            heights[p] = max(heights.get(p, 0.0), _block_y1(blk))

    for p in list(widths.keys()):
        if widths[p] <= 0:
            widths[p] = 600.0
        if heights[p] <= 0:
            heights[p] = 842.0

    median_h = float(median(block_heights)) if block_heights else 14.0
    return widths, heights, max(8.0, median_h)


def _split_line_into_segments(
    line: _LineMeta,
    page_width: float,
    median_h: float,
) -> list[list[OCRBlock]]:
    """Split a visual line into horizontally contiguous block groups (columns)."""
    if not line.blocks:
        return []
    gap_threshold = max(2.8 * median_h, page_width * 0.075)
    segments: list[list[OCRBlock]] = [[line.blocks[0]]]
    for blk in line.blocks[1:]:
        prev = segments[-1][-1]
        gap = _block_x0(blk) - _block_x1(prev)
        if gap > gap_threshold:
            segments.append([blk])
        else:
            segments[-1].append(blk)
    return segments


def _build_segment_spans(seg_blocks: list[OCRBlock]) -> tuple[str, list[tuple[int, int, OCRBlock]]]:
    parts: list[str] = []
    spans: list[tuple[int, int, OCRBlock]] = []
    cursor = 0
    for blk in seg_blocks:
        snippet = blk.text.strip()
        if not snippet:
            continue
        if parts:
            parts.append(" ")
            cursor += 1
        start = cursor
        parts.append(snippet)
        cursor += len(snippet)
        spans.append((start, cursor, blk))
    return "".join(parts), spans


def _starts_with_label(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    return bool(_BLOCK_STARTS_WITH_LABEL_RE.match(stripped))


def _trim_at_next_label(text: str) -> str:
    """Trim trailing text starting at a subsequent known field label on the same line."""
    # Look for a label starting after at least 1 character of value
    for m in _KNOWN_LABEL_STOP_RE.finditer(text):
        if m.start() == 0:
            continue
        prefix = text[: m.start()]
        # Must be preceded by whitespace or separator so we don't split inside words
        if prefix and prefix[-1] in " \t|;,/":
            candidate_tail = text[m.start() :]
            # Confirm it actually looks like a label (ends with :, #, or is a multi-word label)
            if ":" in candidate_tail[:30] or "#" in candidate_tail[:25] or re.search(r"\s{2,}", prefix[-4:]):
                return prefix.strip(" \t|;,-")
    return text.strip()


# ---------------------------------------------------------------------------
# Value Parsers & Normalizers
# ---------------------------------------------------------------------------


def _detect_document_date_preference(lines: list[_LineMeta]) -> str:
    """Detect whether numeric dates in the document use MDY or DMY order."""
    numeric_re = re.compile(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?!\d)")
    mdy_votes = 0
    dmy_votes = 0
    for lm in lines:
        for m in numeric_re.finditer(lm.text):
            a, b = int(m.group(1)), int(m.group(2))
            if a > 12 and 1 <= b <= 12:
                dmy_votes += 1
            elif b > 12 and 1 <= a <= 12:
                mdy_votes += 1
    if mdy_votes > dmy_votes:
        return "mdy"
    return "dmy"


def _normalize_year(year: int) -> int:
    if year < 100:
        return 2000 + year if year <= 69 else 1900 + year
    return year


def _safe_iso_date(year: int, month: int, day: int) -> Optional[str]:
    try:
        d = date(_normalize_year(year), month, day)
    except ValueError:
        return None
    if not (1950 <= d.year <= 2100):
        return None
    return d.isoformat()


_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})[/.-](\d{1,2})[/.-](\d{1,2})(?!\d)")
_DMY_TEXT_DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?[\s,./-]+([A-Za-z]{3,9})\.?[\s,./-]+(\d{2,4})(?!\d)",
    re.IGNORECASE,
)
_MDY_TEXT_DATE_RE = re.compile(
    r"(?<![A-Za-z])([A-Za-z]{3,9})\.?[\s./-]+(\d{1,2})(?:st|nd|rd|th)?[\s,./-]+(\d{2,4})(?!\d)",
    re.IGNORECASE,
)
_NUM_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?!\d)")


def _parse_date(text: str, date_pref: str = "dmy") -> Optional[tuple[str, str, int, int]]:
    """Parse a date string into (iso_yyyy_mm_dd, raw_match, span_start, span_end)."""
    if not text:
        return None

    # 1. YYYY-MM-DD / YYYY/MM/DD
    m = _ISO_DATE_RE.search(text)
    if m:
        iso = _safe_iso_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if iso:
            return iso, m.group(0), m.start(), m.end()

    # 2. DD-Mon-YYYY / 10 Nov 2026 / 10 November 2026
    for m in _DMY_TEXT_DATE_RE.finditer(text):
        month = _MONTH_MAP.get(m.group(2).lower())
        if month:
            iso = _safe_iso_date(int(m.group(3)), month, int(m.group(1)))
            if iso:
                return iso, m.group(0), m.start(), m.end()

    # 3. Mon DD, YYYY / Nov 10, 2026
    for m in _MDY_TEXT_DATE_RE.finditer(text):
        month = _MONTH_MAP.get(m.group(1).lower())
        if month:
            iso = _safe_iso_date(int(m.group(3)), month, int(m.group(2)))
            if iso:
                return iso, m.group(0), m.start(), m.end()

    # 4. DD/MM/YYYY or MM/DD/YYYY (also with - or .)
    for m in _NUM_DATE_RE.finditer(text):
        first, second, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
        iso: Optional[str] = None
        if first > 12 and 1 <= second <= 12:
            iso = _safe_iso_date(yr, second, first)
        elif second > 12 and 1 <= first <= 12:
            iso = _safe_iso_date(yr, first, second)
        elif date_pref == "mdy":
            iso = _safe_iso_date(yr, first, second) or _safe_iso_date(yr, second, first)
        else:
            iso = _safe_iso_date(yr, second, first) or _safe_iso_date(yr, first, second)
        if iso:
            return iso, m.group(0), m.start(), m.end()

    return None


def _parse_currency(text: str) -> Optional[tuple[str, str, int, int]]:
    """Extract and normalize a currency symbol or code to 3-letter ISO 4217."""
    if not text:
        return None
    m = _CURRENCY_TOKEN_RE.search(text)
    if not m:
        return None
    raw = m.group(1)
    normalized = _CURRENCY_MAP.get(raw.lower())
    if not normalized:
        return None
    return normalized, raw, m.start(1), m.end(1)


_AMOUNT_RE = re.compile(
    r"(?P<neg_open>\(\s*)?"
    r"(?P<sign>[-+])?\s*"
    r"(?:(?:US\$|AU\$|CA\$|SG\$|HK\$|NZ\$|A\$|C\$|S\$|Rs\.?|SLRs?|"
    r"USD|EUR|GBP|LKR|INR|THB|JPY|CNY|RMB|AUD|CAD|SGD|HKD|NZD|CHF|AED|MYR|"
    r"[$€£₹฿¥])\s*)?"
    r"(?P<sign2>[-+])?\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d{1,4})?|\d{1,3}(?:\.\d{3})+,\d{2}|\d+(?:\.\d{1,4})?)"
    r"(?:\s*(?:USD|EUR|GBP|LKR|INR|THB|JPY|CNY|RMB|AUD|CAD|SGD|HKD|NZD|CHF|AED|MYR|Rs\.?))?"
    r"(?P<neg_close>\s*\))?"
    r"(?!\s*%)"
    r"(?![/\-]\d)",
    re.IGNORECASE,
)


def _parse_amount(text: str, allow_negative: bool = True, absolute: bool = False) -> Optional[tuple[float, str, int, int]]:
    """Parse a monetary float value, ignoring percentages and dates."""
    if not text:
        return None

    # Strip trailing text after another label if present
    cleaned = _trim_at_next_label(text)
    for m in _AMOUNT_RE.finditer(cleaned):
        raw_span = m.group(0).strip()
        num_str = m.group("num")
        # Skip if immediately preceded by a slash/dash date segment
        if m.start() > 0 and cleaned[m.start() - 1] in "/":
            continue
        # Handle European decimal format (e.g. 1.234,56)
        if "," in num_str and "." in num_str and num_str.rfind(",") > num_str.rfind("."):
            normalized_num = num_str.replace(".", "").replace(",", ".")
        else:
            normalized_num = num_str.replace(",", "")
        try:
            val = float(normalized_num)
        except ValueError:
            continue

        is_neg = bool(
            (m.group("neg_open") and m.group("neg_close"))
            or m.group("sign") == "-"
            or m.group("sign2") == "-"
        )
        if is_neg and not absolute:
            if not allow_negative:
                val = abs(val)
            else:
                val = -abs(val)
        elif absolute:
            val = abs(val)

        return round(val, 4), raw_span, m.start(), m.end()

    return None


_REF_TOKEN_RE = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9/_.\-#]{1,38})\b")


def _parse_ref(text: str) -> Optional[tuple[str, str, int, int]]:
    """Parse a document number or cross-reference code (must contain at least one digit)."""
    if not text:
        return None
    cleaned = _trim_at_next_label(text)
    for m in _REF_TOKEN_RE.finditer(cleaned):
        token = m.group(1).strip(".,;:")
        if not token or not any(ch.isdigit() for ch in token):
            continue
        # Reject standalone date values like 15/03/2026 or 2026-03-15
        if _ISO_DATE_RE.fullmatch(token) or _NUM_DATE_RE.fullmatch(token):
            continue
        # Reject pure currency amounts like 25,000.00
        if re.fullmatch(r"\d{1,3}(?:,\d{3})*(?:\.\d{2})?", token) and ("," in token or "." in token):
            continue
        return token, token, m.start(1), m.start(1) + len(token)
    return None


_TAX_ID_RE = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9\-/ ]{4,28}[A-Za-z0-9])\b")


def _parse_tax_id(text: str) -> Optional[tuple[str, str, int, int]]:
    """Parse a tax/VAT/GST registration identifier."""
    if not text:
        return None
    cleaned = _trim_at_next_label(text)
    # Prefer contiguous alphanumeric/hyphen token first
    m_compact = re.search(r"\b([A-Za-z0-9][A-Za-z0-9\-/]{4,25})\b", cleaned)
    if m_compact:
        token = m_compact.group(1).strip(".,;:")
        if sum(ch.isdigit() for ch in token) >= 4:
            return token, token, m_compact.start(1), m_compact.start(1) + len(token)

    m = _TAX_ID_RE.search(cleaned)
    if m:
        token = re.sub(r"\s+", " ", m.group(1)).strip(".,;:")
        if sum(ch.isdigit() for ch in token) >= 4:
            return token, token, m.start(1), m.end(1)
    return None


_ACCOUNT_RE = re.compile(r"(?<![A-Za-z0-9*])([A-Za-z0-9*X][A-Za-z0-9*X\- ]{3,33}[0-9*X])(?![A-Za-z0-9*])")


def _parse_account_number(text: str) -> Optional[tuple[str, str, int, int]]:
    """Parse a bank account number or IBAN (supports digits, hyphens, spaces, or masked prefixes)."""
    if not text:
        return None
    cleaned = _trim_at_next_label(text)
    m = _ACCOUNT_RE.search(cleaned)
    if not m:
        return None
    raw = m.group(1).strip(".,;:")
    digit_count = sum(ch.isdigit() for ch in raw)
    if digit_count < 4:
        return None
    # Collapse internal multiple spaces
    normalized = re.sub(r"\s+", " ", raw)
    return normalized, raw, m.start(1), m.end(1)


def _parse_text(text: str) -> Optional[tuple[str, str, int, int]]:
    """Clean a free-text header value (company name, address, bank, beneficiary)."""
    if not text:
        return None
    cleaned = _trim_at_next_label(text)
    cleaned = cleaned.strip(" \t:|-")
    if not cleaned or len(cleaned) < 2:
        return None
    if _DOCUMENT_TITLE_RE.match(cleaned):
        return None
    start = text.find(cleaned)
    if start < 0:
        start = 0
    return cleaned, cleaned, start, start + len(cleaned)


def _dispatch_parser(
    kind: str,
    text: str,
    date_pref: str,
) -> Optional[tuple[Union[str, float], str, int, int]]:
    if kind == "date":
        return _parse_date(text, date_pref=date_pref)
    if kind == "amount":
        return _parse_amount(text, allow_negative=True, absolute=False)
    if kind == "discount":
        return _parse_amount(text, allow_negative=False, absolute=True)
    if kind == "currency":
        return _parse_currency(text)
    if kind == "ref":
        return _parse_ref(text)
    if kind == "tax_id":
        return _parse_tax_id(text)
    if kind == "account":
        return _parse_account_number(text)
    return _parse_text(text)


# ---------------------------------------------------------------------------
# Field Specification Builder (Document-Type Aware)
# ---------------------------------------------------------------------------


def _build_field_specs(document_type: DocumentType) -> list[_FieldSpec]:
    """Return ordered extraction specifications tailored to the document type."""
    specs: list[_FieldSpec] = []

    # 1. Supplier details
    supplier_patterns: list[tuple[str, int]] = [
        (r"supplier\s+name", 100),
        (r"vendor\s+name", 100),
        (r"seller\s+name", 95),
        (r"supplier(?!\s+(?:address|tax|vat|gst|tin|code|id|ref|inv))", 90),
        (r"vendor(?!\s+(?:address|tax|vat|gst|tin|code|id|ref|inv))", 90),
        (r"seller(?!\s+(?:address|tax|vat))", 85),
        (r"issued\s+by|billed\s+by|shipped\s+by|delivered\s+by", 80),
    ]
    if document_type != DocumentType.BANK_TRANSFER_SLIP:
        supplier_patterns.append((r"from(?!\s+(?:date|account|acc|a/c|bank))", 70))

    specs.append(
        _FieldSpec(
            field_name="supplier_name",
            patterns=tuple(supplier_patterns),
            kind="text",
        )
    )

    specs.append(
        _FieldSpec(
            field_name="supplier_address",
            patterns=(
                (r"supplier\s+address", 100),
                (r"vendor\s+address", 100),
                (r"seller\s+address", 95),
                (r"company\s+address|business\s+address", 90),
                (r"(?<!shipping\s)(?<!delivery\s)(?<!billing\s)(?<!buyer\s)(?<!customer\s)(?<!bank\s)(?<!branch\s)(?<!beneficiary\s)address", 70),
            ),
            kind="text",
        )
    )

    specs.append(
        _FieldSpec(
            field_name="supplier_tax_id",
            patterns=(
                (r"(?:supplier|vendor|seller)\s+(?:tax|vat|gst)\s*(?:id|no\.?|number|reg(?:istration)?(?:\s*no\.?)?)", 100),
                (r"tax\s+identification\s+(?:no\.?|number)", 95),
                (r"tax\s*(?:id|no\.?|number|reg(?:istration)?(?:\s*no\.?)?)", 90),
                (r"vat\s*(?:no\.?|number|id|reg(?:istration)?(?:\s*no\.?)?)", 90),
                (r"gst(?:in|\s*(?:no\.?|number|id|reg(?:istration)?(?:\s*no\.?)?))", 88),
                (r"tin(?:\s*(?:no\.?|number))?|ein|abn|trn|business\s+reg(?:istration)?\s*(?:no\.?|number)|brn", 80),
            ),
            kind="tax_id",
        )
    )

    # 2. Document numbers & cross-references mapped by document_type
    po_label_patterns: tuple[tuple[str, int], ...] = (
        (r"purchase\s+order\s+(?:no\.?|number|ref(?:erence)?|#)", 100),
        (r"p\.?\s*o\.?\s*(?:no\.?|number|ref(?:erence)?|#)", 95),
        (r"(?:customer|buyer|your)\s+(?:p\.?\s*o\.?|order)\s*(?:no\.?|number|ref(?:erence)?|#)?", 92),
        (r"purchase\s+order(?!\s+date)", 85),
        (r"order\s+(?:no\.?|number|ref(?:erence)?|#)", 80),
    )
    grn_label_patterns: tuple[tuple[str, int], ...] = (
        (r"goods\s+received\s+note\s+(?:no\.?|number|ref(?:erence)?|#)", 100),
        (r"goods\s+receipt\s+(?:note\s+)?(?:no\.?|number|ref(?:erence)?|#)", 98),
        (r"grn\s*(?:no\.?|number|ref(?:erence)?|#)", 95),
        (r"grn(?!\s+date)", 85),
        (r"(?:receiving|delivery\s+receipt)\s+(?:no\.?|number|ref(?:erence)?|#)", 80),
    )
    inv_label_patterns: tuple[tuple[str, int], ...] = (
        (r"(?:tax\s+)?invoice\s+(?:no\.?|number|ref(?:erence)?|#)", 100),
        (r"inv\.?\s*(?:no\.?|number|ref(?:erence)?|#)", 95),
        (r"supplier\s+inv(?:oice)?\s*(?:no\.?|number|ref(?:erence)?|#)", 92),
        (r"bill\s+(?:no\.?|number|#)", 80),
    )
    transfer_ref_patterns: tuple[tuple[str, int], ...] = (
        (r"(?:transfer|wire|fund\s+transfer|ft)\s*(?:ref(?:erence)?|no\.?|number|id|#)", 100),
        (r"(?:transaction|txn)\s*(?:ref(?:erence)?|no\.?|number|id|#)", 96),
        (r"(?:payment|remittance|settlement)\s*(?:ref(?:erence)?|no\.?|number|id|#)", 94),
        (r"utr(?:\s*(?:no\.?|number|ref(?:erence)?))?", 92),
        (r"bank\s+ref(?:erence)?(?:\s*(?:no\.?|number|#))?", 90),
        (r"(?:confirmation|slip|receipt)\s*(?:no\.?|number|ref(?:erence)?|#)", 85),
        (r"ref(?:erence)?\s*(?:no\.?|number|#)", 75),
    )
    generic_doc_no_patterns: tuple[tuple[str, int], ...] = (
        (r"document\s+(?:no\.?|number|#)", 70),
        (r"doc\.?\s*(?:no\.?|number|#)", 65),
    )

    if document_type == DocumentType.PURCHASE_ORDER:
        specs.append(
            _FieldSpec("document_number", po_label_patterns + generic_doc_no_patterns, "ref")
        )
        specs.append(_FieldSpec("grn_reference", grn_label_patterns, "ref"))
        specs.append(_FieldSpec("invoice_reference", inv_label_patterns, "ref"))
        specs.append(_FieldSpec("transfer_reference", transfer_ref_patterns[:-1], "ref"))
    elif document_type == DocumentType.GOODS_RECEIVED_NOTE:
        specs.append(
            _FieldSpec("document_number", grn_label_patterns + generic_doc_no_patterns, "ref")
        )
        specs.append(_FieldSpec("po_reference", po_label_patterns, "ref"))
        specs.append(_FieldSpec("invoice_reference", inv_label_patterns, "ref"))
        specs.append(_FieldSpec("transfer_reference", transfer_ref_patterns[:-1], "ref"))
    elif document_type == DocumentType.SUPPLIER_INVOICE:
        specs.append(
            _FieldSpec("document_number", inv_label_patterns + generic_doc_no_patterns, "ref")
        )
        specs.append(_FieldSpec("po_reference", po_label_patterns, "ref"))
        specs.append(_FieldSpec("grn_reference", grn_label_patterns, "ref"))
        specs.append(_FieldSpec("transfer_reference", transfer_ref_patterns[:-1], "ref"))
    elif document_type == DocumentType.BANK_TRANSFER_SLIP:
        specs.append(_FieldSpec("transfer_reference", transfer_ref_patterns, "ref"))
        specs.append(
            _FieldSpec(
                "document_number",
                (
                    (r"(?:slip|receipt|voucher|document|doc\.?)\s*(?:no\.?|number|#)", 105),
                    (r"(?:transaction|txn)\s*(?:id|no\.?|number)", 102),
                )
                + transfer_ref_patterns,
                "ref",
            )
        )
        specs.append(_FieldSpec("invoice_reference", inv_label_patterns, "ref"))
        specs.append(_FieldSpec("po_reference", po_label_patterns, "ref"))
        specs.append(_FieldSpec("grn_reference", grn_label_patterns, "ref"))
    else:
        # UNKNOWN: match all specific refs and pick best available for document_number
        specs.append(
            _FieldSpec(
                "document_number",
                generic_doc_no_patterns
                + inv_label_patterns
                + po_label_patterns
                + grn_label_patterns
                + transfer_ref_patterns,
                "ref",
            )
        )
        specs.append(_FieldSpec("po_reference", po_label_patterns, "ref"))
        specs.append(_FieldSpec("grn_reference", grn_label_patterns, "ref"))
        specs.append(_FieldSpec("invoice_reference", inv_label_patterns, "ref"))
        specs.append(_FieldSpec("transfer_reference", transfer_ref_patterns[:-1], "ref"))

    # 3. Dates
    if document_type == DocumentType.PURCHASE_ORDER:
        doc_date_patterns: tuple[tuple[str, int], ...] = (
            (r"(?:purchase\s+order|p\.?\s*o\.?)\s+date", 100),
            (r"order\s+date", 98),
            (r"(?:issue|issued|document|doc\.?)\s+date", 90),
            (r"(?<!due\s)(?<!delivery\s)(?<!ship\s)(?<!transfer\s)(?<!payment\s)(?<!value\s)date", 70),
        )
    elif document_type == DocumentType.GOODS_RECEIVED_NOTE:
        doc_date_patterns = (
            (r"(?:goods\s+received\s+note|goods\s+receipt|grn)\s+date", 100),
            (r"(?:receipt|receiving)\s+date", 95),
            (r"(?:document|doc\.?|issue)\s+date", 90),
            (r"(?:received\s+date|date\s+received)", 85),
            (r"(?<!due\s)(?<!delivery\s)(?<!order\s)(?<!po\s)(?<!transfer\s)date", 70),
        )
    elif document_type == DocumentType.BANK_TRANSFER_SLIP:
        doc_date_patterns = (
            (r"(?:slip|document|doc\.?|receipt)\s+date", 100),
            (r"(?:transfer|transaction|txn|payment|value|settlement|execution)\s+date", 90),
            (r"(?<!due\s)(?<!delivery\s)date", 70),
        )
    else:
        doc_date_patterns = (
            (r"(?:tax\s+)?inv(?:oice)?\.?\s+date", 100),
            (r"(?:bill|issue|issued|document|doc\.?)\s+date", 92),
            (r"(?:order|p\.?\s*o\.?|grn)\s+date", 85),
            (r"(?<!due\s)(?<!delivery\s)(?<!ship\s)(?<!received\s)(?<!transfer\s)(?<!payment\s)(?<!value\s)date", 70),
        )

    specs.append(_FieldSpec("document_date", doc_date_patterns, "date"))
    specs.append(
        _FieldSpec(
            "due_date",
            (
                (r"payment\s+due\s+date", 100),
                (r"due\s+date", 98),
                (r"payment\s+due|pay\s+by|pay\s+before|maturity\s+date", 90),
            ),
            "date",
        )
    )
    specs.append(
        _FieldSpec(
            "delivery_date",
            (
                (r"(?:expected|required|req\.?|scheduled)?\s*delivery\s+date", 100),
                (r"date\s+(?:of\s+)?delivery|deliver\s+by", 95),
                (r"(?:date\s+received|received\s+date|ship(?:ping|ment)?\s+date)", 88),
            ),
            "date",
        )
    )
    transfer_date_patterns: list[tuple[str, int]] = [
        (r"(?:date\s+of\s+)?transfer\s+date|date\s+of\s+transfer", 100),
        (r"(?:transaction|txn)\s+date", 96),
        (r"(?:payment|settlement|remittance|execution)\s+date", 94),
        (r"value\s+date", 90),
    ]
    if document_type == DocumentType.BANK_TRANSFER_SLIP:
        transfer_date_patterns.append((r"(?<!due\s)(?<!delivery\s)date", 72))
    specs.append(_FieldSpec("transfer_date", tuple(transfer_date_patterns), "date"))

    # 4. Currency
    specs.append(
        _FieldSpec(
            "currency",
            (
                (r"(?:settlement|payment|transfer|invoice|billing)?\s*currency", 100),
                (r"curr\.?|ccy", 90),
            ),
            "currency",
        )
    )

    # 5. Financial totals
    specs.append(
        _FieldSpec(
            "subtotal",
            (
                (r"sub[\s-]*total", 100),
                (r"total\s+(?:before|excl(?:uding)?\.?)\s+tax", 95),
                (r"(?:taxable|net)\s+(?:amount|total|value)", 90),
                (r"amount\s+before\s+tax", 88),
            ),
            "amount",
            prefer_bottom=True,
        )
    )
    specs.append(
        _FieldSpec(
            "tax_amount",
            (
                (r"(?:total\s+)?(?:sales\s+)?tax\s+amount", 100),
                (r"(?:vat|gst|nbt|sscl)\s+amount", 100),
                (r"total\s+(?:tax|vat|gst)", 96),
                (r"sales\s+tax", 94),
                (r"(?:vat|gst|nbt|sscl)(?!\s*(?:no\.?|number|id|reg|in))", 92),
                (r"(?<!before\s)(?<!excl\.\s)(?<!excluding\s)(?<!incl\.\s)(?<!including\s)tax(?!\s*(?:id|no\.?|number|reg|invoice|exempt|able))", 82),
            ),
            "amount",
            prefer_bottom=True,
            allow_percentage_in_label=True,
        )
    )
    specs.append(
        _FieldSpec(
            "discount_amount",
            (
                (r"(?:total\s+|trade\s+|less[\s:]+)?discount\s+amount", 100),
                (r"(?:total\s+|trade\s+|less[\s:]+)?discount", 94),
            ),
            "discount",
            prefer_bottom=True,
            allow_percentage_in_label=True,
        )
    )
    specs.append(
        _FieldSpec(
            "additional_charges",
            (
                (r"additional\s+charges?", 100),
                (r"(?:other|misc(?:ellaneous)?|extra)\s+charges?", 96),
                (r"shipping\s*(?:&|and)\s*handling(?:\s*(?:charges?|fee))?", 95),
                (r"(?:shipping|freight|delivery|handling|packing|service)\s+(?:charges?|fee|cost)", 92),
                (r"(?:shipping|freight|surcharge|insurance)(?!\s+(?:address|date|method|terms|to|via))", 84),
            ),
            "amount",
            prefer_bottom=True,
        )
    )

    grand_total_patterns: list[tuple[str, int]] = [
        (r"grand\s+total", 100),
        (r"(?:invoice|order|p\.?\s*o\.?|final)\s+total", 98),
        (r"total\s+(?:amount\s+due|amount\s+payable|due|payable)", 97),
        (r"(?:amount\s+due|balance\s+due|amount\s+payable|net\s+payable)", 96),
        (r"total\s+(?:incl(?:uding)?\.?\s+tax|with\s+tax)", 95),
        (r"total\s+amount", 92),
    ]
    if document_type != DocumentType.BANK_TRANSFER_SLIP:
        grand_total_patterns.append(
            (r"(?<!sub)(?<!sub-)(?<!sub\s)(?<!line\s)(?<!net\s)total(?!\s+(?:qty|quantity|items?|units?|tax|vat|gst|discount|weight|before|excl))", 72)
        )
    specs.append(
        _FieldSpec(
            "grand_total",
            tuple(grand_total_patterns),
            "amount",
            prefer_bottom=True,
        )
    )

    # 6. Bank transfer slip fields
    specs.append(
        _FieldSpec(
            "beneficiary_name",
            (
                (r"beneficiary\s+name", 100),
                (r"beneficiary(?!\s+(?:bank|account|acct|acc|a/c|address|iban|swift|code))", 94),
                (r"payee\s+name", 95),
                (r"payee(?!\s+(?:bank|account|a/c))", 88),
                (r"(?:account\s+holder|account\s+name|to\s+account\s+name|credit\s+account\s+name)", 90),
                (r"(?:recipient|receiver)\s+name", 88),
                (r"(?:credit\s+to|paid\s+to|pay\s+to|recipient|receiver)(?!\s+(?:account|a/c|bank|date))", 80),
            ),
            "text",
        )
    )
    specs.append(
        _FieldSpec(
            "bank_name",
            (
                (r"(?:beneficiary|receiving|destination|payee)\s+bank(?:\s+name)?", 100),
                (r"bank\s+name", 98),
                (r"issuing\s+bank|financial\s+institution", 90),
                (r"bank(?!\s+(?:account|acct|acc|a/c|ref|code|charges?|fee|transfer|slip|copy|statement|details))", 78),
            ),
            "text",
        )
    )
    specs.append(
        _FieldSpec(
            "account_number",
            (
                (r"(?:beneficiary|credit|to|payee|destination)\s+(?:bank\s+)?(?:account|acct|acc|a/c)\s*(?:no\.?|number|#)?", 100),
                (r"iban(?:\s*(?:no\.?|number))?", 98),
                (r"(?:bank\s+)?(?:account|acct|acc)\s*(?:no\.?|number|#)", 94),
                (r"a/c\s*(?:no\.?|number|#)?", 92),
                (r"account(?!\s+(?:holder|name|type|currency|balance))", 76),
            ),
            "account",
        )
    )
    transfer_amount_patterns: list[tuple[str, int]] = [
        (r"transfer\s+amount|amount\s+transferred", 100),
        (r"(?:remittance|settlement|wire|payment|transaction|txn|debit|credit)\s+amount", 96),
        (r"amount\s+paid|paid\s+amount", 94),
    ]
    if document_type == DocumentType.BANK_TRANSFER_SLIP:
        transfer_amount_patterns.extend(
            [
                (r"total\s+amount", 86),
                (r"(?<!net\s)(?<!tax\s)(?<!taxable\s)(?<!discount\s)amount(?!\s+(?:in\s+words|due|before))", 80),
            ]
        )
    specs.append(
        _FieldSpec(
            "transfer_amount",
            tuple(transfer_amount_patterns),
            "amount",
            prefer_bottom=False,
        )
    )

    return specs


# ---------------------------------------------------------------------------
# Buyer Section Masking (Prevents Bill-To fields polluting Supplier fields)
# ---------------------------------------------------------------------------


def _find_buyer_regions(lines: list[_LineMeta]) -> list[tuple[int, float, float, float, float]]:
    """Return list of (page, x_min, x_max, y_start, y_end) rectangles belonging to buyer/bill-to blocks."""
    regions: list[tuple[int, float, float, float, float]] = []
    for idx, lm in enumerate(lines):
        for blk in lm.blocks:
            if _BUYER_SECTION_RE.match(blk.text.strip()):
                x0 = _block_x0(blk)
                y0 = _block_y0(blk)
                # Region extends ~5 lines downward in the same column
                y_end = y0 + max(85.0, lm.height * 5.5)
                x_max = x0 + 260.0
                # Trim x_max if another column exists to the right on the same line
                for other in lm.blocks:
                    if _block_x0(other) > _block_x1(blk) + 40.0:
                        x_max = min(x_max, _block_x0(other) - 5.0)
                        break
                regions.append((lm.page, max(0.0, x0 - 20.0), x_max, y0 - 2.0, y_end))
    return regions


def _in_buyer_region(
    block: OCRBlock,
    buyer_regions: list[tuple[int, float, float, float, float]],
) -> bool:
    bx0, by0 = _block_x0(block), _block_y0(block)
    for page, rx0, rx1, ry0, ry1 in buyer_regions:
        if block.page == page and rx0 <= bx0 <= rx1 and ry0 <= by0 <= ry1:
            return True
    return False


# ---------------------------------------------------------------------------
# Core Extraction Strategies (Inline, Right-of-Label, Below-Label)
# ---------------------------------------------------------------------------


def _compile_label_regex(pattern: str, allow_pct: bool) -> re.Pattern[str]:
    pct_part = r"(?:\s*@?\s*\(?\s*\d+(?:\.\d+)?\s*%\)?)?" if allow_pct else ""
    return re.compile(
        rf"(?<![A-Za-z0-9])(?:{pattern}){pct_part}(?=\s*(?:[:#\-]|$|\s)|(?<=#))",
        re.IGNORECASE,
    )


def _extract_inline_from_segment(
    seg_blocks: list[OCRBlock],
    label_re: re.Pattern[str],
    spec: _FieldSpec,
    date_pref: str,
    line: _LineMeta,
) -> Optional[_Candidate]:
    """Strategy 1: Match `Label: Value` (or `Label Value`) inside a contiguous segment."""
    seg_text, spans = _build_segment_spans(seg_blocks)
    if not seg_text:
        return None

    for m in label_re.finditer(seg_text):
        after_label_start = m.end()
        remainder = seg_text[after_label_start:]
        if not remainder or not remainder.strip():
            continue

        # Check separator immediately after label (preserve minus sign before digits/currency)
        sep_match = re.match(r"^\s*([:.#]+|-(?!\s*[\d$€£₹฿¥]))\s*", remainder)
        has_explicit_sep = False
        if sep_match:
            val_offset = after_label_start + sep_match.end()
            has_explicit_sep = True
        elif after_label_start > 0 and seg_text[after_label_start - 1] == "#":
            val_offset = after_label_start
            has_explicit_sep = True
        else:
            if spec.require_delimiter_for_inline:
                continue
            ws_match = re.match(r"^\s+", remainder)
            if not ws_match:
                continue
            val_offset = after_label_start + ws_match.end()

        # Avoid matching a label word in the middle of a phrase (e.g., "Bank" inside "Commercial Bank of Ceylon")
        if m.start() > 0 and not has_explicit_sep:
            continue

        label_blocks = _blocks_for_char_span(spans, m.start(), m.end())
        val_region = seg_text[val_offset:]
        if not val_region.strip():
            continue

        # For free-text fields without a delimiter, require label and value to be in distinct blocks
        if spec.kind == "text" and not has_explicit_sep:
            first_val_blocks = _blocks_for_char_span(spans, val_offset, val_offset + 1)
            if first_val_blocks and first_val_blocks[0] in label_blocks:
                continue

        # For free-text fields, avoid swallowing a following label
        if spec.kind == "text" and _starts_with_label(val_region):
            continue

        parsed = _dispatch_parser(spec.kind, val_region, date_pref)
        if not parsed:
            continue

        value, raw_text, rel_start, rel_end = parsed
        abs_start = val_offset + rel_start
        abs_end = val_offset + rel_end
        val_blocks = _blocks_for_char_span(spans, abs_start, abs_end)
        if not val_blocks:
            continue

        field = make_extracted_field(
            value=value,
            blocks=val_blocks,
            raw_text=raw_text,
        )
        return _Candidate(
            priority=0,  # filled by caller
            strategy_rank=3,
            page=line.page,
            y=_block_y0(val_blocks[0]),
            field=field,
            prefer_bottom=spec.prefer_bottom,
        )

    return None


def _is_standalone_label_segment(
    seg_blocks: list[OCRBlock],
    label_re: re.Pattern[str],
) -> Optional[list[OCRBlock]]:
    """Return the label block(s) if the segment (or a block in it) ends with the label."""
    seg_text, spans = _build_segment_spans(seg_blocks)
    if not seg_text:
        return None

    # Check if the whole segment is just the label (plus optional trailing :/#/-)
    m = label_re.search(seg_text)
    if m:
        tail = seg_text[m.end() :].strip()
        if not tail or re.fullmatch(r"[:.\-#]+", tail):
            return _blocks_for_char_span(spans, m.start(), m.end())

    return None


def _collect_contiguous_blocks(
    blocks: list[OCRBlock],
    start_idx: int,
    word_gap: float,
    x_limit: Optional[float] = None,
) -> list[OCRBlock]:
    """Collect horizontally contiguous value blocks starting at start_idx."""
    collected: list[OCRBlock] = [blocks[start_idx]]
    for blk in blocks[start_idx + 1 :]:
        if x_limit is not None and _block_x0(blk) >= x_limit:
            break
        if _starts_with_label(blk.text):
            break
        gap = _block_x0(blk) - _block_x1(collected[-1])
        if gap > word_gap:
            break
        collected.append(blk)
    return collected


def _extract_right_of_label(
    line: _LineMeta,
    label_blocks: list[OCRBlock],
    spec: _FieldSpec,
    date_pref: str,
    page_width: float,
    median_h: float,
) -> Optional[_Candidate]:
    """Strategy 2: Extract value from block(s) to the right of label_blocks on the same visual line."""
    label_right = max(_block_x1(b) for b in label_blocks)
    right_blocks = [b for b in line.blocks if _block_x0(b) >= label_right - 2.0 and b not in label_blocks]
    if not right_blocks:
        return None

    # Skip standalone punctuation/delimiter blocks like ":" or "-"
    start_idx = 0
    while start_idx < len(right_blocks) and re.fullmatch(r"[:.\-#|]+", right_blocks[start_idx].text.strip()):
        start_idx += 1
    if start_idx >= len(right_blocks):
        return None

    first_val_blk = right_blocks[start_idx]
    if _starts_with_label(first_val_blk.text):
        return None

    gap_to_value = _block_x0(first_val_blk) - label_right
    max_gap = page_width * (0.45 if spec.kind == "text" else 0.72)
    if gap_to_value > max_gap:
        return None

    word_gap = max(2.4 * median_h, page_width * 0.045)
    val_group = _collect_contiguous_blocks(right_blocks, start_idx, word_gap=word_gap)
    group_text, group_spans = _build_segment_spans(val_group)

    parsed = _dispatch_parser(spec.kind, group_text, date_pref)
    if not parsed:
        return None

    value, raw_text, rel_start, rel_end = parsed
    matched_blocks = _blocks_for_char_span(group_spans, rel_start, rel_end)
    if not matched_blocks:
        matched_blocks = val_group

    field = make_extracted_field(
        value=value,
        blocks=matched_blocks,
        raw_text=raw_text,
    )
    return _Candidate(
        priority=0,
        strategy_rank=2,
        page=line.page,
        y=_block_y0(matched_blocks[0]),
        field=field,
        prefer_bottom=spec.prefer_bottom,
    )


def _extract_below_label(
    lines: list[_LineMeta],
    line_idx: int,
    label_blocks: list[OCRBlock],
    spec: _FieldSpec,
    date_pref: str,
    page_width: float,
    median_h: float,
) -> Optional[_Candidate]:
    """Strategy 3: Extract value from block(s) directly below label_blocks with overlapping x-range."""
    label_line = lines[line_idx]
    label_x0 = min(_block_x0(b) for b in label_blocks)
    label_x1 = max(_block_x1(b) for b in label_blocks)
    label_y1 = max(_block_y1(b) for b in label_blocks)
    label_h = max(median_h, max(_block_h(b) for b in label_blocks))

    # Determine x boundary of the next label/column to the right on the same label line
    next_col_x: Optional[float] = None
    for blk in label_line.blocks:
        if blk not in label_blocks and _block_x0(blk) > label_x1 + 4.0:
            next_col_x = _block_x0(blk) - 4.0
            break

    max_dy = max(3.2 * label_h, 42.0)
    align_tol = max(2.0 * label_h, 24.0)
    word_gap = max(2.4 * median_h, page_width * 0.045)

    for next_idx in range(line_idx + 1, min(len(lines), line_idx + 4)):
        cand_line = lines[next_idx]
        if cand_line.page != label_line.page:
            break
        dy = cand_line.y_top - label_y1
        if dy < -4.0:
            continue
        if dy > max_dy:
            break
        if cand_line.is_table_header:
            break

        # Find blocks on cand_line that overlap x-range or closely align with label_blocks
        aligned_indices: list[int] = []
        for b_idx, blk in enumerate(cand_line.blocks):
            bx0, bx1 = _block_x0(blk), _block_x1(blk)
            overlap = min(label_x1, bx1) - max(label_x0, bx0)
            left_aligned = abs(bx0 - label_x0) <= align_tol
            right_aligned = abs(bx1 - label_x1) <= align_tol and spec.kind in ("amount", "discount")
            if overlap > 0 or left_aligned or right_aligned:
                if next_col_x is not None and bx0 >= next_col_x:
                    continue
                aligned_indices.append(b_idx)

        if not aligned_indices:
            continue

        first_idx = aligned_indices[0]
        if _starts_with_label(cand_line.blocks[first_idx].text):
            # Another label sits directly underneath; stop looking further down
            return None

        val_group = _collect_contiguous_blocks(
            cand_line.blocks,
            first_idx,
            word_gap=word_gap,
            x_limit=next_col_x,
        )
        group_text, group_spans = _build_segment_spans(val_group)

        parsed = _dispatch_parser(spec.kind, group_text, date_pref)
        if not parsed:
            continue

        value, raw_text, rel_start, rel_end = parsed
        matched_blocks = _blocks_for_char_span(group_spans, rel_start, rel_end)
        if not matched_blocks:
            matched_blocks = val_group

        field = make_extracted_field(
            value=value,
            blocks=matched_blocks,
            raw_text=raw_text,
        )
        return _Candidate(
            priority=0,
            strategy_rank=1,
            page=cand_line.page,
            y=_block_y0(matched_blocks[0]),
            field=field,
            prefer_bottom=spec.prefer_bottom,
        )

    return None


# ---------------------------------------------------------------------------
# Heuristic Fallbacks
# ---------------------------------------------------------------------------


def _extract_top_left_supplier_fallback(
    lines: list[_LineMeta],
    page_widths: dict[int, float],
    page_heights: dict[int, float],
    median_h: float,
    buyer_regions: list[tuple[int, float, float, float, float]],
    need_name: bool,
    need_address: bool,
) -> tuple[Optional[ExtractedField], Optional[ExtractedField]]:
    """Fallback extraction for supplier_name and supplier_address from page 1 top-left text."""
    if not (need_name or need_address):
        return None, None

    page1_lines = [lm for lm in lines if lm.page == 1]
    if not page1_lines:
        return None, None

    pw = page_widths.get(1, 600.0)
    ph = page_heights.get(1, 842.0)
    max_y = ph * 0.42

    name_field: Optional[ExtractedField] = None
    name_line_idx: Optional[int] = None
    name_x0: float = 0.0
    name_y1: float = 0.0
    addr_blocks_accum: list[OCRBlock] = []
    addr_texts: list[str] = []

    for idx, lm in enumerate(page1_lines[:10]):
        if lm.y_top > max_y:
            break
        if lm.is_table_header:
            break

        # Take the leftmost segment on this line
        segments = _split_line_into_segments(lm, page_width=pw, median_h=median_h)
        if not segments:
            continue
        left_seg = segments[0]
        if _block_x0(left_seg[0]) > pw * 0.52:
            continue
        if _in_buyer_region(left_seg[0], buyer_regions):
            break

        seg_text = line_text(left_seg).strip()
        if not seg_text or len(seg_text) < 2:
            continue

        if _BUYER_SECTION_RE.match(seg_text):
            break
        if _DOCUMENT_TITLE_RE.match(seg_text):
            continue
        if _CONTACT_LINE_RE.match(seg_text) or _starts_with_label(seg_text):
            if name_field is not None:
                # Reached metadata below supplier header (e.g., Tax ID:, Phone:)
                break
            continue

        # Skip pure dates or numeric lines
        if _parse_date(seg_text) is not None and len(seg_text) <= 20:
            continue
        if re.fullmatch(r"[\d\s\-/.,#$€£]+", seg_text):
            continue

        if name_field is None:
            if need_name:
                conf = round(average_confidence(left_seg) * 0.95, 4)
                name_field = make_extracted_field(
                    value=seg_text,
                    blocks=left_seg,
                    raw_text=seg_text,
                    confidence_override=conf,
                )
            name_line_idx = idx
            name_x0 = _block_x0(left_seg[0])
            name_y1 = max(_block_y1(b) for b in left_seg)
            if not need_address:
                break
            continue

        # Collect up to 2 address lines immediately underneath supplier_name
        if need_address and name_line_idx is not None:
            dy = lm.y_top - name_y1
            if dy > max(3.0 * median_h, 38.0):
                break
            if abs(_block_x0(left_seg[0]) - name_x0) > max(3.0 * median_h, 36.0):
                break
            addr_blocks_accum.extend(left_seg)
            addr_texts.append(seg_text)
            name_y1 = max(_block_y1(b) for b in left_seg)
            if len(addr_texts) >= 2:
                break

    addr_field: Optional[ExtractedField] = None
    if need_address and addr_blocks_accum:
        full_addr = ", ".join(addr_texts) if len(addr_texts) > 1 else addr_texts[0]
        conf = round(average_confidence(addr_blocks_accum) * 0.94, 4)
        addr_field = make_extracted_field(
            value=full_addr,
            blocks=addr_blocks_accum,
            raw_text=full_addr,
            confidence_override=conf,
        )

    return name_field, addr_field


def _extract_address_below_supplier_label(
    lines: list[_LineMeta],
    supplier_field: ExtractedField,
    page_widths: dict[int, float],
    median_h: float,
    buyer_regions: list[tuple[int, float, float, float, float]],
) -> Optional[ExtractedField]:
    """If supplier_name was found explicitly and address sits directly underneath it, extract it."""
    if not supplier_field.source:
        return None
    src_page = supplier_field.source.page
    sx0, sy0, _, sh = supplier_field.source.bbox
    sy1 = sy0 + sh
    pw = page_widths.get(src_page, 600.0)

    addr_blocks: list[OCRBlock] = []
    addr_texts: list[str] = []
    prev_y1 = sy1

    for lm in lines:
        if lm.page != src_page or lm.y_top < sy1 - 2.0:
            continue
        if lm.is_table_header:
            break
        dy = lm.y_top - prev_y1
        if dy > max(3.0 * median_h, 36.0):
            break

        segments = _split_line_into_segments(lm, page_width=pw, median_h=median_h)
        matched_seg: Optional[list[OCRBlock]] = None
        for seg in segments:
            if abs(_block_x0(seg[0]) - sx0) <= max(3.0 * median_h, 36.0):
                matched_seg = seg
                break
        if not matched_seg:
            break
        if _in_buyer_region(matched_seg[0], buyer_regions):
            break

        seg_text = line_text(matched_seg).strip()
        if (
            not seg_text
            or _BUYER_SECTION_RE.match(seg_text)
            or _DOCUMENT_TITLE_RE.match(seg_text)
            or _CONTACT_LINE_RE.match(seg_text)
            or _starts_with_label(seg_text)
        ):
            break

        addr_blocks.extend(matched_seg)
        addr_texts.append(seg_text)
        prev_y1 = max(_block_y1(b) for b in matched_seg)
        if len(addr_texts) >= 2:
            break

    if not addr_blocks:
        return None

    full_addr = ", ".join(addr_texts) if len(addr_texts) > 1 else addr_texts[0]
    return make_extracted_field(
        value=full_addr,
        blocks=addr_blocks,
        raw_text=full_addr,
        confidence_override=round(average_confidence(addr_blocks) * 0.92, 4),
    )


def _extract_bank_name_fallback(
    lines: list[_LineMeta],
    page_widths: dict[int, float],
    median_h: float,
) -> Optional[ExtractedField]:
    """Fallback bank_name extraction from top header lines on BANK_TRANSFER_SLIP."""
    page1_lines = [lm for lm in lines if lm.page == 1]
    pw = page_widths.get(1, 600.0)
    for lm in page1_lines[:6]:
        segments = _split_line_into_segments(lm, page_width=pw, median_h=median_h)
        for seg in segments:
            seg_text = line_text(seg).strip()
            if _DOCUMENT_TITLE_RE.match(seg_text):
                continue
            if re.search(r"\bbank\b", seg_text, re.IGNORECASE) and not _starts_with_label(seg_text):
                return make_extracted_field(
                    value=seg_text,
                    blocks=seg,
                    raw_text=seg_text,
                    confidence_override=round(average_confidence(seg) * 0.92, 4),
                )
    return None


def _extract_currency_fallback(
    lines: list[_LineMeta],
    extracted_fields: dict[str, ExtractedField],
) -> Optional[ExtractedField]:
    """Infer currency from monetary total blocks or any currency-prefixed amount block."""
    # First check lines containing extracted grand_total / transfer_amount / subtotal
    preferred_keys = ("grand_total", "transfer_amount", "subtotal", "tax_amount")
    preferred_pages_y: list[tuple[int, float]] = []
    for key in preferred_keys:
        ef = extracted_fields.get(key)
        if ef and ef.source:
            preferred_pages_y.append((ef.source.page, ef.source.bbox[1]))

    # Scan matching lines first, then all blocks
    for p, y in preferred_pages_y:
        for lm in lines:
            if lm.page == p and abs(lm.y_top - y) <= 10.0:
                for blk in lm.blocks:
                    parsed = _parse_currency(blk.text)
                    if parsed:
                        code, raw, _, _ = parsed
                        return make_extracted_field(
                            value=code,
                            blocks=[blk],
                            raw_text=raw,
                            confidence_override=round(average_confidence([blk]) * 0.94, 4),
                        )

    # Scan all blocks for currency symbol/code adjacent to a number
    amount_with_ccy_re = re.compile(
        r"(?:(US\$|AU\$|CA\$|SG\$|HK\$|NZ\$|A\$|C\$|S\$|Rs\.?|SLRs?|"
        r"USD|EUR|GBP|LKR|INR|THB|JPY|CNY|RMB|AUD|CAD|SGD|HKD|NZD|CHF|AED|MYR|"
        r"[$€£₹฿¥])\s*\d|\d[\d.,]*\s*(USD|EUR|GBP|LKR|INR|THB|JPY|CNY|RMB|AUD|CAD|SGD|HKD|NZD|CHF|AED|MYR|Rs\.?))",
        re.IGNORECASE,
    )
    for lm in lines:
        for blk in lm.blocks:
            m = amount_with_ccy_re.search(blk.text)
            if m:
                raw = m.group(1) or m.group(2)
                code = _CURRENCY_MAP.get(raw.lower())
                if code:
                    return make_extracted_field(
                        value=code,
                        blocks=[blk],
                        raw_text=raw,
                        confidence_override=round(average_confidence([blk]) * 0.92, 4),
                    )
    return None


def _extract_remarks_references_fallback(
    lines: list[_LineMeta],
    extracted_fields: dict[str, ExtractedField],
) -> None:
    """Scan Remarks/Narration/Purpose lines for embedded INV-/PO-/GRN- references."""
    remarks_re = re.compile(
        r"\b(?:remarks?|narration|purpose|payment\s+(?:for|details|purpose)|memo|description)\b",
        re.IGNORECASE,
    )
    ref_patterns: list[tuple[str, re.Pattern[str]]] = [
        ("invoice_reference", re.compile(r"\b(INV[-/#]?\d[\w\-/]*)\b", re.IGNORECASE)),
        ("po_reference", re.compile(r"\b(PO[-/#]?\d[\w\-/]*)\b", re.IGNORECASE)),
        ("grn_reference", re.compile(r"\b(GRN[-/#]?\d[\w\-/]*)\b", re.IGNORECASE)),
    ]

    for lm in lines:
        if not remarks_re.search(lm.text):
            continue
        for field_name, pattern in ref_patterns:
            if field_name in extracted_fields:
                continue
            m = pattern.search(lm.text)
            if m:
                val = m.group(1).strip(".,;:")
                val_blocks = _blocks_for_char_span(lm.spans, m.start(1), m.end(1))
                if val_blocks:
                    extracted_fields[field_name] = make_extracted_field(
                        value=val,
                        blocks=val_blocks,
                        raw_text=val,
                        confidence_override=round(average_confidence(val_blocks) * 0.90, 4),
                    )


# ---------------------------------------------------------------------------
# Public Entry Point
# ---------------------------------------------------------------------------


def extract_headers(
    blocks: list[OCRBlock],
    document_type: DocumentType,
) -> ExtractedHeaders:
    """Extract structured header fields with bounding-box provenance from OCR blocks.

    Supports same-line ``Label: Value`` spans (attaching only the matching value
    block(s) to ``source`` when possible), spatial right-of-label lookup on the
    same visual line, spatial below-label lookup with overlapping x-range, and
    document-type-aware fallbacks.
    """
    if not blocks:
        return ExtractedHeaders()

    lines = _build_line_metas(blocks)
    if not lines:
        return ExtractedHeaders()

    page_widths, page_heights, median_h = _estimate_page_dimensions(blocks)
    date_pref = _detect_document_date_preference(lines)
    buyer_regions = _find_buyer_regions(lines)
    specs = _build_field_specs(document_type)

    best_candidates: dict[str, _Candidate] = {}

    for spec in specs:
        compiled_patterns = [
            (_compile_label_regex(pat, spec.allow_percentage_in_label), prio)
            for pat, prio in spec.patterns
        ]

        for line_idx, lm in enumerate(lines):
            # Ignore table headers so column headers like "Total" or "Amount" do not trigger totals
            if lm.is_table_header and spec.kind in ("amount", "discount"):
                continue

            pw = page_widths.get(lm.page, 600.0)
            segments = _split_line_into_segments(lm, page_width=pw, median_h=median_h)

            for seg in segments:
                # Skip generic supplier/tax fields inside a Bill-To / Buyer section
                in_buyer = _in_buyer_region(seg[0], buyer_regions)

                for label_re, priority in compiled_patterns:
                    if (
                        in_buyer
                        and spec.field_name in ("supplier_name", "supplier_address", "supplier_tax_id")
                        and priority < 95
                    ):
                        continue

                    # Strategy 1: Inline `Label: Value` inside this segment
                    cand = _extract_inline_from_segment(seg, label_re, spec, date_pref, lm)
                    if cand is not None:
                        cand.priority = priority
                        prev = best_candidates.get(spec.field_name)
                        if prev is None or cand.sort_key() > prev.sort_key():
                            best_candidates[spec.field_name] = cand
                        continue

                    # Check if this segment is a standalone label (no inline value)
                    label_blocks = _is_standalone_label_segment(seg, label_re)
                    if not label_blocks:
                        continue

                    # Strategy 2: Spatial right-of-label on the same visual line
                    right_cand = _extract_right_of_label(
                        line=lm,
                        label_blocks=label_blocks,
                        spec=spec,
                        date_pref=date_pref,
                        page_width=pw,
                        median_h=median_h,
                    )

                    # Strategy 3: Spatial below-label on subsequent visual line
                    below_cand: Optional[_Candidate] = None
                    if right_cand is None or spec.kind == "text":
                        below_cand = _extract_below_label(
                            lines=lines,
                            line_idx=line_idx,
                            label_blocks=label_blocks,
                            spec=spec,
                            date_pref=date_pref,
                            page_width=pw,
                            median_h=median_h,
                        )

                    # For free-text fields where right-of-label is across a wide gap and below-label exists directly underneath, prefer below-label
                    chosen: Optional[_Candidate] = right_cand
                    if right_cand is not None and below_cand is not None and spec.kind == "text":
                        right_gap = (
                            right_cand.field.source.bbox[0] - max(_block_x1(b) for b in label_blocks)
                            if right_cand.field.source
                            else 0.0
                        )
                        if right_gap > pw * 0.25:
                            chosen = below_cand
                    elif chosen is None:
                        chosen = below_cand

                    if chosen is not None:
                        chosen.priority = priority
                        prev = best_candidates.get(spec.field_name)
                        if prev is None or chosen.sort_key() > prev.sort_key():
                            best_candidates[spec.field_name] = chosen

    extracted: dict[str, ExtractedField] = {
        name: cand.field for name, cand in best_candidates.items()
    }

    # --- Post-processing & Fallbacks ---

    # 1. Supplier name & address fallback from page 1 top-left (for non-bank-slip documents)
    if document_type != DocumentType.BANK_TRANSFER_SLIP:
        if "supplier_name" in extracted and "supplier_address" not in extracted:
            below_addr = _extract_address_below_supplier_label(
                lines=lines,
                supplier_field=extracted["supplier_name"],
                page_widths=page_widths,
                median_h=median_h,
                buyer_regions=buyer_regions,
            )
            if below_addr is not None:
                extracted["supplier_address"] = below_addr

        need_name = "supplier_name" not in extracted
        need_addr = "supplier_address" not in extracted
        if need_name or need_addr:
            fb_name, fb_addr = _extract_top_left_supplier_fallback(
                lines=lines,
                page_widths=page_widths,
                page_heights=page_heights,
                median_h=median_h,
                buyer_regions=buyer_regions,
                need_name=need_name,
                need_address=need_addr,
            )
            if need_name and fb_name is not None:
                extracted["supplier_name"] = fb_name
            if need_addr and fb_addr is not None:
                extracted["supplier_address"] = fb_addr

    # 2. Bank transfer slip specific fallbacks
    if document_type == DocumentType.BANK_TRANSFER_SLIP:
        if "bank_name" not in extracted:
            fb_bank = _extract_bank_name_fallback(lines, page_widths, median_h)
            if fb_bank is not None:
                extracted["bank_name"] = fb_bank
        if "document_number" not in extracted and "transfer_reference" in extracted:
            extracted["document_number"] = extracted["transfer_reference"]
        if "transfer_reference" not in extracted and "document_number" in extracted:
            extracted["transfer_reference"] = extracted["document_number"]
        if "document_date" not in extracted and "transfer_date" in extracted:
            extracted["document_date"] = extracted["transfer_date"]

    # 3. Embedded references in Remarks / Narration / Purpose lines
    _extract_remarks_references_fallback(lines, extracted)

    # 4. Currency fallback from monetary total / amount blocks
    if "currency" not in extracted:
        fb_ccy = _extract_currency_fallback(lines, extracted)
        if fb_ccy is not None:
            extracted["currency"] = fb_ccy

    return ExtractedHeaders(**extracted)
