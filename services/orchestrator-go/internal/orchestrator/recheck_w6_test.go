package orchestrator

// Lane W wiring-6 (Dec 11 2026): pins for red-team survivors X15, X16, X20, X22 @ 0f7c1b4 (C5/C7).

import "testing"

// X15 (C5): an honoured `rechecked` outcome puts the RECORDED event in the manifest (the id that is on the ledger),
// never one recomputed from the item a run holds (a recomputed id can name an event that is not on the ledger).
func TestW6_HonouredRecheckReplaysTheRecordedEventNotARecomputedOne(t *testing.T) {
	recorded := [3]string{"rrk.i.recorded-on-the-ledger", "recorded-payload-hash", "recorded summary"}
	r := &recordedFix{events: map[string][3]string{recorded[0]: recorded}}
	it := w5Item(RecheckOutcomeRechecked, "fixed", "ok", "")
	it.RecheckID, it.AlreadyRecorded = "rc-recorded", true
	r.rechecked = &recordedItem{item: it, event: recorded}
	held := it
	held.RecheckID = "rc-other" // the item a run holds may differ from the one recorded; its event id then differs
	ev, ok := r.onLedger(w5Tenant, w5Snap, held)
	if !ok || ev != recorded {
		t.Fatalf("honoured re-check replays %v (held %v), want the recorded %v", ev, ok, recorded)
	}
}

// X16: an event with the right id but another payload hash or summary is not the outcome this step would write.
func TestW6_OnLedgerComparesHashAndSummary(t *testing.T) {
	it := w5Item(RecheckOutcomeSkipped, "", SkipFixPlanRefused, "PLAN_NOT_FOUND")
	ev, err := recheckItemEvent(w5Tenant, w5Snap, it)
	if err != nil {
		t.Fatal(err)
	}
	for name, got := range map[string][3]string{
		"hash":    {ev.EventID, "0000", ev.Summary},
		"summary": {ev.EventID, ev.PayloadSHA256, ev.Summary + " x"},
	} {
		r := &recordedFix{events: map[string][3]string{ev.EventID: got}}
		if _, ok := r.onLedger(w5Tenant, w5Snap, it); ok {
			t.Errorf("%s differs but the event was taken as held", name)
		}
	}
	r := &recordedFix{events: map[string][3]string{ev.EventID: {ev.EventID, ev.PayloadSHA256, ev.Summary}}}
	if _, ok := r.onLedger(w5Tenant, w5Snap, it); !ok {
		t.Errorf("the exact event is not taken as held")
	}
}

// X20: the LATEST `rechecked` outcome is the one honoured (W2-5), not the first.
func TestW6_LatestRecheckedIsKept(t *testing.T) {
	v := &recheckLedger{done: map[string]*recordedFix{}}
	first := w5Item(RecheckOutcomeRechecked, "fixed", "ok", "")
	first.RecheckID = "rc-first"
	latest := w5Item(RecheckOutcomeRechecked, "not_fixed", "ok", "")
	latest.RecheckID = "rc-latest"
	v.addRecorded(w5Plan, recordedItem{item: first, event: [3]string{"e1", "h1", "s1"}})
	v.addRecorded(w5Plan, recordedItem{item: latest, event: [3]string{"e2", "h2", "s2"}})
	if got := v.done[w5Plan].rechecked; got == nil || got.event[0] != "e2" {
		t.Fatalf("kept %+v, want the latest (e2)", got)
	}
}

// X22: a recorded skip / refusal whose summary is not exactly the one this step writes is not honoured.
func TestW6_PriorItemComparesTheSummary(t *testing.T) {
	it := w5Item(RecheckOutcomeSkipped, "", SkipFixPlanRefused, "PLAN_NOT_FOUND")
	ev := w5Event(t, w5Tenant, w5Snap, it)
	if _, ok := priorItem(ev, w5Tenant, w5Snap); !ok {
		t.Fatalf("the exact event is not honoured")
	}
	ev.Summary += " forged=1"
	if _, ok := priorItem(ev, w5Tenant, w5Snap); ok {
		t.Fatalf("an event with another summary was honoured")
	}
}
