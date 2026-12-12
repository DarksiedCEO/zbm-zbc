package client

// GET /ledger/head through the choke point (creds-4 redesign #2): the answers Head reads, pinned. Written for the
// mutation run of this round: the bad-shape error names the 200 the ledger answered.

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func headServer(t *testing.T, code int, body string) string {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/ledger/head" || r.Header.Get("Authorization") != "Bearer t" {
			t.Errorf("unexpected request %s %s auth=%q", r.Method, r.URL.Path, r.Header.Get("Authorization"))
		}
		w.WriteHeader(code)
		_, _ = w.Write([]byte(body))
	}))
	t.Cleanup(srv.Close)
	return srv.URL
}

func TestLedgerHead_ReadsAValidHead(t *testing.T) {
	h, err := NewLedgerClient(headServer(t, 200, `{"entries":2,"head_seq":1,"head_hash":"`+strings.Repeat("a", 64)+`"}`),
		"t").Head(context.Background())
	if err != nil || h.Entries != 2 || h.HeadSeq == nil || *h.HeadSeq != 1 {
		t.Fatalf("got %+v, %v", h, err)
	}
}

func TestLedgerHead_BadShapeIsABadResponseNamingThe200(t *testing.T) {
	_, err := NewLedgerClient(headServer(t, 200, `{"entries":2,"head_seq":0,"head_hash":"zz"}`), "t").
		Head(context.Background())
	var ue *UpstreamError
	if !errors.As(err, &ue) || ue.Kind != UpstreamBadResponse || ue.StatusCode != 200 || ue.Service != "ledger-rust" ||
		ue.Method != "GET" || ue.Path != "/ledger/head" {
		t.Fatalf("got %#v", err)
	}
}

func TestLedgerHead_404IsUnsupported(t *testing.T) {
	_, err := NewLedgerClient(headServer(t, 404, `{}`), "t").Head(context.Background())
	if !errors.Is(err, ErrHeadUnsupported) {
		t.Fatalf("got %v", err)
	}
}

// TestAppendEvent_ConflictErrorNamesTheRequest: the 409 is ErrEventConflict inside an UpstreamError that names
// POST /ledger/events and the 409 (mutation run of this round).
func TestAppendEvent_ConflictErrorNamesTheRequest(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusConflict)
		_, _ = w.Write([]byte(`{"error":"different content"}`))
	}))
	t.Cleanup(srv.Close)
	_, err := NewLedgerClient(srv.URL, "t").AppendEvent(context.Background(), sampleEvent())
	var ue *UpstreamError
	if !errors.Is(err, ErrEventConflict) || !errors.As(err, &ue) || ue.Method != "POST" || ue.Path != "/ledger/events" ||
		ue.StatusCode != 409 || ue.Kind != UpstreamStatus || ue.Service != "ledger-rust" {
		t.Fatalf("got %#v", err)
	}
}
