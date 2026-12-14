package extractionval

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

const DefaultTolerance = 0.02

var currencyPattern = regexp.MustCompile(`^[A-Z]{3}$`)

type Status string

const (
	StatusValid       Status = "VALID"
	StatusInvalid     Status = "INVALID"
	StatusNeedsReview Status = "NEEDS_REVIEW"
)

type Severity string

const (
	SeverityError   Severity = "ERROR"
	SeverityWarning Severity = "WARNING"
)

type Code string

const (
	CodeUnknownDocumentType  Code = "UNKNOWN_DOCUMENT_TYPE"
	CodeMissingRequiredField Code = "MISSING_REQUIRED_FIELD"
	CodeInvalidNumericValue  Code = "INVALID_NUMERIC_VALUE"
	CodeNegativeValue        Code = "NEGATIVE_VALUE"
	CodeNonPositiveAmount    Code = "NON_POSITIVE_AMOUNT"
	CodeLineTotalMismatch    Code = "LINE_TOTAL_MISMATCH"
	CodeSubtotalMismatch     Code = "SUBTOTAL_MISMATCH"
	CodeGrandTotalMismatch   Code = "GRAND_TOTAL_MISMATCH"
	CodeInvalidCurrency      Code = "INVALID_CURRENCY"
	CodeInvalidDateFormat    Code = "INVALID_DATE_FORMAT"
	CodeInvalidDateOrder     Code = "INVALID_DATE_ORDER"
)

type Config struct {
	Tolerance                    float64
	AllowedCurrencies            map[string]struct{}
	RequireLineItemsForPricedDocs bool
}

func DefaultConfig() Config {
	return Config{
		Tolerance:                    DefaultTolerance,
		RequireLineItemsForPricedDocs: true,
	}
}

type Field struct {
	Present bool
	Value   any
}

func (f *Field) UnmarshalJSON(data []byte) error {
	trimmed := bytes.TrimSpace(data)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		f.Present = false
		f.Value = nil
		return nil
	}
	f.Present = true
	if trimmed[0] == '{' {
		var wrapper struct {
			Value any `json:"value"`
		}
		dec := json.NewDecoder(bytes.NewReader(trimmed))
		dec.UseNumber()
		if err := dec.Decode(&wrapper); err != nil {
			return err
		}
		if wrapper.Value == nil {
			f.Present = false
			f.Value = nil
			return nil
		}
		f.Value = wrapper.Value
		return nil
	}
	dec := json.NewDecoder(bytes.NewReader(trimmed))
	dec.UseNumber()
	var scalar any
	if err := dec.Decode(&scalar); err != nil {
		return err
	}
	f.Value = scalar
	return nil
}

type LineItem struct {
	RowIndex  int   `json:"row_index"`
	Quantity  Field `json:"quantity"`
	UnitPrice Field `json:"unit_price"`
	LineTotal Field `json:"line_total"`
}

type Headers struct {
	DocumentNumber    Field `json:"document_number"`
	TransferReference Field `json:"transfer_reference"`
	DocumentDate      Field `json:"document_date"`
	DueDate           Field `json:"due_date"`
	DeliveryDate      Field `json:"delivery_date"`
	TransferDate      Field `json:"transfer_date"`
	Currency          Field `json:"currency"`
	Subtotal          Field `json:"subtotal"`
	TaxAmount         Field `json:"tax_amount"`
	DiscountAmount    Field `json:"discount_amount"`
	AdditionalCharges Field `json:"additional_charges"`
	GrandTotal        Field `json:"grand_total"`
	TransferAmount    Field `json:"transfer_amount"`
}

type Payload struct {
	DocumentType  string     `json:"document_type"`
	Headers       Headers    `json:"headers"`
	LineItems     []LineItem `json:"line_items"`
	NeedsReview   bool       `json:"needs_review"`
	ReviewReasons []string   `json:"review_reasons"`
}

type Issue struct {
	Code      Code     `json:"code"`
	Severity  Severity `json:"severity"`
	FieldPath string   `json:"field_path"`
	Message   string   `json:"message"`
	Expected  any      `json:"expected,omitempty"`
	Actual    any      `json:"actual,omitempty"`
	RowIndex  *int     `json:"row_index,omitempty"`
}

