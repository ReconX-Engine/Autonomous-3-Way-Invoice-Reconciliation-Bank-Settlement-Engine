"""Bridge between Member 1's PaddleOCR/pdfplumber output and Member 2's extraction pipeline."""

from __future__ import annotations

from typing import Any

from app.extraction.pipeline import extract_document
from app.schemas.extraction import ExtractionResponse, OCRBlock


def ocr_result_to_blocks(ocr_result: dict[str, Any]) -> list[OCRBlock]:
    """Convert Member 1's OCR response dict into positioned OCRBlock objects.

    Member 1's `process()` / `process_document()` returns:
        {
            "pages": [
                {
                    "page": 1,
                    "source": "text_layer" | "ocr",
                    "width": 1700,
                    "height": 2200,
                    "lines": [
                        {
                            "text": "Invoice No: INV-9921",
                            "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                            "confidence": 0.98
                        }
                    ]
                }
            ],
            "seconds": 0.42
        }
    """
    blocks: list[OCRBlock] = []
    if not isinstance(ocr_result, dict):
        return blocks

    for page_data in ocr_result.get("pages", []) or []:
        if not isinstance(page_data, dict):
            continue

        page_num = max(1, int(page_data.get("page", 1)))
        raw_width = page_data.get("width")
        raw_height = page_data.get("height")
        page_width = float(raw_width) if raw_width and float(raw_width) > 0 else None
        page_height = float(raw_height) if raw_height and float(raw_height) > 0 else None

        for line in page_data.get("lines", []) or []:
            if not isinstance(line, dict):
                continue

            text = str(line.get("text", "")).strip()
            if not text:
                continue

            box = line.get("box") or []
            if len(box) < 4:
                continue

            try:
                xs = [float(pt[0]) for pt in box]
                ys = [float(pt[1]) for pt in box]
            except (TypeError, ValueError, IndexError):
                continue

            x = min(xs)
            y = min(ys)
            width = max(xs) - x
            height = max(ys) - y
            if width <= 0 or height <= 0:
                continue

            confidence = float(line.get("confidence", 1.0))
            confidence = max(0.0, min(1.0, confidence))

            blocks.append(
                OCRBlock(
                    text=text,
                    page=page_num,
                    bbox=[x, y, width, height],
                    confidence=confidence,
                    page_width=page_width,
                    page_height=page_height,
                )
            )

    return blocks


def extract_from_ocr_result(ocr_result: dict[str, Any]) -> ExtractionResponse:
    """Run Member 2 classification, header/line-item extraction, and bbox linking on OCR output."""
    blocks = ocr_result_to_blocks(ocr_result)
    return extract_document(blocks)
