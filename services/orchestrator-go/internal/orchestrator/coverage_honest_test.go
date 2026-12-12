package orchestrator

// Falcon sweep fix C6-01 (class C6): honestCoverage passes the note on byte
// for byte unless a covered check did not run; then only that check's entry
// changes, to not covered with NotRunWhy, and every other value keeps its
// JSON text (no HTML escaping). Round 3 (rt-counterfeit): "covered" is read by
// exact key, and an ambiguous note (duplicate keys, case variants of
// "covered"/"agents", a missing or non-bool flag, a reading the client map
// disagrees with) is refused.

import (
	"encoding/json"
	"fmt"
	"math/rand"
	"strings"
	"testing"
)

func TestHonestCoverage_NothingToCorrectIsByteIdentical(t *testing.T) {
	raw := json.RawMessage(`{"z":1, "agents":{"a":{"covered":true,"why":"w"}},"counts":{"n":12345678901234567}}`)
	for _, tc := range []struct {
		covered map[string]bool
		ran     []string
	}{
		{map[string]bool{"a": true}, []string{"a", "b"}},
		{map[string]bool{"a": true}, []string{"a"}},
	} {
		got, err := honestCoverage(raw, tc.covered, tc.ran)
		if err != nil || string(got) != string(raw) {
			t.Fatalf("%v %v: got %s err %v", tc.covered, tc.ran, got, err)
		}
	}
	for _, covered := range []map[string]bool{nil, {"a": true}} { // a fixture scan: no note
		if got, err := honestCoverage(nil, covered, nil); err != nil || got != nil {
			t.Fatalf("nil note: %s %v", got, err)
		}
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

func TestHonestCoverage_AnAmbiguousNoteIsRefused(t *testing.T) {
	for _, raw := range []string{
		`{"agents":{"c-v1":{"covered":true,"Covered":false,"why":"fed"}}}`, // rt-counterfeit repro
		`{"agents":{"c-v1":{"COVERED":true,"covered":false}}}`,
		`{"agents":{"c-v1":{"Covered":true}}}`,   // only a case variant: no exact key
		`{"agents":{"c-v1":{"why":"w"}}}`,        // no flag at all
		`{"agents":{"c-v1":{"covered":"true"}}}`, // not a bool
		`{"agents":{"c-v1":{"covered":1}}}`,
		`{"agents":{"c-v1":{"covered":null}}}`,
		`{"agents":{"c-v1":{"covered":true,"covered":false}}}`,          // duplicate key in an entry
		`{"agents":{"c-v1":{"covered":true},"c-v1":{"covered":false}}}`, // duplicate check id
		`{"agents":{"c-v1":{"covered":false}},"agents":{"c-v1":{"covered":true}}}`,
		`{"Agents":{"c-v1":{"covered":true}},"agents":{"c-v1":{"covered":false}}}`,
		`{"AGENTS":{"c-v1":{"covered":true}}}`,
		`{"agents":{"c-v1":[]}}`,
		`{"agents":{"c-v1":{"covered":true}}} trailing`,
		`{"agents":{"c-v1":{"covered":true}}}{}`,
	} {
		if out, err := honestCoverage(json.RawMessage(raw), map[string]bool{"c-v1": true}, nil); err == nil {
			t.Errorf("%s: passed on as %s, want a refusal", raw, out)
		}
		if out, err := honestCoverage(json.RawMessage(raw), map[string]bool{}, nil); err == nil {
			t.Errorf("%s: passed on as %s, want a refusal", raw, out)
		}
	}
}

func TestHonestCoverage_TheClientMapMustAgreeWithTheExactReading(t *testing.T) {
	raw := json.RawMessage(`{"agents":{"a":{"covered":true},"b":{"covered":false}}}`)
	for _, covered := range []map[string]bool{{}, {"a": true, "b": true}, {"b": true}, {"a": true, "x": true}, nil} {
		if _, err := honestCoverage(raw, covered, []string{"a", "b"}); err == nil {
			t.Errorf("client map %v accepted for %s", covered, raw)
		}
	}
	if _, err := honestCoverage(raw, map[string]bool{"a": true, "b": false}, []string{"a"}); err != nil {
		t.Fatalf("a false entry in the client map is the same reading: %v", err)
	}
}

func TestHonestCoverage_AUnicodeEscapedKeyReadsAsItsText(t *testing.T) {
	raw := json.RawMessage(`{"agents":{"c-v1":{"\u0063overed":true}}}`)
	got, err := honestCoverage(raw, map[string]bool{"c-v1": true}, nil)
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Agents map[string]map[string]any `json:"agents"`
	}
	if err := json.Unmarshal(got, &doc); err != nil || doc.Agents["c-v1"]["covered"] != false {
		t.Fatalf("an escaped key is the same key: %s %v", got, err)
	}
}

func TestHonestCoverage_TheRewriteKeepsEveryOtherValuesText(t *testing.T) {
	raw := json.RawMessage(`{"agents":{"a-v1":{"covered":false,"why":"x < y & z > w"},"c-v1":{"covered":true}},` +
		`"n":1.10,"big":12345678901234567890,"s":"\u003c&amp;"}`)
	got, err := honestCoverage(raw, map[string]bool{"c-v1": true}, nil)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{`"why":"x < y & z > w"`, `"n":1.10`, `"big":12345678901234567890`,
		`"s":"\u003c&amp;"`, `"c-v1":{"covered":false,"why":"` + NotRunWhy + `"}`} {
		if !strings.Contains(string(got), want) {
			t.Errorf("%s not in %s", want, got)
		}
	}
	if strings.Contains(string(got), `\u0026`) || strings.Contains(string(got), `\u003e`) {
		t.Errorf("the rewrite HTML-escaped a value: %s", got)
	}
}

func TestHonestCoverage_PropertyNoUnrunCheckIsPassedOnCovered(t *testing.T) {
	r := rand.New(rand.NewSource(1))
	ids := []string{"broken-store-flows-v1", "coupon-leaks-v1", "revenue-anomalies-v1", "refund-anomalies-v1"}
	keys := []string{"covered", "covered", "covered", "Covered", "COVERED"}
	for i := 0; i < 5000; i++ {
		var parts []string
		exact := map[string]bool{}
		for _, id := range ids {
			if r.Intn(4) == 0 {
				continue
			}
			var kv []string
			for j := 0; j < 1+r.Intn(2); j++ {
				v := r.Intn(2) == 0
				k := keys[r.Intn(len(keys))]
				kv = append(kv, fmt.Sprintf(`"%s":%v`, k, v))
				if k == "covered" {
					exact[id] = v
				}
			}
			parts = append(parts, fmt.Sprintf(`"%s":{%s}`, id, strings.Join(kv, ",")))
		}
		raw := json.RawMessage(`{"agents":{` + strings.Join(parts, ",") + `}}`)
		var ran []string
		did := map[string]bool{}
		for _, id := range ids {
			if r.Intn(2) == 0 {
				ran, did[id] = append(ran, id), true
			}
		}
		client := map[string]bool{}
		for id, v := range exact {
			if v {
				client[id] = true
			}
		}
		out, err := honestCoverage(raw, client, ran)
		if err != nil {
			continue // refused: nothing is passed on
		}
		var doc struct {
			Agents map[string]map[string]json.RawMessage `json:"agents"`
		}
		if err := json.Unmarshal(out, &doc); err != nil {
			t.Fatal(err)
		}
		for id, e := range doc.Agents {
			if string(e["covered"]) == "true" && !did[id] {
				t.Fatalf("unrun %s passed on covered: raw=%s out=%s", id, raw, out)
			}
			if len(e) != 0 && string(e["covered"]) == "" {
				t.Fatalf("%s passed on without an exact covered key: %s", id, out)
			}
		}
	}
}

func TestHonestCoverage_RefusalsHoldEvenWithNothingToCorrect(t *testing.T) {
	// every check ran, so an accepted note would pass through byte for byte: only the parse can refuse these
	all := map[string]bool{"c-v1": true}
	ran := []string{"c-v1"}
	for _, raw := range []string{
		`{}`, `{"z":1}`, // no agents object at all
		`{"agents":{"c-v1":{"covered":true}}} trailing`,
		`{"agents":{"c-v1":{"covered":true}}}{}`,
		`{"agents":{"c-v1":["covered",true]}}`, // an entry that is not an object
		`{"agents":["c-v1",{"covered":true}]}`,
		`["agents",{"c-v1":{"covered":true}}]`,
	} {
		for _, covered := range []map[string]bool{all, {}} {
			if out, err := honestCoverage(json.RawMessage(raw), covered, ran); err == nil {
				t.Errorf("%s (client %v): passed on as %s, want a refusal", raw, covered, out)
			}
		}
	}
}
