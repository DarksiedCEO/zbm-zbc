package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/edge"
	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

// requireAuth wraps a handler so it rejects any request without a valid
// `Authorization: Bearer <token>` header. Uses subtle.ConstantTimeCompare
// (Go's equivalent of Python's hmac.compare_digest) to avoid a timing
// side-channel on the token comparison. /health is deliberately NOT
// wrapped with this — see main().
func requireAuth(token string, next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		const prefix = "Bearer "
		auth := r.Header.Get("Authorization")
		if !strings.HasPrefix(auth, prefix) {
			w.Header().Set("WWW-Authenticate", "Bearer")
			http.Error(w, `{"error":"missing or malformed Authorization header (expected: Bearer <token>)"}`, http.StatusUnauthorized)
			return
		}
		supplied := strings.TrimPrefix(auth, prefix)
		if subtle.ConstantTimeCompare([]byte(supplied), []byte(token)) != 1 {
			w.Header().Set("WWW-Authenticate", "Bearer")
			http.Error(w, `{"error":"invalid token"}`, http.StatusUnauthorized)
			return
		}
		next(w, r)
	}
}

// writeJSON writes v as a JSON response with the given status.
func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

// writeUpstreamError answers 502 for a failed scan/read (fix wave 3, AEGIS
// D3). The full error — which can contain upstream URLs, host:port and
// upstream response bodies — is logged server-side under a random
// correlation id; the caller (and the dashboard, which displays it) gets
// only orchestrator.PublicMessage(err) plus that id.
func writeUpstreamError(w http.ResponseWriter, route string, err error) {
	var b [8]byte
	id := "unavailable"
	if _, rerr := rand.Read(b[:]); rerr == nil {
		id = hex.EncodeToString(b[:])
	}
	log.Printf("correlation_id=%s route=%q error: %v", id, route, err)
	writeJSON(w, http.StatusBadGateway, map[string]string{
		"error":          orchestrator.PublicMessage(err),
		"correlation_id": id,
	})
}

// Server limits (fix wave 1, Sep 24 2026; ADR 0001 "Request limits").
// Finding: main() used http.ListenAndServe, i.e. an http.Server with no
// timeouts at all — a client sending its request head or body one byte at a
// time held a connection and goroutine forever — and no body limit.
const (
	// readHeaderTimeout: the whole request line + headers must arrive in 5s.
	readHeaderTimeout = 5 * time.Second
	// readTimeout: the whole request, body included, must arrive in 15s.
	readTimeout = 15 * time.Second
	// handlerTimeout is the budget for one request's work, i.e. one full scan
	// (every upstream call is additionally bounded by the client's own 10s).
	// Measured on the live 3-process stack (Sep 24 2026): a full fixture scan
	// (15 detection calls, 10 ledger appends, 2 verifies) took 25-100 ms;
	// 60s is several hundred times that, and still bounded.
	handlerTimeout = 60 * time.Second
	// writeTimeout must exceed handlerTimeout so the response of a scan that
	// used its whole budget (a 502 naming the step that timed out) can still
	// be written.
	writeTimeout = handlerTimeout + 15*time.Second
	idleTimeout  = 60 * time.Second
	// maxHeaderBytes: the request line (with its query string) and headers.
	// Callers send a few short headers (a bearer token is < 100 bytes).
	maxHeaderBytes = 16 << 10
	// maxRequestBodyBytes: no route but recheckRunPath takes a request body;
	// anything a client does send is read (up to this) and discarded before
	// the handler runs.
	maxRequestBodyBytes = 64 << 10
	// maxRecheckBodyBytes: POST recheckRunPath carries the scan's findings
	// (orchestrator.MaxRecheckFindings of them, ~1.5 KB each as detection-py
	// writes them). Read whole, before the handler runs, like every body.
	maxRecheckBodyBytes = 2 << 20
)

// recheckRunPath is the re-check step's route (wiring Lane W): the one route that takes a body.
const recheckRunPath = "/revenue-recovery/recheck-applied-fixes"

// keepsBody: the request whose body is handed to its handler (read whole first); every other body is discarded.
func keepsBody(r *http.Request) bool {
	return r.Method == http.MethodPost && r.URL.Path == recheckRunPath
}

// newServer is the orchestrator's http.Server with every limit set.
func newServer(addr string, h http.Handler) *http.Server {
	return &http.Server{
		Addr:              addr,
		Handler:           limitRequests(h),
		ReadHeaderTimeout: readHeaderTimeout,
		ReadTimeout:       readTimeout,
		WriteTimeout:      writeTimeout,
		IdleTimeout:       idleTimeout,
		MaxHeaderBytes:    maxHeaderBytes,
	}
}

