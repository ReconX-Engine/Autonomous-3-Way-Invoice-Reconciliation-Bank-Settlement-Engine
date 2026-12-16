package queue

import (
	"context"
	"strings"
	"encoding/json"
	"fmt"
	"time"

	"github.com/redis/go-redis/v9"
)

const (
	ocrJobsStream = "ocr:jobs"
	jobStatusTTL  = 7 * 24 * time.Hour
)

type OCRJob struct {
	JobID                  string `json:"job_id"`
	DocumentID             string `json:"document_id"`
	Source                 string `json:"source,omitempty"`
	FilePath               string `json:"file_path"`
	ForceOCR               bool   `json:"force_ocr"`
	RemoveFileOnCompletion bool   `json:"remove_file_on_completion"`
}

type Queue struct {
	Client *redis.Client
}

func NewQueue(addrOrURL string) *Queue {
	if strings.HasPrefix(addrOrURL, "redis://") || strings.HasPrefix(addrOrURL, "rediss://") {
		if opts, err := redis.ParseURL(addrOrURL); err == nil {
			return &Queue{Client: redis.NewClient(opts)}
		}
	}
	client := redis.NewClient(&redis.Options{
		Addr: addrOrURL,
	})

	return &Queue{
		Client: client,
	}
}

func (q *Queue) Ping(ctx context.Context) error {
	return q.Client.Ping(ctx).Err()
}

func (q *Queue) Close() error {
	return q.Client.Close()
}

func (q *Queue) EnqueueOCRJob(
	ctx context.Context,
	job OCRJob,
) error {
	if err := validateOCRJob(job); err != nil {
		return err
	}

	payload, err := json.Marshal(job)
	if err != nil {
		return err
	}

	statusKey := "ocr:job:" + job.JobID
	pipe := q.Client.TxPipeline()
	pipe.HSet(ctx, statusKey, map[string]interface{}{
		"job_id":      job.JobID,
		"document_id": job.DocumentID,
		"status":      "queued",
		"attempts":    0,
	})
	pipe.Expire(ctx, statusKey, jobStatusTTL)
	pipe.XAdd(ctx, &redis.XAddArgs{
		Stream: ocrJobsStream,
		Values: map[string]interface{}{
			"payload": string(payload),
		},
	})
	_, err = pipe.Exec(ctx)
	return err
}

func validateOCRJob(job OCRJob) error {
	if job.JobID == "" || job.FilePath == "" {
		return fmt.Errorf("OCR job requires job ID and file path")
	}
	return nil
}
