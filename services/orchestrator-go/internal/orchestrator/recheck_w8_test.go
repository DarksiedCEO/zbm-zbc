package orchestrator

// Lane W wiring-8 (Dec 11 2026) rule tests: W13 pin (rt-mutagen, info) and the phase-3 fairness rules (WQ5-2 by
// construction: see cmd/orchestrator/w8_resend_fairness_test.go for the end-to-end rule).

import (
	"context"
	"errors"
	"fmt"
	"math/rand"
	"strings"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
)

// W13: Lane B writes kind=undo in lower case (detection-py rr_fix/service.py). Any other spelling of the kind is not an
// undo by the ledger's record, so a case-insensitive compare must not slip in.
func TestW8_AppliedKindIsUndoIsCaseSensitive(t *testing.T) {
	p := w5Plan
	for _, kind := range []string{"kind=UNDO", "kind=Undo", "kind=uNdo", "KIND=undo", "Kind=undo"} {
		s := "rrx1 applied by human client=" + w5Tenant + " plan=" + p + " " + kind + " by=op-7 steps=1"
		if appliedKindIsUndo(s, p) {
			t.Errorf("appliedKindIsUndo(%q) = true, want false: only kind=undo is Lane B's undo", s)
		}
	}
	if !appliedKindIsUndo("rrx1 applied by human client="+w5Tenant+" plan="+p+" kind=undo by=op-7 steps=1", p) {
		t.Fatalf("the lower-case kind=undo is no longer an undo")
	}
}

// w8Sim plays phase 3 across runs with resendOrder: slow fixes are refused every time, every other fix is answered at
// once (and is then honoured on later runs, so it leaves phase 3). A run's budget is time: it starts re-sends in the
// order given until m slow ones have started (m drawn from [8, 40]: at least one per worker, 40 = the production
// ratio's slow starts per run); a fast answer frees its worker at once, so the fast ones met on the way cost nothing.
// Each refused one is recorded as the ledger would (count + 1, read position = a new, later position). It returns
// the run (1-based) each fix was first started in.
func w8Sim(order func([]string, map[string]resendHistory) []int, slow map[string]bool, fixes []string, runs int,
	r *rand.Rand) map[string]int {
	hist := map[string]resendHistory{}
	first := map[string]int{}
	left := append([]string(nil), fixes...)
	pos := 0
	for run := 1; run <= runs && len(left) > 0; run++ {
		m := 8 + r.Intn(33)
		var keep []string
		started := map[string]bool{}
		nSlow := 0
		for _, k := range order(left, hist) {
			if nSlow == m {
				break
			}
			started[left[k]] = true
			if slow[left[k]] {
				nSlow++
			}
		}
		for _, f := range left { // the run records in ledger order
			if !started[f] {
				keep = append(keep, f)
				continue
			}
			if _, ok := first[f]; !ok {
				first[f] = run
			}
			if slow[f] {
				pos++
				hist[f] = resendHistory{count: hist[f].count + 1, last: pos}
				keep = append(keep, f)
			}
		}
		left = keep
	}
	return first
}

// Rule (property, randomised over many ledgers and runs): with S persistent refusals anywhere in the ledger (at the
// head, or mixed in), every other fix is first re-sent within ceil(S/8)+1 runs.
func TestW8_ResendOrderReachesEveryFixWithinTheBound(t *testing.T) {
	r := rand.New(rand.NewSource(20261211))
	for trial := 0; trial < 400; trial++ {
		nSlow, nFast := r.Intn(120), 1+r.Intn(40)
		var fixes []string
		slow := map[string]bool{}
		for i := 0; i < nSlow+nFast; i++ {
			fixes = append(fixes, fmt.Sprintf("f%03d", i))
		}
		if trial%2 == 0 { // the red team's shape: every slow refusal at the head
			for i := 0; i < nSlow; i++ {
				slow[fixes[i]] = true
			}
		} else {
			for _, i := range r.Perm(len(fixes))[:nSlow] {
				slow[fixes[i]] = true
			}
		}
		bound := (nSlow+7)/8 + 1
		first := w8Sim(resendOrder, slow, fixes, bound, r)
		for _, f := range fixes {
			if _, ok := first[f]; !ok && !slow[f] {
				t.Fatalf("trial %d (S=%d F=%d): fix %s not re-sent within %d runs", trial, nSlow, nFast, f, bound)
			}
		}
	}
}

