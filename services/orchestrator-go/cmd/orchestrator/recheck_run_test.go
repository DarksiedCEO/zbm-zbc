package main

// Wiring Lane W (docs/rr/wiring-lane-w.md): the re-check step, through the real routes. A scan of a connected store
// (POST /revenue-recovery/scan) records broken-store-flow findings; Lane B's applied-by-a-person records are put on
// the ledger as detection-py writes them (department rr_fix, `rrx.<plan_id>.applied`); then
// POST /revenue-recovery/recheck-applied-fixes re-checks each applied fix on the current snapshot through a fake of
// detection-py's GET /revenue-recovery/fix-plans/{plan_id} and POST /revenue-recovery/recheck that checks the
// request against Lane C's model (unknown fields refused at every level) and answers in Lane C's result shape.
// What is checked is the wiring: which fixes are found, which finding goes with which fix, what is refused, and what
// the run records. The re-check logic itself is detection-py's (tests/test_rr_integration_e2e.py).

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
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
	rcClient  = "acme"
	rcTakenAt = "2026-12-09T08:00:00+00:00"
)

func planIDOf(name string) string {
	sum := sha256.Sum256([]byte("plan " + name))
	return "rrfp1-" + hex.EncodeToString(sum[:])[:40]
}

// rcSnapshotBody is /stores/snapshot's answer with a catalog and the coverage `taken_at` detection-py writes.
func rcSnapshotBody(client string) string {
	b := catalogSnapshotBody(client, catalogJSON)
	return strings.Replace(b, `"coverage":{"data_source":"shopify",`, `"coverage":{"data_source":"shopify","taken_at":"`+
		rcTakenAt+`",`, 1)
}

// planView is a Lane B GET answer (rr_fix service _view / _applied_view).
func planView(client, planID, findingID, kind, state string, applied bool) map[string]any {
	v := map[string]any{
		"plan": map[string]any{"format": "zbm-rr-fix-plan/v1", "plan_id": planID, "client_id": client,
			"finding_id": findingID, "kind": kind, "case": "dead_link_inactive_product", "executes": false},
		"state": state, "source_snapshot_id": snapID, "approval": nil, "approval_void": false,
		"voided_approvals": []any{}, "applied": nil, "audit": []any{},
	}
	if applied {
		v["recheck_fix"] = map[string]any{"fix_id": planID, "finding_id": findingID, "mode": "dry_run",
			"plan_steps": []string{"In the Shopify admin, set product status to ACTIVE."}, "applied_by_human": true,
			"applied_by": "op-andre", "applied_at": "2026-12-09T07:00:00+00:00"}
	}
	return v
}

// rrFront fronts a fakeDetection: broken-store-flows detect, the fix-plan read and the re-check are answered here,
// everything else (/stores/snapshot, the other agents, correlation) is proxied.
type rrFront struct {
	mu       sync.Mutex
	findings func(client string) []map[string]any
	plans    map[string][2]any // plan id -> {status int, body}
	// recheck answers one re-check (status, body) from the decoded request.
	recheck  func(req rcRequest) (int, any)
	rechecks []rcRequest
	reads    []string
	block    chan struct{} // if set, the first re-check waits on it
	entered  chan struct{}
	once     sync.Once
}