// limitRequests runs before routing and auth: a body declared larger than
// maxRequestBodyBytes is refused with 413 without reading it; any other body
// is read through http.MaxBytesReader and discarded BEFORE the handler runs,
// so a scan never starts until its whole request has arrived (a slow body
// runs into readTimeout and is answered 408, an undeclared oversized one
// 413). The handler then gets a context bounded by handlerTimeout.
func limitRequests(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		keep := keepsBody(r)
		limit := int64(maxRequestBodyBytes)
		if keep {
			limit = maxRecheckBodyBytes
		}
		if r.ContentLength > limit {
			w.Header().Set("Connection", "close")
			writeJSON(w, http.StatusRequestEntityTooLarge, map[string]string{"error": "request body too large"})
			return
		}
		r.Body = http.MaxBytesReader(w, r.Body, limit)
		var kept bytes.Buffer
		sink := io.Discard
		if keep {
			sink = &kept
		}
		if _, err := io.Copy(sink, r.Body); err != nil {
			w.Header().Set("Connection", "close")
			var tooLarge *http.MaxBytesError
			var timeout interface{ Timeout() bool }
			switch {
			case errors.As(err, &tooLarge):
				writeJSON(w, http.StatusRequestEntityTooLarge, map[string]string{"error": "request body too large"})
			case errors.As(err, &timeout) && timeout.Timeout():
				writeJSON(w, http.StatusRequestTimeout, map[string]string{"error": "request body not received in time"})
			default:
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "could not read request body"})
			}
			return
		}
		if keep {
			r.Body = io.NopCloser(bytes.NewReader(kept.Bytes()))
		}
		ctx, cancel := context.WithTimeout(r.Context(), handlerTimeout)
		defer cancel()
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

// Perimeter settings (ADR 0023 "Public edge hardening"). The orchestrator's Railway domain is public; Railway's edge
// is a reverse proxy, not a WAF, so the limits are enforced here, per client address (Railway's X-Real-IP).
const (
	clientIPSourceEnv   = "ORCHESTRATOR_CLIENT_IP_SOURCE"
	ratePerMinEnv       = "ORCHESTRATOR_RATE_PER_MIN"
	rateBurstEnv        = "ORCHESTRATOR_RATE_BURST"
	authFailMaxEnv      = "ORCHESTRATOR_AUTH_FAIL_MAX"
	authFailWindowEnv   = "ORCHESTRATOR_AUTH_FAIL_WINDOW_SECONDS"
	defaultRatePerMin   = 30
	defaultRateBurst    = 30
	defaultAuthFailMax  = 10
	defaultAuthFailSecs = 600
)

// isHealth: the one request that passes without a client address (Railway's health check reaches the container
// directly, without the edge's X-Real-IP); it answers a constant.
func isHealth(r *http.Request) bool {
	return (r.Method == http.MethodGet || r.Method == http.MethodHead) && r.URL.Path == "/health"
}

// loadGuard reads the perimeter settings: per client, a token bucket (ORCHESTRATOR_RATE_PER_MIN requests a minute,
// bursts of ORCHESTRATOR_RATE_BURST) and a failed-authentication limit (ORCHESTRATOR_AUTH_FAIL_MAX answers of 401
// inside ORCHESTRATOR_AUTH_FAIL_WINDOW_SECONDS, then 429 until the window ends). A request whose client address
// cannot be determined is refused 403 (except GET /health). Any malformed value refuses the start.
//
// AEGIS edge review H-1/M-1: a request carrying the valid bearer token (constant-time compare, bearerIs) is never
// refused by the lockout or by anything an unauthenticated client did; it is counted in its own bucket table
// (same per-client rate), which unauthenticated traffic can neither fill nor drain. The lockout is kept because it
// is cheap and cuts the requests that reach the handler without the token to 10 per window per client. It does NOT
// slow guessing: every request is compared against the token before any limit (so a valid one always passes), and a
// wrong guess merely gets 429 instead of 401 (AEGIS r2 NEW-1). Token strength is the control: start-up accepts only
// generator-shaped tokens (checkInboundToken).
func loadGuard(getenv func(string) string, token string) (*edge.Guard, error) {
	src, err := edge.ParseIPSource(clientIPSourceEnv, getenv(clientIPSourceEnv))
	if err != nil {
		return nil, err
	}
	perMin, err := edge.IntEnv(getenv, ratePerMinEnv, defaultRatePerMin, 1, 6000)
	if err != nil {
		return nil, err
	}
	burst, err := edge.IntEnv(getenv, rateBurstEnv, defaultRateBurst, 1, 6000)
	if err != nil {
		return nil, err
	}
	failMax, err := edge.IntEnv(getenv, authFailMaxEnv, defaultAuthFailMax, 1, 1000)
	if err != nil {
		return nil, err
	}
	failSecs, err := edge.IntEnv(getenv, authFailWindowEnv, defaultAuthFailSecs, 1, 86400)
	if err != nil {
		return nil, err
	}
	cf, _ := edge.CloudflareRanges()
	return &edge.Guard{Name: "orchestrator-go", Source: src, Open: isHealth, WarnRanges: cf,
		Limit:        edge.NewLimiter(perMin, burst, edge.DefaultMaxKeys),
		AuthFail:     edge.NewFailureLimiter(failMax, time.Duration(failSecs)*time.Second, edge.DefaultMaxKeys),
		Trusted:      bearerIs(token),
		TrustedLimit: edge.NewLimiter(perMin, burst, edge.DefaultMaxKeys)}, nil
}

