package orchestrator

// Lane W wiring-8 (Dec 11 2026) rule tests: W13 pin (rt-mutagen, info) and the phase-3 fairness rules (WQ5-2 by
// construction: see cmd/orchestrator/w8_resend_fairness_test.go for the end-to-end rule).

import "testing"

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
