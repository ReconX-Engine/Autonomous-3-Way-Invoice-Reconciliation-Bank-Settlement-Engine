package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http"
	"strconv"
	"time"

	"github.com/redis/go-redis/v9"
)

const (
	monitoringStream             = "ocr:jobs"
	monitoringGroup              = "ocr-workers"
	monitoringEventStream        = "ocr:metrics"
	monitoringWorkerRegistry     = "ocr:workers:last_seen"
	monitoringWorkerKeyPrefix    = "ocr:worker:"
	monitoringStuckJobThreshold  = 10 * time.Minute
	monitoringStaleWorkerTimeout = 30 * time.Second
	monitoringWorkerVisibility   = 10 * time.Minute
	monitoringQueueThreshold     = int64(20)
	monitoringFailureWindow      = 5 * time.Minute
)

type ocrMonitoringResponse struct {
	GeneratedAt     time.Time              `json:"generated_at"`
	RefreshInterval int                    `json:"refresh_interval_seconds"`
	Thresholds      ocrMonitoringThreshold `json:"thresholds"`
	Queue           ocrQueueMetrics        `json:"queue"`
	Workers         []ocrWorkerMetrics     `json:"workers"`
	Alerts          []ocrMonitoringAlert   `json:"alerts"`
	Events          []ocrMonitoringEvent   `json:"events"`
}

type ocrMonitoringThreshold struct {
	StuckJobSeconds  int   `json:"stuck_job_seconds"`
	StaleWorkerSecs  int   `json:"stale_worker_seconds"`
	QueueBacklogJobs int64 `json:"queue_backlog_jobs"`
}

type ocrQueueMetrics struct {
	StreamLength int64               `json:"stream_length"`
	PendingJobs  int64               `json:"pending_jobs"`
	Lag          *int64              `json:"lag"`
	LagKnown     bool                `json:"lag_known"`
	Backlog      int64               `json:"backlog"`
	StuckPending []ocrPendingJob     `json:"stuck_pending"`
	Consumers    []ocrConsumerMetric `json:"consumers"`
}

type ocrPendingJob struct {
	StreamID    string `json:"stream_id"`
	Consumer    string `json:"consumer"`
	IdleSeconds int64  `json:"idle_seconds"`
}

type ocrConsumerMetric struct {
	Name        string `json:"name"`
	Pending     int64  `json:"pending"`
	IdleSeconds int64  `json:"idle_seconds"`
}

type ocrWorkerMetrics struct {
	WorkerID              string         `json:"worker_id"`
	Consumer              string         `json:"consumer"`
	Host                  string         `json:"host"`
	Status                string         `json:"status"`
	Stale                 bool           `json:"stale"`
	LastSeenAt            time.Time      `json:"last_seen_at"`
	CurrentJobID          string         `json:"current_job_id,omitempty"`
	CurrentDocumentID     string         `json:"current_document_id,omitempty"`
	JobStartedAt          *time.Time     `json:"job_started_at,omitempty"`
	CPUPercent            *float64       `json:"cpu_percent,omitempty"`
	ProcessMemoryBytes    *int64         `json:"process_memory_bytes,omitempty"`
	SystemMemoryUsedBytes *int64         `json:"system_memory_used_bytes,omitempty"`
	SystemMemoryTotal     *int64         `json:"system_memory_total_bytes,omitempty"`
	SystemMemoryPercent   *float64       `json:"system_memory_percent,omitempty"`
	GPU                   *ocrGPUMetrics `json:"gpu,omitempty"`
}

type ocrGPUMetrics struct {
	Available bool           `json:"available"`
	Reason    string         `json:"reason"`
	Devices   []ocrGPUDevice `json:"devices"`
}

type ocrGPUDevice struct {
	Index            int     `json:"index"`
	Name             string  `json:"name"`
	Utilization      float64 `json:"utilization_percent"`
	MemoryUsedBytes  int64   `json:"memory_used_bytes"`
	MemoryTotalBytes int64   `json:"memory_total_bytes"`
}

