"""Deterministic rule-based validation for AI extraction payloads."""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field, is_dataclass, replace
from datetime import date, datetime
from enum import Enum
from typing import Any, Mapping, Optional, Sequence

DEFAULT_TOLERANCE = 0.02
_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")
_PRICED_DOCUMENT_TYPES = {"SUPPLIER_INVOICE", "PURCHASE_ORDER"}
_MONETARY_DOCUMENT_TYPES = {"SUPPLIER_INVOICE", "PURCHASE_ORDER", "BANK_TRANSFER_SLIP"}


class ValidationStatus(str, Enum):
    """Overall outcome of rule-based validation."""

    VALID = "VALID"
    INVALID = "INVALID"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class IssueSeverity(str, Enum):
    """Severity level of an individual validation finding."""

    ERROR = "ERROR"
    WARNING = "WARNING"


class ValidationCode(str, Enum):
    """Machine-readable codes for extraction validation findings."""

    UNKNOWN_DOCUMENT_TYPE = "UNKNOWN_DOCUMENT_TYPE"
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
    INVALID_NUMERIC_VALUE = "INVALID_NUMERIC_VALUE"
    NEGATIVE_VALUE = "NEGATIVE_VALUE"
    NON_POSITIVE_AMOUNT = "NON_POSITIVE_AMOUNT"
    LINE_TOTAL_MISMATCH = "LINE_TOTAL_MISMATCH"
    SUBTOTAL_MISMATCH = "SUBTOTAL_MISMATCH"
    GRAND_TOTAL_MISMATCH = "GRAND_TOTAL_MISMATCH"
    INVALID_CURRENCY = "INVALID_CURRENCY"
    INVALID_DATE_FORMAT = "INVALID_DATE_FORMAT"
    INVALID_DATE_ORDER = "INVALID_DATE_ORDER"


@dataclass(frozen=True)
class ValidationConfig:
    """Configuration options controlling rule tolerances and strictness."""

    tolerance: float = DEFAULT_TOLERANCE
    allowed_currencies: Optional[frozenset[str]] = None
    require_line_items_for_priced_docs: bool = True


