"""Unit tests for the tabular line-item parser and bounding-box provenance."""

from app.extraction.line_item_parser import extract_line_items
from app.schemas.extraction import DocumentType, ExtractedLineItem, OCRBlock

PAGE_W = 612.0
PAGE_H = 792.0


def _block(
    text: str,
    x: float,
    y: float,
    w: float,
    h: float = 14.0,
    page: int = 1,
    confidence: float = 0.96,
) -> OCRBlock:
    return OCRBlock(
        text=text,
        page=page,
        bbox=[x, y, w, h],
        confidence=confidence,
        page_width=PAGE_W,
        page_height=PAGE_H,
    )


def _assert_valid_source(source, expected_page: int | None = None) -> None:
    assert source is not None
    assert source.page >= 1
    if expected_page is not None:
        assert source.page == expected_page
    assert len(source.bbox) == 4
    assert source.bbox[0] >= 0.0
    assert source.bbox[1] >= 0.0
    assert source.bbox[2] > 0.0
    assert source.bbox[3] > 0.0
    if source.normalized_bbox is not None:
        assert len(source.normalized_bbox) == 4
        assert all(0.0 <= coord <= 1.0 for coord in source.normalized_bbox)


def _assert_item_sources(item: ExtractedLineItem, expected_page: int | None = None) -> None:
    _assert_valid_source(item.source, expected_page=expected_page)
    for field_name in (
        "description",
        "product_ref",
        "unit",
        "quantity",
        "unit_price",
        "line_total",
    ):
        cell = getattr(item, field_name)
        if cell is not None:
            _assert_valid_source(cell.source, expected_page=expected_page)


def test_priced_invoice_table_extraction() -> None:
    """Priced invoice/PO table with 50 laptops @ $1,050 = $52,500 and stop markers."""
    blocks = [
        # Document header above table
        _block("TAX INVOICE", 48.0, 40.0, 120.0, 18.0),
        _block("Invoice No: INV-9921", 400.0, 40.0, 140.0),
        _block("PO Reference: PO-1001", 400.0, 60.0, 140.0),
        # Table header row
        _block("SKU", 48.0, 160.0, 40.0),
        _block("Description", 110.0, 160.0, 90.0),
        _block("Unit", 300.0, 160.0, 35.0),
        _block("Qty", 355.0, 160.0, 30.0),
        _block("Unit Price", 410.0, 160.0, 65.0),
        _block("Line Total", 495.0, 160.0, 70.0),
        # Row 1: 50 laptops @ $1,050 = $52,500
        _block("LAP-01", 48.0, 190.0, 48.0, confidence=0.98),
        _block("Business Laptop 15-inch", 110.0, 190.0, 165.0, confidence=0.96),
        _block("pcs", 300.0, 190.0, 26.0, confidence=0.95),
        _block("50", 358.0, 190.0, 20.0, confidence=0.99),
        _block("$1,050.00", 412.0, 190.0, 62.0, confidence=0.97),
        _block("$52,500.00", 495.0, 190.0, 70.0, confidence=0.98),
        # Row 2: 20 USB-C Docks @ $125 = $2,500
        _block("DCK-02", 48.0, 215.0, 50.0, confidence=0.95),
        _block("USB-C Docking Station", 110.0, 215.0, 155.0, confidence=0.94),
        _block("pcs", 300.0, 215.0, 26.0, confidence=0.96),
        _block("20", 358.0, 215.0, 20.0, confidence=0.98),
        _block("$125.00", 416.0, 215.0, 52.0, confidence=0.97),
        _block("$2,500.00", 500.0, 215.0, 65.0, confidence=0.98),
        # Stop markers & summary totals below table
        _block("Subtotal:", 410.0, 260.0, 60.0),
        _block("$55,000.00", 495.0, 260.0, 70.0),
        _block("Tax (5%):", 410.0, 280.0, 60.0),
        _block("$2,750.00", 500.0, 280.0, 65.0),
        _block("Grand Total:", 410.0, 305.0, 75.0),
        _block("$57,750.00", 495.0, 305.0, 70.0),
        _block("Notes: Net 30 payment terms.", 48.0, 360.0, 190.0),
        _block("Authorized Signature", 48.0, 410.0, 140.0),
    ]

    items = extract_line_items(blocks, DocumentType.SUPPLIER_INVOICE)

    assert len(items) == 2

    first = items[0]
    assert first.row_index == 1
    assert first.product_ref is not None and first.product_ref.value == "LAP-01"
    assert first.description is not None and first.description.value == "Business Laptop 15-inch"
    assert first.unit is not None and first.unit.value == "pcs"
    assert first.quantity is not None and first.quantity.value == 50.0
    assert first.unit_price is not None and first.unit_price.value == 1050.0
    assert first.unit_price.raw_text == "$1,050.00"
    assert first.line_total is not None and first.line_total.value == 52500.0
    assert first.line_total.raw_text == "$52,500.00"
    assert 0.95 <= first.row_confidence <= 0.99
    assert first.source is not None
    assert first.source.bbox == [48.0, 190.0, 517.0, 14.0]
    _assert_item_sources(first, expected_page=1)

    second = items[1]
    assert second.row_index == 2
    assert second.product_ref is not None and second.product_ref.value == "DCK-02"
    assert second.description is not None and second.description.value == "USB-C Docking Station"
    assert second.quantity is not None and second.quantity.value == 20.0
    assert second.unit_price is not None and second.unit_price.value == 125.0
    assert second.line_total is not None and second.line_total.value == 2500.0
    _assert_item_sources(second, expected_page=1)


