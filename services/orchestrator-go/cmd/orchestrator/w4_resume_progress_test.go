package main

// Lane W wiring-4 (Dec 11 2026), AEGIS rt-inquisitor E3: after a deadline stop (503 RUN_DEADLINE_REACHED), running
// the step again must make forward progress and finish. Before the fix every re-run re-read the plan of each fix an
// earlier run had recorded, one at a time and first, and stopped at the same place (runs 2 and 3 reached 0 new fixes).
// The route's 60 s handler budget is scaled to a 15 s context (12 s reserve + 3 s of work), and the latencies with it:
// each re-check and (from run 2 on) each fix-plan read answers in 100 ms; 40 applied fixes.

import (
	"context"
	"encoding/json"
	"errors"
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

func TestW4_RunsAfterADeadlineStopFinishEveryFix(t *testing.T) {
	if testing.Short() {
		t.Skip("waits out three scaled 3 s run budgets")
	}
	const fixes, maxRuns = 40, 3
	det, led := newW2Detection(), newW2Ledger()
	target, _ := url.Parse(det.server(t).URL)
	rp := httputil.NewSingleHostReverseProxy(target)
	var mu sync.Mutex
	planDelay := time.Duration(0)
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, "/revenue-recovery/fix-plans/") {
			mu.Lock()
			d := planDelay
			mu.Unlock()
			time.Sleep(d)
		}
		rp.ServeHTTP(w, r)
	}))
	t.Cleanup(proxy.Close)
	orch := orchestrator.New(proxy.URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(limitRequests(newMux(orch, routeTestToken, true)))
	t.Cleanup(srv.Close)
	e := &w2Env{det: det, led: led, srv: srv}
	acme := e.tenant(t, "acme", fixes)
	var fs []client.Finding
	if err := json.Unmarshal(acme.findings, &fs); err != nil {
		t.Fatal(err)
	}
	reached := func() int {
		m := map[string]bool{}
		for _, c := range det.calls() {
			m[c.FixID] = true
		}
		return len(m)
	}
	run := func() (*orchestrator.RecheckRunResult, error) {
		ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		defer cancel()
		return orch.RunRecheck(ctx, orchestrator.RecheckRunRequest{ClientID: "acme", Findings: fs})
	}
	det.mu.Lock()
	det.delay = 100 * time.Millisecond
	det.mu.Unlock()

	_, err := run()
	var re *orchestrator.RequestError
	if !errors.As(err, &re) || re.Reason != "RUN_DEADLINE_REACHED" {
		t.Fatalf("run 1 = %v, want a RUN_DEADLINE_REACHED stop (the scaled budget must cut it off)", err)
	}
	prev := reached()
	if prev == 0 || prev >= fixes {
		t.Fatalf("run 1 reached %d of %d fixes; the scenario needs a partial run", prev, fixes)
	}
	mu.Lock()
	planDelay = 100 * time.Millisecond
	mu.Unlock()

	var final *orchestrator.RecheckRunResult
	for n := 2; n <= maxRuns && final == nil; n++ {
		res, err := run()
		now := reached()
		t.Logf("run %d: err=%v, fixes re-checked so far %d of %d", n, err, now, fixes)
		switch {
		case err == nil:
			final = res
		case errors.As(err, &re) && re.Reason == "RUN_DEADLINE_REACHED":
			if now <= prev {
				t.Fatalf("run %d stopped at the deadline with no new fix re-checked (%d of %d): no forward progress",
					n, now, fixes)
			}
		default:
			t.Fatalf("run %d = %v", n, err)
		}
		prev = now
	}
	if final == nil {
		t.Fatalf("no run of 2..%d finished all %d fixes", maxRuns, fixes)
	}
	if reached() != fixes || final.AppliedFixes != fixes || len(final.Items) != fixes {
		t.Fatalf("finished run: reached %d, applied %d, items %d; want %d each", reached(), final.AppliedFixes,
			len(final.Items), fixes)
	}
	for i, it := range final.Items {
		if it.FixID != acme.plans[i] {
			t.Errorf("item %d is fix %s, want %s (items keep ledger order)", i, it.FixID, acme.plans[i])
		}
		if it.Outcome != orchestrator.RecheckOutcomeRechecked || it.Status != "fixed" {
			t.Errorf("item %d = %+v", i, it)
		}
	}
	for _, p := range acme.plans {
		if n := len(e.itemsFor(p)); n != 1 {
			t.Errorf("fix %s: %d item events on the ledger, want 1 (each outcome recorded once)", p[:14], n)
		}
	}
	if n := len(e.runEvents()["rr_recheck_run_completed"]); n != 1 {
		t.Errorf("completed events %d, want 1", n)
	}
	for _, ab := range e.runEvents()["rr_recheck_run_aborted"] {
		sum, _ := ab["summary"].(string)
		if !strings.Contains(sum, "deadline") || strings.Contains(sum, "unreachable") {
			t.Errorf("aborted summary does not name the budget: %q", sum)
		}
	}
}

// W2-5 still holds on the parallel path: when several fixes an earlier run re-checked are later undone, a re-run
// skips each fix_undone (recorded once), replays only the ones still applied, and sends no re-check.
func TestW4_ParallelReadOfEarlierFixesStillHonoursUndo(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 20)
	if code, _, body := e.recheck(t, "acme", acme.findings); code != http.StatusOK {
		t.Fatalf("run 1 = %d %.300s", code, body)
	}
	before := len(e.det.calls())
	undone := map[string]bool{}
	for i := 0; i < len(acme.plans); i += 3 {
		p := acme.plans[i]
		undone[p] = true
		e.led.undoApplied("acme", p, acme.fids[i])
		e.det.setPlan(p, w2Plan{"acme", acme.fids[i], "fix", "undone"})
		e.det.setPlan(w2PlanID("undo-of-"+p), w2Plan{"acme", acme.fids[i], "undo", "applied"})
	}
	for run := 2; run <= 3; run++ {
		code, res, body := e.recheck(t, "acme", acme.findings)
		if code != http.StatusOK {
			t.Fatalf("run %d = %d %.300s", run, code, body)
		}
		for _, it := range res.Items {
			switch {
			case undone[it.FixID]:
				if it.Outcome != "skipped" || it.Reason != "fix_undone" || it.AlreadyRecorded {
					t.Errorf("run %d: undone fix %s = %+v", run, it.FixID[:14], it)
				}
			case strings.HasPrefix(it.FixID, "rrfp1-") && it.Outcome == "skipped" && it.Reason == "not_a_fix_plan":
			default:
				if it.Outcome != "rechecked" || !it.AlreadyRecorded {
					t.Errorf("run %d: applied fix %s = %+v, want its earlier outcome", run, it.FixID[:14], it)
				}
			}
		}
	}
	if n := len(e.det.calls()) - before; n != 0 {
		t.Errorf("re-checks sent after the undo: %d, want 0", n)
	}
	for p := range undone {
		var skipped int
		for _, ev := range e.itemsFor(p) {
			if strings.Contains(ev["summary"].(string), "o=skipped s=- r=fix_undone ") {
				skipped++
			}
		}
		if skipped != 1 {
			t.Errorf("fix %s: fix_undone item events %d, want 1", p[:14], skipped)
		}
	}
}
