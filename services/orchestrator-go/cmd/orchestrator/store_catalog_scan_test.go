package main

// Lane A (docs/rr/broken-store-flows.md): a store snapshot that carries a
// catalog also runs broken-store-flows-v1 on it, through the real scan route.
// The agent's logic is detection-py's (tests/test_broken_store_flows.py);
// here a fake answers the detect route, and what is checked is the wiring:
// the catalog reaches the route unchanged and in one request, the findings
// (entity types product / product_variant / menu_item) pass the scan contract
// and are recorded, and a snapshot without a catalog runs exactly as before.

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

const bsfAgent = "broken-store-flows-v1"

const catalogJSON = `{"products_complete":true,"collections_complete":true,"menus_complete":true,` +
	`"products":[{"product_id":"shopify-product-1002","handle":"summer-hat","status":"ACTIVE",` +
	`"online_store_published":true,"variants_complete":true,"variants":[{"variant_id":"shopify-variant-2003",` +
	`"available_for_sale":false,"price_usd":"30.00","inventory_policy":"DENY"}]}],"collections":[],` +
	`"menu_items":[{"menu_item_id":"shopify-menu-item-4006","menu_handle":"main-menu","title":"Limited Drop",` +
	`"type":"PRODUCT","depth":1,"target_id":"shopify-product-9999"}]}`

func catalogSnapshotBody(client, catalog string) string {
	base := storeSnapshotBody(client, 2)
	cov := `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + bsfAgent + `":{"covered":true,"why":"catalog read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	if catalog == "" {
		return base
	}
	return strings.TrimSuffix(base, "}") + `,"catalog":` + catalog + `}`
}

// bsfDetection fronts a fakeDetection: it answers the broken-store-flows
// route itself (recording each body) and proxies everything else.
type bsfDetection struct {
	mu     sync.Mutex
	bodies [][]byte
	answer func(client string) []map[string]any
}

func (b *bsfDetection) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agents/broken-store-flows/detect" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		b.mu.Lock()
		b.bodies = append(b.bodies, raw)
		b.mu.Unlock()
		var req struct {
			ClientID string          `json:"client_id"`
			Catalog  json.RawMessage `json:"catalog"`
		}
		if err := json.Unmarshal(raw, &req); err != nil || len(req.Catalog) == 0 || req.Catalog[0] != '{' {
			unprocessable(w, "catalog: not an object")
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"findings": b.answer(req.ClientID)})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func bsfFinding(client, etype, eid, method string) map[string]any {
	return map[string]any{
		"finding_id": findingID(client, bsfAgent, etype, eid, ""), "client_id": client, "agent_id": bsfAgent,
		"leak_category": "broken_store_flow", "entity_type": etype, "entity_id": eid, "period_label": nil,
		"customer_id": client, "cause_certainty": "named", "cause_description": "test broken flow",
		"recoverable_value": nil, "evidence_class": "UNKNOWN", "methodology_id": method,
		"methodology": "test methodology", "detected_at": "2026-12-08T00:00:00Z",
	}
}

