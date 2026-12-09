package main

// Lane O (docs/rr/chargeback-leaks.md): a store snapshot that carries dispute
// records also runs chargeback-leaks-v1 on them, through the real scan route.
// The agent's logic is detection-py's (tests/test_chargeback_leaks.py); here a
// fake answers the detect route, and what is checked is the wiring: the
// records reach the route unchanged in one request with as_of = the coverage
// note's taken_at, the findings pass the scan contract and are recorded, a
// malformed disputes value refuses the snapshot with nothing written, and a
// snapshot without disputes runs exactly as before.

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

const cbAgent = "chargeback-leaks-v1"
const cbTakenAt = "2026-10-24T12:00:00+00:00"

const disputesJSON = `[{"order_id":"shopify-order-5001","dispute_id":"shopify-dispute-101","kind":"chargeback",` +
	`"status":"lost","reason":"general","amount_usd":"120.00","initiated_at":"2026-10-04T12:00:00Z",` +
	`"evidence_due_by":"2026-10-10","evidence_sent_on":null,"finalized_on":"2026-10-20",` +
	`"order_refunded_usd":"0.00","fulfilment":"tracked"},` +
	`{"order_id":"shopify-order-5005","dispute_id":"shopify-dispute-106","kind":"chargeback",` +
	`"status":"needs_response","reason":"general","amount_usd":"55.00","initiated_at":"2026-10-04T12:00:00Z",` +
	`"evidence_due_by":"2026-10-30","evidence_sent_on":null,"finalized_on":null,` +
	`"order_refunded_usd":"0.00","fulfilment":"tracked"}]`

func disputesSnapshotBody(client, disputes, takenAt string) string {
	base := storeSnapshotBody(client, 2)
	taken := ""
	if takenAt != "" {
		taken = `"taken_at":"` + takenAt + `",`
	}
	cov := `"coverage":{"data_source":"shopify",` + taken + `"agents":{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + cbAgent + `":{"covered":true,"why":"disputes read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	if disputes == "" {
		return base
	}
	return strings.TrimSuffix(base, "}") + `,"disputes":` + disputes + `}`
}

// cbDetection fronts a fakeDetection: it answers the chargeback-leaks route
// itself (recording each body) and proxies everything else.
type cbDetection struct {
	mu     sync.Mutex
	bodies [][]byte
}

func (f *cbDetection) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agents/chargeback-leaks/detect" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		f.bodies = append(f.bodies, raw)
		f.mu.Unlock()
		var req struct {
			ClientID string           `json:"client_id"`
			Disputes []map[string]any `json:"disputes"`
		}
		if err := json.Unmarshal(raw, &req); err != nil {
			unprocessable(w, "disputes: not a list")
			return
		}
		out := []map[string]any{}
		for _, d := range req.Disputes {
			out = append(out, cbFinding(req.ClientID, d["order_id"].(string)))
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"findings": out})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func cbFinding(client, orderID string) map[string]any {
	return map[string]any{
		"finding_id": findingID(client, cbAgent, "order", orderID, ""), "client_id": client, "agent_id": cbAgent,
		"leak_category": "chargeback_dispute", "entity_type": "order", "entity_id": orderID, "period_label": nil,
		"customer_id": "not-collected", "cause_certainty": "named", "cause_description": "test dispute",
		"recoverable_value": nil, "evidence_class": "UNKNOWN", "methodology_id": "cb_response_due",
		"methodology": "test methodology", "detected_at": "2026-12-09T00:00:00Z",
	}
}

