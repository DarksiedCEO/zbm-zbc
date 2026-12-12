package detectioncall

// Moved from internal/client/limits_test.go with the transport (creds-4 redesign #2); the expectation is unchanged.

import (
	"net/http"
	"testing"
	"time"
)

func TestClientHasExplicitTimeouts(t *testing.T) {
	c := NewDetectionClient("http://127.0.0.1:1", "t")
	if c.httpClient.Timeout <= 0 || c.httpClient.Timeout > 30*time.Second {
		t.Fatalf("client timeout %v", c.httpClient.Timeout)
	}
	tr, ok := c.httpClient.Transport.(*http.Transport)
	if !ok || tr.ResponseHeaderTimeout <= 0 || tr.MaxResponseHeaderBytes <= 0 || tr.MaxResponseHeaderBytes > 1<<20 {
		t.Fatalf("transport lacks explicit header timeout / size limit: %#v", c.httpClient.Transport)
	}
}

// TestResponseLimitsArePinned: internal/client's size tests use these values.
func TestResponseLimitsArePinned(t *testing.T) {
	if maxDetectionResponseBytes != 8<<20 || maxLedgerResponseBytes != 64<<20 {
		t.Fatalf("limits changed: update internal/client/limits_test.go too")
	}
}
