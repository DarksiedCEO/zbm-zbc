package main

// Wiring-8 rule tests (falcon: rules before code). WQ5-2 came back narrower on e1b4fe5 (rt-siphon RT6_POOL_STALL):
// phase 3 started its re-sends in ledger order from the head on every run, so once enough persistent slow refusals
// sat at the head (S >= 8 x ceil(W/L)) every run re-sent the same head and stalled. Same class two rounds running:
// the fix must guarantee progress by construction. Rule: phase-3 re-sends start fewest prior re-send attempts first
// (each refused re-send is recorded on the ledger for this snapshot), then oldest attempt first, then ledger order;
// writes stay in ledger order. So every refused fix is re-sent within ceil(S/8)+1 runs, whatever the head holds.
// Fake data, loopback only; helpers are w8* so the red team's zz_ probe copies still compile next to this file.

import (
	"context"
	"fmt"
	"net/http"
	"strings"
	"testing"
	"time"
)

// W8-1: S slow refusals at the head of the ledger, F fixes behind them that detection-py now answers at once. With the
// production ratio (625 ms per slow refusal in a 3 s usable window: 40 starts per run) and with a refusal latency past
// the whole usable window (4 s: one start per worker, 8 per run, the tightest case), every one of the F fixes is
// re-sent within ceil(S/8)+1 deadline-limited runs. Then the slow refusals turn fast (still refused) and the next run
// answers 200 with every fix decided.
func TestW8_EveryRefusedFixIsReSentWithinABoundOfRuns(t *testing.T) {
	for _, c := range []struct {
		slow, fixes int
		delay       time.Duration
	}{
		{48, 60, 625 * time.Millisecond}, // the red team's case: 48 > 8 x 5 starts per run
		{16, 24, 4 * time.Second},        // one start per worker per run: the bound is tight
	} {
		t.Run(fmt.Sprintf("slow%d_%s", c.slow, c.delay), func(t *testing.T) {
			bound := (c.slow+7)/8 + 1
			e := newW6Env(t)
			acme := e.tenant(t, "acme", c.fixes)
			e.det.mu.Lock()
			e.det.recheckStatus = http.StatusConflict // run 0: every re-check refused (closed code), fast
			e.det.mu.Unlock()
			if _, err, _ := e.run(context.Background(), acme); err != nil {
				t.Fatalf("run 0: %v", err)
			}
			e.det.mu.Lock()
			e.det.recheckStatus = 0
			e.det.mu.Unlock()
			e.mu.Lock()
			for i := 0; i < c.slow; i++ {
				e.slowRefuse[acme.plans[i]] = c.delay
			}
			e.mu.Unlock()
			sent := map[string]int{} // fast fix -> the run that first re-sent it
			var answers []string
			for run := 1; run <= bound; run++ {
				ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
				_, err, calls := e.run(ctx, acme)
				cancel()
				answers = append(answers, w6Answer(err))
				for _, f := range calls {
					if _, ok := sent[f]; !ok {
						sent[f] = run
					}
				}
			}
			for i := c.slow; i < c.fixes; i++ {
				if _, ok := sent[acme.plans[i]]; !ok {
					t.Fatalf("fast fix %d never re-sent within %d runs (answers %v)", i, bound, answers)
				}
			}
			e.mu.Lock()
			for i := 0; i < c.slow; i++ {
				e.slowRefuse[acme.plans[i]] = time.Nanosecond // detection-py's load is gone: refused at once
			}
			e.mu.Unlock()
			ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
			res, err, _ := e.run(ctx, acme)
			cancel()
			if err != nil {
				t.Fatalf("the run after the bound answered %v, want 200 (answers %v)", err, answers)
			}
			fixed, refused := 0, 0
			for _, it := range res.Items {
				switch {
				case it.Status == "fixed":
					fixed++
				case it.Outcome == "refused":
					refused++
				}
			}
			if len(res.Items) != c.fixes || fixed != c.fixes-c.slow || refused != c.slow {
				t.Fatalf("200 run: %d items, %d fixed, %d refused; want %d, %d, %d", len(res.Items), fixed, refused,
					c.fixes, c.fixes-c.slow, c.slow)
			}
			if e.maxFlight > 8 {
				t.Fatalf("%d re-checks in flight at once, bound is 8", e.maxFlight)
			}
		})
	}
}

// W8-2: every phase-3 re-send that detection-py refuses is counted on the ledger for this snapshot: one
// rr_recheck_resend_refused event per fix and run (department revenue_recovery, subject the fix), while the item
// outcome itself stays recorded once (W2-3). A phase-1 refusal is not a re-send and a re-send answered with a result
// is not a refused attempt. The answer's ledger_events_created counts the attempt events the run wrote.
func TestW8_EachRefusedReSendIsCountedOnTheLedger(t *testing.T) {
	e := newW6Env(t)
	acme := e.tenant(t, "acme", 3)
	e.det.mu.Lock()
	e.det.recheckStatus = http.StatusConflict
	e.det.mu.Unlock()
	attempts := func() map[string]int {
		out := map[string]int{}
		for _, ev := range e.runEvents()["rr_recheck_resend_refused"] {
			id, _ := ev["event_id"].(string)
			if !strings.HasPrefix(id, "rrk.r.") || ev["department"] != "revenue_recovery" {
				t.Fatalf("attempt event %v is not rrk.r.* in revenue_recovery", ev)
			}
			if sum := w6Summary(ev); !strings.HasPrefix(sum, "rrk1 resend_refused fix="+w6Subject(ev)+" run=") ||
				!strings.HasSuffix(sum, " c=RECHECK_IN_PROGRESS") {
				t.Fatalf("attempt summary %q does not name the fix, the run and detection-py's code", sum)
			}
			out[w6Subject(ev)]++
		}
		return out
	}
	created := []int{}
	for run := 0; run < 3; run++ {
		res, err, _ := e.run(context.Background(), acme)
		if err != nil {
			t.Fatalf("refused run %d: %v", run, err)
		}
		created = append(created, res.LedgerEventsCreated)
		got := attempts()
		for _, p := range acme.plans {
			if got[p] != run {
				t.Fatalf("after run %d fix %s has %d refused re-sends on the ledger, want %d", run, p[:14], got[p], run)
			}
		}
	}
	if created[1] != 2+3 || created[2] != 2+3 { // started + completed + one attempt per fix; items already present
		t.Errorf("ledger_events_created per run %v, want runs 1 and 2 to count 2 run events + 3 attempts", created)
	}
	perFix := map[string]int{}
	for _, ev := range e.runEvents()["rr_recheck_run_item"] {
		perFix[w6Subject(ev)]++
	}
	for _, p := range acme.plans {
		if perFix[p] != 1 {
			t.Errorf("fix %s: refused outcome recorded %d times, want once", p[:14], perFix[p])
		}
	}
	e.det.mu.Lock()
	e.det.recheckStatus = 0
	e.det.mu.Unlock()
	if _, err, _ := e.run(context.Background(), acme); err != nil {
		t.Fatalf("passing run: %v", err)
	}
	for _, p := range acme.plans {
		if attempts()[p] != 2 {
			t.Errorf("a re-send answered with a result added a refused attempt for %s", p[:14])
		}
	}
}
