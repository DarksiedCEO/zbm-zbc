package client

// Rules first (Falcon, creds-4 redesign, Dec 11 2026): the pieces of the runtime-evidence gate, each with a planted
// twin (C7). The gate itself is route_evidence_test.go.

import (
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// A synthetic package holding every transport shape the red team used (V1 free func, V2 unexported method between
// comment-looking strings, V7 url.JoinPath + httpClient.Post, strings.Join, NewRequest outside the client type, a
// method value, the client copied into a local) next to things that are NOT transport (Header.Get, url.Values.Get).
const evidenceRuleSrc = `package syn

import (
	"bytes"
	"context"
	"net/http"
	"net/url"
	"strings"
)

type DC struct {
	baseURL    string
	httpClient *http.Client
}

func (c *DC) doJSON(ctx context.Context, method, path string) error {
	req, err := http.NewRequestWithContext(ctx, method, c.baseURL+path, nil)
	if err != nil {
		return err
	}
	_, err = c.httpClient.Do(req)
	return err
}

func Free(ctx context.Context, c *DC) error { return c.doJSON(ctx, http.MethodPost, "/agents/x"+"/detect") }

const open = "/*"

func (c *DC) hidden(ctx context.Context) error { return c.doJSON(ctx, http.MethodPost, "/agents/y/detect") }

const shut = "*/"

func (c *DC) Joined() error {
	u, _ := url.JoinPath(c.baseURL, "agents", "z", "detect")
	_, err := c.httpClient.Post(u, "application/json", bytes.NewReader(nil))
	return err
}

func (c *DC) Strs() error {
	_, err := c.httpClient.Get(c.baseURL + "/" + strings.Join([]string{"a", "b"}, "/"))
	return err
}

func Outside(ctx context.Context, c *DC) error {
	req, _ := http.NewRequest(http.MethodGet, c.baseURL+"/stores/x", nil)
	_, err := http.DefaultClient.Do(req)
	return err
}

func (c *DC) Value() func(*http.Request) (*http.Response, error) { return c.httpClient.Do }

func (c *DC) Copied() error {
	h := c.httpClient
	_, err := h.Head(c.baseURL)
	return err
}

func NotTransport(r *http.Request, q url.Values) string { return r.Header.Get("x") + q.Get("y") }
`

func writeSyn(t *testing.T, src string) string {
	t.Helper()
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "syn.go"), []byte(src), 0o600); err != nil {
		t.Fatal(err)
	}
	return dir
}

func TestTransportSiteFinderSeesEveryRedTeamShape(t *testing.T) {
	sites, err := findTransportSites(writeSyn(t, evidenceRuleSrc), "syn")
	if err != nil {
		t.Fatal(err)
	}
	got := map[string][]string{}
	for _, s := range sites {
		got[s.Func] = append(got[s.Func], s.Desc)
	}
	for k := range got {
		sort.Strings(got[k])
	}
	want := map[string][]string{
		"DC.doJSON": {"http.NewRequestWithContext", "c.httpClient.Do"},
		"Free":      {"c.doJSON"},
		"DC.hidden": {"c.doJSON"},
		"DC.Joined": {"c.httpClient.Post"},
		"DC.Strs":   {"c.httpClient.Get"},
		"Outside":   {"http.NewRequest", "http.DefaultClient.Do"},
		"DC.Value":  {"c.httpClient.Do"},
		"DC.Copied": {"h.Head"},
	}
	for k := range want {
		sort.Strings(want[k])
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("transport sites\n got  %v\n want %v", got, want)
	}
}

func TestCoverageMappingNamesAnUnrunSite(t *testing.T) {
	sites := []transportSite{
		{File: "syn.go", Line: 10, Col: 5, Func: "A", Desc: "c.doJSON"},
		{File: "syn.go", Line: 20, Col: 3, Func: "B", Desc: "c.httpClient.Do"},
		{File: "syn.go", Line: 30, Col: 3, Func: "C", Desc: "http.NewRequest"},
	}
	prof := "mode: set\n" +
		"example.com/m/syn.go:9.10,11.2 1 1\n" + // covers line 10
		"example.com/m/syn.go:19.10,21.2 1 0\n" + // contains line 20, never run
		"example.com/m/other.go:30.1,31.1 1 1\n" // another file: does not cover syn.go:30
	blocks, err := parseCoverProfile(prof)
	if err != nil {
		t.Fatal(err)
	}
	un := uncoveredSites(sites, blocks, func(s transportSite) string { return "example.com/m/" + s.File })
	if len(un) != 2 || !strings.Contains(un[0], "syn.go:20") || !strings.Contains(un[1], "syn.go:30") {
		t.Fatalf("uncovered: %v", un)
	}
	if un := uncoveredSites(sites[:1], blocks, func(s transportSite) string { return "example.com/m/" + s.File }); len(un) != 0 {
		t.Fatalf("a run site was reported: %v", un)
	}
	if _, err := parseCoverProfile("not a profile"); err == nil {
		t.Fatal("a malformed profile was accepted")
	}
}

func TestJudgeEvidenceBothWays(t *testing.T) {
	allowed := [][2]string{{"POST", "/agents/a/detect"}, {"GET", "/fixtures/orders"}, {"GET", "/stores/{client_id}/status"}}
	public := [][2]string{{"GET", "/health"}}
	viol, unused := judgeEvidence([]string{"POST /agents/a/detect", "GET /health", "GET /stores/pca/status",
		"POST /agents/coupon-leaks/detect"}, allowed, public)
	if !reflect.DeepEqual(viol, []string{"POST /agents/coupon-leaks/detect"}) {
		t.Fatalf("violations %v", viol)
	}
	if !reflect.DeepEqual(unused, []string{"GET /fixtures/orders"}) {
		t.Fatalf("unused %v", unused)
	}
	if v, u := judgeEvidence([]string{"POST /agents/a/detect", "GET /fixtures/orders", "GET /stores/x/status"},
		allowed, public); len(v) != 0 || len(u) != 0 {
		t.Fatalf("clean evidence judged %v %v", v, u)
	}
	// A query string or a second slash never smuggles a route past the template match.
	if v, _ := judgeEvidence([]string{"GET /stores/a/b/status"}, allowed, public); len(v) != 1 {
		t.Fatalf("a two-segment value matched a one-segment parameter: %v", v)
	}
}

// The escape guard names a request to any host but the recording upstreams, and lets those through.
func TestEscapeGuardNamesAForeignHost(t *testing.T) {
	det := newRecorder(t, detectionAnswer)
	host := strings.TrimPrefix(det.srv.URL, "http://")
	g := &escapeGuard{next: http.DefaultTransport, allowed: map[string]bool{host: true}}
	c := &http.Client{Transport: g}
	if resp, err := c.Get(det.srv.URL + "/health"); err != nil {
		t.Fatalf("the recording upstream was refused: %v", err)
	} else {
		resp.Body.Close()
	}
	if _, err := c.Post("http://detection.invalid:8000/stores/snapshot", "application/json", nil); err == nil {
		t.Fatal("a foreign host was let through")
	}
	if got := g.list(); len(got) != 1 || got[0] != "POST http://detection.invalid:8000/stores/snapshot" {
		t.Fatalf("escaped: %v", got)
	}
}
