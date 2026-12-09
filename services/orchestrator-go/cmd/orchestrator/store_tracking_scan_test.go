package main

// Lane Q (docs/rr/tracking-leaks.md): a store snapshot that carries tracking
// records also runs tracking-leaks-v1 on them, with the read's as_of, through
// the real scan route. The agent's logic is detection-py's
// (tests/test_tracking_leaks.py); here a fake answers the detect route, and
// what is checked is the wiring: the records and as_of reach the route
// unchanged in one request, the UNKNOWN platform finding passes the scan
// contract and is recorded, a malformed value refuses the snapshot with
// nothing written, and a snapshot without records runs exactly as before.

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"strings"
	"sync"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

const tqAgent = "tracking-leaks-v1"

const tqRecordsJSON = `[{"order_id":"shopify-order-90001","placed_at":"2026-10-20T05:00:00Z","channel":"web",` +
	`"journey":"present","visit_source":"referred"},{"order_id":"shopify-order-90002",` +
	`"placed_at":"2026-10-21T05:00:00Z","channel":"web","journey":"absent","visit_source":null}]`

const tqAsOf = "2026-10-24T12:00:00+00:00"

func tqSnapshotBody(client, tracking string) string {
	base := storeSnapshotBody(client, 2)
	cov := `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + tqAgent + `":{"covered":true,"why":"visit data read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	if tracking == "" {
		return base
	}
	return strings.TrimSuffix(base, "}") + `,"tracking":` + tracking + `}`
}

func tqTracking(asOf, records string) string {
	return `{"as_of":"` + asOf + `","records":` + records + `}`
}

// tqDetection fronts a fakeDetection: it answers the tracking route itself
// (recording each body) with one UNKNOWN platform finding, and proxies
// everything else.
type tqDetection struct {
	mu     sync.Mutex
	bodies [][]byte
}

func (f *tqDetection) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agents/tracking-leaks/detect" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		f.bodies = append(f.bodies, raw)
		f.mu.Unlock()
		var req struct {
			ClientID string            `json:"client_id"`
			AsOf     string            `json:"as_of"`
			Tracking []json.RawMessage `json:"tracking"`
		}
		if err := json.Unmarshal(raw, &req); err != nil || req.AsOf == "" {
			unprocessable(w, "tracking: bad body")
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"findings": []map[string]any{tqFinding(req.ClientID)}})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func tqFinding(client string) map[string]any {
	return map[string]any{
		"finding_id": findingID(client, tqAgent, "platform", "store-visit-data", "2026-10-10"), "client_id": client,
		"agent_id": tqAgent, "leak_category": "tracking_attribution_break", "entity_type": "platform",
		"entity_id": "store-visit-data", "period_label": "2026-10-10", "customer_id": "not-collected",
		"cause_certainty": "uncertain", "cause_description": "test tracking break", "recoverable_value": nil,
		"evidence_class": "UNKNOWN", "methodology_id": "trk_visit_data_break", "methodology": "test methodology",
		"detected_at": "2026-12-09T00:00:00Z",
	}
}

