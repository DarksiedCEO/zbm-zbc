package main

// Lane S (docs/rr/inventory-leaks.md): a store snapshot that carries
// inventory records also runs inventory-leaks-v1 on them, through the real
// scan route. The agent's logic is detection-py's
// (tests/test_inventory_leaks.py); here a fake answers the detect route, and
// what is checked is the wiring: the records reach the route unchanged in one
// request, the findings (product_variant entities, no dollar figure) pass the
// scan contract and are recorded, a malformed inventory value refuses the
// snapshot with nothing written, and a snapshot without inventory runs exactly
// as before.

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

const invAgent = "inventory-leaks-v1"

const inventoryJSON = `{"variants":[{"variant_id":"shopify-variant-9002","product_id":"shopify-product-8002",` +
	`"on_sale_online":true,"available_for_sale":false,"policy":"DENY","available":-3,"incoming":0,` +
	`"in_collection":false,"orders_in_window":2,"units_in_window":5,` +
	`"order_ids":["shopify-order-5002","shopify-order-5003"]},` +
	`{"variant_id":"shopify-variant-9004","product_id":"shopify-product-8004","on_sale_online":true,` +
	`"available_for_sale":true,"policy":"CONTINUE","available":4,"incoming":0,"in_collection":false,` +
	`"orders_in_window":0,"units_in_window":0,"order_ids":[]}]}`

func inventorySnapshotBody(client, inventory string) string {
	base := storeSnapshotBody(client, 2)
	cov := `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + invAgent + `":{"covered":true,"why":"variants and stock read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	if inventory == "" {
		return base
	}
	return strings.TrimSuffix(base, "}") + `,"inventory":` + inventory + `}`
}

// invDetection fronts a fakeDetection: it answers the inventory-leaks route itself
// (recording each body) and proxies everything else.
type invDetection struct {
	mu     sync.Mutex
	bodies [][]byte
}

func (f *invDetection) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agents/inventory-leaks/detect" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		f.mu.Lock()
		f.bodies = append(f.bodies, raw)
		f.mu.Unlock()
		var req struct {
			ClientID  string `json:"client_id"`
			Inventory struct {
				Variants []map[string]any `json:"variants"`
			} `json:"inventory"`
		}
		if err := json.Unmarshal(raw, &req); err != nil {
			unprocessable(w, "inventory: not an object")
			return
		}
		out := []map[string]any{}
		for _, v := range req.Inventory.Variants {
			out = append(out, invFinding(req.ClientID, v["variant_id"].(string)))
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"findings": out})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func invFinding(client, entity string) map[string]any {
	return map[string]any{
		"finding_id": findingID(client, invAgent, "product_variant", entity, ""), "client_id": client,
		"agent_id": invAgent, "leak_category": "inventory_leak", "entity_type": "product_variant",
		"entity_id": entity, "period_label": nil, "customer_id": "not-collected", "cause_certainty": "named",
		"cause_description": "test variant oversold", "recoverable_value": nil, "evidence_class": "UNKNOWN",
		"methodology_id": "inv_oversold", "methodology": "test methodology", "detected_at": "2026-12-09T00:00:00Z",
	}
}

func inventoryServer(t *testing.T, inner *fakeDetection, f *invDetection, led *memLedger) *httptest.Server {
	t.Helper()
	orch := orchestrator.New(f.server(t, inner).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(newMux(orch, routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv
}

func TestStoreInventory_FindingsAreScannedAndRecorded(t *testing.T) {
	inner, led, f := newFakeDetection(), newMemLedger(), &invDetection{}
	inner.stores["acme"] = [2]string{"200", inventorySnapshotBody("acme", inventoryJSON)}
	srv := inventoryServer(t, inner, f, led)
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
	if len(res.AgentsRun) != 9 || res.AgentsRun[8] != invAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	got := map[string]string{}
	for _, x := range res.Findings {
		if x.AgentID == invAgent {
			got[x.EntityID] = x.EntityType
		}
	}
	if len(got) != 2 || got["shopify-variant-9002"] != "product_variant" || got["shopify-variant-9004"] != "product_variant" {
		t.Fatalf("inventory findings %v (%s)", got, body)
	}
	if len(f.bodies) != 1 {
		t.Fatalf("inventory-leaks requests: %d", len(f.bodies))
	}
	var sent struct {
		ClientID  string          `json:"client_id"`
		Inventory json.RawMessage `json:"inventory"`
	}
	if err := json.Unmarshal(f.bodies[0], &sent); err != nil || sent.ClientID != "acme" {
		t.Fatalf("request %s", f.bodies[0])
	}
	var want, gotB bytes.Buffer
	_ = json.Compact(&want, []byte(inventoryJSON))
	_ = json.Compact(&gotB, sent.Inventory)
	if want.String() != gotB.String() {
		t.Fatalf("inventory changed in transit:\n%s\n%s", want.String(), gotB.String())
	}
	fb := recorded(t, srv)
	want2 := map[string]bool{findingID("acme", invAgent, "product_variant", "shopify-variant-9002", ""): true,
		findingID("acme", invAgent, "product_variant", "shopify-variant-9004", ""): true}
	n := 0
	for _, x := range fb.Findings {
		if want2[x.FindingID] {
			n++
		}
	}
	if n != 2 {
		t.Fatalf("recorded inventory findings: %d", n)
	}
}

func TestStoreInventory_WithoutInventoryTheAgentDoesNotRun(t *testing.T) {
	for _, inventory := range []string{"", "null"} {
		inner, led, f := newFakeDetection(), newMemLedger(), &invDetection{}
		inner.stores["acme"] = [2]string{"200", inventorySnapshotBody("acme", inventory)}
		srv := inventoryServer(t, inner, f, led)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code != http.StatusOK {
			t.Fatalf("inventory %q: scan = %d %s", inventory, code, body)
		}
		var res struct {
			AgentsRun []string `json:"agents_run"`
		}
		if err := json.Unmarshal([]byte(body), &res); err != nil {
			t.Fatal(err)
		}
		if len(f.bodies) != 0 || len(res.AgentsRun) != 8 {
			t.Fatalf("inventory %q: inventory-leaks ran: %d requests, %s", inventory, len(f.bodies), body)
		}
	}
}

func TestStoreInventory_MalformedInventoryRefusesTheSnapshot(t *testing.T) {
	for name, body := range map[string]string{
		"list":         inventorySnapshotBody("acme", `[{"a":1}]`),
		"string value": inventorySnapshotBody("acme", `"x"`),
		"number":       inventorySnapshotBody("acme", `1`),
	} {
		inner, led, f := newFakeDetection(), newMemLedger(), &invDetection{}
		inner.stores["acme"] = [2]string{"200", body}
		srv := inventoryServer(t, inner, f, led)
		code, _, out := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(f.bodies) != 0 {
			t.Fatalf("%s: scan = %d (%d requests) %s", name, code, len(f.bodies), out)
		}
		if n := len(led.snapshot()); n != 0 {
			t.Fatalf("%s: ledger entries written: %d", name, n)
		}
	}
}
