"""Tests for bridging Member 1's PaddleOCR/pdfplumber output into Member 2's extraction pipeline."""

from __future__ import annotations

import json
from pathlib import Path

from app.extraction.ocr_bridge import extract_from_ocr_result, ocr_result_to_blocks
from app.schemas.extraction import DocumentType, ExtractionResponse

FIXTURES_DIR = Path(__file__).parent / "fixtures"
DOCS_EXAMPLE = Path(__file__).resolve().parents[2] / "docs" / "extract_contract_example.json"


def _blocks_to_member1_ocr_payload(blocks: list[dict]) -> dict:
    """Convert fixture OCRBlock entries into Member 1's 4-corner polygon OCR output format."""
    pages_map: dict[int, dict] = {}
    for b in blocks:
        page = int(b.get("page", 1))
        if page not in pages_map:
            pages_map[page] = {
                "page": page,
                "source": "ocr",
                "width": b.get("page_width", 612.0),
                "height": b.get("page_height", 792.0),
                "lines": [],
            }
        x, y, w, h = b["bbox"]
        pages_map[page]["lines"].append(
            {
                "text": b["text"],
                "box": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]],
                "confidence": b.get("confidence", 1.0),
            }
        )
    return {"pages": [pages_map[p] for p in sorted(pages_map)], "seconds": 0.25}


def test_ocr_result_to_blocks_converts_tilted_polygon():
    ocr_result = {
        "pages": [
            {
                "page": 1,
                "source": "ocr",
                "width": 1700,
                "height": 2200,
                "lines": [
                    {
                        "text": "Invoice No: INV-9921",
                        "box": [[102, 50], [310, 52], [308, 78], [100, 76]],
                        "confidence": 0.97,
                    },
                    {"text": "   ", "box": [[0, 0], [10, 0], [10, 10], [0, 10]], "confidence": 0.5},
                    {"text": "Invalid box", "box": [[0, 0]], "confidence": 0.9},
                ],
            }
        ],
        "seconds": 0.12,
    }

    blocks = ocr_result_to_blocks(ocr_result)
    assert len(blocks) == 1
    assert blocks[0].text == "Invoice No: INV-9921"
    assert blocks[0].page == 1
    assert blocks[0].bbox == [100.0, 50.0, 210.0, 28.0]
    assert blocks[0].page_width == 1700.0
    assert blocks[0].page_height == 2200.0
    assert blocks[0].confidence == 0.97


def test_extract_from_ocr_result_all_four_document_types():
    cases = [
        ("sample_po_ocr.json", DocumentType.PURCHASE_ORDER, "PO-1001", 1),
        ("sample_grn_ocr.json", DocumentType.GOODS_RECEIVED_NOTE, "GRN-502", 1),
        ("sample_invoice_ocr.json", DocumentType.SUPPLIER_INVOICE, "INV-9921", 1),
        ("sample_bank_slip_ocr.json", DocumentType.BANK_TRANSFER_SLIP, "BTS-7781", 0),
    ]

    for filename, expected_type, expected_doc_num, expected_items in cases:
        raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
        ocr_payload = _blocks_to_member1_ocr_payload(raw["blocks"])

        result = extract_from_ocr_result(ocr_payload)
        assert result.document_type == expected_type, filename
        assert result.headers.document_number is not None, filename
        assert result.headers.document_number.value == expected_doc_num, filename
        assert result.headers.document_number.source is not None, filename
        assert result.headers.document_number.source.page >= 1
        assert len(result.headers.document_number.source.bbox) == 4
        assert len(result.line_items) == expected_items, filename


def test_docs_contract_example_matches_schema():
    data = json.loads(DOCS_EXAMPLE.read_text(encoding="utf-8"))
    validated = ExtractionResponse.model_validate(data)
    assert validated.document_type == DocumentType.SUPPLIER_INVOICE
    assert len(validated.line_items) >= 1
