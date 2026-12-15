package email

import (
	"context"
	"fmt"
	"log/slog"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"unicode"

	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/env"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/gmail"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/inbound"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/pdf"
	"github.com/Rv2003/Autonomous-3-Way-Invoice-Reconciliation-Bank-Settlement-Engine/BACKEND/internal/queue"
	"github.com/jackc/pgx/v5/pgtype"
	gmailapi "google.golang.org/api/gmail/v1"
)

type OCRJobEnqueuer interface {
	EnqueueOCRJob(ctx context.Context, job queue.OCRJob) error
}

var financeEmailOCRPatterns = []*regexp.Regexp{
	regexp.MustCompile(`\binvoices?\b`),
	regexp.MustCompile(`\binv\s*#?\s*\d+\b`),
	regexp.MustCompile(`\btax\s+invoice\b`),
	regexp.MustCompile(`\bproforma\b`),
	regexp.MustCompile(`\bcredit\s+note\b`),
	regexp.MustCompile(`\bdebit\s+note\b`),
	regexp.MustCompile(`\bbills?\b`),
	regexp.MustCompile(`\bbilling\b`),
	regexp.MustCompile(`\bsupplier\b`),
	regexp.MustCompile(`\bvendor\b`),
	regexp.MustCompile(`\bstatement\s+of\s+account\b`),
	regexp.MustCompile(`\baccounts?\s+payable\b`),
	regexp.MustCompile(`\bamount\s+due\b`),
	regexp.MustCompile(`\bpurchase\s+order\b`),
	regexp.MustCompile(`\bp\s*o\s*#?\s*\d+\b`),
	regexp.MustCompile(`\bpo\s*#?\s*\d+\b`),
	regexp.MustCompile(`\bpo\s+(?:number|no|ref|reference)\b`),
	regexp.MustCompile(`\bgrn\b`),
	regexp.MustCompile(`\bgoods\s+received\b`),
	regexp.MustCompile(`\bdelivery\s+note\b`),
	regexp.MustCompile(`\bpacking\s+slip\b`),
	regexp.MustCompile(`\bdispatch\s+note\b`),
	regexp.MustCompile(`\breceipts?\b`),
	regexp.MustCompile(`\bvouchers?\b`),
	regexp.MustCompile(`\bbank\s+transfer\b`),
	regexp.MustCompile(`\btransfer\s+slip\b`),
	regexp.MustCompile(`\bbank\s+slip\b`),
	regexp.MustCompile(`\bdeposit\s+slip\b`),
	regexp.MustCompile(`\bpayments?\b`),
	regexp.MustCompile(`\bremittance\b`),
	regexp.MustCompile(`\bsettlement\b`),
	regexp.MustCompile(`\bwire\s+transfer\b`),
	regexp.MustCompile(`\bswift\s+receipt\b`),
}

type Processor struct {
	mu             sync.Mutex
	syncMu         sync.Mutex
	service        Service
	gmailClient    *gmail.Client
	pdfService     pdf.Service
	inboundService inbound.Service
	ocrQueue       OCRJobEnqueuer
}

func NewProcessor(
	service Service,
	gmailClient *gmail.Client,
	pdfService pdf.Service,
	inboundService inbound.Service,
) *Processor {
	return &Processor{
		service:        service,
		gmailClient:    gmailClient,
		pdfService:     pdfService,
		inboundService: inboundService,
	}
}

func (p *Processor) SetOCRQueue(ocrQueue OCRJobEnqueuer) {
	p.ocrQueue = ocrQueue
}

func (p *Processor) ensureClient(ctx context.Context) (*gmail.Client, error) {
	p.mu.Lock()
	defer p.mu.Unlock()

	if p.gmailClient != nil {
		return p.gmailClient, nil
	}

	client, err := gmail.NewClient(ctx)
	if err != nil {
		return nil, fmt.Errorf("Gmail client is not configured or authorized: %w", err)
	}
	p.gmailClient = client
	return client, nil
}

// ReloadClient refreshes the Gmail API client after OAuth authorization completes.
func (p *Processor) ReloadClient(ctx context.Context) error {
	client, err := gmail.NewClient(ctx)
	if err != nil {
		return err
	}
	p.mu.Lock()
	p.gmailClient = client
	p.mu.Unlock()
	return nil
}