@dataclass(frozen=True)
class ValidationIssue:
    """Single deterministic validation finding on an extracted document."""

    code: ValidationCode
    severity: IssueSeverity
    field_path: str
    message: str
    expected: Any = None
    actual: Any = None
    row_index: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize issue to a JSON-compatible dictionary."""
        return {
            "code": self.code.value,
            "severity": self.severity.value,
            "field_path": self.field_path,
            "message": self.message,
            "expected": self.expected,
            "actual": self.actual,
            "row_index": self.row_index,
        }


@dataclass
class ValidationReport:
    """Aggregated deterministic validation result for an ExtractionResponse."""

    document_type: str
    status: ValidationStatus
    issues: list[ValidationIssue] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    checked_rules: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        """Return True only when all applicable checks passed."""
        return self.status == ValidationStatus.VALID

    @property
    def needs_review(self) -> bool:
        """Return True when the document is invalid or missing verifiable fields."""
        return self.status != ValidationStatus.VALID

    def to_dict(self) -> dict[str, Any]:
        """Serialize report to a JSON-compatible dictionary."""
        return {
            "document_type": self.document_type,
            "status": self.status.value,
            "is_valid": self.is_valid,
            "needs_review": self.needs_review,
            "issues": [issue.to_dict() for issue in self.issues],
            "review_reasons": list(self.review_reasons),
            "checked_rules": list(self.checked_rules),
        }


def _get_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _normalize_doc_type(raw_doc_type: Any) -> str:
    if isinstance(raw_doc_type, Enum):
        return str(raw_doc_type.value).strip().upper()
    if raw_doc_type is None:
        return "UNKNOWN"
    text = str(raw_doc_type).strip().upper()
    return text or "UNKNOWN"


def _extract_field_value(container: Any, field_name: str) -> Any:
    raw = _get_attr_or_key(container, field_name)
    if raw is None:
        return None
    if isinstance(raw, Mapping):
        if "value" in raw:
            return raw.get("value")
        return None
    if hasattr(raw, "value"):
        return getattr(raw, "value")
    return raw


def _parse_number(raw: Any) -> tuple[bool, Optional[float]]:
    if raw is None:
        return True, None
    if isinstance(raw, bool):
        return False, None
    if isinstance(raw, (int, float)):
        numeric = float(raw)
        if not math.isfinite(numeric):
            return False, None
        return True, numeric
    if isinstance(raw, str):
        cleaned = raw.strip().replace(",", "")
        if not cleaned:
            return True, None
        try:
            numeric = float(cleaned)
        except ValueError:
            return False, None
        if not math.isfinite(numeric):
            return False, None
        return True, numeric
    return False, None


def _parse_date_value(raw: Any) -> tuple[bool, Optional[date]]:
    if raw is None:
        return True, None
    if isinstance(raw, datetime):
        return True, raw.date()
    if isinstance(raw, date):
        return True, raw
    if not isinstance(raw, str):
        return False, None
    text = raw.strip()
    if not text:
        return True, None
    iso_candidate = text[:10] if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-" else text
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return True, datetime.strptime(iso_candidate, fmt).date()
        except ValueError:
            continue
    return False, None


def _get_numeric_header(
    headers: Any,
    field_name: str,
    issues: list[ValidationIssue],
    *,
    allow_negative: bool = False,
) -> Optional[float]:
    raw_val = _extract_field_value(headers, field_name)
    ok, number = _parse_number(raw_val)
    if not ok:
        issues.append(
            ValidationIssue(
                code=ValidationCode.INVALID_NUMERIC_VALUE,
                severity=IssueSeverity.ERROR,
                field_path=f"headers.{field_name}",
                message=f"Header field '{field_name}' is not a valid number.",
                actual=raw_val,
            )
        )
        return None
    if number is not None and not allow_negative and number < 0:
        issues.append(
            ValidationIssue(
                code=ValidationCode.NEGATIVE_VALUE,
                severity=IssueSeverity.ERROR,
                field_path=f"headers.{field_name}",
                message=f"Header field '{field_name}' cannot be negative.",
                expected=">= 0",
                actual=number,
            )
        )
    return number


def _validate_currency(
    headers: Any,
    doc_type: str,
    config: ValidationConfig,
    issues: list[ValidationIssue],
    checked_rules: list[str],
) -> None:
    checked_rules.append("currency_format")
    raw_currency = _extract_field_value(headers, "currency")
    if raw_currency is None or (isinstance(raw_currency, str) and not raw_currency.strip()):
        if doc_type in _MONETARY_DOCUMENT_TYPES:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.MISSING_REQUIRED_FIELD,
                    severity=IssueSeverity.WARNING,
                    field_path="headers.currency",
                    message="Currency code is missing and could not be verified.",
                )
            )
        return

    code = str(raw_currency).strip()
    if not _CURRENCY_PATTERN.match(code):
        issues.append(
            ValidationIssue(
                code=ValidationCode.INVALID_CURRENCY,
                severity=IssueSeverity.ERROR,
                field_path="headers.currency",
                message="Currency must be a 3-letter uppercase ISO code.",
                expected="^[A-Z]{3}$",
                actual=raw_currency,
            )
        )
        return

    if config.allowed_currencies is not None and code not in config.allowed_currencies:
        issues.append(
            ValidationIssue(
                code=ValidationCode.INVALID_CURRENCY,
                severity=IssueSeverity.ERROR,
                field_path="headers.currency",
                message=f"Currency '{code}' is not in the allowed currency list.",
                expected=sorted(config.allowed_currencies),
                actual=code,
            )
        )


def _validate_dates(
    headers: Any,
    doc_type: str,
    issues: list[ValidationIssue],
    checked_rules: list[str],
) -> None:
    checked_rules.append("date_ordering")
    parsed_dates: dict[str, Optional[date]] = {}
    for field_name in ("document_date", "due_date", "delivery_date", "transfer_date"):
        raw_val = _extract_field_value(headers, field_name)
        ok, parsed = _parse_date_value(raw_val)
        if not ok:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.INVALID_DATE_FORMAT,
                    severity=IssueSeverity.ERROR,
                    field_path=f"headers.{field_name}",
                    message=f"Date field '{field_name}' must use YYYY-MM-DD format.",
                    expected="YYYY-MM-DD",
                    actual=raw_val,
                )
            )
            parsed_dates[field_name] = None
        else:
            parsed_dates[field_name] = parsed

    if doc_type == "BANK_TRANSFER_SLIP":
        if parsed_dates["transfer_date"] is None and _extract_field_value(headers, "transfer_date") is None:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.MISSING_REQUIRED_FIELD,
                    severity=IssueSeverity.WARNING,
                    field_path="headers.transfer_date",
                    message="Transfer date is missing and could not be verified.",
                )
            )
    elif doc_type == "GOODS_RECEIVED_NOTE":
        has_doc_date = parsed_dates["document_date"] is not None or _extract_field_value(headers, "document_date") is not None
        has_delivery_date = parsed_dates["delivery_date"] is not None or _extract_field_value(headers, "delivery_date") is not None
        if not has_doc_date and not has_delivery_date:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.MISSING_REQUIRED_FIELD,
                    severity=IssueSeverity.WARNING,
                    field_path="headers.delivery_date",
                    message="GRN delivery_date or document_date is missing and could not be verified.",
                )
            )
    elif doc_type != "UNKNOWN":
        if parsed_dates["document_date"] is None and _extract_field_value(headers, "document_date") is None:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.MISSING_REQUIRED_FIELD,
                    severity=IssueSeverity.WARNING,
                    field_path="headers.document_date",
                    message="Document date is missing and could not be verified.",
                )
            )

    doc_date = parsed_dates["document_date"]
    due_date = parsed_dates["due_date"]
    delivery_date = parsed_dates["delivery_date"]

    if doc_date is not None and due_date is not None and due_date < doc_date:
        issues.append(
            ValidationIssue(
                code=ValidationCode.INVALID_DATE_ORDER,
                severity=IssueSeverity.ERROR,
                field_path="headers.due_date",
                message="Due date cannot be earlier than document date.",
                expected=f">= {doc_date.isoformat()}",
                actual=due_date.isoformat(),
            )
        )

    if doc_date is not None and delivery_date is not None and delivery_date < doc_date:
        issues.append(
            ValidationIssue(
                code=ValidationCode.INVALID_DATE_ORDER,
                severity=IssueSeverity.ERROR,
                field_path="headers.delivery_date",
                message="Delivery date cannot be earlier than document date.",
                expected=f">= {doc_date.isoformat()}",
                actual=delivery_date.isoformat(),
            )
        )


def _validate_document_identifiers(
    headers: Any,
    doc_type: str,
    issues: list[ValidationIssue],
    checked_rules: list[str],
) -> None:
    checked_rules.append("required_identifiers")
    if doc_type == "BANK_TRANSFER_SLIP":
        ref_val = _extract_field_value(headers, "transfer_reference")
        if ref_val is None or (isinstance(ref_val, str) and not ref_val.strip()):
            issues.append(
                ValidationIssue(
                    code=ValidationCode.MISSING_REQUIRED_FIELD,
                    severity=IssueSeverity.WARNING,
                    field_path="headers.transfer_reference",
                    message="Transfer reference is missing and requires review.",
                )
            )
        return

    if doc_type in {"SUPPLIER_INVOICE", "PURCHASE_ORDER", "GOODS_RECEIVED_NOTE"}:
        doc_num = _extract_field_value(headers, "document_number")
        if doc_num is None or (isinstance(doc_num, str) and not doc_num.strip()):
            issues.append(
                ValidationIssue(
                    code=ValidationCode.MISSING_REQUIRED_FIELD,
                    severity=IssueSeverity.WARNING,
                    field_path="headers.document_number",
                    message="Document number is missing and requires review.",
                )
            )


def _validate_line_items(
    line_items: Sequence[Any],
    doc_type: str,
    config: ValidationConfig,
    issues: list[ValidationIssue],
    checked_rules: list[str],
) -> tuple[list[float], bool]:
    checked_rules.append("line_item_math")
    valid_line_totals: list[float] = []
    all_line_totals_complete = True

    if not line_items:
        if doc_type in _PRICED_DOCUMENT_TYPES and config.require_line_items_for_priced_docs:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.MISSING_REQUIRED_FIELD,
                    severity=IssueSeverity.WARNING,
                    field_path="line_items",
                    message="No line items were extracted for math reconciliation.",
                )
            )
            all_line_totals_complete = False
        return valid_line_totals, all_line_totals_complete

    for position, item in enumerate(line_items, start=1):
        row_index = _get_attr_or_key(item, "row_index", position)
        if not isinstance(row_index, int):
            row_index = position

        raw_qty = _extract_field_value(item, "quantity")
        raw_price = _extract_field_value(item, "unit_price")
        raw_total = _extract_field_value(item, "line_total")

        qty_ok, qty = _parse_number(raw_qty)
        price_ok, price = _parse_number(raw_price)
        total_ok, line_total = _parse_number(raw_total)

        if not qty_ok:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.INVALID_NUMERIC_VALUE,
                    severity=IssueSeverity.ERROR,
                    field_path=f"line_items[{row_index}].quantity",
                    message=f"Row {row_index} quantity is not a valid number.",
                    actual=raw_qty,
                    row_index=row_index,
                )
            )
        elif qty is not None and qty < 0:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.NEGATIVE_VALUE,
                    severity=IssueSeverity.ERROR,
                    field_path=f"line_items[{row_index}].quantity",
                    message=f"Row {row_index} quantity cannot be negative.",
                    expected=">= 0",
                    actual=qty,
                    row_index=row_index,
                )
            )

        if not price_ok:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.INVALID_NUMERIC_VALUE,
                    severity=IssueSeverity.ERROR,
                    field_path=f"line_items[{row_index}].unit_price",
                    message=f"Row {row_index} unit_price is not a valid number.",
                    actual=raw_price,
                    row_index=row_index,
                )
            )
        elif price is not None and price < 0:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.NEGATIVE_VALUE,
                    severity=IssueSeverity.ERROR,
                    field_path=f"line_items[{row_index}].unit_price",
                    message=f"Row {row_index} unit_price cannot be negative.",
                    expected=">= 0",
                    actual=price,
                    row_index=row_index,
                )
            )

        if not total_ok:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.INVALID_NUMERIC_VALUE,
                    severity=IssueSeverity.ERROR,
                    field_path=f"line_items[{row_index}].line_total",
                    message=f"Row {row_index} line_total is not a valid number.",
                    actual=raw_total,
                    row_index=row_index,
                )
            )
            all_line_totals_complete = False
        elif line_total is not None:
            if line_total < 0:
                issues.append(
                    ValidationIssue(
                        code=ValidationCode.NEGATIVE_VALUE,
                        severity=IssueSeverity.ERROR,
                        field_path=f"line_items[{row_index}].line_total",
                        message=f"Row {row_index} line_total cannot be negative.",
                        expected=">= 0",
                        actual=line_total,
                        row_index=row_index,
                    )
                )
            valid_line_totals.append(line_total)
        else:
            all_line_totals_complete = False

        if doc_type in _PRICED_DOCUMENT_TYPES:
            if qty is None and qty_ok:
                issues.append(
                    ValidationIssue(
                        code=ValidationCode.MISSING_REQUIRED_FIELD,
                        severity=IssueSeverity.WARNING,
                        field_path=f"line_items[{row_index}].quantity",
                        message=f"Row {row_index} is missing quantity for line calculation.",
                        row_index=row_index,
                    )
                )
            if price is None and price_ok:
                issues.append(
                    ValidationIssue(
                        code=ValidationCode.MISSING_REQUIRED_FIELD,
                        severity=IssueSeverity.WARNING,
                        field_path=f"line_items[{row_index}].unit_price",
                        message=f"Row {row_index} is missing unit_price for line calculation.",
                        row_index=row_index,
                    )
                )
            if line_total is None and total_ok:
                issues.append(
                    ValidationIssue(
                        code=ValidationCode.MISSING_REQUIRED_FIELD,
                        severity=IssueSeverity.WARNING,
                        field_path=f"line_items[{row_index}].line_total",
                        message=f"Row {row_index} is missing line_total for reconciliation.",
                        row_index=row_index,
                    )
                )
        elif doc_type == "GOODS_RECEIVED_NOTE":
            if qty is None and qty_ok:
                issues.append(
                    ValidationIssue(
                        code=ValidationCode.MISSING_REQUIRED_FIELD,
                        severity=IssueSeverity.WARNING,
                        field_path=f"line_items[{row_index}].quantity",
                        message=f"Row {row_index} on GRN is missing received quantity.",
                        row_index=row_index,
                    )
                )

        if qty is not None and price is not None and line_total is not None:
            expected_total = round(qty * price, 4)
            if round(abs(expected_total - line_total), 6) > config.tolerance:
                issues.append(
                    ValidationIssue(
                        code=ValidationCode.LINE_TOTAL_MISMATCH,
                        severity=IssueSeverity.ERROR,
                        field_path=f"line_items[{row_index}].line_total",
                        message=(
                            f"Row {row_index} line_total ({line_total}) does not match "
                            f"quantity * unit_price ({expected_total})."
                        ),
                        expected=expected_total,
                        actual=line_total,
                        row_index=row_index,
                    )
                )

    return valid_line_totals, all_line_totals_complete


def _validate_totals(
    headers: Any,
    doc_type: str,
    line_totals: list[float],
    all_line_totals_complete: bool,
    config: ValidationConfig,
    issues: list[ValidationIssue],
    checked_rules: list[str],
) -> None:
    if doc_type == "BANK_TRANSFER_SLIP":
        checked_rules.append("bank_transfer_amount")
        transfer_amount = _get_numeric_header(headers, "transfer_amount", issues)
        if transfer_amount is None:
            if _extract_field_value(headers, "transfer_amount") is None:
                issues.append(
                    ValidationIssue(
                        code=ValidationCode.MISSING_REQUIRED_FIELD,
                        severity=IssueSeverity.WARNING,
                        field_path="headers.transfer_amount",
                        message="Transfer amount is missing and could not be verified.",
                    )
                )
        elif transfer_amount == 0:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.NON_POSITIVE_AMOUNT,
                    severity=IssueSeverity.ERROR,
                    field_path="headers.transfer_amount",
                    message="Transfer amount must be greater than zero.",
                    expected="> 0",
                    actual=transfer_amount,
                )
            )
        return

    if doc_type not in _PRICED_DOCUMENT_TYPES:
        return

    checked_rules.extend(["subtotal_reconciliation", "grand_total_reconciliation"])
    subtotal = _get_numeric_header(headers, "subtotal", issues)
    tax_amount = _get_numeric_header(headers, "tax_amount", issues)
    discount_amount = _get_numeric_header(headers, "discount_amount", issues)
    additional_charges = _get_numeric_header(headers, "additional_charges", issues)
    grand_total = _get_numeric_header(headers, "grand_total", issues)

    if subtotal is None and _extract_field_value(headers, "subtotal") is None:
        issues.append(
            ValidationIssue(
                code=ValidationCode.MISSING_REQUIRED_FIELD,
                severity=IssueSeverity.WARNING,
                field_path="headers.subtotal",
                message="Subtotal is missing and could not be reconciled.",
            )
        )

    if grand_total is None and _extract_field_value(headers, "grand_total") is None:
        issues.append(
            ValidationIssue(
                code=ValidationCode.MISSING_REQUIRED_FIELD,
                severity=IssueSeverity.WARNING,
                field_path="headers.grand_total",
                message="Grand total is missing and could not be reconciled.",
            )
        )

    if subtotal is not None and line_totals and all_line_totals_complete:
        expected_subtotal = round(sum(line_totals), 4)
        if round(abs(expected_subtotal - subtotal), 6) > config.tolerance:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.SUBTOTAL_MISMATCH,
                    severity=IssueSeverity.ERROR,
                    field_path="headers.subtotal",
                    message=(
                        f"Subtotal ({subtotal}) does not match sum of line totals "
                        f"({expected_subtotal})."
                    ),
                    expected=expected_subtotal,
                    actual=subtotal,
                )
            )

    if subtotal is not None and grand_total is not None:
        tax_val = tax_amount if tax_amount is not None else 0.0
        discount_val = discount_amount if discount_amount is not None else 0.0
        charges_val = additional_charges if additional_charges is not None else 0.0
        expected_grand = round(subtotal + tax_val - discount_val + charges_val, 4)
        if round(abs(expected_grand - grand_total), 6) > config.tolerance:
            issues.append(
                ValidationIssue(
                    code=ValidationCode.GRAND_TOTAL_MISMATCH,
                    severity=IssueSeverity.ERROR,
                    field_path="headers.grand_total",
                    message=(
                        f"Grand total ({grand_total}) does not match "
                        f"subtotal + tax - discount + additional charges ({expected_grand})."
                    ),
                    expected=expected_grand,
                    actual=grand_total,
                )
            )


def validate_extraction(
    extraction: Any,
    config: Optional[ValidationConfig] = None,
) -> ValidationReport:
    """Validate an ExtractionResponse object or dict against deterministic business rules."""
    cfg = config or ValidationConfig()
    if cfg.tolerance < 0:
        raise ValueError("tolerance must be non-negative")

    doc_type = _normalize_doc_type(_get_attr_or_key(extraction, "document_type"))
    headers = _get_attr_or_key(extraction, "headers") or {}
    line_items = _get_attr_or_key(extraction, "line_items") or []

    issues: list[ValidationIssue] = []
    checked_rules: list[str] = ["document_type"]

    if doc_type == "UNKNOWN":
        issues.append(
            ValidationIssue(
                code=ValidationCode.UNKNOWN_DOCUMENT_TYPE,
                severity=IssueSeverity.WARNING,
                field_path="document_type",
                message="Document type is UNKNOWN; manual classification review is required.",
                actual=doc_type,
            )
        )

    _validate_document_identifiers(headers, doc_type, issues, checked_rules)
    _validate_currency(headers, doc_type, cfg, issues, checked_rules)
    _validate_dates(headers, doc_type, issues, checked_rules)

    line_totals, all_line_totals_complete = _validate_line_items(
        line_items,
        doc_type,
        cfg,
        issues,
        checked_rules,
    )
    _validate_totals(
        headers,
        doc_type,
        line_totals,
        all_line_totals_complete,
        cfg,
        issues,
        checked_rules,
    )

    has_error = any(issue.severity == IssueSeverity.ERROR for issue in issues)
    has_warning = any(issue.severity == IssueSeverity.WARNING for issue in issues)

    if has_error:
        status = ValidationStatus.INVALID
    elif has_warning:
        status = ValidationStatus.NEEDS_REVIEW
    else:
        status = ValidationStatus.VALID

    review_reasons = list(dict.fromkeys(issue.message for issue in issues))

    return ValidationReport(
        document_type=doc_type,
        status=status,
        issues=issues,
        review_reasons=review_reasons,
        checked_rules=checked_rules,
    )


def merge_review_flags(
    existing_needs_review: bool,
    existing_review_reasons: Sequence[str],
    report: ValidationReport,
) -> tuple[bool, list[str]]:
    """Combine extraction confidence review flags with deterministic validation findings."""
    merged_needs_review = bool(existing_needs_review or report.needs_review)
    combined = list(existing_review_reasons)
    for reason in report.review_reasons:
        if reason not in combined:
            combined.append(reason)
    return merged_needs_review, combined


def apply_validation(
    extraction: Any,
    config: Optional[ValidationConfig] = None,
) -> tuple[Any, ValidationReport]:
    """Validate an extraction payload and return an updated copy paired with its report."""
    report = validate_extraction(extraction, config=config)
    existing_needs_review = bool(_get_attr_or_key(extraction, "needs_review", False))
    raw_reasons = _get_attr_or_key(extraction, "review_reasons", ()) or ()
    existing_reasons = [str(reason) for reason in raw_reasons if reason]
    merged_needs_review, merged_reasons = merge_review_flags(
        existing_needs_review,
        existing_reasons,
        report,
    )

    if isinstance(extraction, Mapping):
        updated = dict(extraction)
        updated["needs_review"] = merged_needs_review
        updated["review_reasons"] = merged_reasons
        return updated, report

    model_copy_fn = getattr(extraction, "model_copy", None)
    if callable(model_copy_fn):
        updated = model_copy_fn(
            update={
                "needs_review": merged_needs_review,
                "review_reasons": merged_reasons,
            }
        )
        return updated, report

    if is_dataclass(extraction) and not isinstance(extraction, type):
        updated = replace(
            extraction,
            needs_review=merged_needs_review,
            review_reasons=merged_reasons,
        )
        return updated, report

    updated = copy.copy(extraction)
    setattr(updated, "needs_review", merged_needs_review)
    setattr(updated, "review_reasons", merged_reasons)
    return updated, report
