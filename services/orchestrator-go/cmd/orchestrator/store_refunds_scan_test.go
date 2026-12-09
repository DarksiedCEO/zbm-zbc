package main

// Lane J (docs/rr/refund-anomalies.md): a store snapshot that carries refund
// records also runs refund-anomalies-v1 on them, through the real scan route.
// The agent's logic is detection-py's (tests/test_refund_anomalies.py); here
// a fake answers the detect route, and what is checked is the wiring: the
// records reach the route unchanged in one request, the findings (order, sku
// and discount_code entities) pass the scan contract and are recorded, a
// malformed refunds value refuses the snapshot, and a snapshot without
// refunds runs exactly as before.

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

const raAgent = "refund-anomalies-v1"

const refundsJSON = `[{"order_id":"shopify-order-5151","placed_at":"2026-10-18T05:00:00Z",` +
	`"financial_status":"refunded","cancelled":false,"edited":false,"refunded_usd":"140.00",` +
	`"lines_complete":true,"lines":[{"sku":"GIFT-BOX","quantity":1,"current_quantity":0,` +
	`"unit_price_usd":"40.00"}],"codes_complete":true,"codes":[]},` +
	`{"order_id":"shopify-order-5126","placed_at":"2026-10-19T05:00:00Z","financial_status":"paid",` +
	`"cancelled":false,"edited":false,"refunded_usd":"0.00","lines_complete":true,"lines":[{"sku":"SOCK-3",` +
	`"quantity":4,"current_quantity":4,"unit_price_usd":"5.00"}],"codes_complete":true,"codes":["SPRING50"]}]`

func refundsSnapshotBody(client, refunds string) string {
	base := storeSnapshotBody(client, 2)
	cov := `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + raAgent + `":{"covered":true,"why":"refund records read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	if refunds == "" {
		return base
	}
	return strings.TrimSuffix(base, "}") + `,"refunds":` + refunds + `}`
}

// raDetection fronts a fakeDetection: it answers the refund-anomalies route
// itself (recording each body) with one finding per entity kind, and proxies
// everything else.
type raDetection struct {
	mu     sync.Mutex
	bodies [][]byte
}

func (f *raDetection) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agents/refund-anomalies/detect" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		f.bodies = append(f.bodies, raw)
		f.mu.Unlock()
		var req struct {
			ClientID string           `json:"client_id"`
			Refunds  []map[string]any `json:"refunds"`
		}
		if err := json.Unmarshal(raw, &req); err != nil {
			unprocessable(w, "refunds: not a list")
			return
		}
		out := []map[string]any{
			raFinding(req.ClientID, "order", req.Refunds[0]["order_id"].(string), "50.00"),
			raFinding(req.ClientID, "sku", "LAMP-9", "619.15"),
			raFinding(req.ClientID, "discount_code", "spring50", ""),
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"findings": out})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func raFinding(client, entityType, entityID, amount string) map[string]any {
	f := map[string]any{
		"finding_id": findingID(client, raAgent, entityType, entityID, ""), "client_id": client, "agent_id": raAgent,
		"leak_category": "refund_anomaly", "entity_type": entityType, "entity_id": entityID, "period_label": nil,
		"customer_id": "not-collected", "cause_certainty": "uncertain", "cause_description": "test refund anomaly",
		"recoverable_value": nil, "evidence_class": "UNKNOWN", "methodology_id": "refund_code_rate",
		"methodology": "test methodology", "detected_at": "2026-12-08T00:00:00Z",
	}
	if amount != "" {
		f["cause_description"] = "test refund anomaly $" + amount
		f["recoverable_value"] = map[string]any{"amount_usd": amount, "classification": "attributed", "confidence": "low"}
		f["evidence_class"] = "ESTIMATED"
		f["methodology_id"] = "refund_over_items"
	}
	return f
}