func (p *Processor) Process(
	ctx context.Context,
	eventID pgtype.UUID,
) error {
	// 1. Load the ingestion event.
	event, err := p.service.GetIngestionEvent(ctx, eventID)
	if err != nil {
		return fmt.Errorf("get ingestion event: %w", err)
	}

	// 2. Mark the event as processing.
	_, err = p.service.MarkIngestionEventProcessing(ctx, eventID)
	if err != nil {
		return fmt.Errorf(
			"mark ingestion event processing: %w",
			err,
		)
	}

	client, err := p.ensureClient(ctx)
	if err != nil {
		_, _ = p.service.MarkIngestionEventFailed(ctx, eventID, err.Error())
		return err
	}

	// 3. Convert Gmail history ID from the database string
	//    into the uint64 required by the Gmail History API.
	historyID, err := strconv.ParseUint(
		event.HistoryID,
		10,
		64,
	)
	if err != nil {
		_, _ = p.service.MarkIngestionEventFailed(
			ctx,
			eventID,
			fmt.Sprintf("invalid history ID: %v", err),
		)

		return fmt.Errorf(
			"parse history ID %q: %w",
			event.HistoryID,
			err,
		)
	}

	// 4. Ask Gmail for messages added since this history ID.
	history, err := client.ListNewMessages(
		ctx,
		historyID,
	)
	if err != nil {
		_, _ = p.service.MarkIngestionEventFailed(
			ctx,
			eventID,
			err.Error(),
		)

		return fmt.Errorf(
			"list new Gmail messages: %w",
			err,
		)
	}

	// 5. Process every new Gmail message.
	for _, messageID := range history.MessageIDs {
		if _, err := p.processMessage(ctx, client, messageID); err != nil {
			_, _ = p.service.MarkIngestionEventFailed(
				ctx,
				eventID,
				err.Error(),
			)
			return err
		}
	}

	// 6. All discovered messages were processed successfully.
	_, err = p.service.MarkIngestionEventProcessed(
		ctx,
		eventID,
	)
	if err != nil {
		return fmt.Errorf(
			"mark ingestion event processed: %w",
			err,
		)
	}

	return nil
}

// SyncRecent scans recent INBOX messages and stores any unseen emails (with or without PDF attachments).
func (p *Processor) SyncRecent(
	ctx context.Context,
	maxMessages int,
) (int, error) {
	if maxMessages <= 0 {
		maxMessages = 10
	}

	// Serialize syncs so the background poller and the dashboard "Sync Inbox"
	// button never process the same message at the same time.
	p.syncMu.Lock()
	defer p.syncMu.Unlock()

	client, err := p.ensureClient(ctx)
	if err != nil {
		return 0, err
	}

	listCall := client.Service().Users.Messages.
		List("me").
		LabelIds("INBOX").
		MaxResults(int64(maxMessages)).
		Context(ctx)
	if syncQuery := strings.TrimSpace(env.GetString("GMAIL_SYNC_QUERY", "")); syncQuery != "" {
		listCall = listCall.Q(syncQuery)
	}
	messages, err := listCall.Do()
	if err != nil {
		return 0, fmt.Errorf("list gmail messages: %w", err)
	}

	count := 0
	for _, msgRef := range messages.Messages {
		saved, err := p.processMessage(ctx, client, msgRef.Id)
		if err != nil {
			continue
		}
		if saved {
			count++
		}
	}

	return count, nil
}

