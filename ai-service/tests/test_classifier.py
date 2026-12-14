"""Unit tests for rule-based procurement and settlement document classification."""

from app.extraction.classifier import classify_document
from app.schemas.extraction import DocumentType, OCRBlock


def _block(
    text: str,
    y: float,
    *,
    x: float = 48.0,
    w: float = 240.0,
    h: float = 16.0,
    page: int = 1,
    page_width: float | None = 600.0,
    page_height: float | None = 800.0,
    confidence: float = 0.98,
) -> OCRBlock:
    """Create a synthetic OCRBlock with deterministic page geometry."""
    return OCRBlock(
        text=text,
        page=page,
        bbox=[x, y, w, h],
        confidence=confidence,
        page_width=page_width,
        page_height=page_height,
    )


def test_classify_purchase_order() -> None:
    blocks = [
        _block("PURCHASE ORDER", y=36.0),
        _block("PO Number: PO-2026-00109", y=72.0),
        _block("Order Date: 2026-03-01", y=96.0),
        _block("Ship To: Central Plant Warehouse, Bangkok", y=120.0),
        _block("Expected Delivery: 2026-03-10", y=144.0),
        _block("Item Description", y=240.0, x=48.0, w=160.0),
        _block("Ordered Qty", y=240.0, x=260.0, w=90.0),
        _block("Subtotal: 25,000.00", y=560.0),
        _block("VAT 7%: 1,750.00", y=584.0),
        _block("Grand Total: 26,750.00", y=608.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.PURCHASE_ORDER
    assert 0.80 <= confidence <= 1.0
    assert review_reasons == []


def test_classify_goods_received_note_with_po_reference() -> None:
    blocks = [
        _block("GOODS RECEIVED NOTE", y=40.0),
        _block("GRN No: GRN-2026-00215", y=76.0),
        _block("PO Number: PO-2026-00109", y=100.0),
        _block("Delivery Date: 2026-03-10", y=124.0),
        _block("Warehouse: Bangkok Receiving Bay 2", y=148.0),
        _block("Ordered Qty", y=260.0, x=240.0, w=90.0),
        _block("Received Qty", y=260.0, x=350.0, w=90.0),
        _block("Accepted Qty", y=260.0, x=450.0, w=90.0),
        _block("Received By: Somchai Prasert", y=640.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.GOODS_RECEIVED_NOTE
    assert 0.80 <= confidence <= 1.0
    assert review_reasons == []


def test_classify_delivery_note_as_goods_received_note() -> None:
    blocks = [
        _block("DELIVERY NOTE", y=32.0),
        _block("Delivery Date: 2026-03-11", y=70.0),
        _block("Warehouse: North Distribution Center", y=96.0),
        _block("Quantity Received: 50 PCS", y=280.0),
        _block("Inspected By: Quality Team", y=610.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.GOODS_RECEIVED_NOTE
    assert 0.75 <= confidence <= 1.0
    assert review_reasons == []


def test_classify_supplier_invoice() -> None:
    blocks = [
        _block("TAX INVOICE", y=36.0),
        _block("Invoice No: INV-2026-00418", y=72.0),
        _block("Invoice Date: 2026-03-15", y=96.0),
        _block("Due Date: 2026-04-14", y=120.0),
        _block("Bill To: Buyer Manufacturing Co., Ltd.", y=156.0),
        _block("Subtotal: 25,000.00", y=540.0),
        _block("VAT 7%: 1,750.00", y=564.0),
        _block("Amount Due: 26,750.00", y=588.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.SUPPLIER_INVOICE
    assert 0.85 <= confidence <= 1.0
    assert review_reasons == []


def test_supplier_invoice_with_po_reference_is_not_misclassified_as_po() -> None:
    blocks = [
        _block("Acme Industrial Supplies Co., Ltd.", y=36.0, x=48.0, w=260.0),
        _block("TAX INVOICE", y=36.0, x=380.0, w=140.0),
        _block("Invoice No: INV-2026-00418", y=76.0),
        _block("PO Number: PO-1001", y=100.0),
        _block("Purchase Order", y=124.0, x=48.0, w=110.0),
        _block(": PO-1001", y=124.0, x=162.0, w=90.0),
        _block("GRN Ref: GRN-2026-00215", y=148.0),
        _block("Due Date: 2026-04-14", y=172.0),
        _block("Subtotal: 25,000.00", y=520.0),
        _block("VAT 7%: 1,750.00", y=544.0),
        _block("Amount Due: 26,750.00", y=568.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.SUPPLIER_INVOICE
    assert 0.85 <= confidence <= 1.0
    assert review_reasons == []


def test_supplier_invoice_without_title_banner_using_supporting_fields() -> None:
    blocks = [
        _block("Acme Industrial Supplies Co., Ltd.", y=42.0),
        _block("Tax ID: 0105551234567", y=66.0),
        _block("Invoice No: INV-2026-00418", y=90.0),
        _block("PO Ref: PO-2026-00109", y=114.0),
        _block("GRN Ref: GRN-2026-00215", y=138.0),
        _block("Invoice Date: 15/03/2026", y=162.0),
        _block("Due Date: 14/04/2026", y=186.0),
        _block("Subtotal: 25,000.00", y=520.0),
        _block("VAT 7%: 1,750.00", y=544.0),
        _block("Grand Total: 26,750.00", y=568.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.SUPPLIER_INVOICE
    assert 0.75 <= confidence <= 1.0
    assert review_reasons == []


def test_classify_bank_transfer_slip() -> None:
    blocks = [
        _block("BANK TRANSFER SLIP", y=34.0),
        _block("Transaction Ref: UTR20260320001928", y=74.0),
        _block("Transfer Date: 2026-03-20", y=98.0),
        _block("Beneficiary Name: Acme Industrial Supplies Co., Ltd.", y=136.0),
        _block("SWIFT Code: BKKBTHBK", y=160.0),
        _block("IBAN: TH0012345678901234", y=184.0),
        _block("Transferred Amount: 26,750.00 THB", y=224.0),
        _block("Invoice Ref: INV-2026-00418", y=260.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.BANK_TRANSFER_SLIP
    assert 0.85 <= confidence <= 1.0
    assert review_reasons == []


def test_classify_payment_advice_as_bank_transfer_slip() -> None:
    blocks = [
        _block("PAYMENT ADVICE", y=40.0),
        _block("Payment Ref: PAY-884422", y=80.0),
        _block("Value Date: 2026-03-22", y=104.0),
        _block("Beneficiary: Global Parts Co., Ltd.", y=140.0),
        _block("Account Number: 123-4-56789-0", y=164.0),
        _block("Amount Transferred: 15,200.00 USD", y=200.0),
        _block("Payment for Invoice #INV-9901", y=240.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.BANK_TRANSFER_SLIP
    assert 0.85 <= confidence <= 1.0
    assert review_reasons == []


def test_top_quarter_title_outweighs_lower_body_title_mention() -> None:
    top_title_blocks = [
        _block("INVOICE", y=40.0),
        _block("Invoice No: INV-2026-0099", y=120.0),
        _block("Due Date: 2026-04-30", y=144.0),
        _block("This billing statement references your purchase order terms.", y=620.0),
    ]
    body_title_blocks = [
        _block("Invoice No: INV-2026-0099", y=120.0),
        _block("Due Date: 2026-04-30", y=144.0),
        _block("INVOICE", y=620.0),
    ]

    top_type, top_conf, top_reasons = classify_document(top_title_blocks)
    body_type, body_conf, body_reasons = classify_document(body_title_blocks)

    assert top_type == DocumentType.SUPPLIER_INVOICE
    assert body_type == DocumentType.SUPPLIER_INVOICE
    assert top_reasons == []
    assert body_reasons == []
    assert top_conf > body_conf


def test_empty_and_whitespace_blocks_return_unknown() -> None:
    empty_type, empty_conf, empty_reasons = classify_document([])
    assert empty_type == DocumentType.UNKNOWN
    assert empty_conf == 0.0
    assert len(empty_reasons) >= 1

    blank_type, blank_conf, blank_reasons = classify_document(
        [_block("   ", y=20.0), _block("\n\t", y=40.0)]
    )
    assert blank_type == DocumentType.UNKNOWN
    assert blank_conf == 0.0
    assert len(blank_reasons) >= 1


def test_unrecognized_text_returns_unknown() -> None:
    blocks = [
        _block("Quarterly Engineering Sync Notes", y=40.0),
        _block("Attendees: Alice, Bob, Charlie", y=80.0),
        _block("Action item: prepare Q3 architecture slides.", y=120.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.UNKNOWN
    assert confidence == 0.0
    assert len(review_reasons) >= 1


def test_weak_single_keyword_returns_unknown() -> None:
    blocks = [
        _block("Internal Summary Sheet", y=40.0),
        _block("Subtotal: 500.00", y=200.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.UNKNOWN
    assert 0.0 <= confidence <= 0.35
    assert len(review_reasons) >= 1


def test_ambiguous_conflicting_document_returns_unknown() -> None:
    blocks = [
        _block("Order Date: 2026-03-01", y=100.0),
        _block("Ship To: Main Plant", y=130.0),
        _block("Invoice Date: 2026-03-01", y=160.0),
        _block("Due Date: 2026-04-01", y=190.0),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.UNKNOWN
    assert 0.0 <= confidence <= 0.45
    assert any("ambiguous" in reason.lower() for reason in review_reasons)


def test_classify_without_explicit_page_dimensions() -> None:
    blocks = [
        _block("PURCHASE ORDER", y=30.0, page_width=None, page_height=None),
        _block("Order Date: 2026-03-01", y=90.0, page_width=None, page_height=None),
        _block("Ordered Qty: 25", y=320.0, page_width=None, page_height=None),
        _block("Ship To: Plant 1", y=650.0, page_width=None, page_height=None),
    ]

    doc_type, confidence, review_reasons = classify_document(blocks)

    assert doc_type == DocumentType.PURCHASE_ORDER
    assert 0.80 <= confidence <= 1.0
    assert review_reasons == []
