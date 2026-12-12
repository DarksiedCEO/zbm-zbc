package main

// Falcon sweep fix C6-01 (class C6, cross-lane drift), Dec 11 2026: a check
// the snapshot's coverage note marks covered but this scan never ran (no
// orchestrator call yet: coupon-leaks-v1, revenue-anomalies-v1) is passed on
// in store_coverage as NOT covered, so no reader can show it as a clean,
// covered check. When every covered check ran, store_coverage is the note's
// bytes unchanged (switch-off parity). Fakes only.

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

func storeSnapshotWithCoverage(client, agents string) string {
	body := storeSnapshotBody(client, 2)
	return strings.Replace(body, `"agents":{"discount-misuse-v1":{"covered":true,"why":"x"}}`, `"agents":`+agents, 1)
}

type covResult struct {
	StoreCoverage json.RawMessage `json:"store_coverage"`
	AgentsRun     []string        `json:"agents_run"`
}

func scanCoverage(t *testing.T, snapshot string) (covResult, *memLedger) {
	t.Helper()
	det, led := newFakeDetection(), newMemLedger()
	det.stores["acme"] = [2]string{"200", snapshot}
	srv := fixWaveServer(t, det, led)
	code, _, body := scan(t, srv, "?client_id=acme")
	if code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	var res covResult
	if err := json.Unmarshal([]byte(body), &res); err != nil {
		t.Fatal(err)
	}
	return res, led
}

func TestStore_ACoveredCheckTheScanNeverRanIsPassedOnAsNotCovered(t *testing.T) {
	agents := `{"discount-misuse-v1":{"covered":true,"why":"x"},` +
		`"coupon-leaks-v1":{"covered":true,"why":"every code use read"},` +
		`"revenue-anomalies-v1":{"covered":true,"why":"30 store days judged"},` +
		`"abandoned-cart-coverage-v1":{"covered":false,"why":"no carts"}}`
	res, led := scanCoverage(t, storeSnapshotWithCoverage("acme", agents))
	var cov struct {
		DataSource string `json:"data_source"`
		Agents     map[string]struct {
			Covered bool   `json:"covered"`
			Why     string `json:"why"`
		} `json:"agents"`
	}
	if err := json.Unmarshal(res.StoreCoverage, &cov); err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"coupon-leaks-v1", "revenue-anomalies-v1"} {
		if a := cov.Agents[id]; a.Covered || a.Why != orchestrator.NotRunWhy {
			t.Fatalf("%s passed on as %+v: a check that never ran must not be covered", id, a)
		}
		for _, r := range res.AgentsRun {
			if r == id {
				t.Fatalf("%s is in agents_run", id)
			}
		}
	}
	if a := cov.Agents["discount-misuse-v1"]; !a.Covered || a.Why != "x" {
		t.Fatalf("a covered check that ran changed: %+v", a)
	}
	if a := cov.Agents["abandoned-cart-coverage-v1"]; a.Covered || a.Why != "no carts" {
		t.Fatalf("an uncovered check changed: %+v", a)
	}
	if cov.DataSource != "shopify" {
		t.Fatalf("other note fields lost: %s", res.StoreCoverage)
	}
	if s := startedSummary(t, led); !strings.HasSuffix(s, " agents=1") {
		t.Fatalf("started record %q: only the covered check that ran", s)
	}
}

func TestStore_WhenEveryCoveredCheckRanTheCoverageBytesAreUnchanged(t *testing.T) {
	body := storeSnapshotBody("acme", 2)
	var snap struct {
		Coverage json.RawMessage `json:"coverage"`
	}
	if err := json.Unmarshal([]byte(body), &snap); err != nil {
		t.Fatal(err)
	}
	res, _ := scanCoverage(t, body)
	if string(res.StoreCoverage) != string(snap.Coverage) {
		t.Fatalf("coverage rewritten with nothing to correct:\n got %s\nwant %s", res.StoreCoverage, snap.Coverage)
	}
}
