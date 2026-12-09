package main

// Lane N (docs/rr/shipping-and-fee-leaks.md): a store snapshot that carries
// shipping-fee records also runs shipping-fee-leaks-v1 on them, with the
// client's rules, through the real scan route. The agent's logic is
// detection-py's (tests/test_shipping_fee_leaks.py); here a fake answers the
// detect route, and what is checked is the wiring: the records and rules reach
// the route unchanged in one request, the findings pass the scan contract and
// are recorded, a malformed value refuses the snapshot, and a snapshot without
// records runs exactly as before.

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

const sfAgent = "shipping-fee-leaks-v1"

const shipFeeJSON = `[{"order_id":"shopify-order-5101","placed_at":"2026-10-20T05:00:00Z",` +
	`"financial_status":"paid","cancelled":false,"edited":false,"refunded_usd":"0.00","lines_complete":true,` +
	`"item_value_usd":"40.00","line_discounts_usd":"0.00","kept_item_value_usd":"40.00","units_ordered":1,` +
	`"units_kept":1,"shipping_complete":true,"shipping_lines":[{"code":"standard-ground","original_usd":"0.00",` +
	`"charged_usd":"0.00"}],"presentment_currency":"USD","total_shop_usd":"40.00","total_presentment":"40.00"}]`

const shipFeeRulesJSON = `{"paid_rate_floors":[{"code":"standard-ground","floor_usd":"7.99"}]}`

func shipFeeSnapshotBody(client, records, rules string) string {
	base := storeSnapshotBody(client, 2)
	cov := `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + sfAgent + `":{"covered":true,"why":"shipping lines read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	extra := ""
	if records != "" {
		extra += `,"shipping_fee":` + records
	}
	if rules != "" {
		extra += `,"shipping_fee_rules":` + rules
	}
	return strings.TrimSuffix(base, "}") + extra + `}`
}

// sfDetection fronts a fakeDetection: it answers the shipping-fee route itself
// (recording each body) with one finding, and proxies everything else.
type sfDetection struct {
	mu     sync.Mutex
	bodies [][]byte
}

func (f *sfDetection) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agents/shipping-fee-leaks/detect" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		f.bodies = append(f.bodies, raw)
		f.mu.Unlock()
		var req struct {
			ClientID    string           `json:"client_id"`
			ShippingFee []map[string]any `json:"shipping_fee"`
		}
		if err := json.Unmarshal(raw, &req); err != nil || len(req.ShippingFee) == 0 {
			unprocessable(w, "shipping_fee: not a list")
			return
		}
		out := []map[string]any{sfFinding(req.ClientID, req.ShippingFee[0]["order_id"].(string))}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"findings": out})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func sfFinding(client, orderID string) map[string]any {
	return map[string]any{
		"finding_id": findingID(client, sfAgent, "order", orderID, ""), "client_id": client, "agent_id": sfAgent,
		"leak_category": "shipping_fee_leak", "entity_type": "order", "entity_id": orderID, "period_label": nil,
		"customer_id": "not-collected", "cause_certainty": "named", "cause_description": "test shipping leak $7.99",
		"recoverable_value": map[string]any{"amount_usd": "7.99", "classification": "attributed", "confidence": "medium"},
		"evidence_class":    "ESTIMATED", "methodology_id": "ship_below_floor", "methodology": "test methodology",
		"detected_at": "2026-12-09T00:00:00Z",
	}
}

