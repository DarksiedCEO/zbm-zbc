package orchestrator

// Lane W wiring-5 (Dec 11 2026): which recorded outcomes a run honours (priorItem), what each is worth
// (addRecorded / onLedger), and what the deadline stop says a re-run does.

import (
	"strings"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
)

const (
	w5Tenant = "acme"
	w5Snap   = "snap-000000000000000000000001"
)

var (
	w5Plan    = "rrfp1-" + strings.Repeat("a", 40)
	w5Finding = "rrf1-" + strings.Repeat("b", 40)
)

// w5Event is the ledger event this step writes for it (as read back from the ledger).
func w5Event(t *testing.T, tenant, snap string, it RecheckItem) client.LedgerEvent {
	t.Helper()
	ev, err := recheckItemEvent(tenant, snap, it)
	if err != nil {
		t.Fatal(err)
	}
	return client.LedgerEvent{EventID: ev.EventID, Department: ledgerDepartment, EventType: eventTypeRecheckItem,
		SubjectID: ev.SubjectID, PayloadSHA256: ev.PayloadSHA256, Summary: ev.Summary}
}

func w5Item(outcome, status, reason, code string) RecheckItem {
	return RecheckItem{FixID: w5Plan, FindingID: w5Finding, Outcome: outcome, Status: status, Reason: reason,
		Code: code}
}

func TestPriorItem_HonoursOnlyOutcomesThisStepWrites(t *testing.T) {
	type tc struct {
		name string
		ev   client.LedgerEvent
		ok   bool
	}
	rechecked := w5Item(RecheckOutcomeRechecked, "fixed", "leak_absent_catalog_read_whole", "")
	rechecked.RecheckID = "rrc-" + strings.Repeat("1", 32)
	undone := w5Item(RecheckOutcomeSkipped, "", SkipFixUndone, "")
	tampered := w5Event(t, w5Tenant, w5Snap, undone)
	tampered.PayloadSHA256 = strings.Repeat("0", 64)
	resummed := w5Event(t, w5Tenant, w5Snap, undone)
	resummed.Summary = strings.Replace(resummed.Summary, "finding="+w5Finding, "finding=-", 1)
	cases := []tc{
		{"rechecked, closed status", w5Event(t, w5Tenant, w5Snap, rechecked), true},
		{"rechecked, unknown status", w5Event(t, w5Tenant, w5Snap, w5Item(RecheckOutcomeRechecked, "bogus", "x", "")),
			false},
		{"rechecked with a code", w5Event(t, w5Tenant, w5Snap, w5Item(RecheckOutcomeRechecked, "fixed", "x", "C")),
			false},
		{"skipped fix_undone", w5Event(t, w5Tenant, w5Snap, undone), true},
		{"skipped not_a_fix_plan", w5Event(t, w5Tenant, w5Snap, w5Item(RecheckOutcomeSkipped, "", SkipNotAFixPlan, "")),
			true},
		{"skipped fix_plan_refused with its code",
			w5Event(t, w5Tenant, w5Snap, w5Item(RecheckOutcomeSkipped, "", SkipFixPlanRefused, "PLAN_NOT_FOUND")), true},
		{"skipped, payload hash not this step's", tampered, false},
		{"skipped, summary not this step's", resummed, false},
		{"skipped, unknown reason", w5Event(t, w5Tenant, w5Snap, w5Item(RecheckOutcomeSkipped, "", "made_up", "")), false},
		{"skipped with a status", w5Event(t, w5Tenant, w5Snap, w5Item(RecheckOutcomeSkipped, "fixed", SkipFixUndone, "")),
			false},
		{"skipped fix_undone with a code",
			w5Event(t, w5Tenant, w5Snap, w5Item(RecheckOutcomeSkipped, "", SkipFixUndone, "X")), false},
		{"refused with its code", w5Event(t, w5Tenant, w5Snap,
			w5Item(RecheckOutcomeRefused, "", reasonRecheckRefused, "RECHECK_IN_PROGRESS")), true},
		{"refused, other reason", w5Event(t, w5Tenant, w5Snap, w5Item(RecheckOutcomeRefused, "", "nope", "C")), false},
		{"refused with a status", w5Event(t, w5Tenant, w5Snap,
			w5Item(RecheckOutcomeRefused, "fixed", reasonRecheckRefused, "C")), false},
		{"unknown outcome", w5Event(t, w5Tenant, w5Snap, w5Item("deleted", "", SkipFixUndone, "")), false},
	}
	for _, c := range cases {
		it, ok := priorItem(c.ev, w5Tenant, w5Snap)
		if ok != c.ok {
			t.Errorf("%s: honoured=%v, want %v", c.name, ok, c.ok)
			continue
		}
		if ok && (!it.item.AlreadyRecorded || it.item.FixID != w5Plan || it.event[0] != c.ev.EventID) {
			t.Errorf("%s: %+v", c.name, it)
		}
	}
	other := w5Event(t, w5Tenant, w5Snap, undone)
	for name, args := range map[string][2]string{"another snapshot": {w5Tenant, "snap-000000000000000000000002"},
		"another tenant": {"beta", w5Snap}} {
		if _, ok := priorItem(other, args[0], args[1]); ok {
			t.Errorf("%s: honoured an outcome of another key", name)
		}
	}
}

