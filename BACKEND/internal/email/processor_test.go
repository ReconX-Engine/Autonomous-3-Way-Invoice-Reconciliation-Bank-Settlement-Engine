package email

import (
	"context"
	"errors"
	"testing"

	repo "github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/adapters/postgresql/sqlc"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/gmail"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/inbound"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/pdf"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/queue"
	"github.com/jackc/pgx/v5/pgtype"
	gmailapi "google.golang.org/api/gmail/v1"
)

type fakeInboundService struct {
	created []inbound.CreateInboundDocumentPayload
	err     error
}

func (f *fakeInboundService) CreateDocument(
	_ context.Context,
	payload inbound.CreateInboundDocumentPayload,
	_ []byte,
) (repo.InboundDocument, error) {
	if f.err != nil {
		return repo.InboundDocument{}, f.err
	}
	f.created = append(f.created, payload)
	return repo.InboundDocument{ID: int64(len(f.created))}, nil
}

func (f *fakeInboundService) ListRecent(_ context.Context, _ string, _ int32) ([]repo.InboundDocument, error) {
	return nil, nil
}

func (f *fakeInboundService) GetDocument(_ context.Context, _ int64) (repo.InboundDocument, error) {
	return repo.InboundDocument{}, nil
}

func (f *fakeInboundService) GetDocumentByExternalID(_ context.Context, _, _ string) (repo.InboundDocument, error) {
	return repo.InboundDocument{}, nil
}

func (f *fakeInboundService) DeleteDocument(_ context.Context, _ int64) (repo.DeleteInboundDocumentRow, error) {
	return repo.DeleteInboundDocumentRow{}, nil
}

type fakePDFService struct {
	saved repo.Pdf
	err   error
	calls int
}

func (f *fakePDFService) ListPdf(_ context.Context) ([]repo.ListPdfRow, error) {
	return nil, nil
}

func (f *fakePDFService) GetPdf(_ context.Context, _ string) (repo.Pdf, error) {
	return repo.Pdf{}, nil
}

func (f *fakePDFService) CreatePdf(_ context.Context, _ pdf.CreatePdfPayload) (repo.Pdf, error) {
	return repo.Pdf{}, nil
}

func (f *fakePDFService) CreatePdfFromBytes(_ context.Context, _ string, _ []byte) (repo.Pdf, error) {
	f.calls++
	if f.err != nil {
		return repo.Pdf{}, f.err
	}
	return f.saved, nil
}

func (f *fakePDFService) DeletePdf(_ context.Context, _ string) (string, error) {
	return "", nil
}

type fakeOCRQueue struct {
	jobs []queue.OCRJob
	err  error
}

func (f *fakeOCRQueue) EnqueueOCRJob(_ context.Context, job queue.OCRJob) error {
	if f.err != nil {
		return f.err
	}
	f.jobs = append(f.jobs, job)
	return nil
}

func testUUID(t *testing.T, raw string) pgtype.UUID {
	t.Helper()
	var id pgtype.UUID
	if err := id.Scan(raw); err != nil {
		t.Fatalf("scan UUID %q: %v", raw, err)
	}
	return id
}

func TestFormatEmailTextFilename(t *testing.T) {
	tests := []struct {
		subject   string
		messageID string
		want      string
	}{
		{subject: "Re: Invoice #2026/04?", messageID: "abc123456", want: "Re_Invoice_2026_04.txt"},
		{subject: "", messageID: "1a1f3b90b0df9236", want: "Email_1a1f3b90.txt"},
		{subject: "   ", messageID: "xyz", want: "Email_xyz.txt"},
	}

	for _, tc := range tests {
		if got := formatEmailTextFilename(tc.subject, tc.messageID); got != tc.want {
			t.Errorf("formatEmailTextFilename(%q, %q) = %q, want %q", tc.subject, tc.messageID, got, tc.want)
		}
	}
}

