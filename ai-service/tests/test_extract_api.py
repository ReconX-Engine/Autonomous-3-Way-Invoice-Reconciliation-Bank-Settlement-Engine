"""End-to-end API tests for document extraction and strict A3WIRBSE-38 bounding-box provenance."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI
from fastapi.testclient import TestClient

from app.extraction.ocr_bridge import extract_from_ocr_result
from app.extraction.pipeline import extract_document
from app.schemas.extraction import DocumentType, ExtractFromBlocksRequest, ExtractionResponse

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = TESTS_DIR / "fixtures"

test_app = FastAPI()


@test_app.post("/extract/from-blocks", response_model=ExtractionResponse)
def _extract_from_blocks(payload: ExtractFromBlocksRequest):
    return extract_document(payload.blocks)


@test_app.post("/extract/from-ocr", response_model=ExtractionResponse)
def _extract_from_ocr(payload: dict[str, Any] = Body(...)):
    return extract_from_ocr_result(payload)


client = TestClient(test_app)


def _load_fixture(filename: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))


def _assert_valid_source(source: Any, label: str) -> None:
    assert isinstance(source, dict), f"{label} missing source"
    assert isinstance(source.get("page"), int) and source["page"] >= 1, f"{label} invalid page"
    bbox = source.get("bbox")
    assert isinstance(bbox, list) and len(bbox) == 4, f"{label} invalid bbox"
    assert bbox[0] >= 0 and bbox[1] >= 0 and bbox[2] > 0 and bbox[3] > 0, f"{label} non-positive bbox"
    norm = source.get("normalized_bbox")
    assert isinstance(norm, list) and len(norm) == 4, f"{label} missing normalized_bbox"
    for coord in norm:
        assert 0.0 <= coord <= 1.0, f"{label} normalized_bbox out of range"


def _assert_all_provenance(body: dict[str, Any]) -> None:
    for field_name, field in body["headers"].items():
        if field is not None and field.get("value") is not None:
            _assert_valid_source(field.get("source"), f"headers.{field_name}")

    for idx, item in enumerate(body["line_items"]):
        _assert_valid_source(item.get("source"), f"line_items[{idx}]")
        for cell_name in ("description", "product_ref", "unit", "quantity", "unit_price", "line_total"):
            cell = item.get(cell_name)
            if cell is not None and cell.get("value") is not None:
                _assert_valid_source(cell.get("source"), f"line_items[{idx}].{cell_name}")


def test_extract_from_blocks_all_four_fixtures_with_provenance():
    expected = {
        "sample_po_ocr.json": (DocumentType.PURCHASE_ORDER.value, "PO-1001", 1),
        "sample_grn_ocr.json": (DocumentType.GOODS_RECEIVED_NOTE.value, "GRN-502", 1),
        "sample_invoice_ocr.json": (DocumentType.SUPPLIER_INVOICE.value, "INV-9921", 1),
        "sample_bank_slip_ocr.json": (DocumentType.BANK_TRANSFER_SLIP.value, "BTS-7781", 0),
    }

    for filename, (doc_type, doc_num, item_count) in expected.items():
        res = client.post("/extract/from-blocks", json=_load_fixture(filename))
        assert res.status_code == 200, filename
        body = res.json()
        assert body["document_type"] == doc_type
        assert body["headers"]["document_number"]["value"] == doc_num
        assert len(body["line_items"]) == item_count
        _assert_all_provenance(body)


def test_extract_from_ocr_endpoint_with_polygon_boxes():
    ocr_payload = {
        "pages": [
            {
                "page": 1,
                "source": "ocr",
                "width": 612,
                "height": 792,
                "lines": [
                    {
                        "text": "TAX INVOICE",
                        "box": [[220, 40], [380, 40], [380, 65], [220, 65]],
                        "confidence": 0.99,
                    },
                    {
                        "text": "Invoice No: INV-4001",
                        "box": [[400, 90], [560, 90], [560, 110], [400, 110]],
                        "confidence": 0.98,
                    },
                    {
                        "text": "Grand Total: $1,250.00",
                        "box": [[400, 600], [560, 600], [560, 620], [400, 620]],
                        "confidence": 0.97,
                    },
                ],
            }
        ],
        "seconds": 0.2,
    }
    res = client.post("/extract/from-ocr", json=ocr_payload)
    assert res.status_code == 200
    body = res.json()
    assert body["document_type"] == DocumentType.SUPPLIER_INVOICE.value
    assert body["headers"]["document_number"]["value"] == "INV-4001"
    assert body["headers"]["grand_total"]["value"] == 1250.0
    _assert_all_provenance(body)


def test_review_flags_on_empty_blocks():
    res = client.post("/extract/from-blocks", json={"blocks": []})
    assert res.status_code == 200
    body = res.json()
    assert body["document_type"] == DocumentType.UNKNOWN.value
    assert body["needs_review"] is True
    assert len(body["review_reasons"]) >= 1


def test_extract_from_blocks_validates_totals_and_flags_mismatch():
    valid_res = client.post("/extract/from-blocks", json=_load_fixture("sample_invoice_ocr.json"))
    assert valid_res.status_code == 200
    valid_body = valid_res.json()
    assert valid_body["needs_review"] is False
    assert valid_body["review_reasons"] == []

    mismatch_fixture = _load_fixture("sample_invoice_ocr.json")
    for block in mismatch_fixture["blocks"]:
        if block.get("text") == "$55,125.00":
            block["text"] = "$99,999.00"
            break

    bad_res = client.post("/extract/from-blocks", json=mismatch_fixture)
    assert bad_res.status_code == 200
    bad_body = bad_res.json()
    assert bad_body["needs_review"] is True
    assert any("Grand total" in reason for reason in bad_body["review_reasons"])
