package telegram

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/pdf"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/queue"
	"github.com/google/uuid"
)

var allowedMime = map[string]string{
	"application/pdf": ".pdf",
	"image/jpeg":      ".jpg",
	"image/png":       ".png",
}

var unsafeChars = regexp.MustCompile(`[^A-Za-z0-9._-]`)

type Handler struct {
	BotToken   string
	UploadDir  string
	Client     *Client
	Store      DocStore
	PdfService pdf.Service
	OCRQueue   OCRJobEnqueuer
	Log        *slog.Logger
}

type OCRJobEnqueuer interface {
	EnqueueOCRJob(context.Context, queue.OCRJob) error
}

	Log        *slog.Logger
}

func (h *Handler) Receive(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(io.LimitReader(r.Body, 1<<20))
	if err != nil {
		http.Error(w, "bad request", http.StatusBadRequest)
		return
	}

	var update Update
	if err := json.Unmarshal(body, &update); err != nil {
		h.logger().Warn("invalid telegram update payload", "err", err)
		http.Error(w, "invalid json", http.StatusBadRequest)
		return
	}

	w.WriteHeader(http.StatusOK)

	if update.Message == nil {
		return
	}

	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()

	if err := h.handleMessage(ctx, update.Message); err != nil {
		h.logger().Error("failed to process telegram message", "err", err)
	}
}

func (h *Handler) RunPolling(ctx context.Context) {
	if h.BotToken == "" || h.Client == nil {
		return
	}
	if err := h.Client.DeleteWebhook(ctx); err != nil {
		h.logger().Warn("failed to clear telegram webhook before polling", "err", err)
	}
	h.logger().Info("telegram polling started")
	var offset int64
	for {
		if ctx.Err() != nil {
			return
		}
		updates, err := h.Client.GetUpdates(ctx, offset, 25)
		if err != nil {
			if ctx.Err() != nil {
				return
			}
			h.logger().Warn("telegram getUpdates failed", "err", err)
			select {
			case <-ctx.Done():
				return
			case <-time.After(3 * time.Second):
			}
			continue
		}
		for _, update := range updates {
			if update.UpdateID >= offset {
				offset = update.UpdateID + 1
			}
			if update.Message == nil {
				continue
			}
			msgCtx, cancel := context.WithTimeout(ctx, 60*time.Second)
			if err := h.handleMessage(msgCtx, update.Message); err != nil {
				h.logger().Error("failed to process telegram message", "err", err)
			}
			cancel()
		}
	}
}

