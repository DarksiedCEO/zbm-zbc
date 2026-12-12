package detectioncall

// GO-E (rt-labyrinth, round 4): the transports sent to c.baseURL+path with no check of baseURL, so a base ending in
// "<route>#" turned an allowlisted route method into a request for <route> (the allowlisted path became a fragment).
// Rule: the base is parsed and validated once at construction (http/https, a host, an optional port, an empty path,
// no query, no fragment, no userinfo); every request URL is the base with its path set to the route literal, built
// as a url.URL. A client built on a bad base sends nothing: every call fails as UpstreamBadRequest.

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
)

type pathRecorder struct {
	mu   sync.Mutex
	seen []string
}

func (p *pathRecorder) server(t *testing.T) *httptest.Server {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p.mu.Lock()
		p.seen = append(p.seen, r.Method+" "+r.URL.RequestURI())
		p.mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{}`))
	}))
	t.Cleanup(srv.Close)
	return srv
}

func badBases(srvURL string) map[string]string {
	host := strings.TrimPrefix(srvURL, "http://")
	return map[string]string{
		"route-then-fragment (GO-E)": srvURL + "/agents/coupon-leaks/detect#",
		"route-then-query":           srvURL + "/agents/coupon-leaks/detect?",
		"query":                      srvURL + "?x=/agents/coupon-leaks/detect",
		"fragment":                   srvURL + "#x",
		"dotdot":                     srvURL + "/agents/coupon-leaks/detect/..",
		"bare-dotdot":                srvURL + "/..",
		"path-prefix":                srvURL + "/agents",
		"userinfo":                   "http://user:pw@" + host,
		"scheme":                     "ftp://" + host,
		"no-host":                    "http:///agents/coupon-leaks/detect",
		"empty":                      "",
		"opaque":                     "http:" + host,
		"space":                      srvURL + " /x",
	}
}

func TestBadBaseURLSendsNothingAndFailsAsBadRequest(t *testing.T) {
	rec := &pathRecorder{}
	srv := rec.server(t)
	s, _ := NewSigner(DetectionAudience, "orchestrator", "orch-a", strings.Repeat("ab", 32))
	for name, base := range badBases(srv.URL) {
		for kind, c := range map[string]*DetectionClient{"bearer": NewDetectionClient(base, "t"),
			"signed": NewDetectionClientSigned(base, s)} {
			var out map[string]any
			err := c.PostCorrelationOverlaps(context.Background(), map[string]any{"findings": []any{}}, &out)
			var ue *UpstreamError
			if !errors.As(err, &ue) || ue.Kind != UpstreamBadRequest {
				t.Errorf("%s/%s (%q): got %v, want a request_build error", name, kind, base, err)
			}
			if _, _, err := c.PostStoresSnapshot(context.Background(), []byte(`{}`)); !errors.As(err, &ue) ||
				ue.Kind != UpstreamBadRequest {
				t.Errorf("%s/%s snapshot: got %v", name, kind, err)
			}
			if ue != nil && strings.Contains(ue.Public(), "coupon") {
				t.Errorf("public error leaks the base: %q", ue.Public())
			}
		}
		l := NewLedgerClient(base, "t")
		if _, _, err := l.GetLedgerVerify(context.Background()); err == nil {
			t.Errorf("%s ledger: a bad base was accepted", name)
		}
	}
	if len(rec.seen) != 0 {
		t.Fatalf("a bad base still sent requests: %v", rec.seen)
	}
}

func TestGoodBaseSendsExactlyTheRoute(t *testing.T) {
	rec := &pathRecorder{}
	srv := rec.server(t)
	for _, base := range []string{srv.URL, srv.URL + "/"} {
		var out map[string]any
		if err := NewDetectionClient(base, "t").PostCorrelationOverlaps(context.Background(),
			map[string]any{"findings": []any{}}, &out); err != nil {
			t.Fatalf("%q: %v", base, err)
		}
	}
	if strings.Join(rec.seen, ",") != "POST /correlation/overlaps,POST /correlation/overlaps" {
		t.Fatalf("sent %v", rec.seen)
	}
}