// bearerIs reports whether a request carries `Authorization: Bearer <token>`, compared in constant time (the same
// comparison requireAuth makes). An empty token trusts nothing.
func bearerIs(token string) func(*http.Request) bool {
	want := []byte(token)
	return func(r *http.Request) bool {
		const prefix = "Bearer "
		auth := r.Header.Get("Authorization")
		if token == "" || !strings.HasPrefix(auth, prefix) {
			return false
		}
		return subtle.ConstantTimeCompare([]byte(strings.TrimPrefix(auth, prefix)), want) == 1
	}
}

// envOr: the setting as given, or its default (for the startup line only; loadGuard has validated it).
func envOr(name string, def int) string {
	if v := os.Getenv(name); v != "" {
		return v
	}
	return strconv.Itoa(def)
}

// guardServer puts the guard in front of everything the server runs, so a refused client is answered before its
// body is read (limitRequests) and before any route or auth check.
func guardServer(srv *http.Server, g *edge.Guard) *http.Server {
	srv.Handler = g.Wrap(srv.Handler)
	return srv
}

// newMux builds the orchestrator's routes.
//
// Fix wave 1 (Sep 24 2026): the dashboard used to GET /revenue-recovery/scan
// on every page view, and the scan route answered any method — so every
// view ran all agents and appended ~10 duplicate findings to the evidence
// ledger (219 -> 229 entries for one page load). Now:
//   - POST /revenue-recovery/scan is the only way to run a scan (it writes
//     every finding to the ledger, by design). Any other method is 405 and
//     runs nothing.
//   - GET /revenue-recovery/findings is read-only: it returns the findings
//     already recorded in the ledger (GET /ledger/entries, kind "finding")
//     with the ledger's verify verdict. It never calls a ledger write
//     endpoint and never calls detection-py. The dashboard uses this.
//     It is per tenant (AEGIS A2 M-1, ADR 0021): ?client_id=<tenant>, or
//     ?scope=all (operator only) — see findingsHandler.
//
// Both require the orchestrator bearer token; /health stays open.
// Method-qualified patterns (Go 1.22+) make the mux answer 405 for a wrong
// method before any handler (or upstream call) runs; "GET" also matches HEAD.
//
// AEGIS final go-live L-2: a scan of the fixture tenant (client_id omitted,
// which defaults to it, or client_id=fixture-pool) writes the fixture pool's
// findings into the append-only ledger. It is refused (403
// FIXTURE_SCAN_DISABLED, before the ledger or detection is called) unless
// allowFixtureScans is set, which main takes from
// ORCHESTRATOR_ALLOW_FIXTURE_SCANS=1 (dev, test and the live runs only; the
// Railway deploy never sets it).
func newMux(orch *orchestrator.Orchestrator, orchestratorToken string, allowFixtureScans bool) *http.ServeMux {
	mux := http.NewServeMux()

	// /health is intentionally open (no auth) — needed for basic
	// liveness/readiness checks without requiring a token.
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "service": "orchestrator-go"})
	})

	// POST /revenue-recovery/scan[?client_id=<tenant>][&as_of=<RFC 3339>]
	// (Revenue Recovery fix wave, Oct 6 2026). client_id omitted = the
	// fixture tenant (the only one with a data source; recorded as
	// tenant_defaulted). as_of omitted = now; it must carry an offset. One
	// scan at a time: a concurrent request is 409 + Retry-After and runs
	// nothing.
	mux.HandleFunc("POST /revenue-recovery/scan", requireAuth(orchestratorToken, func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		for k, vs := range q {
			if (k != "client_id" && k != "as_of") || len(vs) != 1 {
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "only client_id and as_of may be given, once each"})
				return
			}
		}
		req := orchestrator.ScanRequest{ClientID: q.Get("client_id")}
		if q.Has("client_id") && req.ClientID == "" {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "client_id must not be empty"})
			return
		}
		if !allowFixtureScans && (req.ClientID == "" || req.ClientID == orchestrator.FixtureClientID) {
			writeJSON(w, http.StatusForbidden, map[string]string{
				"error": "fixture scans are disabled on this deployment (they would write fixture findings to the " +
					"production ledger); give the client_id of a connected store",
				"reason": "FIXTURE_SCAN_DISABLED",
			})
			return
		}
		if v := q.Get("as_of"); v != "" {
			t, err := time.Parse(time.RFC3339Nano, v)
			if err != nil {
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "as_of must be an RFC 3339 timestamp with a UTC offset"})
				return
			}
			req.AsOf = t
		}
		result, err := orch.RunFullScan(r.Context(), req)
		var reqErr *orchestrator.RequestError
		switch {
		case errors.Is(err, orchestrator.ErrScanInProgress):
			w.Header().Set("Retry-After", "5")
			writeJSON(w, http.StatusConflict, map[string]string{"error": err.Error()})
		case errors.As(err, &reqErr):
			body := map[string]string{"error": reqErr.Msg}
			if reqErr.Reason != "" {
				body["reason"] = reqErr.Reason // ADR 0020: the store connector's closed reason code
			}
			writeJSON(w, reqErr.Status, body)
		case err != nil:
			writeUpstreamError(w, "POST /revenue-recovery/scan", err)
		default:
			writeJSON(w, http.StatusOK, result)
		}
	}))

	// The orchestrator token is the operator's credential (the dashboard,
	// Andre only), so it may ask for any tenant or every tenant. ADR 0021.
	//
	// It is the ONLY credential this service accepts (AEGIS tenant review
	// MED-3). Before any non-operator credential is added, the tenant must
	// come from that credential: mount findingsHandler with
	// tenantFindings(<the credential's own tenant>) — never with
	// operatorFindings, and never with a tenant taken from the request — so a
	// client_id other than its own is refused 403 TENANT_MISMATCH. A
	// credential-to-tenant map does not exist yet and must not be added
	// without that binding (TestNewMux_OnlyTheOperatorCredentialIsMounted).
	mux.HandleFunc("GET /revenue-recovery/findings", requireAuth(orchestratorToken, findingsHandler(orch, operatorFindings)))

	mux.HandleFunc("POST "+recheckRunPath, requireAuth(orchestratorToken, recheckHandler(orch))) // recheckHandler

	return mux
}

