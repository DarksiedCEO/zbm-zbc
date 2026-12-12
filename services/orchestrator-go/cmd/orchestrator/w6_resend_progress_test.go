package main

// Wiring-6 rule tests (falcon: rules before code). WQ5-2 (C3, liveness): the phase-3 re-send of refused fixes must
// make progress across runs. Adapted from the AEGIS rt-siphon probe TestRT5_ResendPhaseNeverCompletes @ 0f7c1b4
// (helpers renamed w6* so the red team's zz_ probe copies still compile next to this file). Fake data, loopback only.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

type w6Env struct {
	*w2Env
	orch       *orchestrator.Orchestrator
	mu         sync.Mutex
	slowRefuse map[string]time.Duration // fix id -> delay before a closed-code refusal answered at the proxy
	delayPass  map[string]time.Duration // fix id -> delay before the re-check is passed on to detection-py
	runCalls   []string                 // re-check fix ids, in arrival order, for the current run
	inFlight   int
	maxFlight  int
}

func newW6Env(t *testing.T) *w6Env {
	t.Helper()
	det, led := newW2Detection(), newW2Ledger()
	e := &w6Env{slowRefuse: map[string]time.Duration{}, delayPass: map[string]time.Duration{}}
	u, _ := url.Parse(det.server(t).URL)
	rp := httputil.NewSingleHostReverseProxy(u)
	dp := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodPost && r.URL.Path == "/revenue-recovery/recheck" {
			raw, _ := io.ReadAll(r.Body)
			r.Body = io.NopCloser(bytes.NewReader(raw))
			var b struct {
				Fix struct {
					FixID string `json:"fix_id"`
				} `json:"fix"`
			}
			_ = json.Unmarshal(raw, &b)
			e.mu.Lock()
			e.runCalls = append(e.runCalls, b.Fix.FixID)
			e.inFlight++
			e.maxFlight = max(e.maxFlight, e.inFlight)
			d, slow := e.slowRefuse[b.Fix.FixID]
			dp := e.delayPass[b.Fix.FixID]
			e.mu.Unlock()
			time.Sleep(dp)
			defer func() { e.mu.Lock(); e.inFlight--; e.mu.Unlock() }()
			if slow && d > 0 {
				time.Sleep(d)
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(http.StatusConflict)
				_, _ = w.Write([]byte(`{"detail":{"code":"RECHECK_IN_PROGRESS","message":"one re-check of a finding runs at a time"}}`))
				return
			}
		}
		rp.ServeHTTP(w, r)
	}))
	t.Cleanup(dp.Close)
	e.orch = orchestrator.New(dp.URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(limitRequests(newMux(e.orch, routeTestToken, true)))
	t.Cleanup(srv.Close)
	e.w2Env = &w2Env{det: det, led: led, srv: srv}
	return e
}

func (e *w6Env) run(ctx context.Context, tn *w2Tenant) (*orchestrator.RecheckRunResult, error, []string) {
	e.mu.Lock()
	e.runCalls = nil
	e.mu.Unlock()
	var fs []client.Finding
	_ = json.Unmarshal(tn.findings, &fs)
	res, err := e.orch.RunRecheck(ctx, orchestrator.RecheckRunRequest{ClientID: tn.client, Findings: fs})
	e.mu.Lock()
	calls := append([]string(nil), e.runCalls...)
	e.mu.Unlock()
	return res, err, calls
}

func w6Answer(err error) string {
	if err == nil {
		return "200"
	}
	var re *orchestrator.RequestError
	if errors.As(err, &re) {
		return re.Reason
	}
	return "err"
}