def test_unpriced_grn_table_extraction() -> None:
    """Unpriced GRN with description, SKU, unit, and received qty parses with null prices."""
    blocks = [
        _block("GOODS RECEIVED NOTE", 48.0, 40.0, 180.0, 18.0),
        _block("GRN No: GRN-502", 420.0, 40.0, 120.0),
        _block("PO Ref: PO-1001", 420.0, 60.0, 120.0),
        # Header without price columns
        _block("SKU", 48.0, 150.0, 40.0),
        _block("Description", 120.0, 150.0, 95.0),
        _block("UOM", 360.0, 150.0, 36.0),
        _block("Received Qty", 440.0, 150.0, 88.0),
        # Rows
        _block("LAP-01", 48.0, 180.0, 50.0, confidence=0.97),
        _block("Business Laptop 15-inch", 120.0, 180.0, 170.0, confidence=0.95),
        _block("pcs", 362.0, 180.0, 26.0, confidence=0.96),
        _block("50", 470.0, 180.0, 22.0, confidence=0.98),
        _block("MON-27", 48.0, 205.0, 54.0, confidence=0.95),
        _block("27-inch 4K IPS Monitor", 120.0, 205.0, 165.0, confidence=0.93),
        _block("pcs", 362.0, 205.0, 26.0, confidence=0.96),
        _block("15", 470.0, 205.0, 22.0, confidence=0.97),
        # Footer stop marker
        _block("Authorized Signature", 48.0, 280.0, 150.0),
    ]

    items = extract_line_items(blocks, DocumentType.GOODS_RECEIVED_NOTE)

    assert len(items) == 2

    row1 = items[0]
    assert row1.row_index == 1
    assert row1.product_ref is not None and row1.product_ref.value == "LAP-01"
    assert row1.description is not None and row1.description.value == "Business Laptop 15-inch"
    assert row1.unit is not None and row1.unit.value == "pcs"
    assert row1.quantity is not None and row1.quantity.value == 50.0
    assert row1.unit_price is None
    assert row1.line_total is None
    _assert_item_sources(row1, expected_page=1)

    row2 = items[1]
    assert row2.row_index == 2
    assert row2.product_ref is not None and row2.product_ref.value == "MON-27"
    assert row2.description is not None and row2.description.value == "27-inch 4K IPS Monitor"
    assert row2.quantity is not None and row2.quantity.value == 15.0
    assert row2.unit_price is None
    assert row2.line_total is None
    _assert_item_sources(row2, expected_page=1)