func tqServer(t *testing.T, inner *fakeDetection, f *tqDetection, led *memLedger) *httptest.Server {
	t.Helper()
	orch := orchestrator.New(f.server(t, inner).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(newMux(orch, routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv
}

func tqCompact(t *testing.T, raw []byte) string {
	t.Helper()
	var b bytes.Buffer
	if err := json.Compact(&b, raw); err != nil {
		t.Fatalf("compact %s: %v", raw, err)
	}
	return b.String()
}

func TestStoreTracking_FindingIsScannedAndRecorded(t *testing.T) {
	inner, led, f := newFakeDetection(), newMemLedger(), &tqDetection{}
	inner.stores["acme"] = [2]string{"200", tqSnapshotBody("acme", tqTracking(tqAsOf, tqRecordsJSON))}
	srv := tqServer(t, inner, f, led)
	code, _, body := scan(t, srv, "?client_id=acme")
	if code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	var res struct {
		AgentsRun []string `json:"agents_run"`
		Findings  []struct {
			AgentID       string          `json:"agent_id"`
			EntityType    string          `json:"entity_type"`
			EvidenceClass string          `json:"evidence_class"`
			Value         json.RawMessage `json:"recoverable_value"`
		} `json:"findings"`
	}
	if err := json.Unmarshal([]byte(body), &res); err != nil {
		t.Fatal(err)
	}
	if len(res.AgentsRun) != 9 || res.AgentsRun[8] != tqAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	n := 0
	for _, x := range res.Findings {
		if x.AgentID == tqAgent {
			n++
			if x.EntityType != "platform" || x.EvidenceClass != "UNKNOWN" || string(x.Value) != "null" {
				t.Fatalf("tracking finding changed in transit: %s", body)
			}
		}
	}
	if n != 1 || len(f.bodies) != 1 {
		t.Fatalf("tracking findings %d, requests %d (%s)", n, len(f.bodies), body)
	}
	var sent struct {
		ClientID string          `json:"client_id"`
		AsOf     string          `json:"as_of"`
		Tracking json.RawMessage `json:"tracking"`
	}
	if err := json.Unmarshal(f.bodies[0], &sent); err != nil || sent.ClientID != "acme" || sent.AsOf != tqAsOf {
		t.Fatalf("request %s", f.bodies[0])
	}
	if tqCompact(t, sent.Tracking) != tqCompact(t, []byte(tqRecordsJSON)) {
		t.Fatalf("records changed in transit: %s", f.bodies[0])
	}
	fb := recorded(t, srv)
	id := findingID("acme", tqAgent, "platform", "store-visit-data", "2026-10-10")
	found := false
	for _, x := range fb.Findings {
		found = found || (x.FindingID == id && x.AmountUSD == nil)
	}
	if !found {
		t.Fatalf("tracking finding not recorded without a figure")
	}
}

func TestStoreTracking_WithoutRecordsTheAgentDoesNotRun(t *testing.T) {
	for _, tracking := range []string{"", "null"} {
		inner, led, f := newFakeDetection(), newMemLedger(), &tqDetection{}
		inner.stores["acme"] = [2]string{"200", tqSnapshotBody("acme", tracking)}
		srv := tqServer(t, inner, f, led)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code != http.StatusOK {
			t.Fatalf("tracking %q: scan = %d %s", tracking, code, body)
		}
		var res struct {
			AgentsRun []string `json:"agents_run"`
		}
		if err := json.Unmarshal([]byte(body), &res); err != nil {
			t.Fatal(err)
		}
		if len(f.bodies) != 0 || len(res.AgentsRun) != 8 {
			t.Fatalf("tracking %q: the agent ran: %d requests, %s", tracking, len(f.bodies), body)
		}
	}
}

func TestStoreTracking_MalformedValuesRefuseTheSnapshot(t *testing.T) {
	tooMany := "[" + strings.TrimSuffix(strings.Repeat("{},", 1001), ",") + "]"
	for name, tracking := range map[string]string{
		"list":           `[1]`,
		"string":         `"x"`,
		"no as_of":       `{"records":[]}`,
		"naive as_of":    tqTracking("2026-10-24T12:00:00", tqRecordsJSON),
		"as_of number":   `{"as_of":1,"records":[]}`,
		"records object": tqTracking(tqAsOf, `{"a":1}`),
		"no records":     `{"as_of":"` + tqAsOf + `"}`,
		"too many":       tqTracking(tqAsOf, tooMany),
	} {
		inner, led, f := newFakeDetection(), newMemLedger(), &tqDetection{}
		inner.stores["acme"] = [2]string{"200", tqSnapshotBody("acme", tracking)}
		srv := tqServer(t, inner, f, led)
		code, _, out := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(f.bodies) != 0 {
			t.Fatalf("%s: scan = %d (%d requests) %s", name, code, len(f.bodies), out)
		}
		if n := len(led.snapshot()); n != 0 {
			t.Fatalf("%s: ledger entries written: %d", name, n)
		}
	}
}

// Q-T2: the snapshot's tracking.store_timezone reaches the detect route
// unchanged (store days are drawn in it there); absent, the field is not
// sent (the route then uses UTC); a value that is not a zone name refuses the
// snapshot with nothing run or written.
func TestStoreTracking_StoreTimezoneIsForwardedUnchanged(t *testing.T) {
	for _, tc := range []struct{ tracking, want string }{
		{`{"as_of":"` + tqAsOf + `","store_timezone":"America/Los_Angeles","records":` + tqRecordsJSON + `}`,
			"America/Los_Angeles"},
		{tqTracking(tqAsOf, tqRecordsJSON), ""},
	} {
		inner, led, f := newFakeDetection(), newMemLedger(), &tqDetection{}
		inner.stores["acme"] = [2]string{"200", tqSnapshotBody("acme", tc.tracking)}
		srv := tqServer(t, inner, f, led)
		if code, _, body := scan(t, srv, "?client_id=acme"); code != http.StatusOK {
			t.Fatalf("scan = %d %s", code, body)
		}
		if len(f.bodies) != 1 {
			t.Fatalf("requests %d", len(f.bodies))
		}
		var sent map[string]json.RawMessage
		if err := json.Unmarshal(f.bodies[0], &sent); err != nil {
			t.Fatal(err)
		}
		raw, ok := sent["store_timezone"]
		if tc.want == "" {
			if ok {
				t.Fatalf("store_timezone sent without one in the snapshot: %s", f.bodies[0])
			}
			continue
		}
		if string(raw) != `"`+tc.want+`"` {
			t.Fatalf("store_timezone %s, want %q", raw, tc.want)
		}
	}
	for name, zone := range map[string]string{"number": `1`, "path": `"../etc/passwd"`, "spaces": `"Los Angeles"`} {
		inner, led, f := newFakeDetection(), newMemLedger(), &tqDetection{}
		tracking := `{"as_of":"` + tqAsOf + `","store_timezone":` + zone + `,"records":` + tqRecordsJSON + `}`
		inner.stores["acme"] = [2]string{"200", tqSnapshotBody("acme", tracking)}
		srv := tqServer(t, inner, f, led)
		code, _, out := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(f.bodies) != 0 || len(led.snapshot()) != 0 {
			t.Fatalf("%s: scan = %d (%d requests) %s", name, code, len(f.bodies), out)
		}
	}
}