func catalogServer(t *testing.T, inner *fakeDetection, b *bsfDetection, led *memLedger) *httptest.Server {
	t.Helper()
	orch := orchestrator.New(b.server(t, inner).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(newMux(orch, routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv
}

func TestStoreCatalog_FindingsAreScannedAndRecorded(t *testing.T) {
	inner, led := newFakeDetection(), newMemLedger()
	inner.stores["acme"] = [2]string{"200", catalogSnapshotBody("acme", catalogJSON)}
	b := &bsfDetection{answer: func(c string) []map[string]any {
		return []map[string]any{
			bsfFinding(c, "menu_item", "shopify-menu-item-4006", "bsf_dead_menu_link"),
			bsfFinding(c, "product", "shopify-product-1002", "bsf_unbuyable_product"),
			bsfFinding(c, "product_variant", "shopify-variant-2005", "bsf_zero_price_variant"),
		}
	}}
	srv := catalogServer(t, inner, b, led)
	code, _, body := scan(t, srv, "?client_id=acme")
	if code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	var res struct {
		AgentsRun []string `json:"agents_run"`
		Findings  []struct {
			AgentID    string `json:"agent_id"`
			EntityType string `json:"entity_type"`
		} `json:"findings"`
	}
	if err := json.Unmarshal([]byte(body), &res); err != nil {
		t.Fatal(err)
	}
	if len(res.AgentsRun) != 9 || res.AgentsRun[8] != bsfAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	types := map[string]bool{}
	for _, f := range res.Findings {
		if f.AgentID == bsfAgent {
			types[f.EntityType] = true
		}
	}
	if len(types) != 3 || !types["menu_item"] || !types["product"] || !types["product_variant"] {
		t.Fatalf("broken-flow findings by entity type: %v (%s)", types, body)
	}
	// one request, the catalog passed through byte-for-byte
	if len(b.bodies) != 1 {
		t.Fatalf("broken-store-flows requests: %d", len(b.bodies))
	}
	var sent struct {
		ClientID string          `json:"client_id"`
		Catalog  json.RawMessage `json:"catalog"`
	}
	if err := json.Unmarshal(b.bodies[0], &sent); err != nil || sent.ClientID != "acme" {
		t.Fatalf("request %s", b.bodies[0])
	}
	var want, got bytes.Buffer
	_ = json.Compact(&want, []byte(catalogJSON))
	_ = json.Compact(&got, sent.Catalog)
	if want.String() != got.String() {
		t.Fatalf("catalog changed in transit:\n%s\n%s", got.String(), want.String())
	}
	if s := startedSummary(t, led); !strings.HasSuffix(s, " agents=2") {
		t.Fatalf("started record %q: want the two covered agents", s)
	}
	fb := recorded(t, srv)
	n := 0
	for _, f := range fb.Findings {
		for _, id := range []string{
			findingID("acme", bsfAgent, "menu_item", "shopify-menu-item-4006", ""),
			findingID("acme", bsfAgent, "product", "shopify-product-1002", ""),
			findingID("acme", bsfAgent, "product_variant", "shopify-variant-2005", ""),
		} {
			if f.FindingID == id {
				n++
			}
		}
	}
	if n != 3 {
		t.Fatalf("recorded broken-flow findings: %d", n)
	}
}

func TestStoreCatalog_CleanCatalogIsAZeroFindingScan(t *testing.T) {
	inner, led := newFakeDetection(), newMemLedger()
	inner.stores["acme"] = [2]string{"200", catalogSnapshotBody("acme", catalogJSON)}
	b := &bsfDetection{answer: func(string) []map[string]any { return []map[string]any{} }}
	srv := catalogServer(t, inner, b, led)
	code, _, body := scan(t, srv, "?client_id=acme")
	if code != http.StatusOK || !strings.Contains(body, `"findings":[]`) {
		t.Fatalf("scan = %d %s", code, body)
	}
	if len(b.bodies) != 1 {
		t.Fatalf("broken-store-flows requests: %d", len(b.bodies))
	}
}

func TestStoreCatalog_NoCatalogMeansTheAgentDoesNotRun(t *testing.T) {
	for name, catalog := range map[string]string{"absent": "", "null": "null"} {
		inner, led := newFakeDetection(), newMemLedger()
		inner.stores["acme"] = [2]string{"200", catalogSnapshotBody("acme", catalog)}
		b := &bsfDetection{answer: func(string) []map[string]any { t.Fatal("agent ran"); return nil }}
		srv := catalogServer(t, inner, b, led)
		code, _, body := scan(t, srv, "?client_id=acme")
		var res struct {
			AgentsRun []string `json:"agents_run"`
		}
		_ = json.Unmarshal([]byte(body), &res)
		if code != http.StatusOK || len(res.AgentsRun) != 8 || strings.Contains(strings.Join(res.AgentsRun, ","), bsfAgent) {
			t.Fatalf("%s: scan = %d %s", name, code, body)
		}
		if len(b.bodies) != 0 {
			t.Fatalf("%s: broken-store-flows requests: %d", name, len(b.bodies))
		}
	}
	// the fixture tenant never runs it either
	inner, led := twoLeakDetection(), newMemLedger()
	b := &bsfDetection{answer: func(string) []map[string]any { t.Fatal("agent ran"); return nil }}
	srv := catalogServer(t, inner, b, led)
	if code, _, body := scan(t, srv, ""); code != http.StatusOK || strings.Contains(body, bsfAgent) {
		t.Fatalf("fixture scan = %d %s", code, body)
	}
}

func TestStoreCatalog_NonObjectCatalogFailsTheScanWithNothingWritten(t *testing.T) {
	for _, catalog := range []string{`[]`, `"x"`, `1`} {
		inner, led := newFakeDetection(), newMemLedger()
		inner.stores["acme"] = [2]string{"200", catalogSnapshotBody("acme", catalog)}
		b := &bsfDetection{answer: func(string) []map[string]any { return nil }}
		srv := catalogServer(t, inner, b, led)
		if code, _, body := scan(t, srv, "?client_id=acme"); code != http.StatusBadGateway {
			t.Fatalf("catalog %s: scan = %d %s", catalog, code, body)
		}
		if n := len(led.snapshot()); n != 0 {
			t.Fatalf("catalog %s: ledger entries written: %d", catalog, n)
		}
	}
}

func TestStoreCatalog_ABrokenFlowFindingForAnotherTenantFailsTheScan(t *testing.T) {
	inner, led := newFakeDetection(), newMemLedger()
	inner.stores["acme"] = [2]string{"200", catalogSnapshotBody("acme", catalogJSON)}
	b := &bsfDetection{answer: func(string) []map[string]any {
		return []map[string]any{bsfFinding("bravo", "product", "shopify-product-1002", "bsf_unbuyable_product")}
	}}
	srv := catalogServer(t, inner, b, led)
	if code, _, body := scan(t, srv, "?client_id=acme"); code != http.StatusBadGateway {
		t.Fatalf("scan = %d %s", code, body)
	}
	if n := len(led.snapshot()); n != 0 {
		t.Fatalf("ledger entries written: %d", n)
	}
}
