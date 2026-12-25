package orchestrator

import (
	"context"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"
	"time"
)

// A ledger that hangs costs its own half of the time, and detection is still asked.
func TestDryRun_EndsInTimeAndAsksBoth(t *testing.T) {
	before := dryRunTimeout
	dryRunTimeout = 400 * time.Millisecond
	defer func() { dryRunTimeout = before }()
	gone := make(chan struct{})
	hangs := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
		select {
		case <-r.Context().Done():
		case <-gone:
		}
	}))
	defer hangs.Close()
	defer close(gone)
	refuses := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusUnauthorized)
	}))
	defer refuses.Close()
	at := time.Now()
	got := New(refuses.URL, "d", hangs.URL, "l").DryRun(context.Background())
	if got.Ready || !slices.Equal(got.Wrong, []string{"LEDGER_SILENT", "DETECTION_REFUSED"}) {
		t.Fatalf("%+v", got)
	}
	if took := time.Since(at); took > 5*time.Second {
		t.Fatalf("took %s", took)
	}
}