// rcRequest mirrors rr_recheck.RecheckRequest; decoding refuses unknown fields at every level, as Lane C does.
type rcRequest struct {
	ClientID string `json:"client_id"`
	Finding  struct {
		FindingID        string  `json:"finding_id"`
		ClientID         string  `json:"client_id"`
		AgentID          string  `json:"agent_id"`
		LeakCategory     string  `json:"leak_category"`
		EntityType       string  `json:"entity_type"`
		EntityID         string  `json:"entity_id"`
		PeriodLabel      *string `json:"period_label"`
		CustomerID       string  `json:"customer_id"`
		CauseCertainty   string  `json:"cause_certainty"`
		CauseDescription string  `json:"cause_description"`
		RecoverableValue any     `json:"recoverable_value"`
		EvidenceClass    string  `json:"evidence_class"`
		ValueBasis       any     `json:"value_basis"`
		MethodologyID    string  `json:"methodology_id"`
		Methodology      string  `json:"methodology"`
		DetectedAt       string  `json:"detected_at"`
	} `json:"finding"`
	Fix struct {
		FixID          string   `json:"fix_id"`
		FindingID      string   `json:"finding_id"`
		Mode           string   `json:"mode"`
		PlanSteps      []string `json:"plan_steps"`
		AppliedByHuman bool     `json:"applied_by_human"`
		AppliedBy      string   `json:"applied_by"`
		AppliedAt      string   `json:"applied_at"`
	} `json:"fix"`
	Snapshot struct {
		SnapshotID string           `json:"snapshot_id"`
		TakenAt    string           `json:"taken_at"`
		ClientID   string           `json:"client_id"`
		Orders     []map[string]any `json:"orders"`
		Catalog    json.RawMessage  `json:"catalog"`
	} `json:"snapshot"`
}

func recheckResult(req rcRequest, status, reason string) map[string]any {
	sum := sha256.Sum256([]byte(req.Finding.FindingID + req.Fix.FixID + req.Snapshot.SnapshotID))
	key := hex.EncodeToString(sum[:])
	none := func(c string) map[string]any {
		return map[string]any{"evidence_class": c, "figure": nil, "reason": "x"}
	}
	return map[string]any{
		"recheck_id": "rrc-" + key[:32], "agent_id": "rr-recheck-v1", "client_id": req.ClientID,
		"finding_id": req.Finding.FindingID, "fix_id": req.Fix.FixID, "snapshot_id": req.Snapshot.SnapshotID,
		"detector_id": req.Finding.AgentID, "leak_category": req.Finding.LeakCategory, "status": status,
		"reason": reason, "recurred_after_snapshot_id": nil,
		"recovered": map[string]any{"OBSERVED": none("OBSERVED"), "ESTIMATED": none("ESTIMATED"),
			"MODELED": none("MODELED"), "UNKNOWN": map[string]any{"evidence_class": "UNKNOWN", "figure": nil}},
		"note": "Figures of different evidence classes are never added together; there is no total.",
	}
}

func (f *rrFront) server(t *testing.T, inner *fakeDetection) *httptest.Server {
	t.Helper()
	target, _ := url.Parse(inner.server(t).URL)
	proxy := httputil.NewSingleHostReverseProxy(target)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch {
		case r.URL.Path == "/agents/broken-store-flows/detect":
			var req struct {
				ClientID string `json:"client_id"`
			}
			_ = json.NewDecoder(r.Body).Decode(&req)
			_ = json.NewEncoder(w).Encode(map[string]any{"findings": f.findings(req.ClientID)})
		case r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, "/revenue-recovery/fix-plans/"):
			f.fixPlan(w, r)
		case r.Method == http.MethodPost && r.URL.Path == "/revenue-recovery/recheck":
			f.recheckRoute(w, r)
		default:
			proxy.ServeHTTP(w, r)
		}
	}))
	t.Cleanup(srv.Close)
	return srv
}

func (f *rrFront) fixPlan(w http.ResponseWriter, r *http.Request) {
	pid := strings.TrimPrefix(r.URL.Path, "/revenue-recovery/fix-plans/")
	f.mu.Lock()
	f.reads = append(f.reads, pid+"?"+r.URL.RawQuery)
	ans, ok := f.plans[pid]
	f.mu.Unlock()
	if !ok || r.URL.Query().Get("client_id") != rcClient {
		w.WriteHeader(http.StatusNotFound)
		_, _ = w.Write([]byte(`{"detail":{"code":"PLAN_NOT_FOUND","message":"no such plan for this client"}}`))
		return
	}
	w.WriteHeader(ans[0].(int))
	_ = json.NewEncoder(w).Encode(ans[1])
}

