package email

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"
)

type fakeSyncer struct {
	calls atomic.Int32
	err   error
}

func (f *fakeSyncer) SyncRecent(ctx context.Context, maxMessages int) (int, error) {
	f.calls.Add(1)
	return 0, f.err
}

func TestRunAutoSyncPollsUntilCancelled(t *testing.T) {
	fake := &fakeSyncer{}
	ctx, cancel := context.WithCancel(context.Background())

	done := make(chan struct{})
	go func() {
		runAutoSync(ctx, fake, 10*time.Millisecond, 10, nil)
		close(done)
	}()

	time.Sleep(55 * time.Millisecond)
	cancel()

	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("auto-sync did not stop after context was cancelled")
	}

	if got := fake.calls.Load(); got < 3 {
		t.Fatalf("expected at least 3 sync calls, got %d", got)
	}
}

func TestRunAutoSyncKeepsRunningWhenGmailIsNotConnected(t *testing.T) {
	fake := &fakeSyncer{err: errors.New("Gmail client is not configured or authorized")}
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Millisecond)
	defer cancel()

	runAutoSync(ctx, fake, 10*time.Millisecond, 10, nil)

	if got := fake.calls.Load(); got < 2 {
		t.Fatalf("expected the poller to keep retrying, got %d calls", got)
	}
}

func TestRunAutoSyncDisabledWithZeroInterval(t *testing.T) {
	fake := &fakeSyncer{}
	runAutoSync(context.Background(), fake, 0, 10, nil)

	if got := fake.calls.Load(); got != 0 {
		t.Fatalf("expected no sync calls when disabled, got %d", got)
	}
}
