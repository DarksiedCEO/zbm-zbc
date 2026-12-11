package orchestrator

// Falcon sweep fix C6-01 (class C6): honestCoverage passes the note on
// unchanged unless a covered check did not run; then only that check's entry
// changes, to not covered with NotRunWhy. Every other value keeps its bytes.

import (
	"encoding/json"
	"testing"
)

func TestHonestCoverage_NothingToCorrectIsByteIdentical(t *testing.T) {
	raw := json.RawMessage(`{"z":1, "agents":{"a":{"covered":true,"why":"w"}},"counts":{"n":12345678901234567}}`)
	for _, tc := range []struct {
		covered map[string]bool
		ran     []string
	}{
		{nil, nil},                                  // a fixture scan: no note
		{map[string]bool{"a": true}, []string{"a", "b"}},
		{map[string]bool{}, []string{}},
	} {
		got, err := honestCoverage(raw, tc.covered, tc.ran)
		if err != nil || string(got) != string(raw) {
			t.Fatalf("%v %v: got %s err %v", tc.covered, tc.ran, got, err)
		}
	}
	if got, err := honestCoverage(nil, map[string]bool{"a": true}, nil); err != nil || got != nil {
		t.Fatalf("nil note: %s %v", got, err)
	}
}

func TestHonestCoverage_OnlyTheUnrunCoveredCheckChanges(t *testing.T) {
	raw := json.RawMessage(`{"agents":{"a":{"covered":true,"why":"w"},"b":{"covered":true,"why":"v"},` +
		`"c":{"covered":false,"why":"u"}},"counts":{"n":12345678901234567},"window":{"x":[1,2.50]}}`)
	got, err := honestCoverage(raw, map[string]bool{"a": true, "b": true}, []string{"a", "c"})
	if err != nil {
		t.Fatal(err)
	}
	var doc map[string]json.RawMessage
	if err := json.Unmarshal(got, &doc); err != nil {
		t.Fatal(err)
	}
	if string(doc["counts"]) != `{"n":12345678901234567}` || string(doc["window"]) != `{"x":[1,2.50]}` {
		t.Fatalf("other values changed: %s", got)
	}
	var agents map[string]map[string]any
	if err := json.Unmarshal(doc["agents"], &agents); err != nil {
		t.Fatal(err)
	}
	if agents["a"]["covered"] != true || agents["a"]["why"] != "w" {
		t.Fatalf("a ran: %v", agents["a"])
	}
	if agents["b"]["covered"] != false || agents["b"]["why"] != NotRunWhy {
		t.Fatalf("b did not run: %v", agents["b"])
	}
	if agents["c"]["covered"] != false || agents["c"]["why"] != "u" {
		t.Fatalf("c was not covered: %v", agents["c"])
	}
}

func TestHonestCoverage_AMalformedNoteIsAnError(t *testing.T) {
	for _, raw := range []string{`[]`, `{"agents":[]}`, `{"agents":`, `{}`, `{"agents":null}`} {
		if _, err := honestCoverage(json.RawMessage(raw), map[string]bool{"a": true}, nil); err == nil {
			t.Fatalf("%s: want an error", raw)
		}
	}
}