func TestIsIgnoredGmailMessage(t *testing.T) {
	tests := []struct {
		name   string
		labels []string
		want   bool
	}{
		{name: "incoming inbox email", labels: []string{"INBOX", "UNREAD"}, want: false},
		{name: "self-sent test email", labels: []string{"SENT", "INBOX"}, want: false},
		{name: "outbound sent only", labels: []string{"SENT"}, want: true},
		{name: "draft", labels: []string{"DRAFT"}, want: true},
		{name: "spam", labels: []string{"SPAM"}, want: true},
		{name: "trash", labels: []string{"TRASH"}, want: true},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			msg := &gmailapi.Message{LabelIds: tc.labels}
			if got := isIgnoredGmailMessage(msg); got != tc.want {
				t.Fatalf("isIgnoredGmailMessage(%v) = %v, want %v", tc.labels, got, tc.want)
			}
		})
	}
}

func TestShouldEnqueueEmailPDFForOCR(t *testing.T) {
	tests := []struct {
		name     string
		filename string
		subject  string
		body     string
		want     bool
	}{
		{
			name:     "invoice filename",
			filename: "test_invoice_INV-2026-1001.pdf",
			subject:  "Monthly docs",
			body:     "Attached.",
			want:     true,
		},
		{
			name:     "purchase order filename",
			filename: "PO-2026-1001.pdf",
			subject:  "New order",
			body:     "",
			want:     true,
		},
		{
			name:     "grn filename",
			filename: "test_grn_GRN-2026-1001.pdf",
			subject:  "Warehouse",
			body:     "",
			want:     true,
		},
		{
			name:     "generic filename with invoice subject",
			filename: "scan_001.pdf",
			subject:  "Tax Invoice for December",
			body:     "",
			want:     true,
		},
		{
			name:     "generic filename with payment advice in body",
			filename: "document.pdf",
			subject:  "Confirmation",
			body:     "Please see attached payment advice and remittance details.",
			want:     true,
		},
		{
			name:     "invoice with attached digit",
			filename: "Supplier Invoice2.pdf",
			subject:  "test1",
			body:     "",
			want:     true,
		},
		{
			name:     "compact inv number filename",
			filename: "INV20261001.pdf",
			subject:  "Attached",
			body:     "",
			want:     true,
		},
		{
			name:     "compact po number filename",
			filename: "PO1001.pdf",
			subject:  "Attached",
			body:     "",
			want:     true,
		},
		{
			name:     "compact grn number filename",
			filename: "GRN01.pdf",
			subject:  "Attached",
			body:     "",
			want:     true,
		},
		{
			name:     "receipt with attached digit",
			filename: "Receipt2.pdf",
			subject:  "Payment",
			body:     "",
			want:     true,
		},
		{
			name:     "unrelated tutorial pdf",
			filename: "Tutorial-3.2.pdf",
			subject:  "Re:",
			body:     "",
			want:     false,
		},
		{
			name:     "unrelated statistical tables",
			filename: "StatistialTables.pdf",
			subject:  "Statistics exam tables",
			body:     "Here are the z-table and t-table PDFs.",
			want:     false,
		},
		{
			name:     "unrelated graph theory assignment",
			filename: "EG_2023_5998_Graph_Theory_Assignment_DNA (2).pdf",
			subject:  "Assignment submission",
			body:     "Attached is my graph theory lab assignment.",
			want:     false,
		},
		{
			name:     "unrelated evaluation schedule",
			filename: "EC5202_Project_Evaluation_Schedule.pdf",
			subject:  "Project Evaluation Schedule",
			body:     "Check your presentation slot.",
			want:     false,
		},
		{
			name:     "no substring false positive on invitation or report",
			filename: "Party_Invitation_Report.pdf",
			subject:  "Invitation to annual report review",
			body:     "See you at the seminar.",
			want:     false,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := shouldEnqueueEmailPDFForOCR(tc.filename, tc.subject, tc.body); got != tc.want {
				t.Fatalf("shouldEnqueueEmailPDFForOCR(%q, %q, %q) = %v, want %v", tc.filename, tc.subject, tc.body, got, tc.want)
			}
		})
	}
}

