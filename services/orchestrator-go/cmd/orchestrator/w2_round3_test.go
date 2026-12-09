package main

// Lane W tester, round 3 (eng-wiring-2, Dec 9 2026): attacks on the builder's round-2 fixes (bb47cde): the
// whole-read check, outcome-keyed item events, resume (already_recorded), the 12 s reserve and the abort records.

import (
	"fmt"
	"net/http"
	"strings"
	"testing"
)

// itemsFor: the rr_recheck_run_item events of one fix.
func (e *w2Env) itemsFor(plan string) []map[string]any {
	out := []map[string]any{}
	for _, ev := range e.runEvents()["rr_recheck_run_item"] {
		if ev["subject_id"] == plan {
			out = append(out, ev)
		}
	}
	return out
}

func TestW2R3_AppendsBetweenVerifyAndReadAreNotAnIncompleteRead(t *testing.T) {
	// Another writer appends between the step's /ledger/verify and its entries read: the read is longer than the
	// verify count and has no gap. That is a whole read, not LEDGER_READ_INCOMPLETE.
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	e.led.mu.Lock()
	e.led.beforeRead = func(l *w2Ledger) {
		for i := 0; i < 3; i++ {
			l.push(map[string]any{"event_id": fmt.Sprintf("other.%d", i), "department": "seo", "event_type": "x",
				"actor": "seo_py", "subject_id": "c", "payload_sha256": w2Hash("x"), "summary": "x"})
		}
	}
	e.led.mu.Unlock()
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK || len(run.Items) != 2 {
		t.Fatalf("a whole read with concurrent appends = %d %.300s", code, body)
	}
}

func TestW2R3_HiddenEntriesCompensatedByNewWritesAreStillIncomplete(t *testing.T) {
	// The scoped read hides 2 rr_fix entries per fix while other writers add as many visible entries in between, so
	// the count read reaches the verify count: the gap must still be caught.
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	e.led.mu.Lock()
	e.led.hideDept = "rr_fix"
	hidden := 0
	for _, en := range e.led.entries {
		if en["department"] == "rr_fix" {
			hidden++
		}
	}
	e.led.beforeRead = func(l *w2Ledger) {
		for i := 0; i < hidden; i++ {
			l.push(map[string]any{"event_id": fmt.Sprintf("other.%d", i), "department": "seo", "event_type": "x",
				"actor": "seo_py", "subject_id": "c", "payload_sha256": w2Hash("x"), "summary": "x"})
		}
	}
	e.led.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusServiceUnavailable || !strings.Contains(body, "LEDGER_READ_INCOMPLETE") {
		t.Fatalf("hidden rr_fix compensated by new writes = %d %.300s", code, body)
	}
	e.assertNothingRechecked(t)
}

func TestW2R3_UndoAfterARecheckIsNotReportedAsAFixedFix(t *testing.T) {
	// Run 1 re-checks a fix: fixed. A person then applies its undo plan (Lane B: the undo's applied check reads the
	// same held snapshot, so no new sync is needed). Run 2 on the same snapshot must report the fix as undone, not
	// replay "already recorded: fixed" for a fix that is no longer in place.
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	if code, _, body := e.recheck(t, "acme", acme.findings); code != http.StatusOK {
		t.Fatalf("run 1 = %d %.300s", code, body)
	}
	e.led.undoApplied("acme", acme.plans[0], acme.fids[0])
	e.det.setPlan(acme.plans[0], w2Plan{"acme", acme.fids[0], "fix", "undone"})
	e.det.setPlan(w2PlanID("undo-of-"+acme.plans[0]), w2Plan{"acme", acme.fids[0], "undo", "applied"})
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK {
		t.Fatalf("run 2 = %d %.300s", code, body)
	}
	for _, it := range run.Items {
		if it.FixID == acme.plans[0] && (it.Outcome != "skipped" || it.Status == "fixed") {
			t.Errorf("an undone fix is reported %q status %q (reason %q): already_recorded hides the undo",
				it.Outcome, it.Status, it.Reason)
		}
	}
}