func refundsServer(t *testing.T, inner *fakeDetection, f *raDetection, led *memLedger) *httptest.Server {
	t.Helper()
	orch := orchestrator.New(f.server(t, inner).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(newMux(orch, routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv
}

func TestStoreRefunds_FindingsAreScannedAndRecorded(t *testing.T) {
	inner, led, f := newFakeDetection(), newMemLedger(), &raDetection{}
	inner.stores["acme"] = [2]string{"200", refundsSnapshotBody("acme", refundsJSON)}
	srv := refundsServer(t, inner, f, led)
	code, _, body := scan(t, srv, "?client_id=acme")
	if code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	var res struct {
		AgentsRun []string `json:"agents_run"`
		Findings  []struct {
			AgentID    string `json:"agent_id"`
			EntityType string `json:"entity_type"`
			EntityID   string `json:"entity_id"`
		} `json:"findings"`
	}
	if err := json.Unmarshal([]byte(body), &res); err != nil {
		t.Fatal(err)
	}
	if len(res.AgentsRun) != 9 || res.AgentsRun[8] != raAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	got := map[string]string{}
	for _, x := range res.Findings {
		if x.AgentID == raAgent {
			got[x.EntityType] = x.EntityID
		}
	}
	want := map[string]string{"order": "shopify-order-5151", "sku": "LAMP-9", "discount_code": "spring50"}
	if len(got) != 3 || got["order"] != want["order"] || got["sku"] != want["sku"] || got["discount_code"] != want["discount_code"] {
		t.Fatalf("refund findings %v (%s)", got, body)
	}
	if len(f.bodies) != 1 {
		t.Fatalf("refund-anomalies requests: %d", len(f.bodies))
	}
	var sent struct {
		ClientID string          `json:"client_id"`
		Refunds  json.RawMessage `json:"refunds"`
	}
	if err := json.Unmarshal(f.bodies[0], &sent); err != nil || sent.ClientID != "acme" {
		t.Fatalf("request %s", f.bodies[0])
	}
	var wantB, gotB bytes.Buffer
	_ = json.Compact(&wantB, []byte(refundsJSON))
	_ = json.Compact(&gotB, sent.Refunds)
	if wantB.String() != gotB.String() {
		t.Fatalf("refunds changed in transit:\n%s\n%s", wantB.String(), gotB.String())
	}
	fb := recorded(t, srv)
	ids := map[string]bool{}
	for et, id := range want {
		ids[findingID("acme", raAgent, et, id, "")] = true
	}
	n := 0
	for _, x := range fb.Findings {
		if ids[x.FindingID] {
			n++
		}
	}
	if n != 3 {
		t.Fatalf("recorded refund findings: %d", n)
	}
}

func TestStoreRefunds_WithoutRefundsTheAgentDoesNotRun(t *testing.T) {
	for _, refunds := range []string{"", "null"} {
		inner, led, f := newFakeDetection(), newMemLedger(), &raDetection{}
		inner.stores["acme"] = [2]string{"200", refundsSnapshotBody("acme", refunds)}
		srv := refundsServer(t, inner, f, led)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code != http.StatusOK {
			t.Fatalf("refunds %q: scan = %d %s", refunds, code, body)
		}
		var res struct {
			AgentsRun []string `json:"agents_run"`
		}
		if err := json.Unmarshal([]byte(body), &res); err != nil {
			t.Fatal(err)
		}
		if len(f.bodies) != 0 || len(res.AgentsRun) != 8 {
			t.Fatalf("refunds %q: refund-anomalies ran: %d requests, %s", refunds, len(f.bodies), body)
		}
	}
}

func TestStoreRefunds_MalformedRefundsRefuseTheSnapshot(t *testing.T) {
	for name, body := range map[string]string{
		"object":       refundsSnapshotBody("acme", `{"a":1}`),
		"too many":     refundsSnapshotBody("acme", "["+strings.TrimSuffix(strings.Repeat("{},", 1001), ",")+"]"),
		"string value": refundsSnapshotBody("acme", `"x"`),
	} {
		inner, led, f := newFakeDetection(), newMemLedger(), &raDetection{}
		inner.stores["acme"] = [2]string{"200", body}
		srv := refundsServer(t, inner, f, led)
		code, _, out := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(f.bodies) != 0 {
			t.Fatalf("%s: scan = %d (%d requests) %s", name, code, len(f.bodies), out)
		}
		if n := len(led.snapshot()); n != 0 {
			t.Fatalf("%s: ledger entries written: %d", name, n)
		}
	}
}