func (f *rrFront) recheckRoute(w http.ResponseWriter, r *http.Request) {
	if f.block != nil {
		f.once.Do(func() { close(f.entered); <-f.block })
	}
	raw, _ := io.ReadAll(r.Body)
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	var req rcRequest
	if err := dec.Decode(&req); err != nil {
		unprocessable(w, "re-check body: "+err.Error())
		return
	}
	if req.Snapshot.ClientID != req.ClientID || req.Finding.ClientID != req.ClientID || req.Snapshot.TakenAt == "" ||
		req.Fix.FindingID != req.Finding.FindingID || !req.Fix.AppliedByHuman || len(req.Snapshot.Catalog) == 0 {
		unprocessable(w, "re-check body breaks Lane C's request model")
		return
	}
	f.mu.Lock()
	f.rechecks = append(f.rechecks, req)
	f.mu.Unlock()
	code, body := f.recheck(req)
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(body)
}

// putFixEvent writes an rr_fix event exactly as detection-py's HttpLedger does (department rr_fix, actor
// detection_py, subject the client id).
func putFixEvent(led *memLedger, client, eventID, eventType, summary string) {
	led.mu.Lock()
	defer led.mu.Unlock()
	sum := sha256.Sum256([]byte(eventID))
	e := memEntry{"kind": "event", "event_id": eventID, "department": "rr_fix", "event_type": eventType,
		"actor": "detection_py", "subject_id": client, "payload_sha256": hex.EncodeToString(sum[:]), "summary": summary}
	led.byEvent[eventID] = led.push(e)
}

func putApplied(led *memLedger, client, planID string) { putAppliedKind(led, client, planID, "fix") }

// putAppliedKind writes the applied record with the plan's kind, as detection-py rr_fix/service.py does
// (kind=entry.plan['kind']): an undo plan's applied record says kind=undo.
func putAppliedKind(led *memLedger, client, planID, kind string) {
	putFixEvent(led, client, "rrx."+planID+".applied", "rr_fix_plan_applied_by_human",
		"rrx1 applied by human client="+client+" plan="+planID+" kind="+kind+" by=op-andre at=2026-12-09T07:00:00Z steps=1")
}

type rcRig struct {
	srv   *httptest.Server
	led   *memLedger
	inner *fakeDetection
	front *rrFront
}

func newRCRig(t *testing.T) *rcRig {
	t.Helper()
	inner, led := newFakeDetection(), newMemLedger()
	inner.stores[rcClient] = [2]string{"200", rcSnapshotBody(rcClient)}
	front := &rrFront{plans: map[string][2]any{}, findings: func(c string) []map[string]any {
		return []map[string]any{
			bsfFinding(c, "menu_item", "shopify-menu-item-4006", "bsf_dead_menu_link"),
			bsfFinding(c, "product", "shopify-product-1002", "bsf_unbuyable_product"),
		}
	}, recheck: func(req rcRequest) (int, any) {
		return http.StatusOK, recheckResult(req, "fixed", "leak_absent_catalog_read_whole")
	}}
	orch := orchestrator.New(front.server(t, inner).URL, "d", led.server(t).URL, "l")
	// limitRequests: the production chain in front of the mux (it reads and hands over this route's body)
	srv := httptest.NewServer(limitRequests(newMux(orch, routeTestToken, true)))
	t.Cleanup(srv.Close)
	return &rcRig{srv: srv, led: led, inner: inner, front: front}
}

// scanFindings runs the real scan route and returns its findings exactly as it answered them.
func (rig *rcRig) scanFindings(t *testing.T) []json.RawMessage {
	t.Helper()
	code, _, body := scan(t, rig.srv, "?client_id="+rcClient)
	if code != http.StatusOK {
		t.Fatalf("scan = %d %s", code, body)
	}
	var res struct {
		Findings []json.RawMessage `json:"findings"`
	}
	if err := json.Unmarshal([]byte(body), &res); err != nil {
		t.Fatal(err)
	}
	return res.Findings
}