func TestW2R3_ResumeAfterAFailedItemWriteRecordsEachOutcomeOnce(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 4)
	e.led.mu.Lock()
	e.led.failEventPrefix, e.led.failEventAfter = "rrk.i.", 2 // the 3rd item write fails
	e.led.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	if code == http.StatusOK {
		t.Fatalf("run with a failing item write = 200 %.300s", body)
	}
	first := len(e.det.calls())
	e.led.mu.Lock()
	e.led.failEventPrefix = ""
	e.led.mu.Unlock()
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK || len(run.Items) != 4 {
		t.Fatalf("resumed run = %d %.300s", code, body)
	}
	resent := len(e.det.calls()) - first
	if resent != 2 {
		t.Errorf("the resumed run sent %d re-checks, want 2 (the fix whose item was lost, and the one not reached)",
			resent)
	}
	done := 0
	for _, it := range run.Items {
		if it.Outcome != "rechecked" || it.Status != "fixed" {
			t.Errorf("item %+v", it)
		}
		if it.AlreadyRecorded {
			done++
		}
	}
	if done != 2 {
		t.Errorf("already_recorded items %d, want 2", done)
	}
	for _, p := range acme.plans {
		if n := len(e.itemsFor(p)); n != 1 {
			t.Errorf("fix %s: %d item events, want 1", p[:14], n)
		}
	}
}

func TestW2R3_RefusedThenRecheckedThenReplayed(t *testing.T) {
	// A refusal (409 RECHECK_IN_PROGRESS) and a later success are two outcomes of one fix on one snapshot: two
	// events, each once; a third run adds nothing and sends nothing.
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 1)
	e.det.mu.Lock()
	e.det.recheckStatus = http.StatusConflict
	e.det.mu.Unlock()
	for i := 0; i < 2; i++ {
		if code, _, body := e.recheck(t, "acme", acme.findings); code != http.StatusOK {
			t.Fatalf("refused run %d = %d %.300s", i, code, body)
		}
	}
	e.det.mu.Lock()
	e.det.recheckStatus = 0
	e.det.mu.Unlock()
	for i := 0; i < 2; i++ {
		if code, _, body := e.recheck(t, "acme", acme.findings); code != http.StatusOK {
			t.Fatalf("run %d = %d %.300s", i, code, body)
		}
	}
	if n := len(e.det.calls()); n != 3 {
		t.Errorf("re-check calls %d, want 3 (2 refused, 1 result, then none)", n)
	}
	evs := e.itemsFor(acme.plans[0])
	outcomes := []string{}
	for _, ev := range evs {
		outcomes = append(outcomes, fmt.Sprint(ev["summary"]))
	}
	if len(evs) != 2 {
		t.Errorf("item events %d, want 2 (refused once, rechecked once): %v", len(evs), outcomes)
	}
}

func TestW2R3_AbortRecordsSayWhy(t *testing.T) {
	// The aborted event is the only durable account of a stopped run: it must name the cause, not "internal error".
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 1)
	e.led.event("rr_fix", "rr_fix_plan_applied_by_human", "acme", "rrx.bad.applied", "rrx1 applied")
	code, _, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusServiceUnavailable {
		t.Fatalf("malformed record = %d %.300s", code, body)
	}
	ab := e.runEvents()["rr_recheck_run_aborted"]
	if len(ab) != 1 {
		t.Fatalf("aborted events %d", len(ab))
	}
	sum := fmt.Sprint(ab[0]["summary"])
	if strings.Contains(sum, "internal error") || !strings.Contains(strings.ToLower(sum), "applied record") {
		t.Errorf("aborted summary does not say why: %q", sum)
	}
	if n := len(e.runEvents()["rr_recheck_run_started"]); n != 0 {
		t.Logf("note: started events %d", n)
	}
}

func TestW2R3_DeadlineStopIsRecordedAsTheBudget(t *testing.T) {
	if testing.Short() {
		t.Skip("waits out the 60 s handler budget")
	}
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 700)
	e.det.mu.Lock()
	e.det.delay = 100 * 1e6 // 100 ms
	e.det.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusServiceUnavailable || !strings.Contains(body, "RUN_DEADLINE_REACHED") {
		t.Fatalf("budget stop = %d %.300s", code, body)
	}
	if strings.Contains(body, "unreachable") {
		t.Errorf("budget stop blamed on detection-py: %.300s", body)
	}
	ab := e.runEvents()["rr_recheck_run_aborted"]
	if len(ab) != 1 {
		t.Fatalf("aborted events %d", len(ab))
	}
	sum := fmt.Sprint(ab[0]["summary"])
	if strings.Contains(sum, "internal error") || strings.Contains(sum, "unreachable") {
		t.Errorf("aborted summary does not say the budget ran out: %q", sum)
	}
	e.det.mu.Lock()
	n := e.det.inFlight
	e.det.mu.Unlock()
	if n != 0 {
		t.Errorf("re-checks still in flight after the answer: %d", n)
	}
}
