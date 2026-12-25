package main

// The dry run (mountDryRun): would a store scan run through? It must fail for each setting that would otherwise fail
// a client's scan after he paid, read no store, and write nothing.

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"slices"
	"strings"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

const (
	dryPath        = "/revenue-recovery/dry-run"
	dryLedgerToken = "ledger-token-for-tests"
)

var dryKey = strings.Repeat("5a", 32)

// dryWorld: detection that checks the signature (written out here, not taken from the signer) and a ledger that
// checks its token, both in front of the usual fakes.
type dryWorld struct {
	key, ledgerToken string         // what the orchestrator is started with
	detection        map[string]int // path -> a status instead of an answer
	ledger           int            // a status instead of an answer
	foreign          bool           // the ledger token is another service's
	verdict          string
	det              *fakeDetection
	led              *memLedger
	ledgerCalls      *recorder
}

func newDryWorld() *dryWorld {
	return &dryWorld{key: dryKey, ledgerToken: dryLedgerToken, detection: map[string]int{}, det: newFakeDetection(),
		led: newMemLedger(), ledgerCalls: &recorder{}}
}

func signedRight(r *http.Request, body []byte) bool {
	key, _ := hex.DecodeString(dryKey)
	sum := sha256.Sum256(body)
	h := r.Header.Get
	m := hmac.New(sha256.New, key)
	_, _ = fmt.Fprintf(m, "ZBM-SVCID-HMAC-SHA256-v1\ndetection-py\n%s\n%s\n%s\n%s\n%s\n%s\n%s", h("X-ZBM-Caller"),
		h("X-ZBM-Key-Id"), h("X-ZBM-Timestamp"), h("X-ZBM-Nonce"), r.Method, r.RequestURI, hex.EncodeToString(sum[:]))
	return h("X-ZBM-Caller") == "orchestrator" && h("X-ZBM-Signature") == "v1="+hex.EncodeToString(m.Sum(nil))
}

func front(t *testing.T, behind *httptest.Server, answer func(http.ResponseWriter, *http.Request, []byte) bool) string {
	t.Helper()
	target, _ := url.Parse(behind.URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(strings.NewReader(string(body)))
		if !answer(w, r, body) {
			proxy.ServeHTTP(w, r)
		}
	}))
	t.Cleanup(srv.Close)
	return srv.URL
}

func (d *dryWorld) orchestrator(t *testing.T) *orchestrator.Orchestrator {
	t.Helper()
	detection := front(t, d.det.server(t), func(w http.ResponseWriter, r *http.Request, body []byte) bool {
		if !signedRight(r, body) {
			w.WriteHeader(http.StatusUnauthorized)
			return true
		}
		if status := d.detection[r.URL.Path]; status != 0 {
			w.WriteHeader(status)
			return true
		}
		if slices.Contains([]string{"/agents/broken-store-flows/detect", "/agents/refund-anomalies/detect",
			"/agents/shipping-fee-leaks/detect", "/agents/failed-payments/detect", clPath, rvPath}, r.URL.Path) {
			d.det.mu.Lock()
			d.det.reqs = append(d.det.reqs, r.Method+" "+r.URL.Path)
			d.det.mu.Unlock()
			_, _ = w.Write([]byte(`{"findings":[]}`))
			return true
		}
		return false
	})
	ledger := front(t, d.led.server(t), func(w http.ResponseWriter, r *http.Request, _ []byte) bool {
		d.ledgerCalls.add(r.Method + " " + r.RequestURI)
		switch {
		case r.Header.Get("Authorization") != "Bearer "+dryLedgerToken:
			w.WriteHeader(http.StatusUnauthorized)
		case d.foreign && r.URL.Query().Get("department") == "revenue_recovery":
			w.WriteHeader(http.StatusForbidden)
		case d.ledger != 0:
			w.WriteHeader(d.ledger)
		case d.verdict != "":
			w.WriteHeader(http.StatusConflict)
			_, _ = w.Write([]byte(d.verdict))
		default:
			return false
		}
		return true
	})
	signer, err := client.NewSigner(client.DetectionAudience, "orchestrator", "test-a", d.key)
	if err != nil {
		t.Fatal(err)
	}
	return orchestrator.NewWithDetectionSigner(detection, signer, ledger, d.ledgerToken)
}

