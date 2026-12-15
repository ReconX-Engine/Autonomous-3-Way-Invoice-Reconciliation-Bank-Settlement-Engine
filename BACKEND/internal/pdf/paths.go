package pdf

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

func appDirectory() (string, error) {
	directory := strings.TrimSpace(os.Getenv("APP_DIR"))
	if directory == "" {
		currentDirectory, err := os.Getwd()
		if err != nil {
			return "", fmt.Errorf("get application directory: %w", err)
		}
		directory = currentDirectory
	}

	absoluteDirectory, err := filepath.Abs(directory)
	if err != nil {
		return "", fmt.Errorf("resolve application directory: %w", err)
	}
	return absoluteDirectory, nil
}

func uploadDirectory() (string, error) {
	directory := strings.TrimSpace(os.Getenv("UPLOAD_DIR"))
	if directory == "" {
		directory = pdfUploadDir
	}
	if !filepath.IsAbs(directory) {
		baseDirectory, err := appDirectory()
		if err != nil {
			return "", err
		}
		directory = filepath.Join(baseDirectory, directory)
	}

	absoluteDirectory, err := filepath.Abs(directory)
	if err != nil {
		return "", fmt.Errorf("resolve PDF upload directory: %w", err)
	}
	return absoluteDirectory, nil
}

func resolveUploadPath(storedPath string) (string, error) {
	root, err := uploadDirectory()
	if err != nil {
		return "", err
	}
	appDir, err := appDirectory()
	if err != nil {
		return "", err
	}

	candidate := filepath.FromSlash(storedPath)
	if !filepath.IsAbs(candidate) {
		candidate = filepath.Join(appDir, candidate)
	}
	candidate, err = filepath.Abs(candidate)
	if err != nil {
		return "", fmt.Errorf("resolve stored PDF path: %w", err)
	}

	relativePath, err := filepath.Rel(root, candidate)
	if err != nil || relativePath == "." || relativePath == ".." ||
		strings.HasPrefix(relativePath, ".."+string(filepath.Separator)) {
		return "", fmt.Errorf("path is outside upload directory")
	}
	return candidate, nil
}