func (h *Handler) handleMessage(ctx context.Context, msg *Message) error {
	var (
		fileID   string
		filename string
		mimeType string
		isPhoto  bool
	)

	if msg.Document != nil {
		fileID = msg.Document.FileID
		filename = msg.Document.FileName
		mimeType = msg.Document.MimeType
	} else if len(msg.Photo) > 0 {
		bestPhoto := msg.Photo[len(msg.Photo)-1]
		fileID = bestPhoto.FileID
		filename = fmt.Sprintf("invoice_photo_%d.jpg", msg.MessageID)
		mimeType = "image/jpeg"
		isPhoto = true
	} else {
		if strings.HasPrefix(msg.Text, "/start") && msg.From != nil {
			_ = h.Client.SendMessage(ctx, msg.From.ID,
				"👋 Welcome to Autonomous 3-Way Invoice Reconciliation Bot!\n\n"+
					"Please attach and send your supplier Invoice PDF (or clear photo) here to queue it for 3-way matching.")
		}
		return nil
	}

	ext := filepath.Ext(filename)
	if ext == "" {
		if val, ok := allowedMime[mimeType]; ok {
			ext = val
		} else {
			ext = ".bin"
			ext = ".pdf"
		}
		filename += ext
	}

	msgIDStr := strconv.FormatInt(msg.MessageID, 10)

	if h.Store != nil {
		exists, err := h.Store.Exists(ctx, "telegram", msgIDStr)
		if err != nil {
			return fmt.Errorf("check existing telegram message: %w", err)
		}
		if exists {
			h.logger().Info("duplicate telegram delivery ignored", "message_id", msgIDStr)
			return nil
		}
	}

	sender := "Telegram User"
	if msg.From != nil {
		if msg.From.Username != "" {
			sender = "@" + msg.From.Username
		} else if msg.From.FirstName != "" {
			sender = msg.From.FirstName
			if msg.From.LastName != "" {
				sender += " " + msg.From.LastName
			}
		}
	}

	var data []byte
	if strings.HasPrefix(fileID, "mock-") {
		data = []byte("%PDF-1.4 Fake Test Invoice Document Generated for Telegram Intake\n%EOF")
	} else {
		filePath, err := h.Client.GetFilePath(ctx, fileID)
		if err != nil {
			return fmt.Errorf("resolve telegram file path: %w", err)
		}

		data, err = h.Client.Download(ctx, filePath)
		if err != nil {
			return fmt.Errorf("download telegram file bytes: %w", err)
		}
	}

	if strings.EqualFold(ext, ".bin") && bytes.HasPrefix(data, []byte("%PDF")) {
		filename = strings.TrimSuffix(filename, ext) + ".pdf"
		ext = ".pdf"
	}

	uploadDir := h.UploadDir
	if uploadDir == "" {
		uploadDir = "uploads"
	}
	if err := os.MkdirAll(uploadDir, 0750); err != nil {
	targetDir := filepath.Join(uploadDir, "telegram")
	if err := os.MkdirAll(targetDir, 0750); err != nil {
		return fmt.Errorf("create storage directory: %w", err)
	}

	safeName := unsafeChars.ReplaceAllString(filename, "_")
	savedPath := filepath.Join(uploadDir, msgIDStr+"_"+safeName)
	savedPath := filepath.Join(targetDir, msgIDStr+"_"+safeName)
	if err := os.WriteFile(savedPath, data, 0640); err != nil {
		return fmt.Errorf("write telegram file to disk: %w", err)
	}

	sum := sha256.Sum256(data)
	shaHex := hex.EncodeToString(sum[:])

	if h.Store != nil {
		_, err := h.Store.Insert(ctx, InboundDocument{
			Source:            "telegram",
			ExternalMessageID: msgIDStr,
			Sender:            sender,
			MediaID:           fileID,
			MimeType:          mimeType,
			OriginalFilename:  filename,
			StoragePath:       filepath.ToSlash(savedPath),
			SHA256:            shaHex,
			SizeBytes:         int64(len(data)),
			Status:            "RECEIVED",
		})
		if err != nil {
			return fmt.Errorf("insert inbound document: %w", err)
		}
	}

	isPDF := strings.EqualFold(ext, ".pdf") || strings.EqualFold(mimeType, "application/pdf")
	isOCRImage := strings.EqualFold(ext, ".jpg") ||
		strings.EqualFold(ext, ".jpeg") ||
		strings.EqualFold(ext, ".png") ||
		strings.EqualFold(mimeType, "image/jpeg") ||
		strings.EqualFold(mimeType, "image/png")
	ocrQueued := false
	ocrJobID := ""
	if isPDF || isOCRImage {
		if h.OCRQueue == nil {
			h.notifyOCRQueueFailure(ctx, msg)
			return fmt.Errorf("OCR queue is not configured for Telegram submissions")
		}
		job := queue.OCRJob{
			JobID:    uuid.NewString(),
			Source:   "telegram",
			FilePath: filepath.ToSlash(savedPath),
		}
		if isPDF && h.PdfService != nil {
			storedName := filename
			if !strings.HasPrefix(strings.ToLower(filename), "[telegram]") {
				storedName = fmt.Sprintf("[telegram] %s", filename)
			}
			pdfRecord, err := h.PdfService.CreatePdf(ctx, pdf.CreatePdfPayload{
				OriginalName: storedName,
				StoredPath:   filepath.ToSlash(savedPath),
				SizeBytes:    int64(len(data)),
				Sha256:       shaHex,
			})
			if err != nil {
				h.logger().Warn("could not link Telegram PDF to the PDF database record; queueing without database result linkage", "err", err)
			} else {
				job.JobID = pdfRecord.ID.String()
				job.DocumentID = pdfRecord.ID.String()
				job.FilePath = pdfRecord.StoredPath
			}
		}
		ocrJobID = job.JobID
		if err := h.OCRQueue.EnqueueOCRJob(ctx, job); err != nil {
			h.notifyOCRQueueFailure(ctx, msg)
			return fmt.Errorf("enqueue Telegram OCR job %s: %w", job.JobID, err)
		}
		ocrQueued = true
	}

	if isPDF && h.PdfService == nil {
		h.logger().Warn("Telegram PDF was queued without PDF database result linkage")
	if strings.EqualFold(ext, ".pdf") && h.PdfService != nil {
		storedName := filename
		if !strings.HasPrefix(strings.ToLower(filename), "[telegram]") {
			storedName = fmt.Sprintf("[telegram] %s", filename)
		}
		_, err := h.PdfService.CreatePdf(ctx, pdf.CreatePdfPayload{
			OriginalName: storedName,
			StoredPath:   filepath.ToSlash(savedPath),
			SizeBytes:    int64(len(data)),
			Sha256:       shaHex,
		})
		if err != nil {
			h.logger().Warn("could not record into pdfs table (duplicate or error)", "err", err)
		}
	}

	h.logger().Info("stored telegram document", "path", savedPath, "sender", sender)

	if msg.From != nil {
		var replyText string
		switch {
		case ocrQueued:
			replyText = fmt.Sprintf("✅ Document received and queued for OCR.\nJob ID: `%s`\nHash: `%s...`", ocrJobID, shaHex[:12])
		case isPhoto:
			replyText = "📸 Image received and stored. OCR supports PDF, JPEG, and PNG files."
		default:
			replyText = fmt.Sprintf("✅ Document received and stored: %s\nOCR supports PDF, JPEG, and PNG files.", filename)
		}
		if err := h.Client.SendMessage(ctx, msg.From.ID, replyText); err != nil {
			h.logger().Warn("failed to send Telegram intake confirmation", "err", err)
		}
		replyText := fmt.Sprintf("✅ Document received: *%s*\nStatus: Queued for 3-Way Reconciliation\nHash: `%s...`",
			filename, shaHex[:12])
		if isPhoto {
			replyText = "📸 Invoice photo received!\nStatus: Queued for OCR & 3-Way Reconciliation"
		}
		_ = h.Client.SendMessage(ctx, msg.From.ID, replyText)
	}

	return nil
}

func (h *Handler) notifyOCRQueueFailure(ctx context.Context, msg *Message) {
	if msg.From == nil || h.Client == nil {
		return
	}
	if err := h.Client.SendMessage(
		ctx,
		msg.From.ID,
		"⚠️ Your document was received, but could not be queued for OCR. Please contact an administrator.",
	); err != nil {
		h.logger().Warn("failed to notify Telegram sender about OCR queue failure", "err", err)
	}
}

func (h *Handler) GetFeed(w http.ResponseWriter, r *http.Request) {
	if h.Store == nil {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte("[]"))
		return
	}

	docs, err := h.Store.ListRecent(r.Context(), "telegram", 10)
	if err != nil {
		h.logger().Error("failed to list recent telegram documents", "err", err)
		http.Error(w, "could not load telegram documents", http.StatusInternalServerError)
		return
	}

	visibleDocs := make([]InboundDocument, 0, len(docs))
	for _, doc := range docs {
		if !strings.EqualFold(doc.Status, "DELETED") {
			visibleDocs = append(visibleDocs, doc)
		}
	}

	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(visibleDocs)
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(docs)
}

func (h *Handler) logger() *slog.Logger {
	if h.Log != nil {
		return h.Log
	}
	return slog.Default()
}