func TestRecordedFix_WhatEachOutcomeIsWorth(t *testing.T) {
	v := &recheckLedger{done: map[string]*recordedFix{}}
	add := func(it RecheckItem) recordedItem {
		r, ok := priorItem(w5Event(t, w5Tenant, w5Snap, it), w5Tenant, w5Snap)
		if !ok {
			t.Fatalf("not honoured: %+v", it)
		}
		v.addRecorded(w5Plan, r)
		return r
	}
	refused := add(w5Item(RecheckOutcomeSkipped, "", SkipFixPlanRefused, "PLAN_NOT_FOUND"))
	r := v.done[w5Plan]
	if r.rechecked != nil || r.undoPlan != nil || len(r.events) != 1 {
		t.Fatalf("after a refusal: %+v", r)
	}
	fixed := add(w5Item(RecheckOutcomeRechecked, "fixed", "ok", ""))
	if r.rechecked == nil || r.rechecked.event != fixed.event || len(r.events) != 2 {
		t.Fatalf("after a re-check: %+v", r)
	}
	fresh := w5Item(RecheckOutcomeSkipped, "", SkipFixPlanRefused, "PLAN_NOT_FOUND")
	if ev, ok := r.onLedger(w5Tenant, w5Snap, fresh); !ok || ev != refused.event {
		t.Errorf("an outcome the ledger holds is not found: %v %v", ev, ok)
	}
	if _, ok := r.onLedger(w5Tenant, w5Snap, w5Item(RecheckOutcomeSkipped, "", SkipFixPlanRefused, "PLAN_STALE")); ok {
		t.Errorf("another code was taken for the recorded refusal")
	}
	if _, ok := r.onLedger(w5Tenant, "snap-000000000000000000000002", fresh); ok {
		t.Errorf("an outcome of another snapshot was taken as recorded")
	}
	if ev, ok := r.onLedger(w5Tenant, w5Snap, r.rechecked.item); !ok || ev != fixed.event {
		t.Errorf("an honoured re-check does not replay its event: %v %v", ev, ok)
	}
	add(w5Item(RecheckOutcomeSkipped, "", SkipNotAFixPlan, ""))
	if r.undoPlan == nil || r.undoPlan.item.Reason != SkipNotAFixPlan {
		t.Errorf("not_a_fix_plan is not kept as final: %+v", r)
	}
}

func TestDeadlineStop_SaysWhatARerunDoes(t *testing.T) {
	msg := func(err error) string { return err.(*RequestError).Msg }
	a := msg(deadlineStop(4, 10, 2, 6))
	if !strings.Contains(a, "with 4 of 10 applied fixes decided (2 had an outcome recorded by earlier runs on this "+
		"snapshot)") || !strings.Contains(a, "; 6 applied fixes with no outcome recorded on this snapshot were not "+
		"reached: run the step again to continue (a re-run takes those first)") {
		t.Errorf("stop with fixes left: %q", a)
	}
	b := msg(deadlineStop(3, 10, 10, 0))
	if strings.Contains(b, "to continue") || !strings.Contains(b, "with 3 of 10 applied fixes decided (10 had") ||
		!strings.Contains(b, "every applied fix has an outcome recorded on this snapshot") {
		t.Errorf("stop with nothing new left: %q", b)
	}
	if e := deadlineStop(0, 1, 0, 1).(*RequestError); e.Status != 503 || e.Reason != "RUN_DEADLINE_REACHED" {
		t.Errorf("status %d reason %q", e.Status, e.Reason)
	}
}
