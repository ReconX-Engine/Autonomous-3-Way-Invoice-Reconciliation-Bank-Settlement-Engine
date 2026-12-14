from enum import Enum

import pytest

from app.prompts import (
    PROMPT_VERSION,
    build_extraction_messages,
    get_prompt_template,
    list_supported_document_types,
    render_classification_prompt,
    render_extraction_prompt,
    render_repair_prompt,
)


class _DummyDocumentType(str, Enum):
    SUPPLIER_INVOICE = "SUPPLIER_INVOICE"
    PURCHASE_ORDER = "PURCHASE_ORDER"
    GOODS_RECEIVED_NOTE = "GOODS_RECEIVED_NOTE"
    BANK_TRANSFER_SLIP = "BANK_TRANSFER_SLIP"
    UNKNOWN = "UNKNOWN"


def test_supported_document_types_cover_contract():
    supported = list_supported_document_types()
    assert supported == (
        "SUPPLIER_INVOICE",
        "PURCHASE_ORDER",
        "GOODS_RECEIVED_NOTE",
        "BANK_TRANSFER_SLIP",
        "UNKNOWN",
    )


def test_render_extraction_prompt_accepts_enum_and_string():
    ocr_text = "ABC SUPPLIERS\nInvoice No: INV-1001\nGrand Total: 18380.00"
    from_enum = render_extraction_prompt(_DummyDocumentType.SUPPLIER_INVOICE, ocr_text)
    from_string = render_extraction_prompt("supplier_invoice", ocr_text)

    assert from_enum == from_string
    assert "SUPPLIER_INVOICE" in from_enum
    assert "INV-1001" in from_enum
    assert "Do not invent, extrapolate, or guess missing values" in from_enum
    assert "due_date" in from_enum


def test_bank_slip_template_has_no_line_items_and_requires_transfer_amount():
    tpl = get_prompt_template("BANK_TRANSFER_SLIP")
    assert tpl.version == PROMPT_VERSION
    assert "transfer_amount" in tpl.required_fields
    assert "transfer_reference" in tpl.optional_fields
    assert tpl.line_item_fields == ()


def test_build_extraction_messages_includes_schema_hint_when_given():
    messages = build_extraction_messages(
        "PURCHASE_ORDER",
        "PO No: PO-8812\nTotal: 487500.00",
        schema_hint='{"type": "object"}',
    )
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    assert "Target document_type: PURCHASE_ORDER" in messages[1]["content"]
    assert '{"type": "object"}' in messages[1]["content"]


def test_render_classification_and_repair_prompts():
    cls_prompt = render_classification_prompt("GRN-2026-001\nPO Ref: PO-10")
    assert "PURCHASE_ORDER" in cls_prompt
    assert "GOODS_RECEIVED_NOTE" in cls_prompt
    assert "GRN-2026-001" in cls_prompt

    repair = render_repair_prompt(
        "SUPPLIER_INVOICE",
        "Keyboard 2 5000 10000",
        '{"grand_total": 15000}',
        ["Line 1 mismatch: expected 10000.00, got 15000.00"],
    )
    assert "Line 1 mismatch: expected 10000.00, got 15000.00" in repair
    assert "Do not fabricate numbers" in repair


def test_invalid_inputs_raise_value_error():
    with pytest.raises(ValueError):
        get_prompt_template("NOT_A_TYPE")

    with pytest.raises(ValueError):
        render_extraction_prompt("SUPPLIER_INVOICE", "   ")

    with pytest.raises(ValueError):
        render_repair_prompt("SUPPLIER_INVOICE", "Invoice text", "  ", ["issue"])