type ocrMonitoringEvent struct {
	StreamID        string    `json:"stream_id"`
	Event           string    `json:"event"`
	WorkerID        string    `json:"worker_id,omitempty"`
	Component       string    `json:"component,omitempty"`
	JobID           string    `json:"job_id,omitempty"`
	DocumentID      string    `json:"document_id,omitempty"`
	Timestamp       time.Time `json:"timestamp"`
	Page            int       `json:"page,omitempty"`
	Lines           int       `json:"lines,omitempty"`
	Pages           int       `json:"pages,omitempty"`
	Attempt         int       `json:"attempt,omitempty"`
	Attempts        int       `json:"attempts,omitempty"`
	Retrying        bool      `json:"retrying,omitempty"`
	Reason          string    `json:"reason,omitempty"`
	Store           string    `json:"store,omitempty"`
	ErrorType       string    `json:"error_type,omitempty"`
	Bytes           int64     `json:"bytes,omitempty"`
	DurationSeconds float64   `json:"seconds,omitempty"`
}

type ocrMonitoringAlert struct {
	ID        string    `json:"id"`
	Severity  string    `json:"severity"`
	Title     string    `json:"title"`
	Message   string    `json:"message"`
	CreatedAt time.Time `json:"created_at"`
}

func (app *application) getOCRMonitoring(w http.ResponseWriter, r *http.Request) {
	if app.ocrQueue == nil || app.ocrQueue.Client == nil {
		http.Error(w, "OCR queue monitoring is unavailable", http.StatusServiceUnavailable)
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()

	response, err := collectOCRMonitoring(ctx, app.ocrQueue.Client, time.Now())
	if err != nil {
		slog.Error("OCR monitoring collection failed", "error", err)
		http.Error(w, "Could not collect OCR monitoring data", http.StatusServiceUnavailable)
		return
	}
	writeJSON(w, http.StatusOK, response)
}

func collectOCRMonitoring(ctx context.Context, client redis.UniversalClient, now time.Time) (ocrMonitoringResponse, error) {
	response := ocrMonitoringResponse{
		GeneratedAt:     now.UTC(),
		RefreshInterval: 3,
		Thresholds: ocrMonitoringThreshold{
			StuckJobSeconds:  int(monitoringStuckJobThreshold.Seconds()),
			StaleWorkerSecs:  int(monitoringStaleWorkerTimeout.Seconds()),
			QueueBacklogJobs: monitoringQueueThreshold,
		},
		Workers: []ocrWorkerMetrics{},
		Events:  []ocrMonitoringEvent{},
	}

	streamLength, err := client.XLen(ctx, monitoringStream).Result()
	if err != nil {
		return response, fmt.Errorf("read OCR stream length: %w", err)
	}
	response.Queue.StreamLength = streamLength

	streamExists, err := client.Exists(ctx, monitoringStream).Result()
	if err != nil {
		return response, fmt.Errorf("check OCR stream: %w", err)
	}
	if streamExists > 0 {
		groups, err := client.XInfoGroups(ctx, monitoringStream).Result()
		if err != nil {
			return response, fmt.Errorf("read OCR consumer groups: %w", err)
		}
		for _, group := range groups {
			if group.Name != monitoringGroup {
				continue
			}
			response.Queue.PendingJobs = group.Pending
			if group.Lag >= 0 {
				lag := group.Lag
				response.Queue.Lag = &lag
				response.Queue.LagKnown = true
				response.Queue.Backlog += lag
			}
			response.Queue.Backlog += group.Pending

			consumers, err := client.XInfoConsumers(ctx, monitoringStream, monitoringGroup).Result()
			if err != nil {
				return response, fmt.Errorf("read OCR consumers: %w", err)
			}
			response.Queue.Consumers = make([]ocrConsumerMetric, 0, len(consumers))
			for _, consumer := range consumers {
				response.Queue.Consumers = append(response.Queue.Consumers, ocrConsumerMetric{
					Name:        consumer.Name,
					Pending:     consumer.Pending,
					IdleSeconds: int64(consumer.Idle.Seconds()),
				})
			}

			pending, err := client.XPendingExt(ctx, &redis.XPendingExtArgs{
				Stream: monitoringStream,
				Group:  monitoringGroup,
				Idle:   monitoringStuckJobThreshold,
				Start:  "-",
				End:    "+",
				Count:  100,
			}).Result()
			if err != nil {
				return response, fmt.Errorf("read stuck OCR jobs: %w", err)
			}
			response.Queue.StuckPending = make([]ocrPendingJob, 0, len(pending))
			for _, item := range pending {
				response.Queue.StuckPending = append(response.Queue.StuckPending, ocrPendingJob{
					StreamID:    item.ID,
					Consumer:    item.Consumer,
					IdleSeconds: int64(item.Idle.Seconds()),
				})
			}
			break
		}
	}
	if !response.Queue.LagKnown && response.Queue.PendingJobs == 0 {
		response.Queue.Backlog = streamLength
	}

	workers, err := readOCRWorkers(ctx, client, now)
	if err != nil {
		return response, err
	}
	response.Workers = workers

	events, err := readOCREvents(ctx, client)
	if err != nil {
		return response, err
	}
	response.Events = events
	response.Alerts = buildOCRAlerts(response, now)
	return response, nil
}

func readOCRWorkers(ctx context.Context, client redis.UniversalClient, now time.Time) ([]ocrWorkerMetrics, error) {
	items, err := client.ZRevRangeWithScores(ctx, monitoringWorkerRegistry, 0, 99).Result()
	if err != nil {
		return nil, fmt.Errorf("read OCR worker registry: %w", err)
	}
	workers := make([]ocrWorkerMetrics, 0, len(items))
	for _, item := range items {
		workerID := fmt.Sprint(item.Member)
		fields, err := client.HGetAll(ctx, monitoringWorkerKeyPrefix+workerID).Result()
		if err != nil {
			return nil, fmt.Errorf("read OCR worker heartbeat %s: %w", workerID, err)
		}
		lastSeen := time.Unix(int64(item.Score), 0).UTC()
		if now.Sub(lastSeen) > monitoringWorkerVisibility {
			continue
		}
		worker := ocrWorkerMetrics{
			WorkerID:   workerID,
			LastSeenAt: lastSeen,
			Status:     "stale",
			Stale:      now.Sub(lastSeen) > monitoringStaleWorkerTimeout,
		}
		if worker.Stale {
			worker.Status = "stale"
		}
		if value, ok := fields["worker_id"]; ok {
			worker.WorkerID = value
		}
		worker.Consumer = fields["consumer"]
		worker.Host = fields["host"]
		if !worker.Stale {
			worker.Status = fields["status"]
		}
		worker.CurrentJobID = fields["current_job_id"]
		worker.CurrentDocumentID = fields["current_document_id"]
		worker.CPUPercent = parseFloatPointer(fields["cpu_percent"])
		worker.ProcessMemoryBytes = parseIntPointer(fields["process_memory_bytes"])
		worker.SystemMemoryUsedBytes = parseIntPointer(fields["system_memory_used_bytes"])
		worker.SystemMemoryTotal = parseIntPointer(fields["system_memory_total_bytes"])
		worker.SystemMemoryPercent = parseFloatPointer(fields["system_memory_percent"])
		if startedAt := parseFloatPointer(fields["job_started_at"]); startedAt != nil && *startedAt > 0 {
			started := time.UnixMilli(int64(*startedAt * 1000)).UTC()
			worker.JobStartedAt = &started
		}
		if rawGPU := fields["gpu"]; rawGPU != "" {
			var gpu ocrGPUMetrics
			if err := json.Unmarshal([]byte(rawGPU), &gpu); err != nil {
				return nil, fmt.Errorf("decode GPU metrics for worker %s: %w", workerID, err)
			}
			worker.GPU = &gpu
		}
		workers = append(workers, worker)
	}
	return workers, nil
}

func readOCREvents(ctx context.Context, client redis.UniversalClient) ([]ocrMonitoringEvent, error) {
	messages, err := client.XRevRangeN(ctx, monitoringEventStream, "+", "-", 50).Result()
	if err != nil {
		if err == redis.Nil {
			return []ocrMonitoringEvent{}, nil
		}
		return nil, fmt.Errorf("read OCR event stream: %w", err)
	}
	events := make([]ocrMonitoringEvent, 0, len(messages))
	for _, message := range messages {
		raw, ok := message.Values["data"].(string)
		if !ok {
			return nil, fmt.Errorf("OCR event %s has no string payload", message.ID)
		}
		var event ocrMonitoringEvent
		if err := json.Unmarshal([]byte(raw), &event); err != nil {
			return nil, fmt.Errorf("decode OCR event %s: %w", message.ID, err)
		}
		event.StreamID = message.ID
		events = append(events, event)
	}
	return events, nil
}

func buildOCRAlerts(response ocrMonitoringResponse, now time.Time) []ocrMonitoringAlert {
	alerts := make([]ocrMonitoringAlert, 0)
	liveWorkers := 0
	for _, worker := range response.Workers {
		if worker.Stale {
			alerts = append(alerts, ocrMonitoringAlert{
				ID:        "worker-stale:" + worker.WorkerID,
				Severity:  "critical",
				Title:     "Worker heartbeat missing",
				Message:   fmt.Sprintf("Worker %s has not sent a heartbeat for more than %d seconds.", worker.WorkerID, int(monitoringStaleWorkerTimeout.Seconds())),
				CreatedAt: now.UTC(),
			})
			continue
		}
		liveWorkers++
		if worker.Status == "processing" && worker.JobStartedAt != nil &&
			now.Sub(*worker.JobStartedAt) >= monitoringStuckJobThreshold {
			alerts = append(alerts, ocrMonitoringAlert{
				ID:        "job-stuck:" + worker.WorkerID + ":" + worker.CurrentJobID,
				Severity:  "warning",
				Title:     "OCR job may be stuck",
				Message:   fmt.Sprintf("Job %s has been processing for at least %d minutes.", worker.CurrentJobID, int(monitoringStuckJobThreshold.Minutes())),
				CreatedAt: now.UTC(),
			})
		}
	}
	for _, pending := range response.Queue.StuckPending {
		alerts = append(alerts, ocrMonitoringAlert{
			ID:        "pending-stuck:" + pending.StreamID,
			Severity:  "warning",
			Title:     "Unclaimed job is idle",
			Message:   fmt.Sprintf("Stream entry %s has been idle for at least %d minutes (consumer %s).", pending.StreamID, int(monitoringStuckJobThreshold.Minutes()), pending.Consumer),
			CreatedAt: now.UTC(),
		})
	}
	if response.Queue.Backlog >= monitoringQueueThreshold {
		alerts = append(alerts, ocrMonitoringAlert{
			ID:        "queue-overload",
			Severity:  "warning",
			Title:     "OCR queue overload",
			Message:   fmt.Sprintf("The OCR queue backlog is %d jobs; the alert threshold is %d.", response.Queue.Backlog, monitoringQueueThreshold),
			CreatedAt: now.UTC(),
		})
	}
	if response.Queue.Backlog > 0 && liveWorkers == 0 {
		alerts = append(alerts, ocrMonitoringAlert{
			ID:        "workers-unavailable",
			Severity:  "critical",
			Title:     "No active OCR workers",
			Message:   "Jobs are waiting, but no worker heartbeat is current.",
			CreatedAt: now.UTC(),
		})
	}
	seenFailures := make(map[string]struct{})
	for _, event := range response.Events {
		if (event.Event == "OCR_FAILED" || event.Event == "JOB_FAILED" || event.Event == "WORKER_FAILED") &&
			!event.Timestamp.IsZero() && now.Sub(event.Timestamp) <= monitoringFailureWindow {
			failureKey := event.JobID
			if failureKey == "" {
				failureKey = event.WorkerID
			}
			if failureKey == "" {
				failureKey = event.StreamID
			}
			if _, found := seenFailures[failureKey]; found {
				continue
			}
			seenFailures[failureKey] = struct{}{}
			alerts = append(alerts, ocrMonitoringAlert{
				ID:        "failure:" + event.StreamID,
				Severity:  "warning",
				Title:     "Recent OCR or worker failure",
				Message:   fmt.Sprintf("%s reported for job %s.", event.Event, valueOrUnknown(event.JobID)),
				CreatedAt: event.Timestamp,
			})
		}
	}
	return alerts
}

func parseFloatPointer(value string) *float64 {
	parsed, err := strconv.ParseFloat(value, 64)
	if err != nil {
		return nil
	}
	return &parsed
}

func parseIntPointer(value string) *int64 {
	parsed, err := strconv.ParseInt(value, 10, 64)
	if err != nil {
		return nil
	}
	return &parsed
}

func valueOrUnknown(value string) string {
	if value == "" {
		return "unknown"
	}
	return value
}