func findingIDOfRaw(t *testing.T, raw json.RawMessage) string {
	t.Helper()
	var f struct {
		FindingID string `json:"finding_id"`
	}
	if err := json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	return f.FindingID
}

type rcRun struct {
	RunID           string `json:"run_id"`
	ClientID        string `json:"client_id"`
	SnapshotID      string `json:"snapshot_id"`
	SnapshotTakenAt string `json:"snapshot_taken_at"`
	AppliedFixes    int    `json:"applied_fixes"`
	Items           []struct {
		FixID     string          `json:"fix_id"`
		FindingID string          `json:"finding_id"`
		Outcome   string          `json:"outcome"`
		Reason    string          `json:"reason"`
		Code      string          `json:"code"`
		Status    string          `json:"status"`
		RecheckID string          `json:"recheck_id"`
		Result    json.RawMessage `json:"result"`
	} `json:"items"`
	LedgerEventsCreated int `json:"ledger_events_created"`
}

func postRecheck(t *testing.T, srv *httptest.Server, query, token string, body []byte) (int, string) {
	t.Helper()
	u := srv.URL + "/revenue-recovery/recheck-applied-fixes" + query
	req, _ := http.NewRequest(http.MethodPost, u, bytes.NewReader(body))
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	return resp.StatusCode, string(b)
}

func recheckBody(fs ...json.RawMessage) []byte {
	if fs == nil {
		fs = []json.RawMessage{}
	}
	b, _ := json.Marshal(map[string]any{"findings": fs})
	return b
}

func runRecheck(t *testing.T, rig *rcRig, fs ...json.RawMessage) rcRun {
	t.Helper()
	code, body := postRecheck(t, rig.srv, "?client_id="+rcClient, routeTestToken, recheckBody(fs...))
	if code != http.StatusOK {
		t.Fatalf("re-check run = %d %s", code, body)
	}
	var run rcRun
	if err := json.Unmarshal([]byte(body), &run); err != nil {
		t.Fatal(err)
	}
	return run
}

func (rig *rcRig) rrkEvents() []memEntry {
	var out []memEntry
	for _, e := range rig.led.snapshot() {
		if id, _ := e["event_id"].(string); strings.HasPrefix(id, "rrk.") {
			out = append(out, e)
		}
	}
	return out
}

