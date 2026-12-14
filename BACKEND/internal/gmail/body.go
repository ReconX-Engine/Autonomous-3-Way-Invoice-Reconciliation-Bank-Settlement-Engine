package gmail

import (
	"encoding/base64"
	"fmt"
	"html"
	"regexp"
	"strings"

	gmailapi "google.golang.org/api/gmail/v1"
)

var (
	styleScriptRe = regexp.MustCompile(`(?is)<(style|script)[^>]*>.*?</(style|script)>`)
	breakTagRe    = regexp.MustCompile(`(?i)</?(br|p|div|li|tr|h[1-6])[^>]*>`)
	htmlTagRe     = regexp.MustCompile(`<[^>]+>`)
	multiNewline  = regexp.MustCompile(`\n{3,}`)
)

// ExtractBody extracts readable text from a Gmail message, preferring text/plain,
// then stripped text/html, and finally the Gmail snippet.
func ExtractBody(message *gmailapi.Message) (string, error) {
	if message == nil {
		return "", fmt.Errorf("message must not be nil")
	}

	if body := findBodyPart(message.Payload, "text/plain"); body != "" {
		return strings.TrimSpace(body), nil
	}

	if htmlBody := findBodyPart(message.Payload, "text/html"); htmlBody != "" {
		if plain := htmlToText(htmlBody); plain != "" {
			return plain, nil
		}
	}

	return strings.TrimSpace(html.UnescapeString(message.Snippet)), nil
}

func findBodyPart(part *gmailapi.MessagePart, mimeType string) string {
	if part == nil {
		return ""
	}

	if strings.EqualFold(strings.TrimSpace(part.MimeType), mimeType) &&
		part.Body != nil && part.Body.Data != "" {
		return decodeBody(part.Body.Data)
	}

	for _, child := range part.Parts {
		if body := findBodyPart(child, mimeType); body != "" {
			return body
		}
	}

	return ""
}

func htmlToText(raw string) string {
	cleaned := styleScriptRe.ReplaceAllString(raw, "")
	cleaned = breakTagRe.ReplaceAllString(cleaned, "\n")
	cleaned = htmlTagRe.ReplaceAllString(cleaned, "")
	cleaned = html.UnescapeString(cleaned)
	cleaned = strings.ReplaceAll(cleaned, "\r\n", "\n")
	cleaned = strings.ReplaceAll(cleaned, "\u00a0", " ")

	lines := strings.Split(cleaned, "\n")
	for i, line := range lines {
		lines[i] = strings.TrimSpace(line)
	}
	cleaned = strings.Join(lines, "\n")
	cleaned = multiNewline.ReplaceAllString(cleaned, "\n\n")
	return strings.TrimSpace(cleaned)
}

func decodeBody(data string) string {
	data = strings.ReplaceAll(data, "-", "+")
	data = strings.ReplaceAll(data, "_", "/")

	decoded, err := base64.StdEncoding.DecodeString(data)
	if err != nil {
		return ""
	}

	return string(decoded)
}