func TestPersistAndQueuePDFAttachmentEnqueuesOCRJob(t *testing.T) {
	const wantID = "11111111-2222-3333-4444-555555555555"
	const wantPath = "uploads/gmail-pdf-123.pdf"

	inboundSvc := &fakeInboundService{}
	pdfSvc := &fakePDFService{
		saved: repo.Pdf{
			ID:         testUUID(t, wantID),
			StoredPath: wantPath,
		},
	}
	ocrQ := &fakeOCRQueue{}

	proc := NewProcessor(nil, nil, pdfSvc, inboundSvc)
	proc.SetOCRQueue(ocrQ)

	err := proc.persistAndQueuePDFAttachment(
		context.Background(),
		"msg-101",
		"supplier@example.com",
		"Invoice INV-2026-1001",
		"Please process attached invoice.",
		gmail.AttachmentInfo{
			AttachmentID: "att-1",
			Filename:     "invoice.pdf",
			MimeType:     "application/pdf",
		},
		[]byte("%PDF-1.4 fake"),
	)
	if err != nil {
		t.Fatalf("persistAndQueuePDFAttachment() unexpected error: %v", err)
	}
	if len(inboundSvc.created) != 1 || pdfSvc.calls != 1 {
		t.Fatalf("expected inbound and pdf creation calls, got inbound=%d pdf=%d", len(inboundSvc.created), pdfSvc.calls)
	}
	if len(ocrQ.jobs) != 1 {
		t.Fatalf("expected 1 OCR job enqueued, got %d", len(ocrQ.jobs))
	}
	gotJob := ocrQ.jobs[0]
	if gotJob.JobID != wantID || gotJob.DocumentID != wantID || gotJob.FilePath != wantPath {
		t.Fatalf("unexpected OCR job payload: %+v", gotJob)
	}
}

func TestPersistAndQueuePDFAttachmentSkipsOCRForUnrelatedPDF(t *testing.T) {
	inboundSvc := &fakeInboundService{}
	pdfSvc := &fakePDFService{
		saved: repo.Pdf{
			ID:         testUUID(t, "22222222-3333-4444-5555-666666666666"),
			StoredPath: "uploads/gmail-pdf-789.pdf",
		},
	}
	ocrQ := &fakeOCRQueue{}

	proc := NewProcessor(nil, nil, pdfSvc, inboundSvc)
	proc.SetOCRQueue(ocrQ)

	err := proc.persistAndQueuePDFAttachment(
		context.Background(),
		"msg-unrelated",
		"student@example.com",
		"Class schedule",
		"Attached evaluation schedule.",
		gmail.AttachmentInfo{
			AttachmentID: "att-9",
			Filename:     "EC5202_Project_Evaluation_Schedule.pdf",
			MimeType:     "application/pdf",
		},
		[]byte("%PDF-1.4 fake"),
	)
	if err != nil {
		t.Fatalf("persistAndQueuePDFAttachment() unexpected error: %v", err)
	}
	if len(inboundSvc.created) != 1 || pdfSvc.calls != 1 {
		t.Fatalf("expected unrelated PDF to still be stored, got inbound=%d pdf=%d", len(inboundSvc.created), pdfSvc.calls)
	}
	if len(ocrQ.jobs) != 0 {
		t.Fatalf("expected 0 OCR jobs for unrelated PDF, got %d", len(ocrQ.jobs))
	}
}