// C7: the property fails against the old order (ledger order from the head on every run).
func TestW8_ResendOrderPropertyFailsForLedgerOrder(t *testing.T) {
	ledger := func(p []string, _ map[string]resendHistory) []int {
		o := make([]int, len(p))
		for i := range o {
			o[i] = i
		}
		return o
	}
	var fixes []string
	slow := map[string]bool{}
	for i := 0; i < 60; i++ {
		fixes = append(fixes, fmt.Sprintf("f%03d", i))
		slow[fixes[i]] = i < 48
	}
	first := w8Sim(ledger, slow, fixes, 7, rand.New(rand.NewSource(1)))
	if _, ok := first["f059"]; ok {
		t.Fatalf("ledger order reached the tail behind 48 slow refusals (at most 40 slow starts a run): simulator broken")
	}
	first = w8Sim(resendOrder, slow, fixes, 7, rand.New(rand.NewSource(1)))
	if _, ok := first["f059"]; !ok {
		t.Fatalf("resendOrder did not reach the tail where ledger order did not")
	}
}

// The order's three keys, each deciding: fewest refused re-sends, then the oldest latest one, then ledger order.
func TestW8_ResendOrderKeys(t *testing.T) {
	pids := []string{"a", "b", "c", "d", "e", "f"}
	hist := map[string]resendHistory{
		"a": {count: 2, last: 1}, // most re-sends: last
		"b": {count: 1, last: 9}, // one re-send, recent
		"c": {count: 1, last: 3}, // one re-send, older than b
		// d: none
		"e": {count: 1, last: 3}, // ties c on both keys: ledger order (c before e)
		// f: none (after d: ledger order)
	}
	got := []string{}
	for _, k := range resendOrder(pids, hist) {
		got = append(got, pids[k])
	}
	if strings.Join(got, "") != "dfceba" {
		t.Fatalf("order %v, want [d f c e b a]", got)
	}
}

// settleResends: what is written, what is named, whether the run stops. k = a re-send not sent (halted pool or
// deadline), j = a failure that is not the deadline. The M06/M09/M12 state (k unsent before a later failure j) is
// built directly: no scheduler luck needed.
func TestW8_SettleResends(t *testing.T) {
	boom := errors.New("boom")
	ok := resendResult{}
	stp := resendResult{stopped: true}
	bad := resendResult{err: boom}
	for name, tc := range map[string]struct {
		sends    []resendResult
		deadline bool
		write    string
		fail     int
		halted   bool
	}{
		"all answered":                   {[]resendResult{ok, ok, ok}, false, "0,1,2", -1, false},
		"unsent in the middle, deadline": {[]resendResult{ok, stp, ok, stp, ok}, false, "0,2,4", -1, true},
		"unsent first":                   {[]resendResult{stp, ok, ok}, false, "1,2", -1, true},
		"cut by the deadline":            {[]resendResult{ok, bad, ok}, true, "0,2", -1, true},
		"k2 unsent, j5 fails":            {[]resendResult{ok, ok, stp, ok, ok, bad, stp}, false, "0,1", 5, true},
		"k0 unsent, j7 fails":            {[]resendResult{stp, ok, ok, ok, ok, ok, ok, bad}, false, "", 7, true},
		"k6 unsent, j7 fails":            {[]resendResult{ok, ok, ok, ok, ok, ok, stp, bad}, false, "0,1,2,3,4,5", 7, true},
		"k5 unsent, j7 fails, j9 fails":  {[]resendResult{ok, ok, ok, ok, ok, stp, ok, bad, ok, bad}, false, "0,1,2,3,4", 7, true},
		"j1 fails before k3 unsent":      {[]resendResult{ok, bad, ok, stp}, false, "0", 1, true},
		"j0 fails":                       {[]resendResult{bad, ok}, false, "", 0, true},
		"nothing to send":                {nil, false, "", -1, false},
	} {
		w, f, h := settleResends(tc.sends, tc.deadline)
		var ws []string
		for _, k := range w {
			ws = append(ws, fmt.Sprint(k))
		}
		if strings.Join(ws, ",") != tc.write || f != tc.fail || h != tc.halted {
			t.Errorf("%s: write %v fail %d halted %v, want %s %d %v", name, w, f, h, tc.write, tc.fail, tc.halted)
		}
	}
}