type Report struct {
	DocumentType  string   `json:"document_type"`
	Status        Status   `json:"status"`
	IsValid       bool     `json:"is_valid"`
	NeedsReview   bool     `json:"needs_review"`
	Issues        []Issue  `json:"issues"`
	ReviewReasons []string `json:"review_reasons"`
	CheckedRules  []string `json:"checked_rules"`
}

func ValidateBytes(data []byte) (Report, error) {
	return ValidateBytesWithConfig(data, DefaultConfig())
}

func ValidateBytesWithConfig(data []byte, cfg Config) (Report, error) {
	if len(bytes.TrimSpace(data)) == 0 {
		return Report{}, errors.New("extraction payload is empty")
	}
	var payload Payload
	if err := json.Unmarshal(data, &payload); err != nil {
		return Report{}, fmt.Errorf("decode extraction payload: %w", err)
	}
	return Validate(payload, cfg)
}

func Validate(payload Payload, cfg Config) (Report, error) {
	if cfg.Tolerance < 0 || math.IsNaN(cfg.Tolerance) || math.IsInf(cfg.Tolerance, 0) {
		return Report{}, errors.New("tolerance must be non-negative")
	}

	docType := normalizeDocType(payload.DocumentType)
	issues := make([]Issue, 0)
	checkedRules := []string{"document_type"}

	if docType == "UNKNOWN" {
		issues = append(issues, Issue{
			Code:      CodeUnknownDocumentType,
			Severity:  SeverityWarning,
			FieldPath: "document_type",
			Message:   "Document type is UNKNOWN; manual classification review is required.",
			Actual:    docType,
		})
	}

	validateIdentifiers(payload.Headers, docType, &issues, &checkedRules)
	validateCurrency(payload.Headers, docType, cfg, &issues, &checkedRules)
	validateDates(payload.Headers, docType, &issues, &checkedRules)

	lineTotals, allLineTotalsComplete := validateLineItems(payload.LineItems, docType, cfg, &issues, &checkedRules)
	validateTotals(payload.Headers, docType, lineTotals, allLineTotalsComplete, cfg, &issues, &checkedRules)

	hasError := false
	hasWarning := false
	for _, issue := range issues {
		if issue.Severity == SeverityError {
			hasError = true
		} else if issue.Severity == SeverityWarning {
			hasWarning = true
		}
	}

	status := StatusValid
	if hasError {
		status = StatusInvalid
	} else if hasWarning {
		status = StatusNeedsReview
	}

	reasons := deduplicateMessages(issues)

	return Report{
		DocumentType:  docType,
		Status:        status,
		IsValid:       status == StatusValid,
		NeedsReview:   status != StatusValid,
		Issues:        issues,
		ReviewReasons: reasons,
		CheckedRules:  checkedRules,
	}, nil
}

func MergeReviewFlags(existingNeedsReview bool, existingReasons []string, report Report) (bool, []string) {
	mergedNeedsReview := existingNeedsReview || report.NeedsReview
	combined := make([]string, 0, len(existingReasons)+len(report.ReviewReasons))
	seen := make(map[string]struct{}, len(existingReasons)+len(report.ReviewReasons))
	for _, reason := range existingReasons {
		if reason == "" {
			continue
		}
		if _, ok := seen[reason]; !ok {
			seen[reason] = struct{}{}
			combined = append(combined, reason)
		}
	}
	for _, reason := range report.ReviewReasons {
		if reason == "" {
			continue
		}
		if _, ok := seen[reason]; !ok {
			seen[reason] = struct{}{}
			combined = append(combined, reason)
		}
	}
	return mergedNeedsReview, combined
}

func ApplyValidation(payload Payload, cfg Config) (Payload, Report, error) {
	report, err := Validate(payload, cfg)
	if err != nil {
		return payload, Report{}, err
	}
	mergedNeedsReview, mergedReasons := MergeReviewFlags(payload.NeedsReview, payload.ReviewReasons, report)
	updated := payload
	updated.NeedsReview = mergedNeedsReview
	updated.ReviewReasons = mergedReasons
	return updated, report, nil
}

