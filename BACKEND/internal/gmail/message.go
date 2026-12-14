package gmail

import (
	"context"
	"fmt"
	"strings"

	gmailapi "google.golang.org/api/gmail/v1"
)

func (c *Client) GetMessage(
	ctx context.Context,
	messageID string,
) (*gmailapi.Message, error) {
	if messageID == "" {
		return nil, fmt.Errorf("message ID must not be empty")
	}

	message, err := c.service.Users.Messages.
		Get("me", messageID).
		Format("full").
		Do()

	if err != nil {
		return nil, fmt.Errorf("failed to get Gmail message: %w", err)
	}

	return message, nil
}

// ExtractSender returns the trimmed From header of a Gmail message.
func ExtractSender(message *gmailapi.Message) (string, error) {
	if message == nil {
		return "", fmt.Errorf("message must not be nil")
	}

	if message.Payload == nil {
		return "", fmt.Errorf("message payload must not be nil")
	}

	sender := extractHeader(message.Payload.Headers, "From")
	if sender == "" {
		return "", fmt.Errorf("Gmail From header not found")
	}

	return sender, nil
}

// ExtractSubject returns the trimmed Subject header of a Gmail message, or empty string if absent.
func ExtractSubject(message *gmailapi.Message) string {
	if message == nil || message.Payload == nil {
		return ""
	}
	return extractHeader(message.Payload.Headers, "Subject")
}

// HasLabel reports whether the Gmail message carries the given label ID.
func HasLabel(message *gmailapi.Message, target string) bool {
	if message == nil {
		return false
	}
	for _, label := range message.LabelIds {
		if strings.EqualFold(strings.TrimSpace(label), target) {
			return true
		}
	}
	return false
}

func extractHeader(headers []*gmailapi.MessagePartHeader, name string) string {
	for _, header := range headers {
		if strings.EqualFold(strings.TrimSpace(header.Name), name) {
			return strings.TrimSpace(header.Value)
		}
	}
	return ""
}