func disputesServer(t *testing.T, inner *fakeDetection, f *cbDetection, led *memLedger) *httptest.Server {
	t.Helper()
	orch := orchestrator.New(f.server(t, inner).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(newMux(orch, routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv
}

func TestStoreDisputes_FindingsAreScannedAndRecorded(t *testing.T) {
	inner, led, f := newFakeDetection(), newMemLedger(), &cbDetection{}
	inner.stores["acme"] = [2]string{"200", disputesSnapshotBody("acme", disputesJSON, cbTakenAt)}
	srv := disputesServer(t, inner, f, led)
	code, _, body := scan(t, srv, "?client_id=acme")
	if code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	var res struct {
		AgentsRun []string `json:"agents_run"`
		Findings  []struct {
			AgentID  string `json:"agent_id"`
			EntityID string `json:"entity_id"`
		} `json:"findings"`
	}
	if err := json.Unmarshal([]byte(body), &res); err != nil {
		t.Fatal(err)
	}
	if len(res.AgentsRun) != 9 || res.AgentsRun[8] != cbAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	got := map[string]bool{}
	for _, x := range res.Findings {
		if x.AgentID == cbAgent {
			got[x.EntityID] = true
		}
	}
	if len(got) != 2 || !got["shopify-order-5001"] || !got["shopify-order-5005"] {
		t.Fatalf("chargeback findings %v (%s)", got, body)
	}
	if len(f.bodies) != 1 {
		t.Fatalf("chargeback-leaks requests: %d", len(f.bodies))
	}
	var sent struct {
		ClientID string          `json:"client_id"`
		AsOf     string          `json:"as_of"`
		Disputes json.RawMessage `json:"disputes"`
	}
	if err := json.Unmarshal(f.bodies[0], &sent); err != nil || sent.ClientID != "acme" || sent.AsOf != cbTakenAt {
		t.Fatalf("request %s", f.bodies[0])
	}
	var want, gotB bytes.Buffer
	_ = json.Compact(&want, []byte(disputesJSON))
	_ = json.Compact(&gotB, sent.Disputes)
	if want.String() != gotB.String() {
		t.Fatalf("disputes changed in transit:\n%s\n%s", want.String(), gotB.String())
	}
	fb := recorded(t, srv)
	want2 := map[string]bool{findingID("acme", cbAgent, "order", "shopify-order-5001", ""): true,
		findingID("acme", cbAgent, "order", "shopify-order-5005", ""): true}
	n := 0
	for _, x := range fb.Findings {
		if want2[x.FindingID] {
			n++
		}
	}
	if n != 2 {
		t.Fatalf("recorded chargeback findings: %d", n)
	}
}

func TestStoreDisputes_WithoutDisputesTheAgentDoesNotRun(t *testing.T) {
	for _, disputes := range []string{"", "null"} {
		inner, led, f := newFakeDetection(), newMemLedger(), &cbDetection{}
		inner.stores["acme"] = [2]string{"200", disputesSnapshotBody("acme", disputes, cbTakenAt)}
		srv := disputesServer(t, inner, f, led)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code != http.StatusOK {
			t.Fatalf("disputes %q: scan = %d %s", disputes, code, body)
		}
		var res struct {
			AgentsRun []string `json:"agents_run"`
		}
		if err := json.Unmarshal([]byte(body), &res); err != nil {
			t.Fatal(err)
		}
		if len(f.bodies) != 0 || len(res.AgentsRun) != 8 {
			t.Fatalf("disputes %q: chargeback-leaks ran: %d requests, %s", disputes, len(f.bodies), body)
		}
	}
}

func TestStoreDisputes_MalformedDisputesRefuseTheSnapshot(t *testing.T) {
	for name, body := range map[string]string{
		"object":       disputesSnapshotBody("acme", `{"a":1}`, cbTakenAt),
		"no taken_at":  disputesSnapshotBody("acme", disputesJSON, ""),
		"naive time":   disputesSnapshotBody("acme", disputesJSON, "2026-10-24T12:00:00"),
		"too many":     disputesSnapshotBody("acme", "["+strings.TrimSuffix(strings.Repeat("{},", 251), ",")+"]", cbTakenAt),
		"string value": disputesSnapshotBody("acme", `"x"`, cbTakenAt),
	} {
		inner, led, f := newFakeDetection(), newMemLedger(), &cbDetection{}
		inner.stores["acme"] = [2]string{"200", body}
		srv := disputesServer(t, inner, f, led)
		code, _, out := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(f.bodies) != 0 {
			t.Fatalf("%s: scan = %d (%d requests) %s", name, code, len(f.bodies), out)
		}
		if n := len(led.snapshot()); n != 0 {
			t.Fatalf("%s: ledger entries written: %d", name, n)
		}
	}
}