func normalizeDocType(raw string) string {
	trimmed := strings.ToUpper(strings.TrimSpace(raw))
	if trimmed == "" {
		return "UNKNOWN"
	}
	return trimmed
}

func isPricedDocType(docType string) bool {
	return docType == "SUPPLIER_INVOICE" || docType == "PURCHASE_ORDER"
}

func isMonetaryDocType(docType string) bool {
	return isPricedDocType(docType) || docType == "BANK_TRANSFER_SLIP"
}

func fieldString(f Field) (string, bool) {
	if !f.Present || f.Value == nil {
		return "", false
	}
	switch v := f.Value.(type) {
	case string:
		trimmed := strings.TrimSpace(v)
		if trimmed == "" {
			return "", false
		}
		return trimmed, true
	case json.Number:
		return v.String(), true
	default:
		return strings.TrimSpace(fmt.Sprint(v)), true
	}
}

func parseNumber(f Field) (ok bool, val *float64) {
	if !f.Present || f.Value == nil {
		return true, nil
	}
	switch v := f.Value.(type) {
	case bool:
		return false, nil
	case json.Number:
		num, err := v.Float64()
		if err != nil || math.IsNaN(num) || math.IsInf(num, 0) {
			return false, nil
		}
		return true, &num
	case float64:
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return false, nil
		}
		num := v
		return true, &num
	case int:
		num := float64(v)
		return true, &num
	case string:
		cleaned := strings.ReplaceAll(strings.TrimSpace(v), ",", "")
		if cleaned == "" {
			return true, nil
		}
		num, err := strconv.ParseFloat(cleaned, 64)
		if err != nil || math.IsNaN(num) || math.IsInf(num, 0) {
			return false, nil
		}
		return true, &num
	default:
		return false, nil
	}
}

func parseDateValue(f Field) (ok bool, val *time.Time) {
	if !f.Present || f.Value == nil {
		return true, nil
	}
	str, hasStr := fieldString(f)
	if !hasStr {
		return true, nil
	}
	if _, isBool := f.Value.(bool); isBool {
		return false, nil
	}
	if _, isNum := f.Value.(json.Number); isNum {
		return false, nil
	}
	candidate := str
	if len(str) >= 10 && str[4] == '-' && str[7] == '-' {
		candidate = str[:10]
	}
	for _, layout := range []string{"2006-01-02", "2006/01/02"} {
		parsed, err := time.Parse(layout, candidate)
		if err == nil {
			return true, &parsed
		}
	}
	return false, nil
}

func getNumericHeader(field Field, fieldName string, issues *[]Issue) *float64 {
	ok, num := parseNumber(field)
	if !ok {
		*issues = append(*issues, Issue{
			Code:      CodeInvalidNumericValue,
			Severity:  SeverityError,
			FieldPath: "headers." + fieldName,
			Message:   fmt.Sprintf("Header field '%s' is not a valid number.", fieldName),
			Actual:    field.Value,
		})
		return nil
	}
	if num != nil && *num < 0 {
		*issues = append(*issues, Issue{
			Code:      CodeNegativeValue,
			Severity:  SeverityError,
			FieldPath: "headers." + fieldName,
			Message:   fmt.Sprintf("Header field '%s' cannot be negative.", fieldName),
			Expected:  ">= 0",
			Actual:    *num,
		})
	}
	return num
}

func validateIdentifiers(headers Headers, docType string, issues *[]Issue, checkedRules *[]string) {
	*checkedRules = append(*checkedRules, "required_identifiers")
	if docType == "BANK_TRANSFER_SLIP" {
		if _, ok := fieldString(headers.TransferReference); !ok {
			*issues = append(*issues, Issue{
				Code:      CodeMissingRequiredField,
				Severity:  SeverityWarning,
				FieldPath: "headers.transfer_reference",
				Message:   "Transfer reference is missing and requires review.",
			})
		}
		return
	}

	if docType == "SUPPLIER_INVOICE" || docType == "PURCHASE_ORDER" || docType == "GOODS_RECEIVED_NOTE" {
		if _, ok := fieldString(headers.DocumentNumber); !ok {
			*issues = append(*issues, Issue{
				Code:      CodeMissingRequiredField,
				Severity:  SeverityWarning,
				FieldPath: "headers.document_number",
				Message:   "Document number is missing and requires review.",
			})
		}
	}
}

