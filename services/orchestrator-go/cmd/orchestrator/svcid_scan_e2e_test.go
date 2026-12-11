package main

// Q-I7-1 (ADR 0055): a scan with signed mode on, through the real entrypoint, reaches all four store agents.
//
// The real orchestrator binary is started with ORCHESTRATOR_SERVICE_IDENTITY=on (main -> detectionSignerFromEnv ->
// orchestrator.NewWithDetectionSigner). Its detection upstream is a fake that enforces detection-py's signed-request
// rules, written here independently of internal/client: the five headers, audience, freshness, nonce replay, the
// HMAC-SHA-256 signature over the ADR's canonical string, and the orchestrator's route allowlist, read from
// docs/security/service-identity-routes.json (which detection-py's tests hold equal to svc_identity.ROUTE_ALLOWLIST
// and derive from this module's call sites). Any refusal is 401/403, as detection-py answers, so the scan fails.
// The real verifier is exercised on the same four routes by detection-py's test_svc_identity_route_drift.py, and the
// two signers agree on TestKnownVector / test_known_vector.

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

var storeAgentRoutes = map[string]string{
	"/agents/broken-store-flows/detect": bsfAgent,
	"/agents/refund-anomalies/detect":   raAgent,
	"/agents/shipping-fee-leaks/detect": sfAgent,
	"/agents/failed-payments/detect":    fpAgent,
}

// signedDetection is detection-py in DETECTION_SERVICE_IDENTITY=on, for one caller and one key.
type signedDetection struct {
	key     []byte
	kid     string
	allowed map[string]bool // "METHOD /path"

	mu      sync.Mutex
	nonces  map[string]bool
	ok      map[string]int    // "METHOD /path" -> verified requests
	denied  map[string]string // "METHOD /path" -> first refusal reason
	bearers int               // requests that carried an Authorization header
}

var (
	e2eKidRE   = regexp.MustCompile(`^[a-z0-9][a-z0-9._-]{0,63}$`)
	e2eTsRE    = regexp.MustCompile(`^[0-9]{1,12}$`)
	e2eNonceRE = regexp.MustCompile(`^[0-9a-f]{32}$`)
	e2eSigRE   = regexp.MustCompile(`^v1=[0-9a-f]{64}$`)
)

func orchestratorAllowlist(t *testing.T) map[string]bool {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "..", "docs", "security", "service-identity-routes.json"))
	if err != nil {
		t.Fatal(err)
	}
	var inv struct {
		Callers map[string]struct {
			Routes [][2]string `json:"routes"`
		} `json:"callers"`
	}
	if err := json.Unmarshal(raw, &inv); err != nil {
		t.Fatal(err)
	}
	out := map[string]bool{}
	for _, r := range inv.Callers["orchestrator"].Routes {
		out[r[0]+" "+r[1]] = true
	}
	if len(out) == 0 {
		t.Fatal("inventory lists no orchestrator routes")
	}
	return out
}

func (d *signedDetection) refuse(w http.ResponseWriter, route, reason string, status int) {
	d.mu.Lock()
	if _, seen := d.denied[route]; !seen {
		d.denied[route] = reason
	}
	d.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if status == http.StatusForbidden {
		_, _ = w.Write([]byte(`{"detail":"caller not allowed for this route"}`))
		return
	}
	_, _ = w.Write([]byte(`{"detail":"invalid service credential"}`))
}

func (d *signedDetection) handler(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		route := r.Method + " " + r.URL.Path
		if r.Header.Get("Authorization") != "" {
			d.mu.Lock()
			d.bearers++
			d.mu.Unlock()
		}
		caller, kid := r.Header.Get("X-ZBM-Caller"), r.Header.Get("X-ZBM-Key-Id")
		ts, nonce, sig := r.Header.Get("X-ZBM-Timestamp"), r.Header.Get("X-ZBM-Nonce"), r.Header.Get("X-ZBM-Signature")
		if !e2eKidRE.MatchString(kid) || caller == "" || !e2eTsRE.MatchString(ts) || !e2eNonceRE.MatchString(nonce) ||
			!e2eSigRE.MatchString(sig) {
			d.refuse(w, route, "MALFORMED", http.StatusUnauthorized)
			return
		}
		if caller != "orchestrator" || kid != d.kid {
			d.refuse(w, route, "UNKNOWN_KEY", http.StatusUnauthorized)
			return
		}
		sec, _ := strconv.ParseInt(ts, 10, 64)
		if skew := time.Now().Unix() - sec; skew > 120 || skew < -120 {
			d.refuse(w, route, "STALE", http.StatusUnauthorized)
			return
		}
		body, _ := io.ReadAll(r.Body)
		sum := sha256.Sum256(body)
		canonical := strings.Join([]string{"ZBM-SVCID-HMAC-SHA256-v1", "detection-py", caller, kid, ts, nonce,
			strings.ToUpper(r.Method), r.URL.RequestURI(), hex.EncodeToString(sum[:])}, "\n")
		mac := hmac.New(sha256.New, d.key)
		mac.Write([]byte(canonical))
		if !hmac.Equal([]byte(sig), []byte("v1="+hex.EncodeToString(mac.Sum(nil)))) {
			d.refuse(w, route, "BAD_SIGNATURE", http.StatusUnauthorized)
			return
		}
		if !d.allowed[route] {
			d.refuse(w, route, "ROUTE_DENIED", http.StatusForbidden)
			return
		}
		d.mu.Lock()
		replay := d.nonces[nonce]
		d.nonces[nonce] = true
		d.mu.Unlock()
		if replay {
			d.refuse(w, route, "REPLAY", http.StatusUnauthorized)
			return
		}
		d.mu.Lock()
		d.ok[route]++
		d.mu.Unlock()
		r.Body = io.NopCloser(strings.NewReader(string(body)))
		next.ServeHTTP(w, r)
	})
}

