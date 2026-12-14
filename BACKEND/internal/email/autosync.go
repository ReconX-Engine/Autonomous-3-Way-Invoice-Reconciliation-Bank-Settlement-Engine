package email

import (
	"context"
	"log/slog"
	"time"
)

// syncer is the part of Processor used by the background poller. It is an
// interface so the polling loop can be tested without a real Gmail account.
type syncer interface {
	SyncRecent(ctx context.Context, maxMessages int) (int, error)
}

// RunAutoSync checks the connected Gmail inbox every interval and stores new
// PDF attachments (and plain emails) the same way the "Sync Inbox" button does.
// New documents then appear on the dashboard through the existing /email/feed
// polling, just like Telegram documents.
//
// Polling is used instead of Gmail Pub/Sub push because it needs no public
// URL, Google Cloud topic, or tunnel, and keeps working when the Docker
// Quick Tunnel URL changes. It stops when ctx is cancelled. An interval of
// zero or less disables polling.
func (p *Processor) RunAutoSync(ctx context.Context, interval time.Duration, maxMessages int, logger *slog.Logger) {
	runAutoSync(ctx, p, interval, maxMessages, logger)
}

func runAutoSync(ctx context.Context, s syncer, interval time.Duration, maxMessages int, logger *slog.Logger) {
	if interval <= 0 {
		return
	}
	if logger == nil {
		logger = slog.Default()
	}

	logger.Info("Gmail auto-sync started", "interval", interval.String())

	ticker := time.NewTicker(interval)
	defer ticker.Stop()

	// Remember the last error so an unconnected inbox does not flood the logs
	// every tick; a message is logged only when the state changes.
	lastErr := ""

	runOnce := func() {
		syncCtx, cancel := context.WithTimeout(ctx, 2*time.Minute)
		defer cancel()

		saved, err := s.SyncRecent(syncCtx, maxMessages)
		if err != nil {
			if err.Error() != lastErr {
				logger.Warn("Gmail auto-sync skipped; connect Gmail from the dashboard to enable it", "error", err)
				lastErr = err.Error()
			}
			return
		}
		if lastErr != "" {
			logger.Info("Gmail auto-sync connected")
			lastErr = ""
		}
		if saved > 0 {
			logger.Info("Gmail auto-sync stored new email documents", "count", saved)
		}
	}

	runOnce()
	for {
		select {
		case <-ctx.Done():
			logger.Info("Gmail auto-sync stopped")
			return
		case <-ticker.C:
			runOnce()
		}
	}
}