func (d *dryWorld) server(t *testing.T, on bool) string {
	t.Helper()
	g, err := loadGuard(envOf(nil), routeTestToken)
	if err != nil {
		t.Fatal(err)
	}
	orch := d.orchestrator(t)
	mux := newMux(orch, routeTestToken, false)
	mountDryRun(mux, orch, routeTestToken, on)
	ts := httptest.NewServer(guardServer(newServer("127.0.0.1:0", mux), g).Handler)
	t.Cleanup(ts.Close)
	return ts.URL
}

func askDry(t *testing.T, method, url, token, realIP string) (int, string) {
	t.Helper()
	req, _ := http.NewRequest(method, url, nil)
	req.Header.Set("Authorization", "Bearer "+token)
	if realIP != "" {
		req.Header.Set("X-Real-IP", realIP)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	return resp.StatusCode, strings.TrimSpace(string(b))
}

func TestDryRun_NamesWhatWouldStopAScan(t *testing.T) {
	const pay = "/agents/failed-payments/detect"
	broken := `{"valid":false,"entries":4,"error":"ChainBroken"}`
	for name, c := range map[string]struct {
		change func(*dryWorld)
		want   string
	}{
		"all is well":             {func(*dryWorld) {}, ""},
		"wrong signing key":       {func(d *dryWorld) { d.key = strings.Repeat("5b", 32) }, `"DETECTION_REFUSED"`},
		"wrong ledger token":      {func(d *dryWorld) { d.ledgerToken = "another" }, `"LEDGER_REFUSED"`},
		"both":                    {func(d *dryWorld) { d.key, d.ledgerToken = strings.Repeat("5b", 32), "x" }, `"LEDGER_REFUSED","DETECTION_REFUSED"`},
		"a check is not open":     {func(d *dryWorld) { d.detection[pay] = 403 }, `"DETECTION_ROUTE_REFUSED"`},
		"overlaps are not open":   {func(d *dryWorld) { d.detection["/correlation/overlaps"] = 403 }, `"DETECTION_ROUTE_REFUSED"`},
		"detection is in need":    {func(d *dryWorld) { d.detection[pay] = 503 }, `"DETECTION_SILENT"`},
		"detection is too busy":   {func(d *dryWorld) { d.detection[pay] = 429 }, `"DETECTION_SILENT"`},
		"detection has no route":  {func(d *dryWorld) { d.detection[pay] = 404 }, `"DETECTION_UNREADABLE"`},
		"ledger is in need":       {func(d *dryWorld) { d.ledger = 500 }, `"LEDGER_SILENT"`},
		"ledger allows no read":   {func(d *dryWorld) { d.ledger = 403 }, `"LEDGER_ROUTE_REFUSED"`},
		"another service's token": {func(d *dryWorld) { d.foreign = true }, `"LEDGER_ROUTE_REFUSED"`},
		"the chain is broken":     {func(d *dryWorld) { d.verdict = broken }, `"LEDGER_BROKEN"`},
	} {
		t.Run(name, func(t *testing.T) {
			d := newDryWorld()
			c.change(d)
			status, body := askDry(t, "POST", d.server(t, true)+dryPath, routeTestToken, "198.51.100.7")
			want := fmt.Sprintf(`{"ready":%t,"wrong":[%s]}`, c.want == "", c.want)
			if status != 200 || body != want {
				t.Fatalf("%d %s, want %s", status, body, want)
			}
			reads := []string{"GET /ledger/verify", "GET /ledger/entries?limit=1&department=revenue_recovery"}
			if calls := d.ledgerCalls.all(); !slices.Equal(calls, reads) && !slices.Equal(calls, reads[:1]) {
				t.Fatalf("ledger calls: %v", calls)
			}
			if slices.Contains(d.det.requests(), "POST /stores/snapshot") {
				t.Fatal("a store's held read was asked for")
			}
		})
	}
}

// A check that a scan calls and the dry run does not is a check nobody asks about before the money.
func TestDryRun_AsksEveryRouteThatAStoreScanAsks(t *testing.T) {
	d := newDryWorld()
	body := strings.TrimSuffix(paymentsSnapshotBody("shop-1", paymentsJSON, fpTakenAt), "}") +
		`,"refunds":[],"shipping_fee":[],"catalog":{"products":[]},"coupon_uses":[],"revenue_orders":[]}`
	const agents = `"agents":{`
	if strings.Count(body, agents) != 1 {
		t.Fatalf("the snapshot has changed: %s", body)
	}
	body = strings.Replace(body, agents, `"revenue":{"complete_from":"2026-08-01T00:00:00Z","store_timezone":"UTC"},`+
		agents+`"coupon-leaks-v1":{"covered":true},"revenue-anomalies-v1":{"covered":true},`, 1)
	d.det.stores["shop-1"] = [2]string{"200", body}
	// something overlaps, so the scan asks for that too
	for _, agent := range []string{"discount-misuse-v1", "affiliate-coupon-extension-v1"} {
		d.det.rules[agent] = everyOrder(agent, "1.00")
	}
	url := d.server(t, true)
	if status, body := askDry(t, "POST", url+"/revenue-recovery/scan?client_id=shop-1", routeTestToken, "198.51.100.7"); status != 200 {
		t.Fatalf("%d %s", status, body)
	}
	scan := map[string]bool{}
	for _, r := range d.det.requests() {
		scan[r] = true
	}
	for _, agent := range []string{"coupon-leaks", "revenue-anomalies"} {
		if !scan["POST /agents/"+agent+"/detect"] {
			t.Fatalf("the scan itself did not ask %s", agent)
		}
	}
	d.det.mu.Lock()
	d.det.reqs = nil
	d.det.mu.Unlock()
	askDry(t, "POST", url+dryPath, routeTestToken, "198.51.100.7")
	for _, r := range d.det.requests() {
		delete(scan, r)
	}
	if delete(scan, "POST /stores/snapshot"); len(scan) > 0 {
		t.Fatalf("not asked in a dry run: %v", scan)
	}
}

func TestDryRun_WhoMayAskAndWhen(t *testing.T) {
	d := newDryWorld()
	url := d.server(t, true) + dryPath
	for name, c := range map[string]struct {
		method, url, token, ip string
		status                 int
		says                   string
	}{
		"without the edge's address": {"POST", url, routeTestToken, "", 403, "client address could not be determined"},
		"with a wrong token":         {"POST", url, "wrong", "198.51.100.7", 401, "invalid token"},
		"as a read":                  {"GET", url, routeTestToken, "198.51.100.7", 405, ""},
		"with a client":              {"POST", url + "?client_id=shop-1", routeTestToken, "198.51.100.7", 400, "no parameters"},
		"when it is off":             {"POST", newDryWorld().server(t, false) + dryPath, routeTestToken, "198.51.100.7", 403, `"reason":"DRY_RUN_OFF"`},
	} {
		if status, body := askDry(t, c.method, c.url, c.token, c.ip); status != c.status || !strings.Contains(body, c.says) {
			t.Errorf("%s: %d %s", name, status, body)
		}
	}
	if len(d.det.requests())+len(d.ledgerCalls.all()) != 0 {
		t.Error("a refused dry run asked a neighbour")
	}
}

func TestDryRun_TheProgramOpensItOnlyWhenToldTo(t *testing.T) {
	for v, want := range map[string]int{"": 403, "0": 403, "1": 200} {
		port, _ := startOrchestrator(t, "", "LEDGER_SERVICE_URL="+deadURL(t), "DETECTION_SERVICE_URL="+deadURL(t),
			"ORCHESTRATOR_CLIENT_IP_SOURCE=", "ORCHESTRATOR_DRY_RUN="+v)
		status, body := askDry(t, "POST", "http://127.0.0.1:"+port+dryPath, bindTestOrchToken, "198.51.100.7")
		if status != want {
			t.Fatalf("%q: %d %s", v, status, body)
		}
		var got orchestrator.DryRunResult
		if want == 200 && (json.Unmarshal([]byte(body), &got) != nil || got.Ready ||
			!slices.Equal(got.Wrong, []string{"LEDGER_SILENT", "DETECTION_SILENT"})) {
			t.Fatalf("nobody there: %s", body)
		}
	}
	if _, err := onOffFromEnv(dryRunEnv, "yes"); err == nil || !strings.Contains(err.Error(), dryRunEnv) {
		t.Fatal("a typo must stop the start")
	}
}