// A refused re-send is counted only when it is exactly the event this step writes for its tenant, fix, snapshot,
// run and code; the worst case fits the ledger.
func TestW8_PriorResendHonoursOnlyItsOwnEvent(t *testing.T) {
	run := strings.Repeat("e", 32)
	ev := func(tenant, snap, plan, run, code string) client.LedgerEvent {
		in, err := resendRefusedEvent(tenant, snap, plan, run, code)
		if err != nil {
			t.Fatal(err)
		}
		return client.LedgerEvent{EventID: in.EventID, Department: in.Department, EventType: in.EventType,
			SubjectID: in.SubjectID, PayloadSHA256: in.PayloadSHA256, Summary: in.Summary}
	}
	good := ev(w5Tenant, w5Snap, w5Plan, run, "RECHECK_IN_PROGRESS")
	if !priorResend(good, w5Tenant, w5Snap) {
		t.Fatalf("its own event is not counted: %+v", good)
	}
	if e := ev(w5Tenant, w5Snap, w5Plan, run, ""); !priorResend(e, w5Tenant, w5Snap) || !strings.HasSuffix(e.Summary, " c=-") {
		t.Fatalf("a refusal with no code is not counted: %+v", e)
	}
	forge := map[string]func(e *client.LedgerEvent){
		"other tenant":   func(e *client.LedgerEvent) { *e = ev("other", w5Snap, w5Plan, run, "X") },
		"other snapshot": func(e *client.LedgerEvent) { *e = ev(w5Tenant, "snap-other", w5Plan, run, "X") },
		"payload":        func(e *client.LedgerEvent) { e.PayloadSHA256 = strings.Repeat("0", 64) },
		"summary code":   func(e *client.LedgerEvent) { e.Summary = strings.Replace(e.Summary, "c=RECHECK", "c=XECHECK", 1) },
		"summary run":    func(e *client.LedgerEvent) { e.Summary = strings.Replace(e.Summary, "run=e", "run=f", 1) },
		"summary extra":  func(e *client.LedgerEvent) { e.Summary += " x=1" },
		"summary kind": func(e *client.LedgerEvent) {
			e.Summary = strings.Replace(e.Summary, "resend_refused", "resend_refusex", 1)
		},
		"summary run key": func(e *client.LedgerEvent) {
			e.Summary = strings.Replace(e.Summary, "run=", "rum=", 1)
		},
		"summary code key": func(e *client.LedgerEvent) {
			e.Summary = strings.Replace(e.Summary, "c=", "d=", 1)
		},
		"summary version": func(e *client.LedgerEvent) {
			e.Summary = "rrk2" + strings.TrimPrefix(e.Summary, "rrk1")
		},
		"id":      func(e *client.LedgerEvent) { e.EventID += "0" },
		"subject": func(e *client.LedgerEvent) { e.SubjectID = "not-a-plan" },
	}
	for name, f := range forge {
		e := good
		f(&e)
		if priorResend(e, w5Tenant, w5Snap) {
			t.Errorf("%s: a forged refused re-send was counted: %+v", name, e)
		}
	}
	worst, err := resendRefusedEvent("c"+strings.Repeat("x", 63), "snap-"+strings.Repeat("0", 24),
		"rrfp1-"+strings.Repeat("a", 40), strings.Repeat("f", 32), "C"+strings.Repeat("D", 63))
	if err != nil || len(worst.Summary) > maxSummaryChars || len(worst.EventID) > 128 ||
		!strings.HasPrefix(worst.EventID, "rrk.r.") {
		t.Fatalf("worst case: %v summary %d id %q", err, len(worst.Summary), worst.EventID)
	}
	if _, err := resendRefusedEvent(w5Tenant, w5Snap, w5Plan, run, strings.Repeat("C", 300)); err == nil {
		t.Fatalf("a summary over the ledger's 280 characters was not refused")
	}
}