// recheckHandler serves POST /revenue-recovery/recheck-applied-fixes?client_id=<tenant> (wiring Lane W,
// docs/rr/wiring-lane-w.md): re-check every fix a person recorded as applied for the tenant, on its current store
// snapshot. Body {"findings": [...]}: the findings exactly as the scan returned them (the ledger keeps only their
// hashes; each is used only if a counted scan of the tenant recorded that exact finding). Operator credential, like
// the scan. client_id is required (no default tenant: the fixture pool has no
// store and no fixes). One run at a time: a concurrent request is 409 + Retry-After and runs nothing.
func recheckHandler(orch *orchestrator.Orchestrator) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		for k, vs := range q {
			if k != "client_id" || len(vs) != 1 {
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "only client_id may be given, once"})
				return
			}
		}
		if q.Get("client_id") == "" {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "client_id is required"})
			return
		}
		body, _ := io.ReadAll(r.Body) // already read whole and bounded by limitRequests
		findings, err := orchestrator.DecodeRecheckBody(body)
		var result *orchestrator.RecheckRunResult
		if err == nil {
			result, err = orch.RunRecheck(r.Context(),
				orchestrator.RecheckRunRequest{ClientID: q.Get("client_id"), Findings: findings})
		}
		var reqErr *orchestrator.RequestError
		switch {
		case errors.Is(err, orchestrator.ErrRecheckInProgress):
			w.Header().Set("Retry-After", "5")
			writeJSON(w, http.StatusConflict, map[string]string{"error": err.Error()})
		case errors.As(err, &reqErr):
			out := map[string]string{"error": reqErr.Msg}
			if reqErr.Reason != "" {
				out["reason"] = reqErr.Reason
			}
			writeJSON(w, reqErr.Status, out)
		case err != nil:
			writeUpstreamError(w, "POST "+recheckRunPath, err)
		default:
			writeJSON(w, http.StatusOK, result)
		}
	}
}

