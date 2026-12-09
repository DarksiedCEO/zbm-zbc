package main

// Lane I (docs/rr/failed-payments.md): a store snapshot that carries payment
// records also runs failed-payments-v1 on them, through the real scan route.
// The agent's logic is detection-py's (tests/test_failed_payments.py); here a
// fake answers the detect route, and what is checked is the wiring: the
// records reach the route unchanged in one request with as_of = the coverage
// note's taken_at, the findings pass the scan contract and are recorded, a
// malformed payments value refuses the snapshot, and a snapshot without
// payments runs exactly as before.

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

const fpAgent = "failed-payments-v1"
const fpTakenAt = "2026-10-24T12:00:00+00:00"

const paymentsJSON = `[{"order_id":"shopify-order-5101","placed_at":"2026-10-19T12:00:00Z",` +
	`"financial_status":"authorized","amount_basis":"exact","merchandise_net_usd":"90.00",` +
	`"same_items_paid_at":null},{"order_id":"shopify-order-5103","placed_at":"2026-10-14T12:00:00Z",` +
	`"financial_status":"pending","amount_basis":"exact","merchandise_net_usd":"80.00","same_items_paid_at":null}]`

func paymentsSnapshotBody(client, payments, takenAt string) string {
	base := storeSnapshotBody(client, 2)
	taken := ""
	if takenAt != "" {
		taken = `"taken_at":"` + takenAt + `",`
	}
	cov := `"coverage":{"data_source":"shopify",` + taken + `"agents":{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + fpAgent + `":{"covered":true,"why":"payment states read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	if payments == "" {
		return base
	}
	return strings.TrimSuffix(base, "}") + `,"payments":` + payments + `}`
}

// fpDetection fronts a fakeDetection: it answers the failed-payments route
// itself (recording each body) and proxies everything else.
type fpDetection struct {
	mu     sync.Mutex
	bodies [][]byte
}

func (f *fpDetection) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agents/failed-payments/detect" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		f.bodies = append(f.bodies, raw)
		f.mu.Unlock()
		var req struct {
			ClientID string           `json:"client_id"`
			Payments []map[string]any `json:"payments"`
		}
		if err := json.Unmarshal(raw, &req); err != nil {
			unprocessable(w, "payments: not a list")
			return
		}
		out := []map[string]any{}
		for _, p := range req.Payments {
			out = append(out, fpFinding(req.ClientID, p["order_id"].(string)))
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"findings": out})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func fpFinding(client, orderID string) map[string]any {
	return map[string]any{
		"finding_id": findingID(client, fpAgent, "order", orderID, ""), "client_id": client, "agent_id": fpAgent,
		"leak_category": "failed_payment", "entity_type": "order", "entity_id": orderID, "period_label": nil,
		"customer_id": "not-collected", "cause_certainty": "named", "cause_description": "test failed payment",
		"recoverable_value": nil, "evidence_class": "UNKNOWN", "methodology_id": "fp_pending_unpaid",
		"methodology": "test methodology", "detected_at": "2026-12-08T00:00:00Z",
	}
}

func paymentsServer(t *testing.T, inner *fakeDetection, f *fpDetection, led *memLedger) *httptest.Server {
	t.Helper()
	orch := orchestrator.New(f.server(t, inner).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(newMux(orch, routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv
}

func TestStorePayments_FindingsAreScannedAndRecorded(t *testing.T) {
	inner, led, f := newFakeDetection(), newMemLedger(), &fpDetection{}
	inner.stores["acme"] = [2]string{"200", paymentsSnapshotBody("acme", paymentsJSON, fpTakenAt)}
	srv := paymentsServer(t, inner, f, led)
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
	if len(res.AgentsRun) != 9 || res.AgentsRun[8] != fpAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	got := map[string]bool{}
	for _, x := range res.Findings {
		if x.AgentID == fpAgent {
			got[x.EntityID] = true
		}
	}
	if len(got) != 2 || !got["shopify-order-5101"] || !got["shopify-order-5103"] {
		t.Fatalf("failed-payment findings %v (%s)", got, body)
	}
	if len(f.bodies) != 1 {
		t.Fatalf("failed-payments requests: %d", len(f.bodies))
	}
	var sent struct {
		ClientID string          `json:"client_id"`
		AsOf     string          `json:"as_of"`
		Payments json.RawMessage `json:"payments"`
	}
	if err := json.Unmarshal(f.bodies[0], &sent); err != nil || sent.ClientID != "acme" || sent.AsOf != fpTakenAt {
		t.Fatalf("request %s", f.bodies[0])
	}
	var want, gotB bytes.Buffer
	_ = json.Compact(&want, []byte(paymentsJSON))
	_ = json.Compact(&gotB, sent.Payments)
	if want.String() != gotB.String() {
		t.Fatalf("payments changed in transit:\n%s\n%s", want.String(), gotB.String())
	}
	fb := recorded(t, srv)
	want2 := map[string]bool{findingID("acme", fpAgent, "order", "shopify-order-5101", ""): true,
		findingID("acme", fpAgent, "order", "shopify-order-5103", ""): true}
	n := 0
	for _, x := range fb.Findings {
		if want2[x.FindingID] {
			n++
		}
	}
	if n != 2 {
		t.Fatalf("recorded failed-payment findings: %d", n)
	}
}

func TestStorePayments_WithoutPaymentsTheAgentDoesNotRun(t *testing.T) {
	for _, payments := range []string{"", "null"} {
		inner, led, f := newFakeDetection(), newMemLedger(), &fpDetection{}
		inner.stores["acme"] = [2]string{"200", paymentsSnapshotBody("acme", payments, fpTakenAt)}
		srv := paymentsServer(t, inner, f, led)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code != http.StatusOK {
			t.Fatalf("payments %q: scan = %d %s", payments, code, body)
		}
		var res struct {
			AgentsRun []string `json:"agents_run"`
		}
		if err := json.Unmarshal([]byte(body), &res); err != nil {
			t.Fatal(err)
		}
		if len(f.bodies) != 0 || len(res.AgentsRun) != 8 {
			t.Fatalf("payments %q: failed-payments ran: %d requests, %s", payments, len(f.bodies), body)
		}
	}
}

func TestStorePayments_MalformedPaymentsRefuseTheSnapshot(t *testing.T) {
	for name, body := range map[string]string{
		"object":       paymentsSnapshotBody("acme", `{"a":1}`, fpTakenAt),
		"no taken_at":  paymentsSnapshotBody("acme", paymentsJSON, ""),
		"naive time":   paymentsSnapshotBody("acme", paymentsJSON, "2026-10-24T12:00:00"),
		"too many":     paymentsSnapshotBody("acme", "["+strings.TrimSuffix(strings.Repeat("{},", 1001), ",")+"]", fpTakenAt),
		"string value": paymentsSnapshotBody("acme", `"x"`, fpTakenAt),
	} {
		inner, led, f := newFakeDetection(), newMemLedger(), &fpDetection{}
		inner.stores["acme"] = [2]string{"200", body}
		srv := paymentsServer(t, inner, f, led)
		code, _, out := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(f.bodies) != 0 {
			t.Fatalf("%s: scan = %d (%d requests) %s", name, code, len(f.bodies), out)
		}
		if n := len(led.snapshot()); n != 0 {
			t.Fatalf("%s: ledger entries written: %d", name, n)
		}
	}
}