func validateCurrency(headers Headers, docType string, cfg Config, issues *[]Issue, checkedRules *[]string) {
	*checkedRules = append(*checkedRules, "currency_format")
	code, ok := fieldString(headers.Currency)
	if !ok {
		if isMonetaryDocType(docType) {
			*issues = append(*issues, Issue{
				Code:      CodeMissingRequiredField,
				Severity:  SeverityWarning,
				FieldPath: "headers.currency",
				Message:   "Currency code is missing and could not be verified.",
			})
		}
		return
	}

	if !currencyPattern.MatchString(code) {
		*issues = append(*issues, Issue{
			Code:      CodeInvalidCurrency,
			Severity:  SeverityError,
			FieldPath: "headers.currency",
			Message:   "Currency must be a 3-letter uppercase ISO code.",
			Expected:  "^[A-Z]{3}$",
			Actual:    headers.Currency.Value,
		})
		return
	}

	if len(cfg.AllowedCurrencies) > 0 {
		if _, allowed := cfg.AllowedCurrencies[code]; !allowed {
			expected := make([]string, 0, len(cfg.AllowedCurrencies))
			for cur := range cfg.AllowedCurrencies {
				expected = append(expected, cur)
			}
			sort.Strings(expected)
			*issues = append(*issues, Issue{
				Code:      CodeInvalidCurrency,
				Severity:  SeverityError,
				FieldPath: "headers.currency",
				Message:   fmt.Sprintf("Currency '%s' is not in the allowed currency list.", code),
				Expected:  expected,
				Actual:    code,
			})
		}
	}
}

func validateDates(headers Headers, docType string, issues *[]Issue, checkedRules *[]string) {
	*checkedRules = append(*checkedRules, "date_ordering")
	type namedDate struct {
		name  string
		field Field
	}
	fields := []namedDate{
		{name: "document_date", field: headers.DocumentDate},
		{name: "due_date", field: headers.DueDate},
		{name: "delivery_date", field: headers.DeliveryDate},
		{name: "transfer_date", field: headers.TransferDate},
	}

	parsedDates := make(map[string]*time.Time, len(fields))
	for _, entry := range fields {
		ok, parsed := parseDateValue(entry.field)
		if !ok {
			*issues = append(*issues, Issue{
				Code:      CodeInvalidDateFormat,
				Severity:  SeverityError,
				FieldPath: "headers." + entry.name,
				Message:   fmt.Sprintf("Date field '%s' must use YYYY-MM-DD format.", entry.name),
				Expected:  "YYYY-MM-DD",
				Actual:    entry.field.Value,
			})
			parsedDates[entry.name] = nil
		} else {
			parsedDates[entry.name] = parsed
		}
	}

	if docType == "BANK_TRANSFER_SLIP" {
		if parsedDates["transfer_date"] == nil && !headers.TransferDate.Present {
			*issues = append(*issues, Issue{
				Code:      CodeMissingRequiredField,
				Severity:  SeverityWarning,
				FieldPath: "headers.transfer_date",
				Message:   "Transfer date is missing and could not be verified.",
			})
		}
	} else if docType == "GOODS_RECEIVED_NOTE" {
		hasDocDate := parsedDates["document_date"] != nil || headers.DocumentDate.Present
		hasDeliveryDate := parsedDates["delivery_date"] != nil || headers.DeliveryDate.Present
		if !hasDocDate && !hasDeliveryDate {
			*issues = append(*issues, Issue{
				Code:      CodeMissingRequiredField,
				Severity:  SeverityWarning,
				FieldPath: "headers.delivery_date",
				Message:   "GRN delivery_date or document_date is missing and could not be verified.",
			})
		}
	} else if docType != "UNKNOWN" {
		if parsedDates["document_date"] == nil && !headers.DocumentDate.Present {
			*issues = append(*issues, Issue{
				Code:      CodeMissingRequiredField,
				Severity:  SeverityWarning,
				FieldPath: "headers.document_date",
				Message:   "Document date is missing and could not be verified.",
			})
		}
	}

	docDate := parsedDates["document_date"]
	dueDate := parsedDates["due_date"]
	deliveryDate := parsedDates["delivery_date"]

	if docDate != nil && dueDate != nil && dueDate.Before(*docDate) {
		*issues = append(*issues, Issue{
			Code:      CodeInvalidDateOrder,
			Severity:  SeverityError,
			FieldPath: "headers.due_date",
			Message:   "Due date cannot be earlier than document date.",
			Expected:  ">= " + docDate.Format("2006-01-02"),
			Actual:    dueDate.Format("2006-01-02"),
		})
	}

	if docDate != nil && deliveryDate != nil && deliveryDate.Before(*docDate) {
		*issues = append(*issues, Issue{
			Code:      CodeInvalidDateOrder,
			Severity:  SeverityError,
			FieldPath: "headers.delivery_date",
			Message:   "Delivery date cannot be earlier than document date.",
			Expected:  ">= " + docDate.Format("2006-01-02"),
			Actual:    deliveryDate.Format("2006-01-02"),
		})
	}
}