// allStoreAgentsSnapshot carries a catalog, refunds, shipping-fee records and payments, with coverage for each agent.
func allStoreAgentsSnapshot(client string) string {
	base := storeSnapshotBody(client, 2)
	cov := `"coverage":{"data_source":"shopify","taken_at":"` + fpTakenAt + `","agents":{` +
		`"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"` + bsfAgent + `":{"covered":true,"why":"catalog read"},` +
		`"` + raAgent + `":{"covered":true,"why":"refund records read"},` +
		`"` + sfAgent + `":{"covered":true,"why":"shipping lines read"},` +
		`"` + fpAgent + `":{"covered":true,"why":"payment states read"}}}`
	base = strings.Replace(base, `"coverage":{"data_source":"shopify","agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}}`, cov, 1)
	return strings.TrimSuffix(base, "}") + `,"catalog":` + catalogJSON + `,"refunds":` + refundsJSON +
		`,"shipping_fee":` + shipFeeJSON + `,"shipping_fee_rules":` + shipFeeRulesJSON + `,"payments":` + paymentsJSON + `}`
}

type signedScanRun struct {
	code   int
	body   string
	det    *signedDetection
	agents []string
}

// runSignedScan starts the real binary in signed mode against the signed fake (allowlist possibly edited) and scans.
func runSignedScan(t *testing.T, edit func(allowed map[string]bool), envKey string) signedScanRun {
	t.Helper()
	keyHex := strings.Repeat("5a", 16) + strings.Repeat("c3", 16)
	key, _ := hex.DecodeString(keyHex)
	det := &signedDetection{key: key, kid: "orch-e2e-a", allowed: orchestratorAllowlist(t), nonces: map[string]bool{},
		ok: map[string]int{}, denied: map[string]string{}}
	if edit != nil {
		edit(det.allowed)
	}
	inner := newFakeDetection()
	inner.stores["acme"] = [2]string{"200", allStoreAgentsSnapshot("acme")}
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	agents := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if _, ok := storeAgentRoutes[r.URL.Path]; ok {
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"findings":[]}`))
			return
		}
		proxy.ServeHTTP(w, r)
	})
	detSrv := httptest.NewServer(det.handler(agents))
	t.Cleanup(detSrv.Close)
	led := newMemLedger()
	ledSrv := led.server(t)
	if envKey == "" {
		envKey = keyHex
	}
	port, err := tryStartOrchestrator(t, "",
		"ORCHESTRATOR_SERVICE_IDENTITY=on", "DETECTION_SVCID_KEY_ID=orch-e2e-a", "DETECTION_SVCID_KEY="+envKey,
		"DETECTION_SERVICE_URL="+detSrv.URL, "LEDGER_SERVICE_URL="+ledSrv.URL)
	if err != nil {
		t.Fatal(err)
	}
	code, body := do(t, http.MethodPost, "http://127.0.0.1:"+port+"/revenue-recovery/scan?client_id=acme", bindTestOrchToken)
	var res struct {
		AgentsRun []string `json:"agents_run"`
	}
	_ = json.Unmarshal([]byte(body), &res)
	return signedScanRun{code: code, body: body, det: det, agents: res.AgentsRun}
}

func TestSignedScanThroughTheRealBinaryReachesAllFourStoreAgents(t *testing.T) {
	run := runSignedScan(t, nil, "")
	if run.code != http.StatusOK {
		t.Fatalf("signed scan = %d %s (refusals %v)", run.code, run.body, run.det.denied)
	}
	if len(run.det.denied) != 0 {
		t.Fatalf("detection refused %v", run.det.denied)
	}
	if run.det.bearers != 0 {
		t.Fatalf("%d signed requests also carried a bearer", run.det.bearers)
	}
	ran := map[string]bool{}
	for _, a := range run.agents {
		ran[a] = true
	}
	for path, agent := range storeAgentRoutes {
		if run.det.ok["POST "+path] != 1 {
			t.Errorf("%s: %d verified signed requests, want 1 (ok %v)", path, run.det.ok["POST "+path], run.det.ok)
		}
		if !ran[agent] {
			t.Errorf("agents_run lacks %s: %v", agent, run.agents)
		}
	}
	if run.det.ok["POST /stores/snapshot"] != 1 {
		t.Errorf("snapshot not fetched with a verified signature: %v", run.det.ok)
	}
}

// Falcon C7: the same scan fails when the allowlist lacks any one of the four routes (Q-I7-1 as it was), and when
// the orchestrator signs with a key detection does not hold. The test above can therefore fail.
func TestSignedScanFailsWhenAStoreAgentRouteIsNotAllowlisted(t *testing.T) {
	for path := range storeAgentRoutes {
		path := path
		t.Run(strings.Split(path, "/")[2], func(t *testing.T) {
			run := runSignedScan(t, func(a map[string]bool) { delete(a, "POST "+path) }, "")
			if run.code == http.StatusOK {
				t.Fatalf("scan succeeded although %s is not allowlisted: %s", path, run.body)
			}
			if run.det.denied["POST "+path] != "ROUTE_DENIED" {
				t.Fatalf("refusals %v, want ROUTE_DENIED on %s", run.det.denied, path)
			}
		})
	}
}

func TestSignedScanFailsWithAKeyDetectionDoesNotHold(t *testing.T) {
	run := runSignedScan(t, nil, strings.Repeat("7e", 32))
	if run.code == http.StatusOK || run.det.denied["POST /stores/snapshot"] != "BAD_SIGNATURE" {
		t.Fatalf("scan = %d, refusals %v", run.code, run.det.denied)
	}
}