// W6-1: 5 refusals that stay slow ahead of 25 fixes detection-py would now pass. Within a bounded number of
// deadline-limited runs every one of the 25 is re-sent, and a run answers 200 with every fix in its items.
func TestW6_ResendPhaseMakesProgressAcrossRuns(t *testing.T) {
	if testing.Short() {
		t.Skip("slow: deadline-limited runs")
	}
	const fixes, slow, maxRuns = 30, 5, 3
	e := newW6Env(t)
	acme := e.tenant(t, "acme", fixes)
	e.det.mu.Lock()
	e.det.recheckStatus = http.StatusConflict // run 1: every re-check refused (closed code), fast
	e.det.mu.Unlock()
	if _, err, _ := e.run(context.Background(), acme); err != nil {
		t.Fatalf("run 1: %v", err)
	}
	e.det.mu.Lock()
	e.det.recheckStatus = 0
	e.det.mu.Unlock()
	e.mu.Lock()
	for i := 0; i < slow; i++ {
		e.slowRefuse[acme.plans[i]] = 2 * time.Second
	}
	e.mu.Unlock()
	sent := map[string]bool{}
	ok := false
	var answers []string
	for run := 0; run < maxRuns && !ok; run++ {
		ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		res, err, calls := e.run(ctx, acme)
		cancel()
		for _, c := range calls {
			sent[c] = true
		}
		answers = append(answers, w6Answer(err))
		if err == nil {
			ok = true
			if len(res.Items) != fixes {
				t.Fatalf("200 run has %d items, want %d", len(res.Items), fixes)
			}
			fixed := 0
			for _, it := range res.Items {
				if it.Status == "fixed" {
					fixed++
				}
			}
			if fixed != fixes-slow {
				t.Fatalf("200 run: %d fixed, want %d", fixed, fixes-slow)
			}
		}
	}
	for i := slow; i < fixes; i++ {
		if !sent[acme.plans[i]] {
			t.Fatalf("fix %d never re-sent within %d runs (answers %v)", i, maxRuns, answers)
		}
	}
	if !ok {
		t.Fatalf("no run answered 200 within %d runs: %v", maxRuns, answers)
	}
	if e.maxFlight > 8 {
		t.Fatalf("%d re-checks in flight at once, bound is 8", e.maxFlight)
	}
}

// W6-2 (edited in wiring-9): phase 3 records its answers in the run's start order (orchestrator.ResendStartOrder of
// the phase-3 set's size, this tenant's earlier runs and the run id), whatever order they arrive in: here later fixes
// answer first (completion order is the reverse of ledger order), and every item is still written in start order.
func TestW6_ResendRecordsInStartOrder(t *testing.T) {
	e := newW6Env(t)
	acme := e.tenant(t, "acme", 12)
	e.det.mu.Lock()
	e.det.recheckStatus = http.StatusConflict
	e.det.mu.Unlock()
	if _, err, _ := e.run(context.Background(), acme); err != nil {
		t.Fatalf("run 1: %v", err)
	}
	e.det.mu.Lock()
	e.det.recheckStatus = 0
	e.det.mu.Unlock()
	e.mu.Lock()
	for i, p := range acme.plans {
		e.delayPass[p] = time.Duration(len(acme.plans)-i) * 40 * time.Millisecond
	}
	e.mu.Unlock()
	n0 := len(e.runEvents()["rr_recheck_run_item"])
	res, err, _ := e.run(context.Background(), acme)
	if err != nil {
		t.Fatalf("run 2: %v", err)
	}
	var subj []string
	for _, ev := range e.runEvents()["rr_recheck_run_item"][n0:] {
		subj = append(subj, w6Subject(ev))
	}
	order := orchestrator.ResendStartOrder(len(acme.plans), 1, res.RunID) // one earlier run of this tenant
	if len(subj) != len(order) {
		t.Fatalf("%d items written, want %d", len(subj), len(order))
	}
	for k, pos := range order {
		if subj[k] != acme.plans[pos] {
			t.Fatalf("item %d written for %s, want start order %v (ledger positions)", k, subj[k], order)
		}
	}
	for i, it := range res.Items { // the answer's items stay in ledger order
		if it.FixID != acme.plans[i] {
			t.Fatalf("answer item %d is %s, want ledger order", i, it.FixID)
		}
	}
}

func w6Subject(ev map[string]any) string { s, _ := ev["subject_id"].(string); return s }

// W6-3 (info): a caller that cancels is not told, nor recorded as, the orchestrator's own budget running out.
func TestW6_CallerCancelIsNotTheDeadline(t *testing.T) {
	e := newW6Env(t)
	acme := e.tenant(t, "acme", 3)
	e.mu.Lock()
	e.delayPass[acme.plans[0]] = 2 * time.Second
	e.mu.Unlock()
	ctx, cancel := context.WithCancel(context.Background())
	time.AfterFunc(300*time.Millisecond, cancel)
	_, err, _ := e.run(ctx, acme)
	var re *orchestrator.RequestError
	if !errors.As(err, &re) || re.Reason != "RUN_CANCELLED" || strings.Contains(re.Msg, "time budget") {
		t.Fatalf("answer %v, want RUN_CANCELLED not naming the time budget", err)
	}
	ab := e.runEvents()["rr_recheck_run_aborted"]
	if len(ab) == 0 {
		t.Fatalf("no abort recorded")
	}
	sum := w6Summary(ab[len(ab)-1])
	if !strings.Contains(sum, "caller cancelled the run") || strings.Contains(sum, "deadline") ||
		strings.Contains(sum, "internal error") {
		t.Fatalf("abort reason %q, want the caller's cancel", sum)
	}
}

func w6Summary(ev map[string]any) string { s, _ := ev["summary"].(string); return s }