// The ledger read counts refused re-sends per fix on this snapshot, the latest position winning, and ignores another
// snapshot's, another tenant's and a forged one.
func TestW8_LedgerReadCountsRefusedReSends(t *testing.T) {
	mk := func(tenant, snap, plan, run string) client.LedgerEvent {
		in, _ := resendRefusedEvent(tenant, snap, plan, run, "RECHECK_IN_PROGRESS")
		return client.LedgerEvent{EventID: in.EventID, Department: in.Department, EventType: in.EventType,
			SubjectID: in.SubjectID, PayloadSHA256: in.PayloadSHA256, Summary: in.Summary}
	}
	other := "rrfp1-" + strings.Repeat("b", 40)
	evs := []client.LedgerEvent{
		mk(w5Tenant, w5Snap, w5Plan, strings.Repeat("1", 32)),
		mk(w5Tenant, w5Snap, other, strings.Repeat("1", 32)),
		mk(w5Tenant, "snap-other", w5Plan, strings.Repeat("2", 32)),
		mk("other", w5Snap, w5Plan, strings.Repeat("2", 32)),
		mk(w5Tenant, w5Snap, w5Plan, strings.Repeat("3", 32)),
	}
	forged := mk(w5Tenant, w5Snap, other, strings.Repeat("4", 32))
	forged.PayloadSHA256 = strings.Repeat("0", 64)
	evs = append(evs, forged)
	v := &recheckLedger{resends: map[string]resendHistory{}}
	for i, ev := range evs {
		v.addResend(ev, w5Tenant, w5Snap, i+1)
	}
	if h := v.resends[w5Plan]; h.count != 2 || h.last != 5 {
		t.Errorf("fix history %+v, want 2 re-sends, latest at read position 5", h)
	}
	if h := v.resends[other]; h.count != 1 || h.last != 2 {
		t.Errorf("other fix history %+v, want 1 re-send at read position 2 (the forged one ignored)", h)
	}
	if len(v.resends) != 2 {
		t.Errorf("histories %v, want only this tenant's fixes on this snapshot", v.resends)
	}
}

// The whole ledger read (readRecheckLedger) counts refused re-sends with their read positions: later events have
// later positions (the age tiebreak of resendOrder), and other events in between still advance the position.
func TestW8_ReadRecheckLedgerKeepsTheLatestRefusedReSend(t *testing.T) {
	other := "rrfp1-" + strings.Repeat("b", 40)
	c := &chain{}
	add := func(plan, run string) {
		in, err := resendRefusedEvent(w5Tenant, w5Snap, plan, run, "RECHECK_IN_PROGRESS")
		if err != nil {
			t.Fatal(err)
		}
		c.event(in)
	}
	add(w5Plan, strings.Repeat("1", 32))
	c.event(client.EventInput{EventID: "seo.x", Department: "seo", EventType: "x", Actor: "seo_py", SubjectID: "c",
		PayloadSHA256: strings.Repeat("a", 64), Summary: "x"})
	add(other, strings.Repeat("1", 32))
	add(w5Plan, strings.Repeat("2", 32))
	foreign, _ := resendRefusedEvent(w5Tenant, w5Snap, other, strings.Repeat("3", 32), "RECHECK_IN_PROGRESS")
	foreign.Department = "seo" // the same event written by another department is not this step's count
	c.event(foreign)
	fl := &fakeLedger{entries: c.json(t)}
	o := New(failingDetection(t).URL, "d", fl.server(t).URL, "l")
	v, err := o.readRecheckLedger(context.Background(), w5Tenant, w5Snap, len(c.entries))
	if err != nil {
		t.Fatal(err)
	}
	a, b := v.resends[w5Plan], v.resends[other]
	if a.count != 2 || b.count != 1 || a.last <= b.last || b.last <= 2 {
		t.Fatalf("histories %+v / %+v: want 2 and 1 re-sends, the fix's latest after the other's, positions counted "+
			"over every event read", a, b)
	}
}
