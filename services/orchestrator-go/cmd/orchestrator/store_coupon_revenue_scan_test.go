package main

// Integration-8: the two checks detection-py fed but no scan ever ran, coupon-leaks-v1 (docs/rr/coupon-leaks.md) and
// revenue-anomalies-v1 (docs/rr/revenue-anomalies.md), run through the real scan route. A fake answers the two detect
// routes; what is checked is the wiring. The checks themselves are detection-py's.

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"reflect"
	"strings"
	"sync"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

const (
	clAgent        = "coupon-leaks-v1"
	rvAgent        = "revenue-anomalies-v1"
	clPath         = "/agents/coupon-leaks/detect"
	rvPath         = "/agents/revenue-anomalies/detect"
	couponUsesJSON = `[{"order_id":"shopify-order-5001","code":"SAVE10","placed_at":"2026-10-20T12:00:00Z","sole_code_discount_usd":"10.00"}]`
	revenueJSON    = `[{"order_id":"shopify-order-5001","placed_at":"2026-10-20T12:00:00Z","status":"counted","merchandise_gross_usd":"90.00","discounts_usd":"10.00"}]`
	revenueFacts   = `{"complete_from":"2026-08-25T12:00:00+00:00","store_timezone":"America/Los_Angeles","orders_recorded":1}`
)

// crSnap builds a snapshot; an empty part is left out.
type crSnap struct {
	uses, orders, facts, takenAt string
	clCovered, rvCovered         string // "true", "false" or "" (not listed)
}

func fullCR() crSnap {
	return crSnap{couponUsesJSON, revenueJSON, revenueFacts, fpTakenAt, "true", "true"}
}

