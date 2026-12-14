package extractionval

import "testing"

func validInvoiceJSON() []byte {
	return []byte(`{
		"document_type": "SUPPLIER_INVOICE",
		"headers": {
			"document_number": {"value": "INV-2026-00418"},
			"document_date": {"value": "2026-03-15"},
			"due_date": {"value": "2026-04-14"},
			"currency": {"value": "THB"},
			"subtotal": {"value": 25000.0},
			"tax_amount": {"value": 1750.0},
			"discount_amount": null,
			"additional_charges": null,
			"grand_total": {"value": 26750.0}
		},
		"line_items": [
			{
				"row_index": 1,
				"quantity": {"value": 10},
				"unit_price": {"value": 1500.0},
				"line_total": {"value": 15000.0}
			},
			{
				"row_index": 2,
				"quantity": {"value": 20},
				"unit_price": {"value": 500.0},
				"line_total": {"value": 10000.0}
			}
		],
		"needs_review": false,
		"review_reasons": []
	}`)
}

func TestValidateBytesValidContractInvoice(t *testing.T) {
	report, err := ValidateBytes(validInvoiceJSON())
	if err != nil {
		t.Fatalf("ValidateBytes() unexpected error: %v", err)
	}
	if report.Status != StatusValid || !report.IsValid || report.NeedsReview {
		t.Fatalf("expected VALID report, got %+v", report)
	}
	if len(report.Issues) != 0 {
		t.Fatalf("expected no issues, got %+v", report.Issues)
	}
}

func TestValidateBytesMathMismatchesAndTolerance(t *testing.T) {
	toleranceOK := []byte(`{
		"document_type": "SUPPLIER_INVOICE",
		"headers": {
			"document_number": {"value": "INV-1"},
			"document_date": {"value": "2026-12-01"},
			"currency": {"value": "LKR"},
			"subtotal": {"value": 100.01},
			"grand_total": {"value": 100.01}
		},
		"line_items": [
			{"row_index": 1, "quantity": {"value": 3}, "unit_price": {"value": 33.33}, "line_total": {"value": 100.01}}
		]
	}`)
	report, err := ValidateBytes(toleranceOK)
	if err != nil {
		t.Fatalf("ValidateBytes() unexpected error: %v", err)
	}
	if report.Status != StatusValid {
		t.Fatalf("expected rounding diff within tolerance to pass, got %+v", report)
	}

	mismatch := []byte(`{
		"document_type": "SUPPLIER_INVOICE",
		"headers": {
			"document_number": {"value": "INV-2"},
			"document_date": {"value": "2026-12-01"},
			"currency": {"value": "LKR"},
			"subtotal": {"value": 20000},
			"tax_amount": {"value": 1000},
			"discount_amount": {"value": 500},
			"grand_total": {"value": 25000}
		},
		"line_items": [
			{"row_index": 1, "quantity": {"value": 2}, "unit_price": {"value": 5000}, "line_total": {"value": 15000}}
		]
	}`)
	badReport, err := ValidateBytes(mismatch)
	if err != nil {
		t.Fatalf("ValidateBytes() unexpected error: %v", err)
	}
	if badReport.Status != StatusInvalid || !badReport.NeedsReview || badReport.IsValid {
		t.Fatalf("expected INVALID report, got %+v", badReport)
	}

	seen := map[Code]bool{}
	for _, issue := range badReport.Issues {
		seen[issue.Code] = true
	}
	for _, want := range []Code{CodeLineTotalMismatch, CodeSubtotalMismatch, CodeGrandTotalMismatch} {
		if !seen[want] {
			t.Fatalf("expected issue code %s in %+v", want, badReport.Issues)
		}
	}
}

