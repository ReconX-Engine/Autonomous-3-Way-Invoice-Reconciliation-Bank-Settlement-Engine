package queue

import "testing"

func TestValidateOCRJobAllowsStandaloneFiles(t *testing.T) {
	if err := validateOCRJob(OCRJob{
		JobID:    "job-1",
		FilePath: "uploads/photo.jpg",
	}); err != nil {
		t.Fatalf("standalone OCR job rejected: %v", err)
	}
}

func TestValidateOCRJobRequiresJobIDAndFilePath(t *testing.T) {
	tests := []struct {
		name string
		job  OCRJob
	}{
		{name: "missing job ID", job: OCRJob{FilePath: "uploads/file.pdf"}},
		{name: "missing file path", job: OCRJob{JobID: "job-1"}},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			if err := validateOCRJob(tt.job); err == nil {
				t.Fatal("expected invalid job to be rejected")
			}
		})
	}
}
