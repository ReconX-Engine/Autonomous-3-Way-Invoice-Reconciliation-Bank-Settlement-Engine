package telegram

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	sqlc "github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/adapters/postgresql/sqlc"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/pdf"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/queue"
	"github.com/jackc/pgx/v5/pgtype"
)

type capturedOCRQueue struct {
	jobs []queue.OCRJob
	err  error
}

type capturedFeedStore struct {
	docs []InboundDocument
}

func (s capturedFeedStore) Exists(context.Context, string, string) (bool, error) {
	return false, nil
}

func (s capturedFeedStore) Insert(context.Context, InboundDocument) (bool, error) {
	return true, nil
}

func (s capturedFeedStore) ListRecent(context.Context, string, int) ([]InboundDocument, error) {
	return s.docs, nil
}

func (q *capturedOCRQueue) EnqueueOCRJob(_ context.Context, job queue.OCRJob) error {
	q.jobs = append(q.jobs, job)
	return q.err
}

type capturedPDFService struct {
	pdf.Service
	record sqlc.Pdf
}

func (s *capturedPDFService) CreatePdf(_ context.Context, payload pdf.CreatePdfPayload) (sqlc.Pdf, error) {
	record := s.record
	record.StoredPath = payload.StoredPath
	return record, nil
}

func TestHandleMessageQueuesOCRSupportedTelegramFiles(t *testing.T) {
	pdfID := pgtype.UUID{
		Bytes: [16]byte{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16},
		Valid: true,
	}
	tests := []struct {
		name           string
		document       *Document
		photo          []PhotoSize
		wantDocumentID string
		wantPDFRecord  bool
	}{
		{
			name:           "PDF uses its database document ID",
			document:       &Document{FileID: "mock-pdf", FileName: "invoice.pdf", MimeType: "application/pdf"},
			wantDocumentID: pdfID.String(),
			wantPDFRecord:  true,
		},
		{
			name:     "PDF content is queued when Telegram omits file metadata",
			document: &Document{FileID: "mock-pdf"},
		},
		{
			name:     "JPEG document is queued without a PDF database ID",
			document: &Document{FileID: "mock-jpeg", FileName: "invoice.jpg", MimeType: "image/jpeg"},
		},
		{
			name:  "Telegram photo is queued",
			photo: []PhotoSize{{FileID: "mock-photo"}},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			ocrQueue := &capturedOCRQueue{}
			uploadDir := t.TempDir()
			handler := &Handler{
				UploadDir: uploadDir,
				OCRQueue:  ocrQueue,
			}
			if tt.wantPDFRecord {
				handler.PdfService = &capturedPDFService{
					record: sqlc.Pdf{ID: pdfID},
				}
			}

			if err := handler.handleMessage(context.Background(), &Message{
				MessageID: 42,
				Document:  tt.document,
				Photo:     tt.photo,
			}); err != nil {
				t.Fatal(err)
			}
			if len(ocrQueue.jobs) != 1 {
				t.Fatalf("queued %d jobs, want 1", len(ocrQueue.jobs))
			}

			job := ocrQueue.jobs[0]
			if job.JobID == "" || job.FilePath == "" {
				t.Fatalf("queued job is missing its ID or path: %+v", job)
			}
			if job.DocumentID != tt.wantDocumentID {
				t.Errorf("document ID = %q, want %q", job.DocumentID, tt.wantDocumentID)
			}
			if job.Source != "telegram" {
				t.Errorf("job source = %q, want telegram", job.Source)
			}
			if _, err := os.Stat(job.FilePath); err != nil {
				t.Errorf("queued file path does not exist: %v", err)
			}
			if got := filepath.Dir(filepath.FromSlash(job.FilePath)); got != uploadDir {
				t.Errorf("Telegram file directory = %q, want manual upload directory %q", got, uploadDir)
			}
		})
	}
}

func TestHandleMessageReportsQueueFailure(t *testing.T) {
	handler := &Handler{
		UploadDir: t.TempDir(),
		OCRQueue: &capturedOCRQueue{
			err: errors.New("Redis unavailable"),
		},
	}

	err := handler.handleMessage(context.Background(), &Message{
		MessageID: 43,
		Document:  &Document{FileID: "mock-pdf", FileName: "invoice.pdf", MimeType: "application/pdf"},
	})
	if err == nil {
		t.Fatal("expected queue failure to be returned")
	}
}

func TestHandleMessageDoesNotQueueUnsupportedFile(t *testing.T) {
	ocrQueue := &capturedOCRQueue{}
	handler := &Handler{
		UploadDir: t.TempDir(),
		OCRQueue:  ocrQueue,
	}

	if err := handler.handleMessage(context.Background(), &Message{
		MessageID: 44,
		Document:  &Document{FileID: "mock-document", FileName: "invoice.docx", MimeType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
	}); err != nil {
		t.Fatal(err)
	}
	if len(ocrQueue.jobs) != 0 {
		t.Fatalf("queued %d unsupported files, want none", len(ocrQueue.jobs))
	}
}

func TestGetFeedOmitsDeletedTelegramDocuments(t *testing.T) {
	handler := &Handler{
		Store: capturedFeedStore{
			docs: []InboundDocument{
				{ID: 1, Status: "DELETED"},
				{ID: 2, Status: "DONE"},
			},
		},
	}
	response := httptest.NewRecorder()

	handler.GetFeed(response, httptest.NewRequest(http.MethodGet, "/telegram/feed", nil))

	if response.Code != http.StatusOK {
		t.Fatalf("status = %d, want %d", response.Code, http.StatusOK)
	}
	var docs []InboundDocument
	if err := json.Unmarshal(response.Body.Bytes(), &docs); err != nil {
		t.Fatal(err)
	}
	if len(docs) != 1 || docs[0].ID != 2 {
		t.Fatalf("feed documents = %+v, want only document 2", docs)
	}
}
