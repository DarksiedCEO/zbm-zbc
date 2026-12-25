package main

// docs/rr/contracts/check-account.md: the accounts the store reader opened
// reach their own check unchanged, and what the checks closed is in the scan
// result unchanged. A check that keeps silent about them fails the scan, and
// nothing is on the ledger.

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"strings"
	"sync"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

const (
	openStacked = `[{"question":"stacked_codes","read":3,"looked_at":2,"left_out":[{"word":"cancelled","n":1}]}]`
	openUnpaid  = `[{"question":"unpaid_orders","read":3,"looked_at":3}]`
	openFlows   = `[{"question":"dead_links","read":1,"looked_at":1},{"question":"free_items","read":0,"looked_at":0}]`
)

func accountsSnapshotBody(accounts string) string {
	base := paymentsSnapshotBody("acme", paymentsJSON, fpTakenAt)
	return strings.TrimSuffix(base, "}") + `,"catalog":{"products":[]},"accounts":` + accounts + `}`
}

// accountDetection answers the three checks that keep accounts; everything else goes to the fake detection-py.
type accountDetection struct {
	mu     sync.Mutex
	sent   map[string]string
	silent string // a route that answers without accounts
	extra  string // a route that answers with accounts nobody opened
}

func (a *accountDetection) scan(t *testing.T, snapshot string) (int, string, *memLedger) {
	t.Helper()
	inner, led := newFakeDetection(), newMemLedger()
	inner.stores["acme"] = [2]string{"200", snapshot}
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	a.sent = map[string]string{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		name := strings.TrimSuffix(strings.TrimPrefix(r.URL.Path, "/agents/"), "/detect")
		if name != "discount-misuse" && name != "failed-payments" && name != "broken-store-flows" {
			proxy.ServeHTTP(w, r)
			return
		}
		raw, _ := io.ReadAll(r.Body)
		var req struct {
			Accounts json.RawMessage `json:"accounts"`
		}
		_ = json.Unmarshal(raw, &req)
		a.mu.Lock()
		a.sent[name] = string(req.Accounts)
		a.mu.Unlock()
		out := `{"findings":[]}`
		if (len(req.Accounts) > 0 || a.extra == name) && a.silent != name {
			out = `{"findings":[],"accounts":[{"closed":"` + name + `", "found": 0}]}`
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.Copy(w, bytes.NewReader([]byte(out)))
	}))
	t.Cleanup(srv.Close)
	mux := httptest.NewServer(newMux(orchestrator.New(srv.URL, "d", led.server(t).URL, "l"), routeTestToken, true))
	t.Cleanup(mux.Close)
	code, _, body := scan(t, mux, "?client_id=acme")
	return code, body, led
}

const allAccounts = `{"discount-misuse-v1":` + openStacked + `,"failed-payments-v1":` + openUnpaid +
	`,"broken-store-flows-v1":` + openFlows + `}`

func TestStoreAccounts_EachCheckGetsItsOwnAndTheResultKeepsWhatItClosed(t *testing.T) {
	d := &accountDetection{}
	code, body, _ := d.scan(t, accountsSnapshotBody(allAccounts))
	if code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	want := map[string]string{"discount-misuse": openStacked, "failed-payments": openUnpaid, "broken-store-flows": openFlows}
	for name, open := range want {
		if d.sent[name] != open {
			t.Errorf("%s was sent %q", name, d.sent[name])
		}
	}
	var res struct {
		Accounts []struct {
			Closed string `json:"closed"`
		} `json:"accounts"`
	}
	if err := json.Unmarshal([]byte(body), &res); err != nil {
		t.Fatal(err)
	}
	got := map[string]int{}
	for _, a := range res.Accounts {
		got[a.Closed]++
	}
	if len(res.Accounts) != 3 || got["discount-misuse"] != 1 || got["failed-payments"] != 1 || got["broken-store-flows"] != 1 {
		t.Fatalf("accounts in the result: %v", got)
	}
}

func TestStoreAccounts_AbsentInTheSnapshotAbsentEverywhere(t *testing.T) {
	d := &accountDetection{}
	code, body, _ := d.scan(t, strings.Replace(accountsSnapshotBody("{}"), `,"accounts":{}`, "", 1))
	if code != http.StatusOK || strings.Contains(body, `"accounts"`) {
		t.Fatalf("scan = %d %s", code, body)
	}
	for name, a := range d.sent {
		if a != "" {
			t.Errorf("%s was sent %q", name, a)
		}
	}
}

func TestStoreAccounts_AMissingUnaskedOrMalformedAccountFailsTheScanWithNothingWritten(t *testing.T) {
	check := func(name string, d *accountDetection, accounts string) {
		code, body, led := d.scan(t, accountsSnapshotBody(accounts))
		if code != http.StatusBadGateway || len(led.snapshot()) != 0 {
			t.Errorf("%s: scan = %d %s, %d ledger entries", name, code, body, len(led.snapshot()))
		}
	}
	for _, name := range []string{"discount-misuse", "failed-payments", "broken-store-flows"} {
		check(name+" is silent", &accountDetection{silent: name}, allAccounts)
	}
	for _, name := range []string{"failed-payments", "broken-store-flows"} {
		check(name+" says more than asked", &accountDetection{extra: name}, `{"discount-misuse-v1":`+openStacked+`}`)
	}
	check("not a list", &accountDetection{}, `{"discount-misuse-v1":{}}`)
	check("null", &accountDetection{}, `{"discount-misuse-v1":null}`)
}
