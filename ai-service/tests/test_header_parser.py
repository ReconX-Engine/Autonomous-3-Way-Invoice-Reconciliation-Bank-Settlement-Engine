"""Unit tests for header field extraction and bounding-box provenance."""

from __future__ import annotations

import pytest

from app.extraction.header_parser import extract_headers
from app.schemas.extraction import DocumentType, ExtractedField, ExtractedHeaders, OCRBlock

PAGE_W = 595.0
PAGE_H = 842.0


def _blk(
    text: str,
    x: float,
    y: float,
    w: float,
    h: float = 14.0,
    page: int = 1,
    confidence: float = 0.96,
    page_width: float | None = PAGE_W,
    page_height: float | None = PAGE_H,
) -> OCRBlock:
    return OCRBlock(
        text=text,
        page=page,
        bbox=[x, y, w, h],
        confidence=confidence,
        page_width=page_width,
        page_height=page_height,
    )


def _assert_all_extracted_sources_valid(headers: ExtractedHeaders) -> None:
    """Assert every non-null ExtractedField carries valid page>=1 and 4-element positive bbox."""
    for field_name in ExtractedHeaders.model_fields:
        field: ExtractedField | None = getattr(headers, field_name)
        if field is None:
            continue
        assert field.value is not None, f"{field_name} has ExtractedField with None value"
        assert 0.0 <= field.confidence <= 1.0, f"{field_name} confidence out of bounds"
        assert field.source is not None, f"{field_name} missing SourceLocation"
        assert field.source.page >= 1, f"{field_name} has invalid page {field.source.page}"
        assert len(field.source.bbox) == 4, f"{field_name} bbox must have 4 elements"
        x, y, w, h = field.source.bbox
        assert x >= 0.0 and y >= 0.0, f"{field_name} has negative origin {field.source.bbox}"
        assert w > 0.0 and h > 0.0, f"{field_name} must have positive width/height {field.source.bbox}"
        if field.source.normalized_bbox is not None:
            assert len(field.source.normalized_bbox) == 4
            for coord in field.source.normalized_bbox:
                assert 0.0 <= coord <= 1.0, f"{field_name} normalized_bbox out of [0, 1]"


def test_supplier_invoice_full_extraction_with_totals_and_refs() -> None:
    blocks = [
        # Top title (should NOT be picked as supplier_name)
        _blk("TAX INVOICE", 230, 18, 130, 18, confidence=0.99),
        # Left top-header supplier fallback
        _blk("Acme Industrial Supplies Co., Ltd.", 48, 42, 240, 16, confidence=0.97),
        _blk("123 Sukhumvit Rd, Wattana, Bangkok 10110", 48, 64, 260, 14, confidence=0.94),
        _blk("Tax ID: 0105551234567", 48, 82, 165, 14, confidence=0.95),
        # Right metadata column
        _blk("Invoice No: INV-2026-00418", 390, 42, 155, 14, confidence=0.98),
        _blk("PO Ref: PO-2026-00109", 390, 60, 148, 14, confidence=0.96),
        _blk("GRN Ref: GRN-2026-00215", 390, 78, 154, 14, confidence=0.95),
        _blk("Invoice Date: 15/03/2026", 390, 96, 150, 14, confidence=0.96),
        _blk("Due Date: 14/04/2026", 390, 114, 140, 14, confidence=0.95),
        _blk("Currency: THB", 390, 132, 95, 14, confidence=0.98),
        # Line-items table header (Total column must NOT hijack grand_total)
        _blk("Item", 48, 210, 40, 14),
        _blk("Description", 110, 210, 100, 14),
        _blk("Qty", 300, 210, 30, 14),
        _blk("Unit Price", 380, 210, 65, 14),
        _blk("Total", 480, 210, 45, 14),
        _blk("15,000.00", 480, 232, 65, 14),
        # Totals summary at bottom
        _blk("Subtotal: 25,000.00", 400, 520, 145, 14, confidence=0.97),
        _blk("Discount: -500.00", 400, 538, 145, 14, confidence=0.95),
        _blk("VAT 7%: 1,715.00", 400, 556, 145, 14, confidence=0.97),
        _blk("Shipping Charges: 250.00", 400, 574, 155, 14, confidence=0.96),
        _blk("Grand Total: 26,465.00", 400, 596, 155, 16, confidence=0.98),
    ]

    headers = extract_headers(blocks, DocumentType.SUPPLIER_INVOICE)

    assert headers.supplier_name is not None
    assert headers.supplier_name.value == "Acme Industrial Supplies Co., Ltd."
    assert headers.supplier_address is not None
    assert headers.supplier_address.value == "123 Sukhumvit Rd, Wattana, Bangkok 10110"
    assert headers.supplier_tax_id is not None
    assert headers.supplier_tax_id.value == "0105551234567"

    assert headers.document_number is not None
    assert headers.document_number.value == "INV-2026-00418"
    assert headers.po_reference is not None
    assert headers.po_reference.value == "PO-2026-00109"
    assert headers.grn_reference is not None
    assert headers.grn_reference.value == "GRN-2026-00215"
    assert headers.invoice_reference is None

    assert headers.document_date is not None
    assert headers.document_date.value == "2026-03-15"
    assert headers.document_date.raw_text == "15/03/2026"
    assert headers.due_date is not None
    assert headers.due_date.value == "2026-04-14"
    assert headers.due_date.raw_text == "14/04/2026"

    assert headers.currency is not None
    assert headers.currency.value == "THB"

    assert headers.subtotal is not None and headers.subtotal.value == 25000.0
    assert headers.discount_amount is not None and headers.discount_amount.value == 500.0
    assert headers.tax_amount is not None and headers.tax_amount.value == 1715.0
    assert headers.additional_charges is not None and headers.additional_charges.value == 250.0
    assert headers.grand_total is not None and headers.grand_total.value == 26465.0

    _assert_all_extracted_sources_valid(headers)


