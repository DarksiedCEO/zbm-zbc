package orchestrator

// Lane W wiring-7 (Dec 11 2026): X22 pin (C7). The round-6 test TestW6_PriorItemComparesTheSummary appended a
// token, so its summary had 8 parts and was refused by the part count before the summary compare: it could not
// kill X22. Here the summary keeps 7 parts and parses to the same fields (two key=value parts swapped), so the id
// and payload hash still match: only `want.Summary != ev.Summary` refuses it.

import (
	"strings"
	"testing"
)

func TestW7_PriorItemRefusesASummaryWithTheSameFieldsInAnotherOrder(t *testing.T) {
	it := w5Item(RecheckOutcomeSkipped, "", SkipFixPlanRefused, "PLAN_NOT_FOUND")
	ev := w5Event(t, w5Tenant, w5Snap, it)
	parts := strings.Split(ev.Summary, " ")
	if len(parts) != 7 || !strings.HasPrefix(parts[4], "s=") || !strings.HasPrefix(parts[5], "r=") {
		t.Fatalf("summary layout changed: %q", ev.Summary)
	}
	parts[4], parts[5] = parts[5], parts[4]
	ev.Summary = strings.Join(parts, " ")
	if _, ok := priorItem(ev, w5Tenant, w5Snap); ok {
		t.Fatalf("a recorded skip whose summary is not the one this step writes was honoured: %q", ev.Summary)
	}
}

// Undo parking: the ledger's applied record is an undo only when it names this plan once and says kind=undo once.
func TestW7_AppliedKindIsUndoReadsOnlyLaneBsRecord(t *testing.T) {
	p := w5Plan
	rec := func(rest string) string { return "rrx1 applied by human client=" + w5Tenant + " " + rest }
	for name, tc := range map[string]struct {
		summary string
		want    bool
	}{
		"undo":                 {rec("plan=" + p + " kind=undo by=op-7 at=2026-12-08T12:30:00Z steps=1"), true},
		"fix":                  {rec("plan=" + p + " kind=fix by=op-7 at=2026-12-08T12:30:00Z steps=1"), false},
		"no kind":              {rec("plan=" + p + " by=op-7 steps=1"), false},
		"kind twice, undo 1st": {rec("plan=" + p + " kind=undo kind=fix steps=1"), false},
		"kind twice, undo 2nd": {rec("plan=" + p + " kind=fix kind=undo steps=1"), false},
		"another plan":         {rec("plan=" + p + "0 kind=undo steps=1"), false},
		"plan twice":           {rec("plan=" + p + " plan=" + p + " kind=undo steps=1"), false},
		"no plan":              {rec("kind=undo steps=1"), false},
		"kind prefix":          {rec("plan=" + p + " kind=undone steps=1"), false},
	} {
		if got := appliedKindIsUndo(tc.summary, p); got != tc.want {
			t.Errorf("%s: appliedKindIsUndo(%q) = %v, want %v", name, tc.summary, got, tc.want)
		}
	}
}