// findingsAccess is what the credential that mounts findingsHandler may read
// (ADR 0021; AEGIS tenant review MED-3). It is either the operator's — any
// client_id, or scope=all — or bound to exactly one tenant, taken from the
// credential itself: then only client_id=<that tenant> is served and any
// other client_id is refused 403 TENANT_MISMATCH before the ledger is read.
// There is no third kind: a credential that may name any tenant without
// being the operator cannot be expressed (findingsHandler panics at mount).
type findingsAccess struct {
	allTenants bool
	tenant     string
}

// operatorFindings: the operator credential (ORCHESTRATOR_SERVICE_TOKEN).
var operatorFindings = findingsAccess{allTenants: true}

// tenantFindings binds a credential to its own tenant. No such credential
// exists today; this is the only way one may be mounted.
func tenantFindings(clientID string) findingsAccess { return findingsAccess{tenant: clientID} }

func (a findingsAccess) valid() bool {
	return a.allTenants == (a.tenant == "") && (a.allTenants || orchestrator.ValidClientID(a.tenant))
}

// findingsHandler serves GET /revenue-recovery/findings?client_id=<tenant>
// or ?scope=all (AEGIS A2 M-1, ADR 0021). Exactly one of the two must be
// given, once: a request naming neither is refused 400
// FINDINGS_SCOPE_REQUIRED before the ledger is read — every tenant is never
// the default. client_id must pass orchestrator.ValidClientID (the same
// rule the scan route's tenants are recorded under). scope=all is refused
// 403 ALL_TENANTS_FORBIDDEN unless access is the operator's; a client_id
// other than a tenant-bound credential's own is refused 403 TENANT_MISMATCH.
func findingsHandler(orch *orchestrator.Orchestrator, access findingsAccess) http.HandlerFunc {
	if !access.valid() {
		panic("findingsHandler: access must be operatorFindings or tenantFindings(<a valid client_id>)")
	}
	return func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		for k, vs := range q {
			if (k != "client_id" && k != "scope") || len(vs) != 1 {
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "only client_id or scope may be given, once each"})
				return
			}
		}
		var scope orchestrator.FindingsScope
		switch {
		case q.Has("client_id") && q.Has("scope"):
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "give client_id or scope=all, not both"})
			return
		case q.Has("client_id"):
			scope.ClientID = q.Get("client_id")
			if !orchestrator.ValidClientID(scope.ClientID) {
				writeJSON(w, http.StatusBadRequest, map[string]string{
					"error": "client_id must be 1-64 characters: letters, digits and . _ : - (starting with a letter or digit)",
				})
				return
			}
			if !access.allTenants && scope.ClientID != access.tenant {
				writeJSON(w, http.StatusForbidden, map[string]string{
					"error":  "this credential may read only its own tenant's findings",
					"reason": "TENANT_MISMATCH",
				})
				return
			}
		case q.Has("scope"):
			if q.Get("scope") != "all" {
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "scope must be all"})
				return
			}
			if !access.allTenants {
				writeJSON(w, http.StatusForbidden, map[string]string{
					"error":  "this credential may not read every tenant's findings; give its client_id",
					"reason": "ALL_TENANTS_FORBIDDEN",
				})
				return
			}
			scope.AllTenants = true
		default:
			writeJSON(w, http.StatusBadRequest, map[string]string{
				"error":  "findings are per tenant: give client_id=<tenant>, or scope=all for every tenant (operator only)",
				"reason": "FINDINGS_SCOPE_REQUIRED",
			})
			return
		}
		result, err := orch.RecordedFindings(r.Context(), scope)
		if err != nil {
			writeUpstreamError(w, "GET /revenue-recovery/findings", err)
			return
		}
		writeJSON(w, http.StatusOK, result)
	}
}