def test_purchase_order_extraction_with_buyer_isolation() -> None:
    blocks = [
        _blk("PURCHASE ORDER", 210, 20, 160, 18),
        _blk("Vendor:", 45, 55, 48, 14),
        _blk("Global Tech Components Ltd.", 100, 55, 180, 14, confidence=0.97),
        _blk("Vendor Address:", 45, 75, 92, 14),
        _blk("88 Tech Park Ave, Singapore 138588", 142, 75, 200, 14, confidence=0.95),
        _blk("VAT No: SG-201944512K", 45, 95, 150, 14, confidence=0.96),
        # Buyer section below must not override supplier fields
        _blk("Bill To:", 45, 130, 50, 14),
        _blk("Contoso Manufacturing PLC", 45, 148, 170, 14),
        _blk("Address: 999 Buyer Blvd, New York", 45, 166, 200, 14),
        # Right PO metadata
        _blk("PO No:", 380, 55, 45, 14),
        _blk("PO-2026-00912", 435, 55, 95, 14, confidence=0.99),
        _blk("Order Date: Nov 10, 2026", 380, 75, 155, 14, confidence=0.97),
        _blk("Expected Delivery Date: 10-Dec-2026", 380, 95, 195, 14, confidence=0.95),
        # Totals with dollar symbol (currency fallback -> USD)
        _blk("Subtotal", 360, 480, 55, 14),
        _blk("$4,800.00", 485, 480, 68, 14, confidence=0.98),
        _blk("Sales Tax (10%)", 360, 500, 90, 14),
        _blk("$480.00", 485, 500, 68, 14, confidence=0.97),
        _blk("Order Total", 360, 522, 75, 16),
        _blk("$5,280.00", 485, 522, 68, 16, confidence=0.99),
    ]

    headers = extract_headers(blocks, DocumentType.PURCHASE_ORDER)

    assert headers.supplier_name is not None
    assert headers.supplier_name.value == "Global Tech Components Ltd."
    # Value-only bbox check: excludes "Vendor:" label block at x=45
    assert headers.supplier_name.source is not None
    assert headers.supplier_name.source.bbox == [100.0, 55.0, 180.0, 14.0]

    assert headers.supplier_address is not None
    assert headers.supplier_address.value == "88 Tech Park Ave, Singapore 138588"
    assert headers.supplier_tax_id is not None
    assert headers.supplier_tax_id.value == "SG-201944512K"

    assert headers.document_number is not None
    assert headers.document_number.value == "PO-2026-00912"
    assert headers.document_number.source is not None
    assert headers.document_number.source.bbox == [435.0, 55.0, 95.0, 14.0]

    assert headers.document_date is not None
    assert headers.document_date.value == "2026-11-10"
    assert headers.document_date.raw_text == "Nov 10, 2026"

    assert headers.delivery_date is not None
    assert headers.delivery_date.value == "2026-12-10"
    assert headers.delivery_date.raw_text == "10-Dec-2026"

    assert headers.currency is not None
    assert headers.currency.value == "USD"

    assert headers.subtotal is not None and headers.subtotal.value == 4800.0
    assert headers.tax_amount is not None and headers.tax_amount.value == 480.0
    assert headers.grand_total is not None and headers.grand_total.value == 5280.0
    assert headers.grand_total.source is not None
    assert headers.grand_total.source.bbox == [485.0, 522.0, 68.0, 16.0]

    _assert_all_extracted_sources_valid(headers)


