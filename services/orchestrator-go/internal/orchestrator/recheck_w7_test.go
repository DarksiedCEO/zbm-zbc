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