func TestRecheckRun_EveryAppliedFixIsRecheckedOnTheCurrentSnapshotAndRecorded(t *testing.T) {
	rig := newRCRig(t)
	fs := rig.scanFindings(t)
	if len(fs) != 2 {
		t.Fatalf("scan findings %d", len(fs))
	}
	deadLink, unbuyable := findingIDOfRaw(t, fs[0]), findingIDOfRaw(t, fs[1])
	pFixed, pUndo, pUndone, pNoFinding := planIDOf("fixed"), planIDOf("undo"), planIDOf("undone"), planIDOf("nofinding")
	rig.front.plans[pFixed] = [2]any{200, planView(rcClient, pFixed, deadLink, "fix", "applied", true)}
	rig.front.plans[pUndo] = [2]any{200, planView(rcClient, pUndo, unbuyable, "undo", "applied", true)}
	rig.front.plans[pUndone] = [2]any{200, planView(rcClient, pUndone, unbuyable, "fix", "undone", true)}
	other := findingID(rcClient, bsfAgent, "product_variant", "shopify-variant-9", "")
	rig.front.plans[pNoFinding] = [2]any{200, planView(rcClient, pNoFinding, other, "fix", "applied", true)}
	putFixEvent(rig.led, rcClient, "rrx."+pFixed+".created", "rr_fix_plan_created", "rrx1 fix planned")
	for _, p := range []string{pFixed, pUndone, pUndo, pNoFinding} {
		kind := "fix"
		if p == pUndo { // Wiring-7: an undo is final only when the ledger's applied record says so too
			kind = "undo"
		}
		putAppliedKind(rig.led, rcClient, p, kind)
	}
	putApplied(rig.led, "other-client", planIDOf("x")) // another tenant's: never read
	putFixEvent(rig.led, rcClient, "rrx."+planIDOf("y")+".applied", "rr_fix_plan_approved", "rrx1 approved")

	run := runRecheck(t, rig, fs...)
	if run.ClientID != rcClient || run.SnapshotID != snapID || run.SnapshotTakenAt != rcTakenAt || run.AppliedFixes != 4 {
		t.Fatalf("run header %+v", run)
	}
	got := map[string]string{}
	for _, it := range run.Items {
		got[it.FixID] = it.Outcome + "/" + it.Reason + "/" + it.Status
	}
	want := map[string]string{
		pFixed:     "rechecked/leak_absent_catalog_read_whole/fixed",
		pUndone:    "skipped/fix_undone/",
		pUndo:      "skipped/not_a_fix_plan/",
		pNoFinding: "skipped/finding_not_supplied/",
	}
	if fmt.Sprint(got) != fmt.Sprint(want) {
		t.Fatalf("items\n got %v\nwant %v", got, want)
	}
	// exactly one re-check, of the fixed plan's finding, on the current snapshot as /stores/snapshot gave it
	if len(rig.front.rechecks) != 1 {
		t.Fatalf("re-checks sent %d", len(rig.front.rechecks))
	}
	rq := rig.front.rechecks[0]
	if rq.Finding.FindingID != deadLink || rq.Fix.FixID != pFixed || rq.Snapshot.SnapshotID != snapID ||
		rq.Snapshot.TakenAt != rcTakenAt || rq.Snapshot.ClientID != rcClient || len(rq.Snapshot.Orders) != 2 {
		t.Fatalf("re-check request %+v", rq)
	}
	var cat, sent any
	_ = json.Unmarshal([]byte(catalogJSON), &cat)
	_ = json.Unmarshal(rq.Snapshot.Catalog, &sent)
	if fmt.Sprint(cat) != fmt.Sprint(sent) {
		t.Fatalf("the catalog did not reach the re-check unchanged")
	}
	for _, r := range rig.front.reads {
		if !strings.HasSuffix(r, "?client_id="+rcClient) {
			t.Fatalf("a fix plan was read without the tenant: %s", r)
		}
	}
	// the run is on the ledger: started, one item per applied fix, completed
	evs := rig.rrkEvents()
	if len(evs) != 6 || evs[0]["event_type"] != "rr_recheck_run_started" ||
		evs[5]["event_type"] != "rr_recheck_run_completed" {
		t.Fatalf("run events %v", evs)
	}
	for _, e := range evs[1:5] {
		if e["event_type"] != "rr_recheck_run_item" || e["department"] != "revenue_recovery" ||
			len(e["summary"].(string)) > 280 {
			t.Fatalf("item event %v", e)
		}
	}
	if !strings.Contains(evs[1]["summary"].(string), "o=rechecked s=fixed r=leak_absent_catalog_read_whole") {
		t.Fatalf("item summary %v", evs[1]["summary"])
	}
	// the scan view is unchanged by the run's events: no excluded scan, the same findings
	fb := recorded(t, rig.srv)
	if len(fb.ExcludedScans) != 0 || len(fb.Findings) != 2 {
		t.Fatalf("recorded findings after a re-check run: %+v", fb)
	}
}