func main() {
	detectionURL := os.Getenv("DETECTION_SERVICE_URL")
	if detectionURL == "" {
		detectionURL = "http://localhost:8000"
	}
	ledgerURL := os.Getenv("LEDGER_SERVICE_URL")
	if ledgerURL == "" {
		ledgerURL = "http://localhost:8090"
	}
	// Same class of bug as ledger-rust's confirmed 0.0.0.0 finding: no host
	// in ":"+port means Go's net/http binds every network interface, not
	// just localhost. Fixed the same way — configurable, loopback default.
	bindAddr := os.Getenv("ORCHESTRATOR_BIND_ADDR")
	if bindAddr == "" {
		bindAddr = "127.0.0.1"
	}
	port := os.Getenv("ORCHESTRATOR_PORT")
	if port == "" {
		port = "8080"
	}

	// Fail closed, matching detection-py's own startup behavior: this
	// process refuses to start at all without both tokens configured,
	// rather than silently running unauthenticated or unable to reach
	// its upstream.
	detectionToken := os.Getenv("DETECTION_SERVICE_TOKEN")
	if detectionToken == "" {
		log.Fatal(
			"DETECTION_SERVICE_TOKEN is not set. orchestrator-go refuses to start " +
				"without it (fail closed, not open) — detection-py requires this exact " +
				"value as its ZBM_SERVICE_TOKEN, or every call to it will fail with 401.",
		)
	}
	orchestratorToken := os.Getenv("ORCHESTRATOR_SERVICE_TOKEN")
	if orchestratorToken == "" {
		log.Fatal(
			"ORCHESTRATOR_SERVICE_TOKEN is not set. orchestrator-go refuses to start " +
				"without it (fail closed, not open) — this is the token callers (e.g. the " +
				"dashboard) must present to reach /revenue-recovery/scan and /revenue-recovery/findings.",
		)
	}
	// ADR 0023: the token guards a public domain, so it must be a real secret, not a placeholder.
	if err := checkInboundToken(orchestratorToken, detectionToken, os.Getenv("LEDGER_SERVICE_TOKEN")); err != nil {
		log.Fatalf("orchestrator-go: REFUSING TO START — %v", err)
	}
	if err := checkRef("DETECTION_SERVICE_TOKEN", detectionToken); err != nil {
		log.Fatalf("orchestrator-go: REFUSING TO START — %v", err)
	}
	// Independent review, Sep 22 2026 (CONFIRMED): ledger-rust had zero
	// authentication and has now been fixed to fail closed on its own
	// LEDGER_SERVICE_TOKEN. This process must present that same token on
	// every call or every ledger write/read will fail with 401 — so this
	// fails closed here too, rather than starting and silently failing
	// every scan's ledger writes the first time one runs.
	ledgerToken := os.Getenv("LEDGER_SERVICE_TOKEN")
	if ledgerToken == "" {
		log.Fatal(
			"LEDGER_SERVICE_TOKEN is not set. orchestrator-go refuses to start " +
				"without it (fail closed, not open) — ledger-rust requires this exact " +
				"value, or every ledger write/read will fail with 401.",
		)
	}
	if err := checkRef("LEDGER_SERVICE_TOKEN", ledgerToken); err != nil {
		log.Fatalf("orchestrator-go: REFUSING TO START — %v", err)
	}

	allowFixtureScans, err := fixtureScansFromEnv(os.Getenv("ORCHESTRATOR_ALLOW_FIXTURE_SCANS"))
	if err != nil {
		log.Fatalf("orchestrator-go: REFUSING TO START — %v", err)
	}
	if allowFixtureScans {
		log.Printf("orchestrator-go: ORCHESTRATOR_ALLOW_FIXTURE_SCANS=1 — fixture scans write fixture findings to the ledger (dev/test only)")
	}

	guard, err := loadGuard(os.Getenv, orchestratorToken)
	if err != nil {
		log.Fatalf("orchestrator-go: REFUSING TO START — %v", err)
	}
	_, cfVersion := edge.CloudflareRanges()
	// AEGIS edge review M-2: say at start where the client address comes from (and the limits), in one parseable line
	log.Printf("orchestrator-go edge event=edge_config client_ip_source=%s rate_per_min=%s rate_burst=%s "+
		"auth_fail_max=%s auth_fail_window_s=%s valid_token_bypasses_lockout=true cloudflare_ranges=%q",
		guard.Source, envOr(ratePerMinEnv, defaultRatePerMin), envOr(rateBurstEnv, defaultRateBurst),
		envOr(authFailMaxEnv, defaultAuthFailMax), envOr(authFailWindowEnv, defaultAuthFailSecs), cfVersion)

	orch := orchestrator.New(detectionURL, detectionToken, ledgerURL, ledgerToken)

	srv := guardServer(newServer(bindAddr+":"+port, newMux(orch, orchestratorToken, allowFixtureScans)), guard)
	// Bind first, then announce: ORCHESTRATOR_PORT=0 lets the kernel pick a free port, and ORCHESTRATOR_PORT_FILE
	// (optional) receives the port actually bound, so a caller (the tests) never has to guess a free port and race
	// another process for it (fix wave 25, scout C2-1 — the ledger-rust LEDGER_PORT_FILE pattern, ADR 0003 §11).
	ln, err := net.Listen("tcp", srv.Addr)
	if err != nil {
		log.Fatalf("orchestrator-go: cannot listen on %s: %v", srv.Addr, err)
	}
	bound := strconv.Itoa(ln.Addr().(*net.TCPAddr).Port)
	if pf := os.Getenv("ORCHESTRATOR_PORT_FILE"); pf != "" {
		if err := publishPortFile(pf, bound); err != nil {
			log.Fatalf("orchestrator-go: REFUSING TO START — ORCHESTRATOR_PORT_FILE=%q: %v", pf, err)
		}
		removeOnStop(pf)
	}
	log.Printf("orchestrator-go listening on %s:%s (detection service at %s, ledger at %s)", bindAddr, bound, detectionURL, ledgerURL)
	log.Fatal(srv.Serve(ln))
}