func (s crSnap) body(client string) string {
	agents := `"discount-misuse-v1":{"covered":true,"why":"x"}`
	if s.clCovered != "" {
		agents += `,"` + clAgent + `":{"covered":` + s.clCovered + `,"why":"codes"}`
	}
	if s.rvCovered != "" {
		agents += `,"` + rvAgent + `":{"covered":` + s.rvCovered + `,"why":"days"}`
	}
	cov := `"coverage":{"data_source":"shopify"`
	if s.takenAt != "" {
		cov += `,"taken_at":"` + s.takenAt + `"`
	}
	if s.facts != "" {
		cov += `,"revenue":` + s.facts
	}
	cov += `,"agents":{` + agents + `}}`
	base := strings.Replace(storeSnapshotBody(client, 2),
		`"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	base = strings.TrimSuffix(base, "}")
	if s.uses != "" {
		base += `,"coupon_uses":` + s.uses
	}
	if s.orders != "" {
		base += `,"revenue_orders":` + s.orders
	}
	return base + "}"
}

type crDetection struct {
	mu     sync.Mutex
	bodies map[string][][]byte
	answer func(path, client string) (int, any)
}

func crFinding(path, client string) map[string]any {
	f := map[string]any{"client_id": client, "customer_id": "not-collected", "cause_certainty": "uncertain",
		"cause_description": "test", "recoverable_value": nil, "evidence_class": "UNKNOWN", "methodology": "test",
		"detected_at": "2026-12-08T00:00:00Z", "period_label": "2026-10-20"}
	if path == clPath {
		f["agent_id"], f["leak_category"], f["entity_type"], f["entity_id"] = clAgent, "coupon_leak", "discount_code", "SAVE10"
		f["methodology_id"] = "coupon_surge_no_figure"
	} else {
		f["agent_id"], f["leak_category"], f["entity_type"], f["entity_id"] = rvAgent, "revenue_anomaly", "platform", "store"
		f["methodology_id"] = "revenue_day_robust_z"
	}
	f["finding_id"] = findingID(client, f["agent_id"].(string), f["entity_type"].(string), f["entity_id"].(string), "2026-10-20")
	return f
}

func crServer(t *testing.T, snapshot string, answer func(path, client string) (int, any)) (*httptest.Server, *crDetection, *memLedger) {
	t.Helper()
	inner, led := newFakeDetection(), newMemLedger()
	inner.stores["acme"] = [2]string{"200", snapshot}
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	d := &crDetection{bodies: map[string][][]byte{}, answer: answer}
	det := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != clPath && r.URL.Path != rvPath {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		d.mu.Lock()
		d.bodies[r.URL.Path] = append(d.bodies[r.URL.Path], raw)
		d.mu.Unlock()
		status, out := http.StatusOK, any(map[string]any{"findings": []any{crFinding(r.URL.Path, "acme")}})
		if d.answer != nil {
			status, out = d.answer(r.URL.Path, "acme")
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_ = json.NewEncoder(w).Encode(out)
	}))
	t.Cleanup(det.Close)
	srv := httptest.NewServer(newMux(orchestrator.New(det.URL, "d", led.server(t).URL, "l"), routeTestToken, true))
	t.Cleanup(srv.Close)
	return srv, d, led
}

type crResult struct {
	AgentsRun []string `json:"agents_run"`
	Findings  []struct {
		AgentID   string `json:"agent_id"`
		FindingID string `json:"finding_id"`
	} `json:"findings"`
	StoreCoverage struct {
		Agents map[string]struct {
			Covered bool   `json:"covered"`
			Why     string `json:"why"`
		} `json:"agents"`
	} `json:"store_coverage"`
}

func ran(res crResult, id string) bool {
	for _, a := range res.AgentsRun {
		if a == id {
			return true
		}
	}
	return false
}

func crScan(t *testing.T, srv *httptest.Server) crResult {
	t.Helper()
	code, _, body := scan(t, srv, "?client_id=acme")
	if code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	var res crResult
	if err := json.Unmarshal([]byte(body), &res); err != nil {
		t.Fatal(err)
	}
	return res
}

func sameJSON(t *testing.T, got, want string) {
	t.Helper()
	var g, w any
	if json.Unmarshal([]byte(got), &g) != nil || json.Unmarshal([]byte(want), &w) != nil || !reflect.DeepEqual(g, w) {
		t.Fatalf("request body\n got %s\nwant %s", got, want)
	}
}

func TestStoreCouponRevenue_BothChecksRunOnceAndAreRecorded(t *testing.T) {
	srv, d, _ := crServer(t, fullCR().body("acme"), nil)
	res := crScan(t, srv)
	if len(res.AgentsRun) != 10 || res.AgentsRun[8] != rvAgent || res.AgentsRun[9] != clAgent {
		t.Fatalf("agents run %v", res.AgentsRun)
	}
	if len(d.bodies[clPath]) != 1 || len(d.bodies[rvPath]) != 1 {
		t.Fatalf("requests: coupon %d revenue %d", len(d.bodies[clPath]), len(d.bodies[rvPath]))
	}
	sameJSON(t, string(d.bodies[clPath][0]), `{"client_id":"acme","as_of":"`+fpTakenAt+`","coupon_uses":`+couponUsesJSON+`}`)
	sameJSON(t, string(d.bodies[rvPath][0]), `{"client_id":"acme","as_of":"`+fpTakenAt+`","revenue_orders":`+revenueJSON+
		`,"complete_from":"2026-08-25T12:00:00+00:00","store_timezone":"America/Los_Angeles"}`)
	for _, id := range []string{clAgent, rvAgent} {
		if a := res.StoreCoverage.Agents[id]; !a.Covered {
			t.Fatalf("%s ran and is passed on as not covered: %+v", id, a)
		}
	}
	want := map[string]bool{findingID("acme", clAgent, "discount_code", "SAVE10", "2026-10-20"): true,
		findingID("acme", rvAgent, "platform", "store", "2026-10-20"): true}
	n := 0
	for _, x := range recorded(t, srv).Findings {
		if want[x.FindingID] {
			n++
		}
	}
	if n != 2 {
		t.Fatalf("recorded findings of the two checks: %d, want 2", n)
	}
}

func TestStoreCouponRevenue_NotCalledWithoutCoverageOrRecords(t *testing.T) {
	edit := func(f func(*crSnap)) string { s := fullCR(); f(&s); return s.body("acme") }
	for name, tc := range map[string]struct {
		snapshot         string
		coupons, revenue bool
	}{
		"no coupon records":     {edit(func(s *crSnap) { s.uses = "" }), false, true},
		"null coupon records":   {edit(func(s *crSnap) { s.uses = "null" }), false, true},
		"coupons not covered":   {edit(func(s *crSnap) { s.clCovered = "false" }), false, true},
		"coupons not listed":    {edit(func(s *crSnap) { s.clCovered = "" }), false, true},
		"no revenue records":    {edit(func(s *crSnap) { s.orders = "" }), true, false},
		"null revenue records":  {edit(func(s *crSnap) { s.orders = "null" }), true, false},
		"revenue not covered":   {edit(func(s *crSnap) { s.rvCovered = "false" }), true, false},
		"unusable revenue read": {edit(func(s *crSnap) { s.rvCovered, s.orders, s.facts = "false", "[]", `{"error":"X"}` }), true, false},
		"covered, empty lists":  {edit(func(s *crSnap) { s.uses, s.orders = "[]", "[]" }), true, true},
	} {
		srv, d, _ := crServer(t, tc.snapshot, func(string, string) (int, any) { return 200, map[string]any{"findings": []any{}} })
		res := crScan(t, srv)
		if got := len(d.bodies[clPath]) == 1; got != tc.coupons || ran(res, clAgent) != tc.coupons {
			t.Errorf("%s: coupon check called %v, in agents_run %v, want %v", name, got, ran(res, clAgent), tc.coupons)
		}
		if got := len(d.bodies[rvPath]) == 1; got != tc.revenue || ran(res, rvAgent) != tc.revenue {
			t.Errorf("%s: revenue check called %v, in agents_run %v, want %v", name, got, ran(res, rvAgent), tc.revenue)
		}
		for id, did := range map[string]bool{clAgent: tc.coupons, rvAgent: tc.revenue} {
			if !did && res.StoreCoverage.Agents[id].Covered {
				t.Errorf("%s: %s did not run and is passed on as covered", name, id)
			}
		}
	}
}

func TestStoreCouponRevenue_ASnapshotOutsideTheContractIsRefusedBeforeAnyCheck(t *testing.T) {
	many := "[" + strings.TrimSuffix(strings.Repeat("{},", 1001), ",") + "]"
	for name, f := range map[string]func(*crSnap){
		"coupon records an object":  func(s *crSnap) { s.uses = `{"a":1}` },
		"coupon records too many":   func(s *crSnap) { s.uses = many },
		"coupons without taken_at":  func(s *crSnap) { s.takenAt, s.orders, s.rvCovered = "", "", "" },
		"revenue records a string":  func(s *crSnap) { s.orders = `"x"` },
		"revenue records too many":  func(s *crSnap) { s.orders = many },
		"revenue without taken_at":  func(s *crSnap) { s.takenAt, s.uses, s.clCovered = "", "", "" },
		"revenue without facts":     func(s *crSnap) { s.facts = "" },
		"complete_from not a time":  func(s *crSnap) { s.facts = `{"complete_from":"yesterday","store_timezone":"UTC"}` },
		"complete_from, no offset":  func(s *crSnap) { s.facts = `{"complete_from":"2026-08-25T12:00:00","store_timezone":"UTC"}` },
		"no store time zone":        func(s *crSnap) { s.facts = `{"complete_from":"2026-08-25T12:00:00Z"}` },
		"store time zone, a number": func(s *crSnap) { s.facts = `{"complete_from":"2026-08-25T12:00:00Z","store_timezone":7}` },
	} {
		s := fullCR()
		f(&s)
		srv, d, led := crServer(t, s.body("acme"), nil)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(d.bodies) != 0 || len(led.entries) != 0 {
			t.Errorf("%s: scan = %d, %d checks called, %d ledger events (%s)", name, code, len(d.bodies), len(led.entries), body)
		}
	}
}

func TestStoreCouponRevenue_ARefusalOrAnotherTenantsFindingFailsTheScanWithNothingRecorded(t *testing.T) {
	ok := func(path string) (int, any) { return 200, map[string]any{"findings": []any{crFinding(path, "acme")}} }
	for name, answer := range map[string]func(path, client string) (int, any){
		"claim book refuses": func(p, _ string) (int, any) {
			if p == clPath {
				return 503, map[string]any{"detail": map[string]any{"reason": "COUPON_LEDGER_UNREADABLE", "message": "m"}}
			}
			return ok(p)
		},
		"revenue check fails": func(p, _ string) (int, any) {
			if p == rvPath {
				return 503, map[string]any{"detail": "x"}
			}
			return ok(p)
		},
		"another tenant": func(p, _ string) (int, any) {
			return 200, map[string]any{"findings": []any{crFinding(p, "other")}}
		},
	} {
		srv, _, led := crServer(t, fullCR().body("acme"), answer)
		code, _, body := scan(t, srv, "?client_id=acme")
		if code == http.StatusOK || len(led.entries) != 0 {
			t.Errorf("%s: scan = %d, %d ledger events (%s)", name, code, len(led.entries), body)
		}
	}
}