def test_grn_prefers_received_qty_over_ordered_qty() -> None:
    """When a GRN has both Ordered Qty and Received Qty columns, Received Qty wins."""
    blocks = [
        _block("Code", 48.0, 150.0, 42.0),
        _block("Item Description", 110.0, 150.0, 110.0),
        _block("Ordered Qty", 330.0, 150.0, 80.0),
        _block("Received Qty", 440.0, 150.0, 85.0),
        # Partial delivery: 50 ordered, 45 received
        _block("LAP-01", 48.0, 180.0, 48.0),
        _block("Business Laptop", 110.0, 180.0, 120.0),
        _block("50", 360.0, 180.0, 20.0),
        _block("45", 470.0, 180.0, 20.0),
    ]

    items = extract_line_items(blocks, DocumentType.GOODS_RECEIVED_NOTE)

    assert len(items) == 1
    assert items[0].quantity is not None
    assert items[0].quantity.value == 45.0
    assert items[0].unit_price is None
    assert items[0].line_total is None
    _assert_item_sources(items[0], expected_page=1)


def test_multiline_wrapped_description_merges_text_and_bboxes() -> None:
    """Wrapped description lines append text and merge both description and full-row bboxes."""
    blocks = [
        # Table header
        _block("Item", 48.0, 150.0, 40.0),
        _block("Description", 110.0, 150.0, 90.0),
        _block("Qty", 350.0, 150.0, 30.0),
        _block("Rate", 415.0, 150.0, 40.0),
        _block("Amount", 495.0, 150.0, 60.0),
        # Row 1 main line
        _block("LAP-01", 48.0, 180.0, 48.0, 14.0),
        _block("Enterprise Business Laptop", 110.0, 180.0, 175.0, 14.0),
        _block("50", 355.0, 180.0, 20.0, 14.0),
        _block("$1,050.00", 412.0, 180.0, 62.0, 14.0),
        _block("$52,500.00", 495.0, 180.0, 70.0, 14.0),
        # Wrapped continuation line 1 (description column only)
        _block("15.6-inch Matte Display, 16GB RAM", 110.0, 198.0, 205.0, 14.0),
        # Wrapped continuation line 2 (description column only)
        _block("512GB NVMe SSD, 3-Year Onsite Warranty", 110.0, 216.0, 215.0, 14.0),
        # Row 2
        _block("MOU-09", 48.0, 245.0, 50.0, 14.0),
        _block("Wireless Ergonomic Mouse", 110.0, 245.0, 160.0, 14.0),
        _block("50", 355.0, 245.0, 20.0, 14.0),
        _block("$30.00", 420.0, 245.0, 46.0, 14.0),
        _block("$1,500.00", 500.0, 245.0, 65.0, 14.0),
        # Summary stop marker
        _block("Total Amount:", 400.0, 290.0, 85.0, 14.0),
        _block("$54,000.00", 495.0, 290.0, 70.0, 14.0),
    ]

    items = extract_line_items(blocks, DocumentType.PURCHASE_ORDER)

    assert len(items) == 2

    row1 = items[0]
    assert row1.row_index == 1
    assert row1.product_ref is not None and row1.product_ref.value == "LAP-01"
    assert row1.description is not None
    assert row1.description.value == (
        "Enterprise Business Laptop "
        "15.6-inch Matte Display, 16GB RAM "
        "512GB NVMe SSD, 3-Year Onsite Warranty"
    )
    # Description bbox must span from y=180 to y=216+14=230 (height=50) and max width=215
    assert row1.description.source is not None
    assert row1.description.source.bbox == [110.0, 180.0, 215.0, 50.0]
    # Full-row bbox must span from x=48 to x=565 (width=517) and y=180 to y=230 (height=50)
    assert row1.source is not None
    assert row1.source.bbox == [48.0, 180.0, 517.0, 50.0]
    assert row1.quantity is not None and row1.quantity.value == 50.0
    assert row1.unit_price is not None and row1.unit_price.value == 1050.0
    assert row1.line_total is not None and row1.line_total.value == 52500.0
    _assert_item_sources(row1, expected_page=1)

    row2 = items[1]
    assert row2.row_index == 2
    assert row2.description is not None and row2.description.value == "Wireless Ergonomic Mouse"
    assert row2.line_total is not None and row2.line_total.value == 1500.0
    _assert_item_sources(row2, expected_page=1)