// processMessage retrieves one Gmail message and stores either its PDF attachments
// or, when no PDF attachment is present, its formatted text body in inbound_documents.
func (p *Processor) processMessage(ctx context.Context, client *gmail.Client, messageID string) (bool, error) {
	// Skip if already ingested or marked DELETED.
	if existing, err := p.inboundService.GetDocumentByExternalID(ctx, "email", messageID); err == nil && existing.ID != 0 {
		return false, nil
	}

	message, err := client.GetMessage(ctx, messageID)
	if err != nil {
		return false, fmt.Errorf("get Gmail message %q: %w", messageID, err)
	}

	if isIgnoredGmailMessage(message) {
		return false, nil
	}

	sender, err := gmail.ExtractSender(message)
	if err != nil {
		sender = "Unknown Sender"
	}

	subject := gmail.ExtractSubject(message)

	body, err := gmail.ExtractBody(message)
	if err != nil {
		return false, fmt.Errorf("extract Gmail message body %q: %w", messageID, err)
	}

	attachments, err := gmail.ListAttachments(message)
	if err != nil {
		return false, fmt.Errorf("list Gmail attachments %q: %w", messageID, err)
	}

	var pdfAttachments []gmail.AttachmentInfo
	for _, attachment := range attachments {
		if isPDFAttachment(attachment.Filename, attachment.MimeType) {
			pdfAttachments = append(pdfAttachments, attachment)
		}
	}

	if len(pdfAttachments) > 0 {
		return p.storePDFAttachments(ctx, client, message.Id, sender, subject, body, pdfAttachments)
	}

	return p.storeEmailBodyDocument(ctx, message.Id, sender, subject, body)
}

func (p *Processor) storePDFAttachments(
	ctx context.Context,
	client *gmail.Client,
	messageID string,
	sender string,
	subject string,
	body string,
	attachments []gmail.AttachmentInfo,
) (bool, error) {
	saved := false
	for _, attachment := range attachments {
		data, err := client.DownloadAttachment(
			ctx,
			messageID,
			attachment.AttachmentID,
		)
		if err != nil {
			return saved, fmt.Errorf(
				"download PDF attachment %q from Gmail message %q: %w",
				attachment.Filename,
				messageID,
				err,
			)
		}

		if len(data) == 0 {
			return saved, fmt.Errorf("PDF attachment %q is empty", attachment.Filename)
		}

		if err := p.persistAndQueuePDFAttachment(ctx, messageID, sender, subject, body, attachment, data); err != nil {
			return saved, err
		}

		saved = true
	}

	return saved, nil
}

func (p *Processor) persistAndQueuePDFAttachment(
	ctx context.Context,
	messageID string,
	sender string,
	subject string,
	body string,
	attachment gmail.AttachmentInfo,
	data []byte,
) error {
	_, err := p.inboundService.CreateDocument(
		ctx,
		inbound.CreateInboundDocumentPayload{
			Source:            "email",
			ExternalMessageID: messageID,
			Sender:            sender,
			MediaID:           attachment.AttachmentID,
			MimeType:          attachment.MimeType,
			OriginalFilename:  attachment.Filename,
			Status:            "RECEIVED",
		},
		data,
	)
	if err != nil {
		return fmt.Errorf("store inbound document %q: %w", attachment.Filename, err)
	}

	savedPdf, err := p.pdfService.CreatePdfFromBytes(ctx, attachment.Filename, data)
	if err != nil {
		return fmt.Errorf("store PDF attachment %q: %w", attachment.Filename, err)
	}

	if isGmailOCRFilterEnabled() && !shouldEnqueueEmailPDFForOCR(attachment.Filename, subject, body) {
		slog.Info(
			"skipping OCR enqueue for unrelated email PDF",
			"message_id", messageID,
			"filename", attachment.Filename,
			"subject", subject,
		)
		return nil
	}

	if err := p.enqueuePdfOCR(ctx, savedPdf.ID, savedPdf.StoredPath); err != nil {
		return fmt.Errorf("enqueue OCR for PDF attachment %q: %w", attachment.Filename, err)
	}

	return nil
}

func (p *Processor) enqueuePdfOCR(ctx context.Context, pdfID pgtype.UUID, storedPath string) error {
	if p.ocrQueue == nil {
		return nil
	}
	jobID := pdfID.String()
	if !pdfID.Valid || jobID == "" || storedPath == "" {
		return fmt.Errorf("OCR job requires saved PDF ID and stored path")
	}
	return p.ocrQueue.EnqueueOCRJob(ctx, queue.OCRJob{
		JobID:      jobID,
		DocumentID: jobID,
		FilePath:   storedPath,
	})
}

func isGmailOCRFilterEnabled() bool {
	raw := strings.ToLower(strings.TrimSpace(env.GetString("GMAIL_OCR_FILTER_ENABLED", "true")))
	return raw != "false" && raw != "0" && raw != "no" && raw != "off"
}

