package pdf

import (
	"crypto/sha256"
	"encoding/hex"
	stdjson "encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"mime"
	"net/http"
	"os"
	"path/filepath"
	"strings"

	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/json"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/queue"
	"github.com/go-chi/chi/v5"
	"github.com/jackc/pgx/v5"
)

const (
	maxPDFUploadSize = 25 << 20
	pdfUploadDir     = "uploads"
)

type handler struct {
	service  Service
	ocrQueue *queue.Queue
}

func NewHandler(service Service, ocrQueue *queue.Queue) *handler {
	return &handler{
		service:  service,
		ocrQueue: ocrQueue,
	}
}

func (h *handler) ListPdf(w http.ResponseWriter, r *http.Request) {
	pdfs, err := h.service.ListPdf(r.Context())
	if err != nil {
		log.Println(err)
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	json.Write(w, http.StatusOK, pdfs)
}

func (h *handler) GetPdfExtraction(w http.ResponseWriter, r *http.Request) {
	doc, err := h.service.GetPdf(r.Context(), chi.URLParam(r, "id"))
	if err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			http.Error(w, "Document not found", http.StatusNotFound)
			return
		}
		if errors.Is(err, ErrInvalidDocumentID) {
			http.Error(w, "Invalid document ID", http.StatusBadRequest)
			return
		}
		log.Printf("load PDF extraction metadata: %v", err)
		http.Error(w, "Could not load document extraction", http.StatusInternalServerError)
		return
	}

	var parsedData map[string]any
	var extraction any
	var pages any
	if len(doc.ExtractedData) > 0 {
		if err := stdjson.Unmarshal(doc.ExtractedData, &parsedData); err == nil {
			extraction = parsedData["extraction"]
			pages = parsedData["pages"]
		}
	}

	var docType *string
	if doc.DocType.Valid {
		docType = &doc.DocType.String
	}
	var extractedText *string
	if doc.ExtractedText.Valid {
		extractedText = &doc.ExtractedText.String
	}
	var errorMessage *string
	if doc.ErrorMessage.Valid {
		errorMessage = &doc.ErrorMessage.String
	}
	var processedAt any
	if doc.ProcessedAt.Valid {
		processedAt = doc.ProcessedAt.Time
	}

	json.Write(w, http.StatusOK, map[string]any{
		"id":             doc.ID.String(),
		"original_name":  doc.OriginalName,
		"size_bytes":     doc.SizeBytes,
		"status":         doc.Status,
		"doc_type":       docType,
		"uploaded_at":    doc.UploadedAt.Time,
		"processed_at":   processedAt,
		"error_message":  errorMessage,
		"extracted_text": extractedText,
		"extraction":     extraction,
		"pages":          pages,
		"extracted_data": parsedData,
	})
}

func (h *handler) ViewPdf(w http.ResponseWriter, r *http.Request) {
	pdf, err := h.service.GetPdf(r.Context(), chi.URLParam(r, "id"))
	if err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			http.Error(w, "Document not found", http.StatusNotFound)
			return
		}
		if errors.Is(err, ErrInvalidDocumentID) {
			http.Error(w, "Invalid document ID", http.StatusBadRequest)
			return
		}
		log.Printf("load PDF metadata: %v", err)
		http.Error(w, "Could not load document", http.StatusInternalServerError)
		return
	}

	filePath, err := safeUploadPath(pdf.StoredPath)
	if err != nil {
		log.Printf("refusing to serve PDF outside upload directory: %q", pdf.StoredPath)
		http.Error(w, "Could not open document", http.StatusInternalServerError)
		return
	}
	file, err := os.Open(filePath)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			http.Error(w, "Document file not found", http.StatusNotFound)
			return
		}
		log.Printf("open PDF %q: %v", filePath, err)
		http.Error(w, "Could not open document", http.StatusInternalServerError)
		return
	}
	defer file.Close()

	info, err := file.Stat()
	if err != nil {
		log.Printf("stat PDF %q: %v", filePath, err)
		http.Error(w, "Could not open document", http.StatusInternalServerError)
		return
	}
	if !info.Mode().IsRegular() {
		log.Printf("PDF is not a regular file: %q", filePath)
		http.Error(w, "Could not open document", http.StatusInternalServerError)
		return
	}

	w.Header().Set("Content-Type", "application/pdf")
	w.Header().Set("Content-Disposition", mime.FormatMediaType("inline", map[string]string{
		"filename": pdf.OriginalName,
	}))
	w.Header().Set("X-Content-Type-Options", "nosniff")
	http.ServeContent(w, r, pdf.OriginalName, info.ModTime(), file)
}

func (h *handler) DeletePdf(w http.ResponseWriter, r *http.Request) {
	storedPath, err := h.service.DeletePdf(r.Context(), chi.URLParam(r, "id"))
	if err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			http.Error(w, "Document not found", http.StatusNotFound)
			return
		}
		log.Printf("delete PDF metadata: %v", err)
		http.Error(w, "Could not delete document", http.StatusInternalServerError)
		return
	}

	cleanPath, err := safeUploadPath(storedPath)
	if err != nil {
		log.Printf("refusing to remove PDF outside upload directory: %q", storedPath)
		http.Error(w, "Document was removed from the list, but its file could not be safely deleted", http.StatusInternalServerError)
		return
	}
	if err := os.Remove(cleanPath); err != nil && !errors.Is(err, os.ErrNotExist) {
		log.Printf("remove deleted PDF file %q: %v", cleanPath, err)
		http.Error(w, "Document was removed from the list, but its file could not be deleted", http.StatusInternalServerError)
		return
	}

	w.WriteHeader(http.StatusNoContent)
}

