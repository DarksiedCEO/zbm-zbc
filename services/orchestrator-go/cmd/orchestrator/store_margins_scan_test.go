package main

// Lane R (docs/rr/margin-leaks.md): a store snapshot that carries margin
// records also runs margin-leaks-v1 on them, through the real scan route. The
// agent's logic is detection-py's (tests/test_margin_leaks.py); here a fake
// answers the detect route, and what is checked is the wiring: the records
// reach the route unchanged in one request, the findings (product_variant and
// order entities) pass the scan contract and are recorded, a malformed margins
// value refuses the snapshot with nothing written, and a snapshot without
// margins runs exactly as before.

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

const mrAgent = "margin-leaks-v1"

const marginsJSON = `{"variants":[{"variant_id":"shopify-variant-9001","product_id":"shopify-product-8001",` +
	`"available_for_sale":true,"price_usd":"10.00","compare_at_price_usd":null,"unit_cost_usd":"12.00"}],` +
	`"order_lines":[{"order_id":"shopify-order-5002","line_position":0,"variant_id":"shopify-variant-9001",` +
	`"units":3,"unit_price_usd":"10.00","line_discount_usd":"0.00","unit_cost_usd":"12.00",` +
	`"order_discount_not_counted":false}]}`

func marginsSnapshotBody(client, margins string) string {
	base := storeSnapshotBody(client, 2)
	cov := `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + mrAgent + `":{"covered":true,"why":"variants and costs read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	if margins == "" {
		return base
	}
	return strings.TrimSuffix(base, "}") + `,"margins":` + margins + `}`
}

// mrDetection fronts a fakeDetection: it answers the margin-leaks route itself
// (recording each body) and proxies everything else.
type mrDetection struct {
	mu     sync.Mutex
	bodies [][]byte
}

func (f *mrDetection) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agents/margin-leaks/detect" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		f.bodies = append(f.bodies, raw)
		f.mu.Unlock()
		var req struct {
			ClientID string `json:"client_id"`
			Margins  struct {
				Variants   []map[string]any `json:"variants"`
				OrderLines []map[string]any `json:"order_lines"`
			} `json:"margins"`
		}
		if err := json.Unmarshal(raw, &req); err != nil {
			unprocessable(w, "margins: not an object")
			return
		}
		out := []map[string]any{}
		for _, v := range req.Margins.Variants {
			out = append(out, mrFinding(req.ClientID, "product_variant", v["variant_id"].(string), nil))
		}
		for _, li := range req.Margins.OrderLines {
			out = append(out, mrFinding(req.ClientID, "order", li["order_id"].(string), map[string]any{
				"amount_usd": "6.00", "classification": "attributed", "confidence": "low"}))
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"findings": out})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func mrFinding(client, etype, entity string, value map[string]any) map[string]any {
	ev, method, cause := "UNKNOWN", "margin_below_cost", "test variant below cost"
	if value != nil {
		ev, method, cause = "ESTIMATED", "margin_line_below_cost", "test line, est. $6.00 below cost"
	}
	return map[string]any{
		"finding_id": findingID(client, mrAgent, etype, entity, ""), "client_id": client, "agent_id": mrAgent,
		"leak_category": "margin_leak", "entity_type": etype, "entity_id": entity, "period_label": nil,
		"customer_id": "not-collected", "cause_certainty": "named", "cause_description": cause,
		"recoverable_value": value, "evidence_class": ev, "methodology_id": method,
		"methodology": "test methodology", "detected_at": "2026-12-09T00:00:00Z",
	}
}

func marginsServer(t *testing.T, inner *fakeDetection, f *mrDetection, led *memLedger) *httptest.Server {
	t.Helper()
	orch := orchestrator.New(f.server(t, inner).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(newMux(orch, routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv
}

func TestStoreMargins_FindingsAreScannedAndRecorded(t *testing.T) {
	inner, led, f := newFakeDetection(), newMemLedger(), &mrDetection{}
	inner.stores["acme"] = [2]string{"200", marginsSnapshotBody("acme", marginsJSON)}
	srv := marginsServer(t, inner, f, led)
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
	if len(res.AgentsRun) != 9 || res.AgentsRun[8] != mrAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	got := map[string]string{}
	for _, x := range res.Findings {
		if x.AgentID == mrAgent {
			got[x.EntityID] = x.EntityType
		}
	}
	if len(got) != 2 || got["shopify-variant-9001"] != "product_variant" || got["shopify-order-5002"] != "order" {
		t.Fatalf("margin findings %v (%s)", got, body)
	}
	if len(f.bodies) != 1 {
		t.Fatalf("margin-leaks requests: %d", len(f.bodies))
	}
	var sent struct {
		ClientID string          `json:"client_id"`
		Margins  json.RawMessage `json:"margins"`
	}
	if err := json.Unmarshal(f.bodies[0], &sent); err != nil || sent.ClientID != "acme" {
		t.Fatalf("request %s", f.bodies[0])
	}
	var want, gotB bytes.Buffer
	_ = json.Compact(&want, []byte(marginsJSON))
	_ = json.Compact(&gotB, sent.Margins)
	if want.String() != gotB.String() {
		t.Fatalf("margins changed in transit:\n%s\n%s", want.String(), gotB.String())
	}
	fb := recorded(t, srv)
	want2 := map[string]bool{findingID("acme", mrAgent, "product_variant", "shopify-variant-9001", ""): true,
		findingID("acme", mrAgent, "order", "shopify-order-5002", ""): true}
	n := 0
	for _, x := range fb.Findings {
		if want2[x.FindingID] {
			n++
		}
	}
	if n != 2 {
		t.Fatalf("recorded margin findings: %d", n)
	}
}

func TestStoreMargins_WithoutMarginsTheAgentDoesNotRun(t *testing.T) {
	for _, margins := range []string{"", "null"} {
		inner, led, f := newFakeDetection(), newMemLedger(), &mrDetection{}
		inner.stores["acme"] = [2]string{"200", marginsSnapshotBody("acme", margins)}
		srv := marginsServer(t, inner, f, led)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code != http.StatusOK {
			t.Fatalf("margins %q: scan = %d %s", margins, code, body)
		}
		var res struct {
			AgentsRun []string `json:"agents_run"`
		}
		if err := json.Unmarshal([]byte(body), &res); err != nil {
			t.Fatal(err)
		}
		if len(f.bodies) != 0 || len(res.AgentsRun) != 8 {
			t.Fatalf("margins %q: margin-leaks ran: %d requests, %s", margins, len(f.bodies), body)
		}
	}
}

func TestStoreMargins_MalformedMarginsRefuseTheSnapshot(t *testing.T) {
	for name, body := range map[string]string{
		"list":         marginsSnapshotBody("acme", `[{"a":1}]`),
		"string value": marginsSnapshotBody("acme", `"x"`),
		"number":       marginsSnapshotBody("acme", `1`),
	} {
		inner, led, f := newFakeDetection(), newMemLedger(), &mrDetection{}
		inner.stores["acme"] = [2]string{"200", body}
		srv := marginsServer(t, inner, f, led)
		code, _, out := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(f.bodies) != 0 {
			t.Fatalf("%s: scan = %d (%d requests) %s", name, code, len(f.bodies), out)
		}
		if n := len(led.snapshot()); n != 0 {
			t.Fatalf("%s: ledger entries written: %d", name, n)
		}
	}
}