def test_goods_received_note_extraction() -> None:
    blocks = [
        _blk("GOODS RECEIVED NOTE", 190, 20, 190, 18),
        _blk("Supplier: Lanka Steel Traders (Pvt) Ltd", 42, 60, 230, 14),
        _blk("Address: 45 Galle Road, Colombo 03", 42, 80, 210, 14),
        _blk("GRN No: GRN-2026-0441", 370, 60, 155, 14),
        _blk("PO Ref", 370, 80, 42, 14),
        _blk(":", 415, 80, 6, 14),
        _blk("PO-2026-00912", 425, 80, 95, 14),
        _blk("Invoice Ref: INV-2026-7721", 370, 100, 165, 14),
        _blk("GRN Date: 2026-03-18", 370, 120, 140, 14),
        _blk("Delivery Date: 17/03/2026", 370, 140, 155, 14),
        _blk("Grand Total: Rs. 145,000.00", 370, 460, 170, 16),
    ]

    headers = extract_headers(blocks, DocumentType.GOODS_RECEIVED_NOTE)

    assert headers.supplier_name is not None
    assert headers.supplier_name.value == "Lanka Steel Traders (Pvt) Ltd"
    assert headers.supplier_address is not None
    assert headers.supplier_address.value == "45 Galle Road, Colombo 03"

    assert headers.document_number is not None
    assert headers.document_number.value == "GRN-2026-0441"
    assert headers.po_reference is not None
    assert headers.po_reference.value == "PO-2026-00912"
    # Separate colon block skipped; bbox tightly matches value block only
    assert headers.po_reference.source is not None
    assert headers.po_reference.source.bbox == [425.0, 80.0, 95.0, 14.0]

    assert headers.invoice_reference is not None
    assert headers.invoice_reference.value == "INV-2026-7721"

    assert headers.document_date is not None
    assert headers.document_date.value == "2026-03-18"
    assert headers.delivery_date is not None
    assert headers.delivery_date.value == "2026-03-17"
    assert headers.delivery_date.raw_text == "17/03/2026"

    assert headers.currency is not None
    assert headers.currency.value == "LKR"
    assert headers.grand_total is not None and headers.grand_total.value == 145000.0

    _assert_all_extracted_sources_valid(headers)


