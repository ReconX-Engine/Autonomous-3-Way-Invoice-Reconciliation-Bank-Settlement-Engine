package main

import (
	"testing"
	"time"
)

func TestBuildOCRAlerts(t *testing.T) {
	now := time.Date(2026, 5, 1, 12, 0, 0, 0, time.UTC)
	startedAt := now.Add(-11 * time.Minute)
	response := ocrMonitoringResponse{
		Queue: ocrQueueMetrics{
			Backlog: 20,
			StuckPending: []ocrPendingJob{
				{StreamID: "123-0", Consumer: "worker-a"},
			},
		},
		Workers: []ocrWorkerMetrics{
			{WorkerID: "worker-a", Stale: true},
			{WorkerID: "worker-b", Status: "processing", JobStartedAt: &startedAt, CurrentJobID: "job-1"},
			{WorkerID: "worker-c", Status: "idle"},
		},
		Events: []ocrMonitoringEvent{
			{StreamID: "event-2", Event: "JOB_FAILED", JobID: "job-2", Timestamp: now.Add(-time.Second)},
			{StreamID: "event-1", Event: "OCR_FAILED", JobID: "job-2", Timestamp: now.Add(-time.Minute)},
		},
	}

	alerts := buildOCRAlerts(response, now)
	found := make(map[string]bool, len(alerts))
	for _, alert := range alerts {
		found[alert.ID] = true
	}

	for _, id := range []string{
		"worker-stale:worker-a",
		"job-stuck:worker-b:job-1",
		"pending-stuck:123-0",
		"queue-overload",
		"failure:event-2",
	} {
		if !found[id] {
			t.Errorf("missing alert %q", id)
		}
	}
	if found["workers-unavailable"] {
		t.Error("active worker should prevent the no-worker alert")
	}
	failureAlerts := 0
	for _, alert := range alerts {
		if alert.ID == "failure:event-1" || alert.ID == "failure:event-2" {
			failureAlerts++
		}
	}
	if failureAlerts != 1 {
		t.Errorf("got %d alerts for one failed job, want 1", failureAlerts)
	}
}

func TestBuildOCRAlertsUsesThresholds(t *testing.T) {
	now := time.Date(2026, 5, 1, 12, 0, 0, 0, time.UTC)
	response := ocrMonitoringResponse{
		Queue:   ocrQueueMetrics{Backlog: monitoringQueueThreshold - 1},
		Workers: []ocrWorkerMetrics{{WorkerID: "worker-a", Status: "idle"}},
	}

	if alerts := buildOCRAlerts(response, now); len(alerts) != 0 {
		t.Fatalf("got %d alerts below all thresholds, want none", len(alerts))
	}
}
