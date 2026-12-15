package pdf

import (
	"path/filepath"
	"testing"
)

func TestUploadDirectoryResolvesRelativeToAppDirectory(t *testing.T) {
	appDir := t.TempDir()
	t.Setenv("APP_DIR", appDir)
	t.Setenv("UPLOAD_DIR", "uploads")

	got, err := uploadDirectory()
	if err != nil {
		t.Fatalf("uploadDirectory returned error: %v", err)
	}

	want := filepath.Join(appDir, "uploads")
	if got != want {
		t.Fatalf("uploadDirectory() = %q, want %q", got, want)
	}
}

func TestSafeUploadPathResolvesSharedVolumePaths(t *testing.T) {
	appDir := t.TempDir()
	uploadDir := filepath.Join(appDir, "uploads")
	t.Setenv("APP_DIR", appDir)
	t.Setenv("UPLOAD_DIR", uploadDir)

	tests := []struct {
		name string
		path string
		want string
	}{
		{
			name: "legacy relative path",
			path: filepath.ToSlash(filepath.Join("uploads", "invoice.pdf")),
			want: filepath.Join(uploadDir, "invoice.pdf"),
		},
		{
			name: "absolute shared-volume path",
			path: filepath.Join(uploadDir, "invoice.pdf"),
			want: filepath.Join(uploadDir, "invoice.pdf"),
		},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			got, err := safeUploadPath(test.path)
			if err != nil {
				t.Fatalf("safeUploadPath returned error: %v", err)
			}
			if got != test.want {
				t.Fatalf("safeUploadPath() = %q, want %q", got, test.want)
			}
		})
	}
}

func TestSafeUploadPathRejectsPathsOutsideSharedVolume(t *testing.T) {
	appDir := t.TempDir()
	uploadDir := filepath.Join(appDir, "uploads")
	t.Setenv("APP_DIR", appDir)
	t.Setenv("UPLOAD_DIR", uploadDir)

	outsidePath := filepath.Join(appDir, "private.pdf")
	if _, err := safeUploadPath(outsidePath); err == nil {
		t.Fatal("safeUploadPath accepted a path outside the upload directory")
	}
	if _, err := safeUploadPath(filepath.Join("uploads", "..", "private.pdf")); err == nil {
		t.Fatal("safeUploadPath accepted a relative traversal path")
	}
}