func safeUploadPath(storedPath string) (string, error) {
	cleanPath := filepath.Clean(filepath.FromSlash(storedPath))
	relativePath, err := filepath.Rel(pdfUploadDir, cleanPath)
	if err != nil || filepath.IsAbs(cleanPath) || relativePath == ".." ||
		relativePath == "." || strings.HasPrefix(relativePath, ".."+string(filepath.Separator)) {
		return "", fmt.Errorf("path is outside upload directory")
	}
	return cleanPath, nil
}

func (h *handler) CreatePdf(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, maxPDFUploadSize)
	if err := r.ParseMultipartForm(1 << 20); err != nil {
		var maxBytesErr *http.MaxBytesError
		if errors.As(err, &maxBytesErr) {
			http.Error(w, "PDF upload exceeds the 25 MB limit", http.StatusRequestEntityTooLarge)
			return
		}
		http.Error(w, "invalid multipart form; upload the PDF in the file field", http.StatusBadRequest)
		return
	}
	if r.MultipartForm != nil {
		defer r.MultipartForm.RemoveAll()
	}

	file, header, err := r.FormFile("file")
	if err != nil {
		http.Error(w, "missing PDF file in the file field", http.StatusBadRequest)
		return
	}
	defer file.Close()

	originalName := filepath.Base(strings.ReplaceAll(header.Filename, "\\", "/"))
	if originalName == "." || originalName == "" || !strings.EqualFold(filepath.Ext(originalName), ".pdf") {
		http.Error(w, "uploaded file must have a .pdf extension", http.StatusBadRequest)
		return
	}

	if err := os.MkdirAll(pdfUploadDir, 0750); err != nil {
		log.Printf("create PDF upload directory: %v", err)
		http.Error(w, "could not store PDF", http.StatusInternalServerError)
		return
	}

	dst, err := os.CreateTemp(pdfUploadDir, "pdf-*.pdf")
	if err != nil {
		log.Printf("create PDF upload file: %v", err)
		http.Error(w, "could not store PDF", http.StatusInternalServerError)
		return
	}
	storedPath := dst.Name()
	cleanup := func() {
		if err := os.Remove(storedPath); err != nil && !errors.Is(err, os.ErrNotExist) {
			log.Printf("remove unrecorded PDF %q: %v", storedPath, err)
		}
	}

	hash := sha256.New()
	size, copyErr := io.Copy(io.MultiWriter(dst, hash), file)
	closeErr := dst.Close()
	if copyErr != nil || closeErr != nil {
		cleanup()
		if copyErr != nil {
			log.Printf("store uploaded PDF: %v", copyErr)
		} else {
			log.Printf("close stored PDF: %v", closeErr)
		}
		http.Error(w, "could not store PDF", http.StatusInternalServerError)
		return
	}
	if size == 0 {
		cleanup()
		http.Error(w, "uploaded PDF is empty", http.StatusBadRequest)
		return
	}

	payload := CreatePdfPayload{
		OriginalName: originalName,
		StoredPath:   filepath.ToSlash(storedPath),
		SizeBytes:    size,
		Sha256:       hex.EncodeToString(hash.Sum(nil)),
	}
	pdf, err := h.service.CreatePdf(r.Context(), payload)
	if err != nil {
		cleanup()
		var pgErr interface{ SQLState() string }
		if errors.As(err, &pgErr) && pgErr.SQLState() == "23505" {
			http.Error(w, "This PDF has already been uploaded", http.StatusConflict)
			return
		}
		log.Println(err)
		http.Error(w, fmt.Sprintf("could not save PDF metadata: %v", err), http.StatusInternalServerError)
		return
	}

	jobID := pdf.ID.String()
	if h.ocrQueue == nil {
		log.Printf("enqueue OCR skipped for PDF %s: OCR queue is not initialized", jobID)
		http.Error(w, "OCR queue is not initialized", http.StatusServiceUnavailable)
		return
	}
	if err := h.ocrQueue.EnqueueOCRJob(r.Context(), queue.OCRJob{
		JobID:      jobID,
		DocumentID: jobID,
		FilePath:   pdf.StoredPath,
	}); err != nil {
		rollbackPath, rollbackErr := h.service.DeletePdf(r.Context(), jobID)
		if rollbackErr != nil {
			log.Printf("enqueue OCR for PDF %s: %v; remove PDF metadata: %v", jobID, err, rollbackErr)
			http.Error(w, "could not queue OCR; the uploaded PDF may need manual cleanup", http.StatusServiceUnavailable)
			return
		}
		cleanPath, pathErr := safeUploadPath(rollbackPath)
		if pathErr != nil {
			log.Printf("enqueue OCR for PDF %s: %v; unsafe rollback path %q", jobID, err, rollbackPath)
		} else if removeErr := os.Remove(cleanPath); removeErr != nil && !errors.Is(removeErr, os.ErrNotExist) {
			log.Printf("enqueue OCR for PDF %s: %v; remove uploaded file %q: %v", jobID, err, cleanPath, removeErr)
		}
		log.Printf("enqueue OCR for PDF %s: %v", jobID, err)
		http.Error(w, "could not queue OCR; the uploaded PDF was not retained", http.StatusServiceUnavailable)
		return
	}

	w.Header().Set("X-OCR-Job-ID", jobID)
	json.Write(w, http.StatusCreated, pdf)
}