def test_bank_transfer_slip_and_empty_blocks_return_empty() -> None:
    """Bank transfer slips and empty OCR block lists always return []."""
    bank_blocks = [
        _block("BANK TRANSFER SLIP", 48.0, 40.0, 160.0, 18.0),
        _block("Description", 48.0, 120.0, 80.0),
        _block("Amount", 420.0, 120.0, 60.0),
        _block("Invoice Settlement INV-9921", 48.0, 150.0, 180.0),
        _block("$55,125.00", 420.0, 150.0, 75.0),
    ]

    assert extract_line_items(bank_blocks, DocumentType.BANK_TRANSFER_SLIP) == []
    assert extract_line_items([], DocumentType.SUPPLIER_INVOICE) == []
    assert extract_line_items([], DocumentType.PURCHASE_ORDER) == []
    assert extract_line_items([], DocumentType.GOODS_RECEIVED_NOTE) == []


def test_fallback_regex_parser_without_table_header() -> None:
    """Headerless documents fall back to '<description> <qty> <unit_price> <line_total>' parsing."""
    blocks = [
        _block("SUPPLIER INVOICE", 48.0, 40.0, 150.0, 18.0),
        _block("Invoice No: INV-7788", 400.0, 40.0, 140.0),
        # Multi-block headerless row
        _block("Business Laptop 15-inch", 48.0, 160.0, 180.0, confidence=0.95),
        _block("50", 300.0, 160.0, 22.0, confidence=0.98),
        _block("pcs", 332.0, 160.0, 24.0, confidence=0.96),
        _block("$1,050.00", 390.0, 160.0, 65.0, confidence=0.97),
        _block("$52,500.00", 480.0, 160.0, 72.0, confidence=0.98),
        # Single-block headerless row
        _block("HDMI Cable 2m 10 $15.00 $150.00", 48.0, 190.0, 260.0, confidence=0.92),
        # Stop marker
        _block("Grand Total: $52,650.00", 380.0, 240.0, 170.0),
    ]

    items = extract_line_items(blocks, DocumentType.SUPPLIER_INVOICE)

    assert len(items) == 2

    first = items[0]
    assert first.row_index == 1
    assert first.description is not None and first.description.value == "Business Laptop 15-inch"
    assert first.quantity is not None and first.quantity.value == 50.0
    assert first.unit is not None and first.unit.value == "pcs"
    assert first.unit_price is not None and first.unit_price.value == 1050.0
    assert first.line_total is not None and first.line_total.value == 52500.0
    _assert_item_sources(first, expected_page=1)

    second = items[1]
    assert second.row_index == 2
    assert second.description is not None and second.description.value == "HDMI Cable 2m"
    assert second.quantity is not None and second.quantity.value == 10.0
    assert second.unit_price is not None and second.unit_price.value == 15.0
    assert second.line_total is not None and second.line_total.value == 150.0
    _assert_item_sources(second, expected_page=1)