func shipFeeServer(t *testing.T, inner *fakeDetection, f *sfDetection, led *memLedger) *httptest.Server {
	t.Helper()
	orch := orchestrator.New(f.server(t, inner).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(newMux(orch, routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv
}

func compactJSON(t *testing.T, raw []byte) string {
	t.Helper()
	var b bytes.Buffer
	if err := json.Compact(&b, raw); err != nil {
		t.Fatalf("compact %s: %v", raw, err)
	}
	return b.String()
}

func TestStoreShippingFee_FindingsAreScannedAndRecorded(t *testing.T) {
	inner, led, f := newFakeDetection(), newMemLedger(), &sfDetection{}
	inner.stores["acme"] = [2]string{"200", shipFeeSnapshotBody("acme", shipFeeJSON, shipFeeRulesJSON)}
	srv := shipFeeServer(t, inner, f, led)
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
	if len(res.AgentsRun) != 9 || res.AgentsRun[8] != sfAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	n := 0
	for _, x := range res.Findings {
		if x.AgentID == sfAgent && x.EntityID == "shopify-order-5101" {
			n++
		}
	}
	if n != 1 || len(f.bodies) != 1 {
		t.Fatalf("shipping-fee findings %d, requests %d (%s)", n, len(f.bodies), body)
	}
	var sent struct {
		ClientID    string          `json:"client_id"`
		ShippingFee json.RawMessage `json:"shipping_fee"`
		Rules       json.RawMessage `json:"rules"`
	}
	if err := json.Unmarshal(f.bodies[0], &sent); err != nil || sent.ClientID != "acme" {
		t.Fatalf("request %s", f.bodies[0])
	}
	if compactJSON(t, sent.ShippingFee) != compactJSON(t, []byte(shipFeeJSON)) ||
		compactJSON(t, sent.Rules) != compactJSON(t, []byte(shipFeeRulesJSON)) {
		t.Fatalf("records or rules changed in transit: %s", f.bodies[0])
	}
	fb := recorded(t, srv)
	id := findingID("acme", sfAgent, "order", "shopify-order-5101", "")
	found := false
	for _, x := range fb.Findings {
		found = found || x.FindingID == id
	}
	if !found {
		t.Fatalf("shipping-fee finding not recorded")
	}
}

func TestStoreShippingFee_RulesAbsentAreNotSent(t *testing.T) {
	inner, led, f := newFakeDetection(), newMemLedger(), &sfDetection{}
	inner.stores["acme"] = [2]string{"200", shipFeeSnapshotBody("acme", shipFeeJSON, "null")}
	srv := shipFeeServer(t, inner, f, led)
	if code, _, body := scan(t, srv, "?client_id=acme"); code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	if len(f.bodies) != 1 || bytes.Contains(f.bodies[0], []byte(`"rules"`)) {
		t.Fatalf("request %q", f.bodies)
	}
}

func TestStoreShippingFee_WithoutRecordsTheAgentDoesNotRun(t *testing.T) {
	for _, records := range []string{"", "null"} {
		inner, led, f := newFakeDetection(), newMemLedger(), &sfDetection{}
		inner.stores["acme"] = [2]string{"200", shipFeeSnapshotBody("acme", records, shipFeeRulesJSON)}
		srv := shipFeeServer(t, inner, f, led)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code != http.StatusOK {
			t.Fatalf("records %q: scan = %d %s", records, code, body)
		}
		var res struct {
			AgentsRun []string `json:"agents_run"`
		}
		if err := json.Unmarshal([]byte(body), &res); err != nil {
			t.Fatal(err)
		}
		if len(f.bodies) != 0 || len(res.AgentsRun) != 8 {
			t.Fatalf("records %q: shipping-fee ran: %d requests, %s", records, len(f.bodies), body)
		}
	}
}

func TestStoreShippingFee_MalformedValuesRefuseTheSnapshot(t *testing.T) {
	for name, body := range map[string]string{
		"records object": shipFeeSnapshotBody("acme", `{"a":1}`, shipFeeRulesJSON),
		"records string": shipFeeSnapshotBody("acme", `"x"`, shipFeeRulesJSON),
		"too many":       shipFeeSnapshotBody("acme", "["+strings.TrimSuffix(strings.Repeat("{},", 1001), ",")+"]", ""),
		"rules list":     shipFeeSnapshotBody("acme", shipFeeJSON, `[1]`),
		"rules string":   shipFeeSnapshotBody("acme", shipFeeJSON, `"x"`),
	} {
		inner, led, f := newFakeDetection(), newMemLedger(), &sfDetection{}
		inner.stores["acme"] = [2]string{"200", body}
		srv := shipFeeServer(t, inner, f, led)
		code, _, out := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(f.bodies) != 0 {
			t.Fatalf("%s: scan = %d (%d requests) %s", name, code, len(f.bodies), out)
		}
		if n := len(led.snapshot()); n != 0 {
			t.Fatalf("%s: ledger entries written: %d", name, n)
		}
	}
}