def test_bank_transfer_slip_extraction() -> None:
    blocks = [
        _blk("Commercial Bank of Ceylon PLC", 45, 22, 220, 18, confidence=0.98),
        _blk("BANK TRANSFER SLIP", 210, 46, 160, 16, confidence=0.99),
        _blk("Transfer Reference", 45, 85, 115, 14),
        _blk("FT-20261110-88921", 230, 85, 130, 14, confidence=0.98),
        _blk("Transfer Date", 45, 108, 88, 14),
        _blk("10-Nov-2026", 230, 108, 90, 14, confidence=0.97),
        _blk("Beneficiary Name", 45, 132, 110, 14),
        _blk("Acme Industrial Supplies Co., Ltd.", 230, 132, 225, 14, confidence=0.96),
        _blk("Beneficiary Account No", 45, 156, 135, 14),
        _blk("1002-4589-7712", 230, 156, 115, 14, confidence=0.99),
        _blk("Transfer Amount", 45, 180, 105, 14),
        _blk("LKR 26,750.00", 230, 180, 110, 14, confidence=0.99),
        _blk("Remarks: Settlement for INV-2026-00418 / PO-2026-00109", 45, 210, 340, 14, confidence=0.95),
    ]

    headers = extract_headers(blocks, DocumentType.BANK_TRANSFER_SLIP)

    assert headers.bank_name is not None
    assert headers.bank_name.value == "Commercial Bank of Ceylon PLC"
    # Bank name should NOT be misclassified as supplier_name on a transfer slip
    assert headers.supplier_name is None

    assert headers.transfer_reference is not None
    assert headers.transfer_reference.value == "FT-20261110-88921"
    assert headers.transfer_reference.source is not None
    assert headers.transfer_reference.source.bbox == [230.0, 85.0, 130.0, 14.0]

    assert headers.document_number is not None
    assert headers.document_number.value == "FT-20261110-88921"

    assert headers.transfer_date is not None
    assert headers.transfer_date.value == "2026-11-10"
    assert headers.transfer_date.raw_text == "10-Nov-2026"
    assert headers.document_date is not None
    assert headers.document_date.value == "2026-11-10"

    assert headers.beneficiary_name is not None
    assert headers.beneficiary_name.value == "Acme Industrial Supplies Co., Ltd."
    assert headers.beneficiary_name.source is not None
    assert headers.beneficiary_name.source.bbox == [230.0, 132.0, 225.0, 14.0]

    assert headers.account_number is not None
    assert headers.account_number.value == "1002-4589-7712"
    assert headers.account_number.source is not None
    assert headers.account_number.source.bbox == [230.0, 156.0, 115.0, 14.0]

    assert headers.transfer_amount is not None
    assert headers.transfer_amount.value == 26750.0
    assert headers.currency is not None
    assert headers.currency.value == "LKR"

    assert headers.invoice_reference is not None
    assert headers.invoice_reference.value == "INV-2026-00418"
    assert headers.po_reference is not None
    assert headers.po_reference.value == "PO-2026-00109"

    _assert_all_extracted_sources_valid(headers)


def test_spatial_below_label_and_mdy_date_disambiguation() -> None:
    """Stacked grid headers extract directly underneath with overlapping x-range."""
    blocks = [
        # Row 1: standalone labels across 4 columns
        _blk("Invoice Number", 40, 100, 90, 12),
        _blk("PO Number", 180, 100, 75, 12),
        _blk("Invoice Date", 310, 100, 80, 12),
        _blk("Due Date", 440, 100, 70, 12),
        # Row 2: values directly below each label
        _blk("INV-55501", 40, 118, 72, 14, confidence=0.98),
        _blk("PO-11200", 180, 118, 68, 14, confidence=0.97),
        _blk("03/25/2026", 310, 118, 75, 14, confidence=0.96),
        _blk("04/10/2026", 440, 118, 75, 14, confidence=0.95),
        # Row 3/4: below-label totals
        _blk("Grand Total", 440, 300, 75, 12),
        _blk("€1,250.50", 440, 318, 75, 14, confidence=0.99),
    ]

    headers = extract_headers(blocks, DocumentType.SUPPLIER_INVOICE)

    assert headers.document_number is not None
    assert headers.document_number.value == "INV-55501"
    assert headers.document_number.source is not None
    assert headers.document_number.source.bbox == [40.0, 118.0, 72.0, 14.0]

    assert headers.po_reference is not None
    assert headers.po_reference.value == "PO-11200"
    assert headers.po_reference.source is not None
    assert headers.po_reference.source.bbox == [180.0, 118.0, 68.0, 14.0]

    # 03/25/2026 disambiguates document locale to MM/DD/YYYY -> 04/10/2026 becomes 2026-04-10
    assert headers.document_date is not None
    assert headers.document_date.value == "2026-03-25"
    assert headers.document_date.raw_text == "03/25/2026"
    assert headers.due_date is not None
    assert headers.due_date.value == "2026-04-10"
    assert headers.due_date.raw_text == "04/10/2026"

    assert headers.grand_total is not None
    assert headers.grand_total.value == 1250.5
    assert headers.grand_total.source is not None
    assert headers.grand_total.source.bbox == [440.0, 318.0, 75.0, 14.0]
    assert headers.currency is not None
    assert headers.currency.value == "EUR"

    _assert_all_extracted_sources_valid(headers)


