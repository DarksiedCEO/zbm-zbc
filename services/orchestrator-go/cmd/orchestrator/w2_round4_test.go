package main

// Lane W, approved fix round 4 (Dec 9 2026): regressions for W2-5 and W2-6 through the real route
// (POST /revenue-recovery/recheck-applied-fixes) against the fake detection-py and ledger-rust.

import (
	"fmt"
	"net/http"
	"strings"
	"testing"
)

// W2-5: the plan is read before an earlier run's outcome is honoured. Undone after a "fixed" re-check on the same
// snapshot: skipped fix_undone, the skip is on the ledger, nothing is re-checked, and it stays skipped on replay.
func TestW2R4_UndoneAfterARecheckIsSkippedAndRecorded(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	if code, _, body := e.recheck(t, "acme", acme.findings); code != http.StatusOK {
		t.Fatalf("run 1 = %d %.300s", code, body)
	}
	before := len(e.det.calls())
	e.led.undoApplied("acme", acme.plans[0], acme.fids[0])
	e.det.setPlan(acme.plans[0], w2Plan{"acme", acme.fids[0], "fix", "undone"})
	e.det.setPlan(w2PlanID("undo-of-"+acme.plans[0]), w2Plan{"acme", acme.fids[0], "undo", "applied"})
	for run := 2; run <= 3; run++ {
		code, res, body := e.recheck(t, "acme", acme.findings)
		if code != http.StatusOK {
			t.Fatalf("run %d = %d %.300s", run, code, body)
		}
		got := map[string]string{}
		for _, it := range res.Items {
			got[it.FixID] = fmt.Sprintf("%s/%s/%s/%v", it.Outcome, it.Reason, it.Status, it.AlreadyRecorded)
		}
		if got[acme.plans[0]] != "skipped/fix_undone//false" {
			t.Errorf("run %d: undone fix = %q, want skipped/fix_undone", run, got[acme.plans[0]])
		}
		if !strings.HasPrefix(got[acme.plans[1]], "rechecked/") || !strings.HasSuffix(got[acme.plans[1]], "/true") {
			t.Errorf("run %d: the fix still applied = %q, want its earlier outcome (already_recorded)", run,
				got[acme.plans[1]])
		}
	}
	if n := len(e.det.calls()) - before; n != 0 {
		t.Errorf("re-checks sent after the undo: %d, want 0", n)
	}
	var skipped int
	for _, ev := range e.itemsFor(acme.plans[0]) {
		if strings.Contains(fmt.Sprint(ev["summary"]), "o=skipped s=- r=fix_undone ") {
			skipped++
		}
	}
	if skipped != 1 {
		t.Errorf("fix_undone item events on the ledger: %d, want 1 (recorded once, replayed identically)", skipped)
	}
}

// W2-6: the abort record of a LEDGER_STATE_INVALID run names the cause in the orchestrator's own words.
func TestW2R4_LedgerStateInvalidAbortNamesTheCause(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 1)
	e.led.event("rr_fix", "rr_fix_plan_applied_by_human", "acme", "rrx.bad.applied", "rrx1 applied")
	if code, _, body := e.recheck(t, "acme", acme.findings); code != http.StatusServiceUnavailable ||
		!strings.Contains(body, "LEDGER_STATE_INVALID") {
		t.Fatalf("malformed record = %d %.300s", code, body)
	}
	ab := e.runEvents()["rr_recheck_run_aborted"]
	if len(ab) != 1 {
		t.Fatalf("aborted events %d", len(ab))
	}
	want := "ledger read failed: the ledger holds an rr_fix applied record of this client whose event id is not " +
		"rrx.<plan_id>.applied"
	if sum := fmt.Sprint(ab[0]["summary"]); !strings.HasSuffix(sum, want) {
		t.Errorf("aborted summary %q, want it to end %q", sum, want)
	}
}