func validateLineItems(
	items []LineItem,
	docType string,
	cfg Config,
	issues *[]Issue,
	checkedRules *[]string,
) ([]float64, bool) {
	*checkedRules = append(*checkedRules, "line_item_math")
	validLineTotals := make([]float64, 0, len(items))
	allLineTotalsComplete := true

	if len(items) == 0 {
		if isPricedDocType(docType) && cfg.RequireLineItemsForPricedDocs {
			*issues = append(*issues, Issue{
				Code:      CodeMissingRequiredField,
				Severity:  SeverityWarning,
				FieldPath: "line_items",
				Message:   "No line items were extracted for math reconciliation.",
			})
			allLineTotalsComplete = false
		}
		return validLineTotals, allLineTotalsComplete
	}

	for i, item := range items {
		rowIdx := item.RowIndex
		if rowIdx <= 0 {
			rowIdx = i + 1
		}
		rowPtr := &rowIdx

		qtyOK, qty := parseNumber(item.Quantity)
		priceOK, price := parseNumber(item.UnitPrice)
		totalOK, lineTotal := parseNumber(item.LineTotal)

		if !qtyOK {
			*issues = append(*issues, Issue{
				Code:      CodeInvalidNumericValue,
				Severity:  SeverityError,
				FieldPath: fmt.Sprintf("line_items[%d].quantity", rowIdx),
				Message:   fmt.Sprintf("Row %d quantity is not a valid number.", rowIdx),
				Actual:    item.Quantity.Value,
				RowIndex:  rowPtr,
			})
		} else if qty != nil && *qty < 0 {
			*issues = append(*issues, Issue{
				Code:      CodeNegativeValue,
				Severity:  SeverityError,
				FieldPath: fmt.Sprintf("line_items[%d].quantity", rowIdx),
				Message:   fmt.Sprintf("Row %d quantity cannot be negative.", rowIdx),
				Expected:  ">= 0",
				Actual:    *qty,
				RowIndex:  rowPtr,
			})
		}

		if !priceOK {
			*issues = append(*issues, Issue{
				Code:      CodeInvalidNumericValue,
				Severity:  SeverityError,
				FieldPath: fmt.Sprintf("line_items[%d].unit_price", rowIdx),
				Message:   fmt.Sprintf("Row %d unit_price is not a valid number.", rowIdx),
				Actual:    item.UnitPrice.Value,
				RowIndex:  rowPtr,
			})
		} else if price != nil && *price < 0 {
			*issues = append(*issues, Issue{
				Code:      CodeNegativeValue,
				Severity:  SeverityError,
				FieldPath: fmt.Sprintf("line_items[%d].unit_price", rowIdx),
				Message:   fmt.Sprintf("Row %d unit_price cannot be negative.", rowIdx),
				Expected:  ">= 0",
				Actual:    *price,
				RowIndex:  rowPtr,
			})
		}

		if !totalOK {
			*issues = append(*issues, Issue{
				Code:      CodeInvalidNumericValue,
				Severity:  SeverityError,
				FieldPath: fmt.Sprintf("line_items[%d].line_total", rowIdx),
				Message:   fmt.Sprintf("Row %d line_total is not a valid number.", rowIdx),
				Actual:    item.LineTotal.Value,
				RowIndex:  rowPtr,
			})
			allLineTotalsComplete = false
		} else if lineTotal != nil {
			if *lineTotal < 0 {
				*issues = append(*issues, Issue{
					Code:      CodeNegativeValue,
					Severity:  SeverityError,
					FieldPath: fmt.Sprintf("line_items[%d].line_total", rowIdx),
					Message:   fmt.Sprintf("Row %d line_total cannot be negative.", rowIdx),
					Expected:  ">= 0",
					Actual:    *lineTotal,
					RowIndex:  rowPtr,
				})
			}
			validLineTotals = append(validLineTotals, *lineTotal)
		} else {
			allLineTotalsComplete = false
		}

		if isPricedDocType(docType) {
			if qty == nil && qtyOK {
				*issues = append(*issues, Issue{
					Code:      CodeMissingRequiredField,
					Severity:  SeverityWarning,
					FieldPath: fmt.Sprintf("line_items[%d].quantity", rowIdx),
					Message:   fmt.Sprintf("Row %d is missing quantity for line calculation.", rowIdx),
					RowIndex:  rowPtr,
				})
			}
			if price == nil && priceOK {
				*issues = append(*issues, Issue{
					Code:      CodeMissingRequiredField,
					Severity:  SeverityWarning,
					FieldPath: fmt.Sprintf("line_items[%d].unit_price", rowIdx),
					Message:   fmt.Sprintf("Row %d is missing unit_price for line calculation.", rowIdx),
					RowIndex:  rowPtr,
				})
			}
			if lineTotal == nil && totalOK {
				*issues = append(*issues, Issue{
					Code:      CodeMissingRequiredField,
					Severity:  SeverityWarning,
					FieldPath: fmt.Sprintf("line_items[%d].line_total", rowIdx),
					Message:   fmt.Sprintf("Row %d is missing line_total for reconciliation.", rowIdx),
					RowIndex:  rowPtr,
				})
			}
		} else if docType == "GOODS_RECEIVED_NOTE" {
			if qty == nil && qtyOK {
				*issues = append(*issues, Issue{
					Code:      CodeMissingRequiredField,
					Severity:  SeverityWarning,
					FieldPath: fmt.Sprintf("line_items[%d].quantity", rowIdx),
					Message:   fmt.Sprintf("Row %d on GRN is missing received quantity.", rowIdx),
					RowIndex:  rowPtr,
				})
			}
		}

		if qty != nil && price != nil && lineTotal != nil {
			expectedTotal := round4(*qty * *price)
			if exceedsTolerance(expectedTotal, *lineTotal, cfg.Tolerance) {
				*issues = append(*issues, Issue{
					Code:      CodeLineTotalMismatch,
					Severity:  SeverityError,
					FieldPath: fmt.Sprintf("line_items[%d].line_total", rowIdx),
					Message:   fmt.Sprintf("Row %d line_total (%v) does not match quantity * unit_price (%v).", rowIdx, *lineTotal, expectedTotal),
					Expected:  expectedTotal,
					Actual:    *lineTotal,
					RowIndex:  rowPtr,
				})
			}
		}
	}

	return validLineTotals, allLineTotalsComplete
}

