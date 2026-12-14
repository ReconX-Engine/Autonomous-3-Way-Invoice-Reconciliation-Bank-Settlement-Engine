package email

import (
	"testing"

	gmailapi "google.golang.org/api/gmail/v1"
)

func TestFormatEmailTextFilename(t *testing.T) {
	tests := []struct {
		subject   string
		messageID string
		want      string
	}{
		{subject: "Re: Invoice #2026/04?", messageID: "abc123456", want: "Re_Invoice_2026_04.txt"},
		{subject: "", messageID: "1a1f3b90b0df9236", want: "Email_1a1f3b90.txt"},
		{subject: "   ", messageID: "xyz", want: "Email_xyz.txt"},
	}

	for _, tc := range tests {
		if got := formatEmailTextFilename(tc.subject, tc.messageID); got != tc.want {
			t.Errorf("formatEmailTextFilename(%q, %q) = %q, want %q", tc.subject, tc.messageID, got, tc.want)
		}
	}
}

func TestIsIgnoredGmailMessage(t *testing.T) {
	tests := []struct {
		name   string
		labels []string
		want   bool
	}{
		{name: "incoming inbox email", labels: []string{"INBOX", "UNREAD"}, want: false},
		{name: "self-sent test email", labels: []string{"SENT", "INBOX"}, want: false},
		{name: "outbound sent only", labels: []string{"SENT"}, want: true},
		{name: "draft", labels: []string{"DRAFT"}, want: true},
		{name: "spam", labels: []string{"SPAM"}, want: true},
		{name: "trash", labels: []string{"TRASH"}, want: true},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			msg := &gmailapi.Message{LabelIds: tc.labels}
			if got := isIgnoredGmailMessage(msg); got != tc.want {
				t.Fatalf("isIgnoredGmailMessage(%v) = %v, want %v", tc.labels, got, tc.want)
			}
		})
	}
}