// Token hygiene (ADR 0023; AEGIS A2 M-2, edge review L-1 and r2 NEW-1). The orchestrator's bearer is the only thing
// between its public domain and the Revenue Recovery routes, and the failed-auth lockout does NOT slow guessing of it
// (a request is compared against the token before any limit, so a valid token always passes; ADR 0023 §4). Token
// strength is therefore the control, and only generator-shaped tokens are accepted at start-up:
//   - exactly 64 lowercase hex characters (`openssl rand -hex 32`, 256 bits), or
//   - 43 or more base64url characters, [A-Za-z0-9_-], no padding (>= 256 bits; e.g.
//     `openssl rand -base64 32 | tr '+/' '-_' | tr -d '='`).
//
// On top of the shape, a token that a generator would practically never produce is refused (each rule's false-refusal
// rate on generated tokens is far below 1 in 10^8; TestGeneratedTokensAreNeverRefused): fewer than minDistinctChars
// different characters, a repeatWindow-character block occurring twice, a runWindow-character run of consecutive
// characters (0123456789...), a placeholder word, an unresolved Railway reference. It must also differ from the two
// tokens this process SENDS upstream (a compromised upstream must not learn the inbound token). The value never
// appears in a message.
const (
	hexTokenLen      = 64
	minBase64URLLen  = 43
	minDistinctChars = 10
	repeatWindow     = 10
	runWindow        = 10
	tokenMakeAdvice  = "make it with `openssl rand -hex 32`"
	inboundTokenName = "ORCHESTRATOR_SERVICE_TOKEN"
)

// unresolvedRefMarkers: a Railway variable reference that did not resolve reaches the process as its literal text,
// e.g. "${{FIN_ONBOARDING_CALLER_TOKEN}}" (finance-py config._check_ref, AEGIS night review M-2).
var unresolvedRefMarkers = []string{"${{", "{{", "}}"}

// placeholderWords: text a human types instead of a generated secret, spelled in the base64url alphabet (the only
// shape a word can appear in; hex holds none). Only words of 7 or more letters: a shorter word turns up by chance in
// random base64url often enough to refuse a real token.
var placeholderWords = []string{"changeme", "change-me", "change_me", "placeholder", "replaceme", "replace-me",
	"replace_me", "your-token", "your_token", "yourtoken", "example", "password", "passw0rd", "orchestrator",
	"qwertyuiop"}

// generatorShaped: 64 lowercase hex, or >= 43 base64url characters.
func generatorShaped(tok string) bool {
	if len(tok) == hexTokenLen {
		hex := true
		for i := 0; i < len(tok); i++ {
			c := tok[i]
			hex = hex && (c >= '0' && c <= '9' || c >= 'a' && c <= 'f')
		}
		if hex {
			return true
		}
	}
	if len(tok) < minBase64URLLen {
		return false
	}
	for i := 0; i < len(tok); i++ {
		c := tok[i]
		if !(c >= '0' && c <= '9' || c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c == '-' || c == '_') {
			return false
		}
	}
	return true
}

func distinctChars(tok string) int {
	seen := map[byte]bool{}
	for i := 0; i < len(tok); i++ {
		seen[tok[i]] = true
	}
	return len(seen)
}

func hasRepeatedBlock(tok string) bool {
	seen := map[string]bool{}
	for i := 0; i+repeatWindow <= len(tok); i++ {
		w := tok[i : i+repeatWindow]
		if seen[w] {
			return true
		}
		seen[w] = true
	}
	return false
}