func TestValidateCurrencyDatesNegativesAndMissing(t *testing.T) {
	badFields := []byte(`{
		"document_type": "PURCHASE_ORDER",
		"headers": {
			"document_number": {"value": "PO-1"},
			"document_date": {"value": "2026-12-30"},
			"due_date": {"value": "2026-12-01"},
			"currency": {"value": "LKR123"},
			"subtotal": {"value": 100},
			"tax_amount": {"value": -10},
			"grand_total": {"value": 90}
		},
		"line_items": [
			{"row_index": 1, "quantity": {"value": -1}, "unit_price": {"value": 100}, "line_total": {"value": 100}}
		]
	}`)
	report, err := ValidateBytes(badFields)
	if err != nil {
		t.Fatalf("ValidateBytes() unexpected error: %v", err)
	}
	if report.Status != StatusInvalid {
		t.Fatalf("expected INVALID status, got %s", report.Status)
	}
	seen := map[Code]bool{}
	for _, issue := range report.Issues {
		seen[issue.Code] = true
	}
	for _, want := range []Code{CodeInvalidCurrency, CodeInvalidDateOrder, CodeNegativeValue} {
		if !seen[want] {
			t.Fatalf("expected code %s, got %+v", want, report.Issues)
		}
	}

	missingPrice := []byte(`{
		"document_type": "SUPPLIER_INVOICE",
		"headers": {
			"document_number": {"value": "INV-3"},
			"document_date": {"value": "2026-12-01"},
			"currency": {"value": "USD"},
			"subtotal": {"value": 100},
			"grand_total": {"value": 100}
		},
		"line_items": [
			{"row_index": 1, "quantity": {"value": 2}, "unit_price": null, "line_total": {"value": 100}}
		]
	}`)
	reviewReport, err := ValidateBytes(missingPrice)
	if err != nil {
		t.Fatalf("ValidateBytes() unexpected error: %v", err)
	}
	if reviewReport.Status != StatusNeedsReview || !reviewReport.NeedsReview || reviewReport.IsValid {
		t.Fatalf("expected NEEDS_REVIEW when unit_price missing, got %+v", reviewReport)
	}
}

func TestBankSlipGRNAndApplyValidation(t *testing.T) {
	bankSlip := []byte(`{
		"document_type": "BANK_TRANSFER_SLIP",
		"headers": {
			"transfer_reference": {"value": "UTR-991"},
			"transfer_date": {"value": "2026-12-10"},
			"currency": {"value": "LKR"},
			"transfer_amount": {"value": "18,500.00"}
		},
		"line_items": [],
		"needs_review": false,
		"review_reasons": ["Low confidence on bank_name"]
	}`)
	report, err := ValidateBytes(bankSlip)
	if err != nil {
		t.Fatalf("ValidateBytes() unexpected error: %v", err)
	}
	if report.Status != StatusValid {
		t.Fatalf("expected valid bank slip, got %+v", report)
	}

	payload := Payload{
		DocumentType: "BANK_TRANSFER_SLIP",
		Headers: Headers{
			TransferReference: Field{Present: true, Value: "UTR-992"},
			TransferDate:      Field{Present: true, Value: "2026-12-10"},
			Currency:          Field{Present: true, Value: "LKR"},
			TransferAmount:    Field{Present: true, Value: 0.0},
		},
		NeedsReview:   false,
		ReviewReasons: []string{"Low confidence on bank_name"},
	}
	updated, appliedReport, err := ApplyValidation(payload, DefaultConfig())
	if err != nil {
		t.Fatalf("ApplyValidation() unexpected error: %v", err)
	}
	if appliedReport.Status != StatusInvalid || !updated.NeedsReview {
		t.Fatalf("expected INVALID and NeedsReview=true, got %+v %+v", updated, appliedReport)
	}
	if len(updated.ReviewReasons) != 2 {
		t.Fatalf("expected 2 merged review reasons, got %+v", updated.ReviewReasons)
	}

	grn := Payload{
		DocumentType: "GOODS_RECEIVED_NOTE",
		Headers: Headers{
			DocumentNumber: Field{Present: true, Value: "GRN-502"},
			DeliveryDate:   Field{Present: true, Value: "2026-11-08"},
		},
		LineItems: []LineItem{
			{RowIndex: 1, Quantity: Field{Present: true, Value: 50}},
		},
	}
	grnReport, err := Validate(grn, DefaultConfig())
	if err != nil {
		t.Fatalf("Validate() unexpected error: %v", err)
	}
	if grnReport.Status != StatusValid {
		t.Fatalf("expected GRN with delivery_date only to be VALID, got %+v", grnReport)
	}
}

func TestInvalidConfigReturnsError(t *testing.T) {
	_, err := Validate(Payload{}, Config{Tolerance: -0.5})
	if err == nil {
		t.Fatal("expected error for negative tolerance")
	}
}
