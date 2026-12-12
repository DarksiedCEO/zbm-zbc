package orchestrator

// Falcon sweep fix C6-01 (class C6, cross-lane drift), Dec 11 2026.
//
// detection-py's coverage note says which checks the store's DATA feeds. A
// check can be fed and still not run: coupon-leaks-v1 and
// revenue-anomalies-v1 have no orchestrator call yet (an open item). Such a
// check found nothing because it never looked, so the scan result must not
// pass it on as covered: a report would show it as a clean check ("yes | 0").
// The ledger's started record already names only the checks that ran.
// Contract: docs/rr/contracts/coverage-means-ran.md.
//
// Round 3 (rt-counterfeit): "covered" is read here by exact key, the way the
// report reads it, never through a case-insensitive struct decode. A note
// that two readers could read differently is refused.

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"sort"
	"strings"
)

// NotRunWhy is the reason given for a covered check the scan did not run.
// detection-py's rr_report.NOT_RUN_WHY is the same text (contract test).
const NotRunWhy = "this scan did not run this check (the orchestrator has no call for it yet), so it could not find anything"

var errAmbiguousCoverage = errors.New("the coverage note is ambiguous (duplicate or case-variant keys, " +
	"or a missing or non-boolean covered flag)")

// exactCovered reads the note's agents.<id>.covered flags by exact key. It
// refuses a note with duplicate keys at the top level, in agents or in an
// entry; a key that differs from "agents" or "covered" only in case; an entry
// without a boolean "covered"; or anything after the top-level object.
func exactCovered(raw json.RawMessage) (map[string]bool, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	var out map[string]bool
	err := object(dec, func(key string) error {
		if key != "agents" {
			if strings.EqualFold(key, "agents") {
				return errAmbiguousCoverage
			}
			return skip(dec)
		}
		if out != nil {
			return errAmbiguousCoverage
		}
		out = map[string]bool{}
		return object(dec, func(id string) error {
			if _, dup := out[id]; dup {
				return errAmbiguousCoverage
			}
			var flag *bool
			if err := object(dec, func(k string) error {
				if k != "covered" {
					if strings.EqualFold(k, "covered") {
						return errAmbiguousCoverage
					}
					return skip(dec)
				}
				tok, err := dec.Token()
				if err != nil {
					return err
				}
				b, isBool := tok.(bool)
				if !isBool {
					return errAmbiguousCoverage
				}
				flag = &b
				return nil
			}); err != nil {
				return err
			}
			if flag == nil {
				return errAmbiguousCoverage
			}
			out[id] = *flag
			return nil
		})
	})
	if err != nil {
		return nil, err
	}
	if out == nil {
		return nil, errAmbiguousCoverage
	}
	if _, err := dec.Token(); err != io.EOF {
		return nil, errAmbiguousCoverage
	}
	return out, nil
}

// object reads one JSON object from dec, calling member for each key (the
// value is next in dec). A key seen twice in the same object is refused.
func object(dec *json.Decoder, member func(string) error) error {
	tok, err := dec.Token()
	if err != nil {
		return err
	}
	if tok != json.Delim('{') {
		return errAmbiguousCoverage
	}
	seen := map[string]bool{}
	for dec.More() {
		tok, err := dec.Token()
		if err != nil {
			return err
		}
		key := tok.(string) // a key inside an object is always a string
		if seen[key] {
			return errAmbiguousCoverage
		}
		seen[key] = true
		if err := member(key); err != nil {
			return err
		}
	}
	_, err = dec.Token() // the closing '}'
	return err
}

func skip(dec *json.Decoder) error {
	var v json.RawMessage
	return dec.Decode(&v)
}

// honestCoverage returns raw unchanged, byte for byte, unless a check the note
// marks covered did not run; then only those checks' entries become
// {"covered":false,"why":NotRunWhy}, every other value keeps its JSON text
// (no HTML escaping), and the top-level members are re-written compactly in
// sorted key order. covered is the client's reading of the same note
// (internal/client/store.go): if it disagrees with the exact-key reading the
// note is refused, as is any ambiguous note. A nil note (a fixture scan) is
// passed through.
func honestCoverage(raw json.RawMessage, covered map[string]bool, ran []string) (json.RawMessage, error) {
	if raw == nil {
		return raw, nil
	}
	exact, err := exactCovered(raw)
	if err != nil {
		return nil, err
	}
	for id, c := range exact {
		if c != covered[id] {
			return nil, errAmbiguousCoverage
		}
	}
	for id, c := range covered {
		if c && !exact[id] {
			return nil, errAmbiguousCoverage
		}
	}
	did := make(map[string]bool, len(ran))
	for _, id := range ran {
		did[id] = true
	}
	var missing []string
	for id, c := range exact {
		if c && !did[id] {
			missing = append(missing, id)
		}
	}
	if len(missing) == 0 {
		return raw, nil
	}
	sort.Strings(missing)
	var doc map[string]json.RawMessage
	if err := json.Unmarshal(raw, &doc); err != nil {
		return nil, err
	}
	var agents map[string]json.RawMessage
	if err := json.Unmarshal(doc["agents"], &agents); err != nil {
		return nil, err
	}
	entry, err := marshalNoEscape(struct {
		Covered bool   `json:"covered"`
		Why     string `json:"why"`
	}{false, NotRunWhy})
	if err != nil {
		return nil, err
	}
	for _, id := range missing {
		agents[id] = entry
	}
	if doc["agents"], err = marshalNoEscape(agents); err != nil {
		return nil, err
	}
	return marshalNoEscape(doc)
}

// marshalNoEscape is json.Marshal without HTML escaping (also of RawMessage
// values), so values other than the corrected entries keep their text.
func marshalNoEscape(v any) (json.RawMessage, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimRight(buf.Bytes(), "\n"), nil
}