func validateTotals(
	headers Headers,
	docType string,
	lineTotals []float64,
	allLineTotalsComplete bool,
	cfg Config,
	issues *[]Issue,
	checkedRules *[]string,
) {
	if docType == "BANK_TRANSFER_SLIP" {
		*checkedRules = append(*checkedRules, "bank_transfer_amount")
		transferAmount := getNumericHeader(headers.TransferAmount, "transfer_amount", issues)
		if transferAmount == nil {
			if !headers.TransferAmount.Present {
				*issues = append(*issues, Issue{
					Code:      CodeMissingRequiredField,
					Severity:  SeverityWarning,
					FieldPath: "headers.transfer_amount",
					Message:   "Transfer amount is missing and could not be verified.",
				})
			}
		} else if *transferAmount == 0 {
			*issues = append(*issues, Issue{
				Code:      CodeNonPositiveAmount,
				Severity:  SeverityError,
				FieldPath: "headers.transfer_amount",
				Message:   "Transfer amount must be greater than zero.",
				Expected:  "> 0",
				Actual:    *transferAmount,
			})
		}
		return
	}

	if !isPricedDocType(docType) {
		return
	}

	*checkedRules = append(*checkedRules, "subtotal_reconciliation", "grand_total_reconciliation")
	subtotal := getNumericHeader(headers.Subtotal, "subtotal", issues)
	taxAmount := getNumericHeader(headers.TaxAmount, "tax_amount", issues)
	discountAmount := getNumericHeader(headers.DiscountAmount, "discount_amount", issues)
	additionalCharges := getNumericHeader(headers.AdditionalCharges, "additional_charges", issues)
	grandTotal := getNumericHeader(headers.GrandTotal, "grand_total", issues)

	if subtotal == nil && !headers.Subtotal.Present {
		*issues = append(*issues, Issue{
			Code:      CodeMissingRequiredField,
			Severity:  SeverityWarning,
			FieldPath: "headers.subtotal",
			Message:   "Subtotal is missing and could not be reconciled.",
		})
	}

	if grandTotal == nil && !headers.GrandTotal.Present {
		*issues = append(*issues, Issue{
			Code:      CodeMissingRequiredField,
			Severity:  SeverityWarning,
			FieldPath: "headers.grand_total",
			Message:   "Grand total is missing and could not be reconciled.",
		})
	}

	if subtotal != nil && len(lineTotals) > 0 && allLineTotalsComplete {
		sum := 0.0
		for _, val := range lineTotals {
			sum += val
		}
		expectedSubtotal := round4(sum)
		if exceedsTolerance(expectedSubtotal, *subtotal, cfg.Tolerance) {
			*issues = append(*issues, Issue{
				Code:      CodeSubtotalMismatch,
				Severity:  SeverityError,
				FieldPath: "headers.subtotal",
				Message:   fmt.Sprintf("Subtotal (%v) does not match sum of line totals (%v).", *subtotal, expectedSubtotal),
				Expected:  expectedSubtotal,
				Actual:    *subtotal,
			})
		}
	}

	if subtotal != nil && grandTotal != nil {
		taxVal := derefOrZero(taxAmount)
		discountVal := derefOrZero(discountAmount)
		chargesVal := derefOrZero(additionalCharges)
		expectedGrand := round4(*subtotal + taxVal - discountVal + chargesVal)
		if exceedsTolerance(expectedGrand, *grandTotal, cfg.Tolerance) {
			*issues = append(*issues, Issue{
				Code:      CodeGrandTotalMismatch,
				Severity:  SeverityError,
				FieldPath: "headers.grand_total",
				Message:   fmt.Sprintf("Grand total (%v) does not match subtotal + tax - discount + additional charges (%v).", *grandTotal, expectedGrand),
				Expected:  expectedGrand,
				Actual:    *grandTotal,
			})
		}
	}
}

func round4(val float64) float64 {
	return math.Round(val*10000) / 10000
}

func exceedsTolerance(expected, actual, tolerance float64) bool {
	diff := math.Round(math.Abs(expected-actual)*1e6) / 1e6
	return diff > tolerance
}

func derefOrZero(val *float64) float64 {
	if val == nil {
		return 0.0
	}
	return *val
}

func deduplicateMessages(issues []Issue) []string {
	reasons := make([]string, 0, len(issues))
	seen := make(map[string]struct{}, len(issues))
	for _, issue := range issues {
		if _, ok := seen[issue.Message]; !ok {
			seen[issue.Message] = struct{}{}
			reasons = append(reasons, issue.Message)
		}
	}
	return reasons
}
