package orchestrator

import (
	"strings"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
)

func pageOf(eventID string) *client.LedgerEntriesPage {
	return &client.LedgerEntriesPage{Entries: 1, Events: []client.LedgerEvent{{EventID: eventID,
		Department: ledgerDepartment, EventType: eventTypeRecheckItem, SubjectID: "acme"}}}
}

// The longest item summary fits the ledger's 280 characters: every field at its bound.
func TestRecheckItemSummary_WorstCaseFitsTheLedger(t *testing.T) {
	it := RecheckItem{
		FixID:     "rrfp1-" + strings.Repeat("a", 40),
		FindingID: "rrf1-" + strings.Repeat("b", 40),
		Outcome:   RecheckOutcomeRechecked,
		Status:    "inconclusive",
		Reason:    strings.Repeat("r", 64),
		Code:      "C" + strings.Repeat("D", 63),
	}
	ev, err := recheckItemEvent("c"+strings.Repeat("x", 63), "snap-"+strings.Repeat("0", 24), it)
	if err != nil {
		t.Fatal(err)
	}
	if len(ev.Summary) > maxSummaryChars || len(ev.EventID) > 128 {
		t.Fatalf("summary %d chars, event id %d chars", len(ev.Summary), len(ev.EventID))
	}
	if strings.HasPrefix(ev.EventID, "rr.") {
		t.Fatalf("a re-check run event id must stay out of the scan fold: %s", ev.EventID)
	}
}

// Run events never enter the scan fold: recorded.go reads only "rr.<32 hex>." ids.
func TestRecheckRunEvents_AreNotFoldedAsScans(t *testing.T) {
	fold := &ledgerFold{scans: map[string]*scanEvents{}}
	runID := strings.Repeat("f", 32)
	for _, id := range []string{recheckEventID(runID, "started"), recheckEventID(runID, "completed"),
		recheckEventID(runID, "i.rrfp1-"+strings.Repeat("a", 40))} {
		fold.add(pageOf(id))
	}
	if len(fold.scans) != 0 {
		t.Fatalf("re-check run events were folded as scans: %v", fold.order)
	}
}

func TestDecodeRecheckBody_OnlyTheFindingsObject(t *testing.T) {
	for _, body := range []string{``, `[]`, `{}`, `{"findings":null}`, `{"findings":[],"x":1}`,
		`{"findings":[]} {"findings":[]}`, `{"findings":[{"finding_id":"x","unknown":1}]}`} {
		if _, err := DecodeRecheckBody([]byte(body)); err == nil {
			t.Errorf("accepted %q", body)
		}
	}
	if fs, err := DecodeRecheckBody([]byte(` {"findings":[]} `)); err != nil || len(fs) != 0 {
		t.Fatalf("refused the empty list: %v", err)
	}
}
