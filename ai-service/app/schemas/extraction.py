"""Shared Pydantic v2 JSON API contract for document classification and extraction."""

from enum import Enum
from typing import Optional, Union

from pydantic import BaseModel, Field, field_validator


class DocumentType(str, Enum):
    """Supported procurement and settlement document classes."""

    PURCHASE_ORDER = "PURCHASE_ORDER"
    GOODS_RECEIVED_NOTE = "GOODS_RECEIVED_NOTE"
    SUPPLIER_INVOICE = "SUPPLIER_INVOICE"
    BANK_TRANSFER_SLIP = "BANK_TRANSFER_SLIP"
    UNKNOWN = "UNKNOWN"


class SourceLocation(BaseModel):
    """Bounding box provenance linking an extracted value back to the source page."""

    page: int = Field(..., ge=1, description="1-indexed page number")
    bbox: list[float] = Field(
        ...,
        description="Absolute bounding box [x, y, width, height] in page coordinate space",
    )
    normalized_bbox: Optional[list[float]] = Field(
        default=None,
        description="Normalized bounding box [nx, ny, nw, nh] in 0..1 page coordinates",
    )

    @field_validator("bbox")
    @classmethod
    def validate_bbox_length(cls, value: list[float]) -> list[float]:
        if len(value) != 4:
            raise ValueError("bbox must contain exactly 4 numbers: [x, y, width, height]")
        return value

    @field_validator("normalized_bbox")
    @classmethod
    def validate_normalized_bbox(cls, value: Optional[list[float]]) -> Optional[list[float]]:
        if value is None:
            return value
        if len(value) != 4:
            raise ValueError(
                "normalized_bbox must contain exactly 4 numbers: [nx, ny, nw, nh]"
            )
        return value


class OCRBlock(BaseModel):
    """Single OCR or PDF text block with page geometry and recognition confidence."""

    text: str = Field(..., description="Recognized text content of the block")
    page: int = Field(default=1, ge=1, description="1-indexed page number")
    bbox: list[float] = Field(
        ...,
        description="Absolute bounding box [x, y, width, height]",
    )
    confidence: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="OCR confidence score in [0.0, 1.0]",
    )
    page_width: Optional[float] = Field(
        default=None,
        gt=0,
        description="Page width in the same coordinate units as bbox",
    )
    page_height: Optional[float] = Field(
        default=None,
        gt=0,
        description="Page height in the same coordinate units as bbox",
    )

    @field_validator("bbox")
    @classmethod
    def validate_bbox_length(cls, value: list[float]) -> list[float]:
        if len(value) != 4:
            raise ValueError("bbox must contain exactly 4 numbers: [x, y, width, height]")
        return value


class ExtractFromBlocksRequest(BaseModel):
    """Request payload for running extraction directly on pre-computed OCR blocks."""

    blocks: list[OCRBlock] = Field(
        default_factory=list,
        description="Ordered or unordered list of OCR text blocks from the document",
    )


class ExtractedField(BaseModel):
    """Structured field value with raw OCR text, confidence, and source bounding box."""

    value: Union[str, float, None] = Field(
        default=None,
        description="Normalized or parsed value (string, numeric float, or null)",
    )
    raw_text: Optional[str] = Field(
        default=None,
        description="Original matched text before normalization",
    )
    confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Combined extraction and OCR confidence score in [0.0, 1.0]",
    )
    source: Optional[SourceLocation] = Field(
        default=None,
        description="Page and bounding box where the value was extracted",
    )


class ExtractedLineItem(BaseModel):
    """Single tabular line item extracted from a PO, GRN, or Supplier Invoice."""

    row_index: int = Field(..., ge=0, description="1-indexed row order in the document table")
    description: Optional[ExtractedField] = None
    product_ref: Optional[ExtractedField] = None
    unit: Optional[ExtractedField] = None
    quantity: Optional[ExtractedField] = None
    unit_price: Optional[ExtractedField] = None
    line_total: Optional[ExtractedField] = None
    row_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Aggregate confidence score across extracted columns in this row",
    )
    source: Optional[SourceLocation] = Field(
        default=None,
        description="Merged bounding box covering the entire row",
    )


class ExtractedHeaders(BaseModel):
    """Document-level header, reference, date, monetary total, and banking fields."""

    supplier_name: Optional[ExtractedField] = None
    supplier_address: Optional[ExtractedField] = None
    supplier_tax_id: Optional[ExtractedField] = None
    document_number: Optional[ExtractedField] = None
    po_reference: Optional[ExtractedField] = None
    grn_reference: Optional[ExtractedField] = None
    invoice_reference: Optional[ExtractedField] = None
    transfer_reference: Optional[ExtractedField] = None
    document_date: Optional[ExtractedField] = None
    due_date: Optional[ExtractedField] = None
    delivery_date: Optional[ExtractedField] = None
    transfer_date: Optional[ExtractedField] = None
    currency: Optional[ExtractedField] = None
    subtotal: Optional[ExtractedField] = None
    tax_amount: Optional[ExtractedField] = None
    discount_amount: Optional[ExtractedField] = None
    additional_charges: Optional[ExtractedField] = None
    grand_total: Optional[ExtractedField] = None
    beneficiary_name: Optional[ExtractedField] = None
    bank_name: Optional[ExtractedField] = None
    account_number: Optional[ExtractedField] = None
    transfer_amount: Optional[ExtractedField] = None


class ExtractionResponse(BaseModel):
    """Complete classification and extraction response returned by the AI service."""

    document_type: DocumentType = Field(
        ...,
        description="Predicted document category",
    )
    document_type_confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Confidence score for the predicted document_type",
    )
    headers: ExtractedHeaders = Field(
        default_factory=ExtractedHeaders,
        description="Extracted header, reference, date, total, and payment fields",
    )
    line_items: list[ExtractedLineItem] = Field(
        default_factory=list,
        description="Extracted table rows for item-bearing documents",
    )
    overall_confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Weighted overall confidence across classification, headers, and line items",
    )
    needs_review: bool = Field(
        ...,
        description="True when low confidence or missing critical fields require human review",
    )
    review_reasons: list[str] = Field(
        default_factory=list,
        description="Human-readable explanations for why manual review was triggered",
    )
    raw_text: str = Field(
        ...,
        description="Reconstructed plain text of the document in reading order",
    )