@pytest.mark.parametrize(
    ("raw_symbol", "expected_iso"),
    [
        ("$", "USD"),
        ("€", "EUR"),
        ("£", "GBP"),
        ("Rs.", "LKR"),
        ("LKR", "LKR"),
        ("USD", "USD"),
        ("EUR", "EUR"),
        ("GBP", "GBP"),
        ("INR", "INR"),
    ],
)
def test_currency_normalization_variants(raw_symbol: str, expected_iso: str) -> None:
    blocks = [_blk(f"Currency: {raw_symbol}", 40, 40, 120, 14)]
    headers = extract_headers(blocks, DocumentType.SUPPLIER_INVOICE)

    assert headers.currency is not None
    assert headers.currency.value == expected_iso
    assert headers.currency.raw_text == raw_symbol
    _assert_all_extracted_sources_valid(headers)


@pytest.mark.parametrize(
    ("raw_date", "expected_iso"),
    [
        ("2026-11-10", "2026-11-10"),
        ("15/03/2026", "2026-03-15"),
        ("03/25/2026", "2026-03-25"),
        ("10-Nov-2026", "2026-11-10"),
        ("Nov 10, 2026", "2026-11-10"),
    ],
)
def test_date_normalization_variants(raw_date: str, expected_iso: str) -> None:
    blocks = [_blk(f"Invoice Date: {raw_date}", 40, 40, 160, 14)]
    headers = extract_headers(blocks, DocumentType.SUPPLIER_INVOICE)

    assert headers.document_date is not None
    assert headers.document_date.value == expected_iso
    assert headers.document_date.raw_text == raw_date
    _assert_all_extracted_sources_valid(headers)


def test_multipage_totals_and_empty_blocks() -> None:
    empty_headers = extract_headers([], DocumentType.SUPPLIER_INVOICE)
    for field_name in ExtractedHeaders.model_fields:
        assert getattr(empty_headers, field_name) is None

    multipage_blocks = [
        _blk("Invoice No: INV-2026-MP1", 380, 40, 160, 14, page=1),
        _blk("Subtotal: £1,000.00", 380, 500, 150, 14, page=2),
        _blk("VAT 20%: £200.00", 380, 520, 150, 14, page=2),
        _blk("Grand Total: £1,200.00", 380, 544, 160, 16, page=2),
    ]
    headers = extract_headers(multipage_blocks, DocumentType.SUPPLIER_INVOICE)

    assert headers.document_number is not None
    assert headers.document_number.source is not None
    assert headers.document_number.source.page == 1

    assert headers.grand_total is not None
    assert headers.grand_total.value == 1200.0
    assert headers.grand_total.source is not None
    assert headers.grand_total.source.page == 2
    assert headers.currency is not None
    assert headers.currency.value == "GBP"

    _assert_all_extracted_sources_valid(headers)