func TestRecheckRun_AFindingTheLedgerDoesNotHoldIsNeverRechecked(t *testing.T) {
	rig := newRCRig(t)
	fs := rig.scanFindings(t)
	pid := planIDOf("tampered")
	rig.front.plans[pid] = [2]any{200, planView(rcClient, pid, findingIDOfRaw(t, fs[0]), "fix", "applied", true)}
	putApplied(rig.led, rcClient, pid)
	var f map[string]any
	_ = json.Unmarshal(fs[0], &f)
	f["cause_description"] = "a different cause than the scan recorded"
	tampered, _ := json.Marshal(f)
	run := runRecheck(t, rig, tampered)
	if len(run.Items) != 1 || run.Items[0].Reason != "finding_not_on_ledger" || len(rig.front.rechecks) != 0 {
		t.Fatalf("items %+v, re-checks %d", run.Items, len(rig.front.rechecks))
	}
}

func TestRecheckRun_RefusalsAreTheItemsOutcomeAndTheRunGoesOn(t *testing.T) {
	rig := newRCRig(t)
	fs := rig.scanFindings(t)
	a, b := planIDOf("ledger-down"), planIDOf("stale")
	rig.front.plans[a] = [2]any{200, planView(rcClient, a, findingIDOfRaw(t, fs[0]), "fix", "applied", true)}
	rig.front.plans[b] = [2]any{409, map[string]any{"detail": map[string]any{"code": "PLAN_STALE", "message": "stale"}}}
	putApplied(rig.led, rcClient, a)
	putApplied(rig.led, rcClient, b)
	rig.front.recheck = func(rcRequest) (int, any) {
		return 503, map[string]any{"detail": map[string]any{"reason": "LEDGER_UNAVAILABLE", "message": "no ledger"}}
	}
	run := runRecheck(t, rig, fs...)
	got := map[string]string{}
	for _, it := range run.Items {
		got[it.FixID] = it.Outcome + "/" + it.Reason + "/" + it.Code
	}
	if got[a] != "refused/recheck_refused/LEDGER_UNAVAILABLE" || got[b] != "skipped/fix_plan_refused/PLAN_STALE" {
		t.Fatalf("items %v", got)
	}
	if evs := rig.rrkEvents(); len(evs) != 4 || evs[3]["event_type"] != "rr_recheck_run_completed" {
		t.Fatalf("run events %v", evs)
	}
}

func TestRecheckRun_AnUnreadableAnswerStopsTheRunAndRecordsItAborted(t *testing.T) {
	rig := newRCRig(t)
	fs := rig.scanFindings(t)
	pid := planIDOf("broken")
	rig.front.plans[pid] = [2]any{200, planView(rcClient, pid, findingIDOfRaw(t, fs[0]), "fix", "applied", true)}
	putApplied(rig.led, rcClient, pid)
	rig.front.recheck = func(rcRequest) (int, any) { return 500, map[string]any{"error": "boom"} }
	code, body := postRecheck(t, rig.srv, "?client_id="+rcClient, routeTestToken, recheckBody(fs...))
	if code != http.StatusBadGateway || strings.Contains(body, "127.0.0.1") {
		t.Fatalf("run = %d %s", code, body)
	}
	evs := rig.rrkEvents()
	if len(evs) != 2 || evs[0]["event_type"] != "rr_recheck_run_started" ||
		evs[1]["event_type"] != "rr_recheck_run_aborted" {
		t.Fatalf("run events %v", evs)
	}
}

func TestRecheckRun_AnAnswerForAnotherFixFailsTheRun(t *testing.T) {
	rig := newRCRig(t)
	fs := rig.scanFindings(t)
	pid := planIDOf("other-fix")
	rig.front.plans[pid] = [2]any{200, planView(rcClient, pid, findingIDOfRaw(t, fs[0]), "fix", "applied", true)}
	putApplied(rig.led, rcClient, pid)
	rig.front.recheck = func(req rcRequest) (int, any) {
		r := recheckResult(req, "fixed", "leak_absent_catalog_read_whole")
		r["fix_id"] = planIDOf("someone-else")
		return 200, r
	}
	code, body := postRecheck(t, rig.srv, "?client_id="+rcClient, routeTestToken, recheckBody(fs...))
	if code != http.StatusBadGateway || !strings.Contains(body, "re-check result that is not the contract") {
		t.Fatalf("run = %d %s", code, body)
	}
}

