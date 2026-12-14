package gmail

import (
	"encoding/base64"
	"testing"

	gmailapi "google.golang.org/api/gmail/v1"
)

func encodeBase64URL(s string) string {
	return base64.URLEncoding.EncodeToString([]byte(s))
}

func TestExtractBody(t *testing.T) {
	tests := []struct {
		name    string
		message *gmailapi.Message
		want    string
	}{
		{
			name: "prefers plain text part",
			message: &gmailapi.Message{
				Payload: &gmailapi.MessagePart{
					MimeType: "multipart/alternative",
					Parts: []*gmailapi.MessagePart{
						{
							MimeType: "text/plain",
							Body:     &gmailapi.MessagePartBody{Data: encodeBase64URL("Invoice #101 total $500")},
						},
						{
							MimeType: "text/html",
							Body:     &gmailapi.MessagePartBody{Data: encodeBase64URL("<p>HTML version</p>")},
						},
					},
				},
			},
			want: "Invoice #101 total $500",
		},
		{
			name: "falls back to html part stripped to text",
			message: &gmailapi.Message{
				Payload: &gmailapi.MessagePart{
					MimeType: "text/html",
					Body: &gmailapi.MessagePartBody{
						Data: encodeBase64URL("<div><style>.x{color:red}</style><p>Hello &amp; Welcome</p><p>Amount: 250</p></div>"),
					},
				},
			},
			want: "Hello & Welcome\n\nAmount: 250",
		},
		{
			name: "falls back to snippet when parts have no body",
			message: &gmailapi.Message{
				Snippet: "Quick note &amp; summary",
				Payload: &gmailapi.MessagePart{
					MimeType: "text/plain",
				},
			},
			want: "Quick note & summary",
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			got, err := ExtractBody(tc.message)
			if err != nil {
				t.Fatalf("ExtractBody() unexpected error: %v", err)
			}
			if got != tc.want {
				t.Fatalf("ExtractBody() = %q, want %q", got, tc.want)
			}
		})
	}
}

func TestExtractSubjectAndHasLabel(t *testing.T) {
	msg := &gmailapi.Message{
		LabelIds: []string{"UNREAD", "INBOX"},
		Payload: &gmailapi.MessagePart{
			Headers: []*gmailapi.MessagePartHeader{
				{Name: "From", Value: "supplier@example.com"},
				{Name: "Subject", Value: "Re: Payment Settlement Notice"},
			},
		},
	}

	if got := ExtractSubject(msg); got != "Re: Payment Settlement Notice" {
		t.Fatalf("ExtractSubject() = %q", got)
	}
	if !HasLabel(msg, "inbox") {
		t.Fatalf("expected HasLabel(INBOX) to be true")
	}
	if HasLabel(msg, "SENT") {
		t.Fatalf("expected HasLabel(SENT) to be false")
	}
}