func TestPersistAndQueuePDFAttachmentCanDisableOCRFilter(t *testing.T) {
	t.Setenv("GMAIL_OCR_FILTER_ENABLED", "false")

	inboundSvc := &fakeInboundService{}
	pdfSvc := &fakePDFService{
		saved: repo.Pdf{
			ID:         testUUID(t, "33333333-4444-5555-6666-777777777777"),
			StoredPath: "uploads/gmail-pdf-999.pdf",
		},
	}
	ocrQ := &fakeOCRQueue{}

	proc := NewProcessor(nil, nil, pdfSvc, inboundSvc)
	proc.SetOCRQueue(ocrQ)

	err := proc.persistAndQueuePDFAttachment(
		context.Background(),
		"msg-unfiltered",
		"student@example.com",
		"Notes",
		"Class notes",
		gmail.AttachmentInfo{
			AttachmentID: "att-10",
			Filename:     "StatistialTables.pdf",
			MimeType:     "application/pdf",
		},
		[]byte("%PDF-1.4 fake"),
	)
	if err != nil {
		t.Fatalf("persistAndQueuePDFAttachment() unexpected error: %v", err)
	}
	if len(ocrQ.jobs) != 1 {
		t.Fatalf("expected 1 OCR job when filter is disabled, got %d", len(ocrQ.jobs))
	}
}

func TestPersistAndQueuePDFAttachmentHandlesNilQueueAndErrors(t *testing.T) {
	validPDF := repo.Pdf{
		ID:         testUUID(t, "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
		StoredPath: "uploads/gmail-pdf-456.pdf",
	}

	procNoQueue := NewProcessor(nil, nil, &fakePDFService{saved: validPDF}, &fakeInboundService{})
	err := procNoQueue.persistAndQueuePDFAttachment(
		context.Background(),
		"msg-102",
		"supplier@example.com",
		"Invoice #2",
		"",
		gmail.AttachmentInfo{AttachmentID: "att-2", Filename: "invoice2.pdf", MimeType: "application/pdf"},
		[]byte("%PDF-1.4 fake"),
	)
	if err != nil {
		t.Fatalf("expected nil error when OCR queue is unset, got %v", err)
	}

	ocrErrQueue := &fakeOCRQueue{}
	procPDFFail := NewProcessor(nil, nil, &fakePDFService{err: errors.New("duplicate sha256")}, &fakeInboundService{})
	procPDFFail.SetOCRQueue(ocrErrQueue)
	err = procPDFFail.persistAndQueuePDFAttachment(
		context.Background(),
		"msg-103",
		"supplier@example.com",
		"Invoice #3",
		"",
		gmail.AttachmentInfo{AttachmentID: "att-3", Filename: "invoice_dup.pdf", MimeType: "application/pdf"},
		[]byte("%PDF-1.4 fake"),
	)
	if err == nil {
		t.Fatal("expected error when CreatePdfFromBytes fails")
	}
	if len(ocrErrQueue.jobs) != 0 {
		t.Fatalf("expected no OCR job when CreatePdfFromBytes fails, got %d", len(ocrErrQueue.jobs))
	}

	procQueueFail := NewProcessor(nil, nil, &fakePDFService{saved: validPDF}, &fakeInboundService{})
	procQueueFail.SetOCRQueue(&fakeOCRQueue{err: errors.New("redis unavailable")})
	err = procQueueFail.persistAndQueuePDFAttachment(
		context.Background(),
		"msg-104",
		"supplier@example.com",
		"Invoice #4",
		"",
		gmail.AttachmentInfo{AttachmentID: "att-4", Filename: "invoice4.pdf", MimeType: "application/pdf"},
		[]byte("%PDF-1.4 fake"),
	)
	if err == nil {
		t.Fatal("expected error when EnqueueOCRJob fails")
	}
}

func TestStoreEmailBodyDocumentDoesNotEnqueueOCR(t *testing.T) {
	ocrQ := &fakeOCRQueue{}
	inboundSvc := &fakeInboundService{}
	proc := NewProcessor(nil, nil, nil, inboundSvc)
	proc.SetOCRQueue(ocrQ)

	saved, err := proc.storeEmailBodyDocument(
		context.Background(),
		"msg-text-1",
		"supplier@example.com",
		"Payment Advice",
		"Please find payment confirmation.",
	)
	if err != nil {
		t.Fatalf("storeEmailBodyDocument() unexpected error: %v", err)
	}
	if !saved {
		t.Fatal("expected saved=true")
	}
	if len(ocrQ.jobs) != 0 {
		t.Fatalf("expected 0 OCR jobs for non-PDF email body, got %d", len(ocrQ.jobs))
	}
}