func TestRecheckRun_ANotConnectedStoreIsRefusedWithNothingReadOrWritten(t *testing.T) {
	rig := newRCRig(t)
	before := len(rig.led.snapshot())
	code, body := postRecheck(t, rig.srv, "?client_id=nostore", routeTestToken, recheckBody())
	if code != http.StatusConflict || !strings.Contains(body, `"reason":"NOT_CONNECTED"`) {
		t.Fatalf("run = %d %s", code, body)
	}
	if len(rig.led.snapshot()) != before || len(rig.front.reads) != 0 || len(rig.front.rechecks) != 0 {
		t.Fatalf("a refused run read or wrote something")
	}
}

func TestRecheckRun_RequestRules(t *testing.T) {
	rig := newRCRig(t)
	fs := rig.scanFindings(t)
	var foreign map[string]any
	_ = json.Unmarshal(fs[0], &foreign)
	foreign["client_id"] = "other-client"
	fb, _ := json.Marshal(foreign)
	extra := bytes.Replace(recheckBody(fs[0]), []byte(`"findings"`), []byte(`"x":1,"findings"`), 1)
	cases := []struct {
		name, query, token string
		body               []byte
		want               int
	}{
		{"no token", "?client_id=" + rcClient, "", recheckBody(), 401},
		{"wrong token", "?client_id=" + rcClient, routeTestToken + "x", recheckBody(), 401},
		{"no client", "", routeTestToken, recheckBody(), 400},
		{"extra query", "?client_id=" + rcClient + "&as_of=x", routeTestToken, recheckBody(), 400},
		{"bad client", "?client_id=a%20b", routeTestToken, recheckBody(), 400},
		{"no body", "?client_id=" + rcClient, routeTestToken, nil, 400},
		{"null findings", "?client_id=" + rcClient, routeTestToken, []byte(`{"findings":null}`), 400},
		{"unknown field", "?client_id=" + rcClient, routeTestToken, extra, 400},
		{"two objects", "?client_id=" + rcClient, routeTestToken, append(recheckBody(), recheckBody()...), 400},
		{"another tenant's finding", "?client_id=" + rcClient, routeTestToken, recheckBody(fb), 422},
		{"too large", "?client_id=" + rcClient, routeTestToken, bytes.Repeat([]byte(" "), 2<<20+1), 413},
	}
	before := len(rig.led.snapshot())
	for _, c := range cases {
		if code, body := postRecheck(t, rig.srv, c.query, c.token, c.body); code != c.want {
			t.Errorf("%s: %d %s", c.name, code, body)
		}
	}
	if len(rig.led.snapshot()) != before || len(rig.front.rechecks) != 0 {
		t.Fatalf("a refused request wrote or re-checked")
	}
	// a body over the other routes' 64 KiB limit is fine here (whitespace is valid JSON padding)
	big := append(bytes.Repeat([]byte(" "), 100<<10), recheckBody(fs...)...)
	if code, body := postRecheck(t, rig.srv, "?client_id="+rcClient, routeTestToken, big); code != 200 {
		t.Fatalf("100 KiB body = %d %s", code, body)
	}
	getURL := rig.srv.URL + "/revenue-recovery/recheck-applied-fixes?client_id=" + rcClient
	if code, _ := do(t, http.MethodGet, getURL, routeTestToken); code != http.StatusMethodNotAllowed {
		t.Fatalf("GET = %d", code)
	}
}