def test_multiblock_value_span_and_two_column_below_label() -> None:
    """Verify multi-token value bboxes exclude label blocks and two-column headers stay isolated."""
    blocks = [
        # Left column: label above multi-line supplier & address; right column: inline fields
        _blk("Supplier:", 45, 50, 52, 14),
        _blk("Invoice No: INV-8881", 390, 50, 140, 14, confidence=0.98),
        _blk("Delta Logistics Inc.", 45, 70, 130, 14, confidence=0.96),
        _blk("PO#PO-2026-331", 390, 70, 110, 14, confidence=0.97),
        _blk("742 Evergreen Terrace, Springfield", 45, 90, 195, 14, confidence=0.95),
        # Multi-block date value on same line
        _blk("Due Date:", 390, 90, 56, 14, confidence=0.99),
        _blk("Nov", 452, 90, 22, 14, confidence=0.95),
        _blk("10,", 478, 90, 18, 14, confidence=0.94),
        _blk("2026", 500, 90, 30, 14, confidence=0.96),
        # Parenthetical discount
        _blk("Discount: ($120.50)", 390, 400, 140, 14, confidence=0.96),
        _blk("Total Amount: $1,879.50", 390, 420, 155, 16, confidence=0.98),
    ]

    headers = extract_headers(blocks, DocumentType.SUPPLIER_INVOICE)

    assert headers.supplier_name is not None
    assert headers.supplier_name.value == "Delta Logistics Inc."
    assert headers.supplier_name.source is not None
    assert headers.supplier_name.source.bbox == [45.0, 70.0, 130.0, 14.0]

    assert headers.supplier_address is not None
    assert headers.supplier_address.value == "742 Evergreen Terrace, Springfield"

    assert headers.document_number is not None
    assert headers.document_number.value == "INV-8881"
    assert headers.po_reference is not None
    assert headers.po_reference.value == "PO-2026-331"

    assert headers.due_date is not None
    assert headers.due_date.value == "2026-11-10"
    assert headers.due_date.raw_text == "Nov 10, 2026"
    # Merged bbox covers ONLY ["Nov", "10,", "2026"] (x=452..530), excluding "Due Date:" at x=390
    assert headers.due_date.source is not None
    assert headers.due_date.source.bbox == [452.0, 90.0, 78.0, 14.0]

    assert headers.discount_amount is not None
    assert headers.discount_amount.value == 120.5
    assert headers.grand_total is not None
    assert headers.grand_total.value == 1879.5
    assert headers.currency is not None
    assert headers.currency.value == "USD"

    _assert_all_extracted_sources_valid(headers)


def test_explicit_bank_labels_masked_account_and_unknown_doc_type() -> None:
    slip_blocks = [
        _blk("PAYMENT RECEIPT", 210, 20, 140, 16),
        _blk("Slip Number:", 40, 42, 80, 14),
        _blk("BTS-7781", 130, 42, 65, 14),
        _blk("Beneficiary Bank: HSBC Sri Lanka", 40, 60, 220, 14),
        _blk("Payee Name: Premier Supplier Solutions Ltd.", 40, 82, 260, 14),
        _blk("Account No: ****-****-5678", 40, 104, 180, 14),
        _blk("Transfer Reference: TXN-994412", 40, 126, 185, 14),
        _blk("Payment Date: 2026-08-05", 40, 148, 165, 14),
        _blk("Amount: INR 85,000.00", 40, 170, 155, 14),
    ]
    slip_headers = extract_headers(slip_blocks, DocumentType.BANK_TRANSFER_SLIP)
    assert slip_headers.document_number is not None
    assert slip_headers.document_number.value == "BTS-7781"
    assert slip_headers.bank_name is not None
    assert slip_headers.bank_name.value == "HSBC Sri Lanka"
    assert slip_headers.beneficiary_name is not None
    assert slip_headers.beneficiary_name.value == "Premier Supplier Solutions Ltd."
    assert slip_headers.account_number is not None
    assert slip_headers.account_number.value == "****-****-5678"
    assert slip_headers.transfer_reference is not None
    assert slip_headers.transfer_reference.value == "TXN-994412"
    assert slip_headers.transfer_date is not None
    assert slip_headers.transfer_date.value == "2026-08-05"
    assert slip_headers.transfer_amount is not None
    assert slip_headers.transfer_amount.value == 85000.0
    assert slip_headers.currency is not None
    assert slip_headers.currency.value == "INR"
    _assert_all_extracted_sources_valid(slip_headers)

    unknown_blocks = [
        _blk("Premier Supplier Solutions Ltd.", 40, 30, 210, 16),
        _blk("Document No: DOC-2026-01", 360, 30, 165, 14),
        _blk("Date: 05/08/2026", 360, 50, 120, 14),
        _blk("Total: $320.00", 360, 200, 110, 14),
    ]
    unknown_headers = extract_headers(unknown_blocks, DocumentType.UNKNOWN)
    assert unknown_headers.supplier_name is not None
    assert unknown_headers.supplier_name.value == "Premier Supplier Solutions Ltd."
    assert unknown_headers.document_number is not None
    assert unknown_headers.document_number.value == "DOC-2026-01"
    assert unknown_headers.document_date is not None
    assert unknown_headers.document_date.value == "2026-08-05"
    assert unknown_headers.grand_total is not None
    assert unknown_headers.grand_total.value == 320.0
    _assert_all_extracted_sources_valid(unknown_headers)