func hasSequentialRun(tok string) bool {
	up, down := 1, 1
	for i := 1; i < len(tok); i++ {
		d := int(tok[i]) - int(tok[i-1])
		if d == 1 {
			up++
		} else {
			up = 1
		}
		if d == -1 {
			down++
		} else {
			down = 1
		}
		if up >= runWindow || down >= runWindow {
			return true
		}
	}
	return false
}

func hasPlaceholderWord(tok string) bool {
	low := strings.ToLower(tok)
	for _, w := range placeholderWords {
		if strings.Contains(low, w) {
			return true
		}
	}
	return false
}

// checkRef refuses a value holding an unresolved Railway reference (names the setting only).
func checkRef(name, v string) error {
	for _, m := range unresolvedRefMarkers {
		if strings.Contains(v, m) {
			return fmt.Errorf("%s holds an unresolved Railway reference (a '${{...}}' placeholder), not a token: "+
				"set the referenced variable in Railway, then redeploy", name)
		}
	}
	return nil
}

// checkInboundToken applies every rule above to ORCHESTRATOR_SERVICE_TOKEN; each rule has its own message.
func checkInboundToken(tok string, outbound ...string) error {
	const name = inboundTokenName
	if err := checkRef(name, tok); err != nil {
		return err
	}
	if !generatorShaped(tok) {
		return fmt.Errorf("%s must be exactly 64 lowercase hex characters (`openssl rand -hex 32`) or at least 43 "+
			"base64url characters [A-Za-z0-9_-] without padding; a hand-made token is refused because the lockout "+
			"does not slow guessing (ADR 0023 §4)", name)
	}
	if distinctChars(tok) < minDistinctChars {
		return fmt.Errorf("%s has fewer than %d different characters: not a generated secret; %s", name,
			minDistinctChars, tokenMakeAdvice)
	}
	if hasRepeatedBlock(tok) {
		return fmt.Errorf("%s repeats a %d-character block: not a generated secret; %s", name, repeatWindow,
			tokenMakeAdvice)
	}
	if hasSequentialRun(tok) {
		return fmt.Errorf("%s holds a run of %d consecutive characters (like 0123456789): not a generated secret; %s",
			name, runWindow, tokenMakeAdvice)
	}
	if hasPlaceholderWord(tok) {
		return fmt.Errorf("%s looks like a placeholder, not a generated secret; %s", name, tokenMakeAdvice)
	}
	for _, o := range outbound {
		if o != "" && subtle.ConstantTimeCompare([]byte(o), []byte(tok)) == 1 {
			return fmt.Errorf("%s must differ from DETECTION_SERVICE_TOKEN and LEDGER_SERVICE_TOKEN (tokens this "+
				"process sends upstream)", name)
		}
	}
	return nil
}

// fixtureScansFromEnv reads ORCHESTRATOR_ALLOW_FIXTURE_SCANS: unset, empty or
// "0" = refused (the production default), "1" = allowed. Anything else stops
// the start-up, so a typo cannot quietly leave fixture scans on or off.
func fixtureScansFromEnv(v string) (bool, error) {
	switch v {
	case "", "0":
		return false, nil
	case "1":
		return true, nil
	}
	return false, fmt.Errorf("ORCHESTRATOR_ALLOW_FIXTURE_SCANS must be unset, 0 or 1")
}

// publishPortFile writes the bound port to path atomically (a temp file in the same directory, then rename), so a
// reader sees either no file or the whole port. The file is a HINT, like ledger-rust's (ADR 0003 §11): a SIGKILL
// leaves it behind, so a reader checks the port (GET /health) and, if it started the process, that the process is
// still alive before trusting it.
func publishPortFile(path, port string) error {
	tmp, err := os.CreateTemp(filepath.Dir(path), "."+filepath.Base(path)+".tmp-*")
	if err != nil {
		return err
	}
	if _, err := fmt.Fprintf(tmp, "%s\n", port); err != nil {
		tmp.Close()
		os.Remove(tmp.Name())
		return err
	}
	if err := tmp.Close(); err != nil {
		os.Remove(tmp.Name())
		return err
	}
	if err := os.Rename(tmp.Name(), path); err != nil {
		os.Remove(tmp.Name())
		return err
	}
	return nil
}

// removeOnStop removes the port file on SIGINT/SIGTERM, then dies of the same signal (default disposition).
func removeOnStop(path string) {
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, syscall.SIGINT, syscall.SIGTERM)
	go func() {
		sig := <-ch
		os.Remove(path)
		signal.Reset(sig)
		_ = syscall.Kill(os.Getpid(), sig.(syscall.Signal))
	}()
}