def test_split_word_headers_and_multipage_table() -> None:
    """Word-level OCR headers ('Unit'+'Price', 'Line'+'Total') and page 2 continuation work."""
    blocks = [
        # Page 1 split-word header
        _block("Particulars", 60.0, 150.0, 75.0, page=1),
        _block("Qty", 310.0, 150.0, 26.0, page=1),
        _block("Unit", 380.0, 150.0, 28.0, page=1),
        _block("Price", 412.0, 150.0, 34.0, page=1),
        _block("Line", 485.0, 150.0, 28.0, page=1),
        _block("Total", 517.0, 150.0, 34.0, page=1),
        # Page 1 row with word-split description & separate currency symbol
        _block("Industrial", 60.0, 180.0, 62.0, page=1),
        _block("Valve", 126.0, 180.0, 34.0, page=1),
        _block("DN50", 164.0, 180.0, 34.0, page=1),
        _block("10", 314.0, 180.0, 18.0, page=1),
        _block("$", 376.0, 180.0, 8.0, page=1),
        _block("1,500.00", 386.0, 180.0, 56.0, page=1),
        _block("$15,000.00", 482.0, 180.0, 68.0, page=1),
        # Page 2 repeated header and second row
        _block("Particulars", 60.0, 90.0, 75.0, page=2),
        _block("Qty", 310.0, 90.0, 26.0, page=2),
        _block("Unit", 380.0, 90.0, 28.0, page=2),
        _block("Price", 412.0, 90.0, 34.0, page=2),
        _block("Line", 485.0, 90.0, 28.0, page=2),
        _block("Total", 517.0, 90.0, 34.0, page=2),
        _block("Pressure Gauge", 60.0, 120.0, 110.0, page=2),
        _block("20", 314.0, 120.0, 18.0, page=2),
        _block("$500.00", 388.0, 120.0, 52.0, page=2),
        _block("$10,000.00", 482.0, 120.0, 68.0, page=2),
        _block("Subtotal", 380.0, 170.0, 55.0, page=2),
        _block("$25,000.00", 482.0, 170.0, 68.0, page=2),
    ]

    items = extract_line_items(blocks, DocumentType.PURCHASE_ORDER)

    assert len(items) == 2

    assert items[0].row_index == 1
    assert items[0].description is not None and items[0].description.value == "Industrial Valve DN50"
    assert items[0].quantity is not None and items[0].quantity.value == 10.0
    assert items[0].unit_price is not None and items[0].unit_price.value == 1500.0
    assert items[0].line_total is not None and items[0].line_total.value == 15000.0
    _assert_item_sources(items[0], expected_page=1)

    assert items[1].row_index == 2
    assert items[1].description is not None and items[1].description.value == "Pressure Gauge"
    assert items[1].quantity is not None and items[1].quantity.value == 20.0
    assert items[1].unit_price is not None and items[1].unit_price.value == 500.0
    assert items[1].line_total is not None and items[1].line_total.value == 10000.0
    _assert_item_sources(items[1], expected_page=2)


def test_inline_subtotal_with_amount_in_words_stops_table() -> None:
    blocks = [
        _block("Description", 48.0, 160.0, 120.0),
        _block("Qty", 355.0, 160.0, 30.0),
        _block("Unit Price", 410.0, 160.0, 65.0),
        _block("Line Total", 495.0, 160.0, 70.0),
        _block("CAB-06 Cat6 Ethernet Cable 305m roll", 48.0, 190.0, 220.0),
        _block("10", 358.0, 190.0, 20.0),
        _block("120", 412.0, 190.0, 35.0),
        _block("1200", 495.0, 190.0, 40.0),
        _block("SWT-24 24-Port Gigabit Switch pcs", 48.0, 215.0, 210.0),
        _block("4", 358.0, 215.0, 20.0),
        _block("250", 412.0, 215.0, 35.0),
        _block("1000", 495.0, 215.0, 40.0),
        _block("TWO THOUSAND THREE HUNDRED TWENTY FIVE USD", 48.0, 240.0, 260.0),
        _block("SUBTOTAL $2,200.00 ONLY", 350.0, 240.0, 180.0),
    ]

    items = extract_line_items(blocks, DocumentType.SUPPLIER_INVOICE)

    assert len(items) == 2
    assert items[1].description is not None
    assert items[1].description.value == "SWT-24 24-Port Gigabit Switch pcs"
    _assert_item_sources(items[1], expected_page=1)