func shouldEnqueueEmailPDFForOCR(filename, subject, body string) bool {
	combined := normalizeEmailFilterText(filename + " " + subject + " " + body)
	if combined == "" {
		return false
	}
	for _, pattern := range financeEmailOCRPatterns {
		if pattern.MatchString(combined) {
			return true
		}
	}
	return false
}

func normalizeEmailFilterText(input string) string {
	var b strings.Builder
	b.Grow(len(input) + 16)
	prevSpace := true
	prevKind := 0
	for _, r := range strings.ToLower(input) {
		kind := 0
		if unicode.IsLetter(r) {
			kind = 1
		} else if unicode.IsDigit(r) {
			kind = 2
		} else if r == '#' {
			kind = 3
		}
		if kind != 0 {
			if !prevSpace && ((prevKind == 1 && kind == 2) || (prevKind == 2 && kind == 1)) {
				b.WriteByte(' ')
			}
			b.WriteRune(r)
			prevSpace = false
			prevKind = kind
			continue
		}
		if !prevSpace {
			b.WriteByte(' ')
			prevSpace = true
			prevKind = 0
		}
	}
	return strings.TrimSpace(b.String())
}

func (p *Processor) storeEmailBodyDocument(
	ctx context.Context,
	messageID string,
	sender string,
	subject string,
	body string,
) (bool, error) {
	content := formatEmailBodyContent(sender, subject, body)
	filename := formatEmailTextFilename(subject, messageID)

	_, err := p.inboundService.CreateDocument(
		ctx,
		inbound.CreateInboundDocumentPayload{
			Source:            "email",
			ExternalMessageID: messageID,
			Sender:            sender,
			MediaID:           "email-body",
			MimeType:          "text/plain; charset=utf-8",
			OriginalFilename:  filename,
			Status:            "RECEIVED",
		},
		[]byte(content),
	)
	if err != nil {
		return false, fmt.Errorf("store inbound email body %q: %w", filename, err)
	}

	return true, nil
}

func formatEmailBodyContent(sender, subject, body string) string {
	displaySubject := strings.TrimSpace(subject)
	if displaySubject == "" {
		displaySubject = "(No Subject)"
	}

	displayBody := strings.TrimSpace(body)
	if displayBody == "" {
		displayBody = "(No message body)"
	}

	return fmt.Sprintf("From: %s\nSubject: %s\n\n%s\n", sender, displaySubject, displayBody)
}

func formatEmailTextFilename(subject, messageID string) string {
	trimmed := strings.TrimSpace(subject)
	var b strings.Builder
	lastUnderscore := false

	for _, r := range trimmed {
		if unicode.IsLetter(r) || unicode.IsDigit(r) || r == '-' || r == '.' {
			b.WriteRune(r)
			lastUnderscore = false
			continue
		}
		if !lastUnderscore && b.Len() > 0 {
			b.WriteByte('_')
			lastUnderscore = true
		}
	}

	slug := strings.Trim(b.String(), "_.")
	if runes := []rune(slug); len(runes) > 60 {
		slug = strings.Trim(string(runes[:60]), "_.")
	}
	if slug == "" {
		shortID := messageID
		if len(shortID) > 8 {
			shortID = shortID[:8]
		}
		if shortID == "" {
			shortID = "message"
		}
		slug = "Email_" + shortID
	}

	return slug + ".txt"
}

func isIgnoredGmailMessage(message *gmailapi.Message) bool {
	if gmail.HasLabel(message, "DRAFT") ||
		gmail.HasLabel(message, "TRASH") ||
		gmail.HasLabel(message, "SPAM") {
		return true
	}

	// Ignore outbound-only sent emails while allowing self-sent tests that are also in INBOX.
	if gmail.HasLabel(message, "SENT") && !gmail.HasLabel(message, "INBOX") {
		return true
	}

	return false
}

func isPDFAttachment(
	filename string,
	mimeType string,
) bool {
	if strings.EqualFold(
		strings.TrimSpace(mimeType),
		"application/pdf",
	) {
		return true
	}

	return strings.EqualFold(
		filepath.Ext(filename),
		".pdf",
	)
}