func TestRecheckRun_OneRunAtATime(t *testing.T) {
	rig := newRCRig(t)
	fs := rig.scanFindings(t)
	pid := planIDOf("slow")
	rig.front.plans[pid] = [2]any{200, planView(rcClient, pid, findingIDOfRaw(t, fs[0]), "fix", "applied", true)}
	putApplied(rig.led, rcClient, pid)
	rig.front.block, rig.front.entered = make(chan struct{}), make(chan struct{})
	done := make(chan int)
	go func() {
		code, _ := postRecheck(t, rig.srv, "?client_id="+rcClient, routeTestToken, recheckBody(fs...))
		done <- code
	}()
	<-rig.front.entered
	code, body := postRecheck(t, rig.srv, "?client_id="+rcClient, routeTestToken, recheckBody(fs...))
	if code != http.StatusConflict {
		t.Fatalf("concurrent run = %d %s", code, body)
	}
	close(rig.front.block)
	if code := <-done; code != http.StatusOK {
		t.Fatalf("first run = %d", code)
	}
}

func TestRecheckRun_ASnapshotLargerThanTheRecheckTakesIsRefusedUpFront(t *testing.T) {
	rig := newRCRig(t)
	var orders []string
	for i := 0; i < 501; i++ {
		orders = append(orders, fmt.Sprintf(`{"order_id":"o%d","customer_id":"not-collected"}`, i))
	}
	body := strings.Replace(rcSnapshotBody(rcClient), `"orders":[`, `"orders":[`+strings.Join(orders, ",")+",", 1)
	rig.inner.stores[rcClient] = [2]string{"200", body}
	before := len(rig.led.snapshot())
	code, out := postRecheck(t, rig.srv, "?client_id="+rcClient, routeTestToken, recheckBody())
	if code != http.StatusUnprocessableEntity || !strings.Contains(out, "at most 500") {
		t.Fatalf("run = %d %s", code, out)
	}
	if len(rig.led.snapshot()) != before || len(rig.front.reads) != 0 {
		t.Fatalf("a refused run read plans or wrote")
	}
}

// Round 2 (W2-1, W2-2, W2-3/4): the closed reason codes and the resumed run, on the tester's fakes.
func TestRecheckRun_Round2ReasonCodesAndResume(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	e.led.mu.Lock()
	e.led.hideDept = "rr_fix"
	e.led.mu.Unlock()
	if code, _, body := e.recheck(t, "acme", acme.findings); code != 503 ||
		!strings.Contains(body, `"reason":"LEDGER_READ_INCOMPLETE"`) {
		t.Fatalf("scoped read = %d %s", code, body)
	}
	e.led.mu.Lock()
	e.led.hideDept = ""
	e.led.mu.Unlock()
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != 200 || len(run.Items) != 2 {
		t.Fatalf("run = %d %s", code, body)
	}
	var again struct {
		Items []struct {
			Outcome         string `json:"outcome"`
			Status          string `json:"status"`
			AlreadyRecorded bool   `json:"already_recorded"`
		} `json:"items"`
	}
	_, _, body = e.recheck(t, "acme", acme.findings)
	_ = json.Unmarshal([]byte(body), &again)
	if len(again.Items) != 2 || !again.Items[0].AlreadyRecorded || again.Items[0].Status != "fixed" ||
		len(e.det.calls()) != 2 {
		t.Fatalf("resumed run %s (re-checks sent %d)", body, len(e.det.calls()))
	}
	e.led.event("rr_fix", "rr_fix_plan_applied_by_human", "acme", "rrx.bad.applied", "rrx1 applied")
	if code, _, body := e.recheck(t, "acme", acme.findings); code != 503 ||
		!strings.Contains(body, `"reason":"LEDGER_STATE_INVALID"`) {
		t.Fatalf("malformed record = %d %s", code, body)
	}
	if n := len(e.runEvents()["rr_recheck_run_aborted"]); n != 1 {
		t.Fatalf("aborted events %d", n)
	}
}
