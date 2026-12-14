"""Bounding box geometry and visual line grouping helpers for OCR blocks."""

from collections import defaultdict
from typing import Optional, Union

from app.schemas.extraction import ExtractedField, OCRBlock, SourceLocation


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def merge_bboxes(blocks: list[OCRBlock]) -> list[float]:
    """Compute the enclosing [x, y, width, height] bounding box across OCR blocks."""
    if not blocks:
        return [0.0, 0.0, 0.0, 0.0]

    min_x = min(block.bbox[0] for block in blocks)
    min_y = min(block.bbox[1] for block in blocks)
    max_x = max(block.bbox[0] + max(block.bbox[2], 0.0) for block in blocks)
    max_y = max(block.bbox[1] + max(block.bbox[3], 0.0) for block in blocks)

    return [
        round(float(min_x), 4),
        round(float(min_y), 4),
        round(float(max(0.0, max_x - min_x)), 4),
        round(float(max(0.0, max_y - min_y)), 4),
    ]


def normalize_bbox(
    bbox: list[float],
    page_width: Optional[float],
    page_height: Optional[float],
) -> Optional[list[float]]:
    """Normalize an absolute [x, y, w, h] box into [nx, ny, nw, nh] in the 0..1 range."""
    if (
        not bbox
        or len(bbox) != 4
        or page_width is None
        or page_height is None
        or page_width <= 0
        or page_height <= 0
    ):
        return None

    x, y, w, h = bbox
    nx = _clamp(x / page_width)
    ny = _clamp(y / page_height)
    nw = _clamp(w / page_width)
    nh = _clamp(h / page_height)
    return [round(nx, 4), round(ny, 4), round(nw, 4), round(nh, 4)]


def average_confidence(blocks: list[OCRBlock]) -> float:
    """Compute the mean OCR confidence score across blocks, clamped to [0.0, 1.0]."""
    if not blocks:
        return 0.0

    mean_conf = sum(block.confidence for block in blocks) / len(blocks)
    return round(_clamp(float(mean_conf)), 4)


def build_source_location(blocks: list[OCRBlock]) -> Optional[SourceLocation]:
    """Build a SourceLocation covering the provided OCR blocks on their primary page."""
    if not blocks:
        return None

    primary_page = min(block.page for block in blocks)
    page_blocks = [block for block in blocks if block.page == primary_page]

    page_width: Optional[float] = None
    page_height: Optional[float] = None
    for block in page_blocks:
        if (
            block.page_width is not None
            and block.page_height is not None
            and block.page_width > 0
            and block.page_height > 0
        ):
            page_width = block.page_width
            page_height = block.page_height
            break

    merged = merge_bboxes(page_blocks)
    normalized = normalize_bbox(merged, page_width, page_height)
    return SourceLocation(
        page=primary_page,
        bbox=merged,
        normalized_bbox=normalized,
    )


def make_extracted_field(
    value: Union[str, float, None],
    blocks: list[OCRBlock],
    raw_text: Optional[str] = None,
    confidence_override: Optional[float] = None,
) -> ExtractedField:
    """Construct an ExtractedField with provenance and confidence derived from blocks."""
    if raw_text is None and blocks:
        joined = line_text(blocks)
        resolved_raw_text: Optional[str] = joined if joined else None
    else:
        resolved_raw_text = raw_text

    if confidence_override is not None:
        confidence = round(_clamp(float(confidence_override)), 4)
    else:
        confidence = average_confidence(blocks)

    source = build_source_location(blocks)
    return ExtractedField(
        value=value,
        raw_text=resolved_raw_text,
        confidence=confidence,
        source=source,
    )


def group_blocks_into_lines(
    blocks: list[OCRBlock],
    y_tolerance: float = 8.0,
) -> list[list[OCRBlock]]:
    """Group OCR blocks into visual lines per page, sorted top-to-bottom and left-to-right."""
    if not blocks:
        return []

    by_page: dict[int, list[OCRBlock]] = defaultdict(list)
    for block in blocks:
        if block.text and block.text.strip():
            by_page[block.page].append(block)

    all_lines: list[list[OCRBlock]] = []

    for page in sorted(by_page.keys()):
        page_blocks = sorted(
            by_page[page],
            key=lambda b: (b.bbox[1] + b.bbox[3] / 2.0, b.bbox[0]),
        )

        # Each cluster stores (running_center_y_sum, blocks_in_line)
        clusters: list[tuple[float, list[OCRBlock]]] = []
        for block in page_blocks:
            center_y = block.bbox[1] + block.bbox[3] / 2.0
            if not clusters:
                clusters.append((center_y, [block]))
                continue

            last_sum, last_blocks = clusters[-1]
            last_avg_y = last_sum / len(last_blocks)
            if abs(center_y - last_avg_y) <= y_tolerance:
                last_blocks.append(block)
                clusters[-1] = (last_sum + center_y, last_blocks)
            else:
                clusters.append((center_y, [block]))

        clusters.sort(key=lambda item: item[0] / len(item[1]))
        for _, line_blocks in clusters:
            line_blocks.sort(key=lambda b: (b.bbox[0], b.bbox[1]))
            all_lines.append(line_blocks)

    return all_lines


def line_text(line: list[OCRBlock]) -> str:
    """Join non-empty text snippets in a line with single spaces."""
    parts = [block.text.strip() for block in line if block.text and block.text.strip()]
    return " ".join(parts)
