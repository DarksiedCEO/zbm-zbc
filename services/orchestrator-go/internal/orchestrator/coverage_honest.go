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

import (
	"encoding/json"
	"errors"
	"sort"
)

// NotRunWhy is the reason given for a covered check the scan did not run.
// detection-py's rr_report.NOT_RUN_WHY is the same text (contract test).
const NotRunWhy = "this scan did not run this check (the orchestrator has no call for it yet), so it could not find anything"

var errCoverageShape = errors.New("the coverage note has no agents object")

// honestCoverage returns raw unchanged (byte for byte) unless a check in
// covered did not run; then only those checks' entries become
// {"covered":false,"why":NotRunWhy}. Every other value keeps its bytes (the
// top-level keys are re-encoded in sorted order only in that case).
func honestCoverage(raw json.RawMessage, covered map[string]bool, ran []string) (json.RawMessage, error) {
	did := make(map[string]bool, len(ran))
	for _, id := range ran {
		did[id] = true
	}
	var missing []string
	for id, c := range covered {
		if c && !did[id] {
			missing = append(missing, id)
		}
	}
	if raw == nil || len(missing) == 0 {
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
	if agents == nil {
		return nil, errCoverageShape
	}
	entry, err := json.Marshal(struct {
		Covered bool   `json:"covered"`
		Why     string `json:"why"`
	}{false, NotRunWhy})
	if err != nil {
		return nil, err
	}
	for _, id := range missing {
		agents[id] = entry
	}
	if doc["agents"], err = json.Marshal(agents); err != nil {
		return nil, err
	}
	return json.Marshal(doc)
}
