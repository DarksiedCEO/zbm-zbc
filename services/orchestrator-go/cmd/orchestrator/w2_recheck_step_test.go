package main

// Lane W tester (eng-wiring-2, Dec 9 2026): independent tests of the orchestrator's re-check step, written from the
// lane spec, through the real routes and the production middleware:
//
//	POST /revenue-recovery/scan?client_id=X                   records the client's findings (counted scan)
//	POST /revenue-recovery/recheck-applied-fixes?client_id=X  the step under test, body {"findings": [...]}
//
// Spec points covered: tenant scope; ledger unreachable / failing / cut-off / caller-scoped / malformed -> fail
// closed with nothing re-checked and the error surfaced; detection-py time-out, 5xx, 409, 422 -> no retry storm and
// a retry that is idempotent; two runs record each outcome once; undone and voided fixes not re-checked; 1,000
// applied fixes stay bounded. Fakes: w2_recheck_fakes_test.go.

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

type w2Env struct {
	det *w2Detection
	led *w2Ledger
	srv *httptest.Server
}

func newW2Env(t *testing.T) *w2Env {
	t.Helper()
	det, led := newW2Detection(), newW2Ledger()
	orch := orchestrator.New(det.server(t).URL, "d", led.server(t).URL, "l")
	srv := httptest.NewServer(limitRequests(newMux(orch, routeTestToken, true)))
	t.Cleanup(srv.Close)
	return &w2Env{det: det, led: led, srv: srv}
}

// w2Tenant is one client with n broken-store-flow leaks, scanned (findings recorded by a counted scan), and a
// person's applied fix plan for each finding, recorded on the ledger and held by detection-py.
type w2Tenant struct {
	client   string
	fids     []string
	plans    []string
	findings json.RawMessage // exactly what the scan answered
}

func (e *w2Env) tenant(t *testing.T, client string, n int) *w2Tenant {
	t.Helper()
	e.det.mu.Lock()
	e.det.snapshots[client] = w2Snap(1)
	e.det.mu.Unlock()
	tn := &w2Tenant{client: client}
	for i := 0; i < n; i++ {
		tn.fids = append(tn.fids, e.det.leak(client, fmt.Sprintf("shopify-menu-item-%d", 4000+i)))
	}
	code, sb, body := scan(t, e.srv, "?client_id="+w2Q(client))
	if code != http.StatusOK {
		t.Fatalf("scan %s = %d %.400s", client, code, body)
	}
	tn.findings = sb.Findings
	for _, fid := range tn.fids {
		plan := w2PlanID(client + "|" + fid)
		tn.plans = append(tn.plans, plan)
		e.led.fixApplied(client, plan, fid)
		e.det.addFix(client, plan, fid)
	}
	return tn
}

type w2Item struct {
	FixID     string          `json:"fix_id"`
	FindingID string          `json:"finding_id"`
	Outcome   string          `json:"outcome"`
	Reason    string          `json:"reason"`
	Code      string          `json:"code"`
	Status    string          `json:"status"`
	Result    json.RawMessage `json:"result"`
	// AlreadyRecorded: round 2 (bb47cde) marks a fix an earlier run recorded on this snapshot.
	AlreadyRecorded bool `json:"already_recorded"`
}

type w2Run struct {
	RunID        string   `json:"run_id"`
	ClientID     string   `json:"client_id"`
	SnapshotID   string   `json:"snapshot_id"`
	AppliedFixes int      `json:"applied_fixes"`
	Items        []w2Item `json:"items"`
}

func (e *w2Env) recheck(t *testing.T, client string, findings json.RawMessage) (int, w2Run, string) {
	t.Helper()
	body := []byte(`{"findings":` + string(findings) + `}`)
	req, _ := http.NewRequest(http.MethodPost, e.srv.URL+"/revenue-recovery/recheck-applied-fixes?client_id="+w2Q(client),
		bytes.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+routeTestToken)
	req.Header.Set("Content-Type", "application/json")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("re-check run: %v", err)
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(resp.Body)
	var run w2Run
	_ = json.Unmarshal(raw, &run)
	return resp.StatusCode, run, string(raw)
}

// runEvents: the re-check run events the orchestrator wrote (rrk.*), by event type.
func (e *w2Env) runEvents() map[string][]map[string]any {
	out := map[string][]map[string]any{}
	e.led.mu.Lock()
	defer e.led.mu.Unlock()
	for _, en := range e.led.entries {
		if id, _ := en["event_id"].(string); strings.HasPrefix(id, "rrk.") {
			et := fmt.Sprint(en["event_type"])
			out[et] = append(out[et], en)
		}
	}
	return out
}

// assertNothingRechecked: no re-check call, no run item and no completed run on the ledger.
func (e *w2Env) assertNothingRechecked(t *testing.T) {
	t.Helper()
	if c := e.det.calls(); len(c) != 0 {
		t.Errorf("re-check calls made: %d (first %+v)", len(c), c[0])
	}
	ev := e.runEvents()
	if n := len(ev["rr_recheck_run_item"]) + len(ev["rr_recheck_run_completed"]); n != 0 {
		t.Errorf("run items / completions recorded: %d", n)
	}
}

func assertSurfaced(t *testing.T, code int, body string) {
	t.Helper()
	if code == http.StatusOK {
		t.Fatalf("expected the failure to be surfaced, got 200: %.300s", body)
	}
	if !strings.Contains(body, `"error"`) {
		t.Errorf("failure has no error message: %.300s", body)
	}
	if strings.Contains(body, "127.0.0.1") {
		t.Errorf("failure leaks an upstream address: %.300s", body)
	}
}

// ---------------------------------------------------------------------------------------------------------------
// tenant scope

func TestW2_AnotherClientsAppliedFixesAreNeverRechecked(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	globex := e.tenant(t, "globex", 3)

	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK {
		t.Fatalf("run = %d %.400s", code, body)
	}
	if run.AppliedFixes != 2 || len(run.Items) != 2 {
		t.Fatalf("acme run saw %d applied fixes, %d items; want 2: %.600s", run.AppliedFixes, len(run.Items), body)
	}
	calls := e.det.calls()
	if len(calls) != 2 {
		t.Fatalf("re-check calls %d, want 2", len(calls))
	}
	for _, c := range calls {
		if c.ClientID != "acme" || !strings.Contains(strings.Join(acme.plans, ","), c.FixID) {
			t.Errorf("re-check sent for client %q fix %q", c.ClientID, c.FixID)
		}
		snap, _ := c.Body["snapshot"].(map[string]any)
		if snap["client_id"] != "acme" {
			t.Errorf("re-check snapshot of client %v", snap["client_id"])
		}
	}
	for _, r := range e.det.requests() {
		for _, p := range globex.plans {
			if strings.Contains(r, p) {
				t.Errorf("another client's plan was read: %s", r)
			}
		}
	}
	// Globex's own findings sent under acme's tenant: refused before anything runs.
	before := len(e.det.calls())
	code, _, body = e.recheck(t, "acme", globex.findings)
	if code == http.StatusOK {
		t.Fatalf("acme run with globex's findings = 200: %.300s", body)
	}
	if len(e.det.calls()) != before {
		t.Errorf("re-checks made with another client's findings")
	}
}

func TestW2_AppliedRecordOfAnotherTenantsPlanIsNotRechecked(t *testing.T) {
	// The ledger names a plan under acme that detection-py holds for globex: the step must not re-check globex's
	// plan under acme (detection-py's tenant-scoped read refuses it).
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 1)
	globex := e.tenant(t, "globex", 1)
	e.led.event("rr_fix", "rr_fix_plan_applied_by_human", "acme", "rrx."+globex.plans[0]+".applied",
		"rrx1 applied by human client=acme plan="+globex.plans[0]+" kind=fix by=op-7 at=2026-12-08T11:00:00Z steps=1")
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK {
		t.Fatalf("run = %d %.400s", code, body)
	}
	for _, c := range e.det.calls() {
		if c.FixID == globex.plans[0] || c.FindingID == globex.fids[0] {
			t.Fatalf("globex's fix re-checked under acme: %+v", c)
		}
	}
	for _, it := range run.Items {
		if it.FixID == globex.plans[0] && it.Outcome == "rechecked" {
			t.Fatalf("globex's plan item = %+v", it)
		}
	}
}

// ---------------------------------------------------------------------------------------------------------------
// the ledger: fail closed

func TestW2_LedgerUnreachable_FailsClosed(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	e.led.mu.Lock()
	e.led.down = true
	e.led.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	assertSurfaced(t, code, body)
	e.assertNothingRechecked(t)
}

func TestW2_LedgerEntriesReadFails_FailsClosed(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	e.led.mu.Lock()
	e.led.entriesStatus = http.StatusInternalServerError
	e.led.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	assertSurfaced(t, code, body)
	e.assertNothingRechecked(t)
}

func TestW2_LedgerPageCutOff_FailsClosed(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 3)
	e.led.mu.Lock()
	e.led.truncateRead = e.led.reads + 1 // the step's (next) read is cut off mid-page
	e.led.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	assertSurfaced(t, code, body)
	e.assertNothingRechecked(t)
}

func TestW2_LedgerReadMissingRRFix_FailsClosed(t *testing.T) {
	// A caller-scoped read (ledger-rust F-4: orchestrator-go's caller without read_departments rr_fix, which the
	// lane's own doc lists as not configured) returns a partial ledger: every rr_fix event is missing while
	// /ledger/head and /ledger/verify count them. "No fix was applied" and "the step cannot see the applied
	// records" must not look the same: the run must not complete as a clean run of zero fixes.
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	e.led.mu.Lock()
	e.led.hideDept = "rr_fix"
	e.led.mu.Unlock()
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code == http.StatusOK {
		t.Fatalf("a ledger read missing %d applied records answered 200 with applied_fixes=%d (a clean-looking run "+
			"of nothing): %.300s", len(acme.plans), run.AppliedFixes, body)
	}
	e.assertNothingRechecked(t)
}

func TestW2_LedgerMalformedEntry_FailsClosed(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	e.led.mu.Lock()
	e.led.overrideBody = `[{"seq":0,"event_id":"x","department":"rr_fix"}]` // no kind
	e.led.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	assertSurfaced(t, code, body)
	e.assertNothingRechecked(t)
}

func TestW2_MalformedAppliedRecord_FailsClosed(t *testing.T) {
	// An rr_fix applied-by-a-person event for this tenant whose event id is not Lane B's rrx.<plan_id>.applied
	// (Lane B never writes one: its ids are deterministic). The step cannot tell which fix it records, so it can
	// neither re-check it nor report it as handled: the run must fail closed with the error surfaced, re-checking
	// nothing, not silently drop the record and re-check the rest.
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	e.led.event("rr_fix", "rr_fix_plan_applied_by_human", "acme", "rrx.rrfp1-NOT-A-PLAN.applied",
		"rrx1 applied by human client=acme plan=rrfp1-NOT-A-PLAN kind=fix by=op-7 at=2026-12-08T11:00:00Z steps=1")
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code == http.StatusOK {
		t.Fatalf("a malformed applied record was skipped silently: 200, applied_fixes=%d, %d re-checks made: %.300s",
			run.AppliedFixes, len(e.det.calls()), body)
	}
	e.assertNothingRechecked(t)
}

// ---------------------------------------------------------------------------------------------------------------
// detection-py faults: no retry storm; a retry is idempotent

func TestW2_DetectionHangs_OneCallAbortedNoStorm(t *testing.T) {
	if testing.Short() {
		t.Skip("waits out the 10 s upstream timeout")
	}
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 3)
	e.det.mu.Lock()
	e.det.hang = true
	e.det.mu.Unlock()
	start := time.Now()
	code, _, body := e.recheck(t, "acme", acme.findings)
	took := time.Since(start)
	assertSurfaced(t, code, body)
	if n := len(e.det.calls()); n != 1 {
		t.Errorf("re-check calls on a hung detection-py: %d, want 1 (no retry storm)", n)
	}
	if took > 40*time.Second {
		t.Errorf("run took %s on a hung detection-py", took)
	}
	ev := e.runEvents()
	if len(ev["rr_recheck_run_completed"]) != 0 || len(ev["rr_recheck_run_aborted"]) != 1 {
		t.Errorf("run events after a time-out: completed %d aborted %d", len(ev["rr_recheck_run_completed"]),
			len(ev["rr_recheck_run_aborted"]))
	}
}

func TestW2_Detection5xx_OneCallThenIdempotentRetry(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 3)
	e.det.mu.Lock()
	e.det.recheckStatus = http.StatusInternalServerError
	e.det.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	assertSurfaced(t, code, body)
	if n := len(e.det.calls()); n != 1 {
		t.Fatalf("re-check calls on a 500: %d, want 1 (the run stops, no retries)", n)
	}
	// detection-py recovers; the operator retries the step.
	e.det.mu.Lock()
	e.det.recheckStatus = 0
	e.det.mu.Unlock()
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK || len(run.Items) != 3 {
		t.Fatalf("retry = %d, %d items: %.400s", code, len(run.Items), body)
	}
	for _, it := range run.Items {
		if it.Outcome != "rechecked" || it.Status != "fixed" {
			t.Errorf("retry item %+v", it)
		}
	}
	e.det.mu.Lock()
	stored := len(e.det.results)
	e.det.mu.Unlock()
	if stored != 3 {
		t.Errorf("detection-py stored %d re-check results, want 3 (one per fix)", stored)
	}
}

func TestW2_Detection409ClosedCode_ItemRefusedOneCallEach(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 4)
	e.det.mu.Lock()
	e.det.recheckStatus = http.StatusConflict
	e.det.mu.Unlock()
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK {
		t.Fatalf("run = %d %.300s", code, body)
	}
	if n := len(e.det.calls()); n != 4 {
		t.Errorf("re-check calls %d, want 4 (one per fix, never retried)", n)
	}
	for _, it := range run.Items {
		if it.Outcome != "refused" || it.Code != "RECHECK_IN_PROGRESS" || it.Status != "" {
			t.Errorf("item %+v", it)
		}
	}
}

func TestW2_Detection422_StopsWithOneCall(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 3)
	e.det.mu.Lock()
	e.det.recheckStatus = http.StatusUnprocessableEntity
	e.det.mu.Unlock()
	code, _, body := e.recheck(t, "acme", acme.findings)
	assertSurfaced(t, code, body)
	if n := len(e.det.calls()); n != 1 {
		t.Errorf("re-check calls on a 422: %d, want 1", n)
	}
	if ev := e.runEvents(); len(ev["rr_recheck_run_completed"]) != 0 {
		t.Errorf("a run that hit a 422 was recorded completed")
	}
}

func TestW2_Detection503ClosedCode_OneCallEachRunCompletes(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 3)
	e.det.mu.Lock()
	e.det.recheckFailFirst = 3
	e.det.mu.Unlock()
	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK {
		t.Fatalf("run = %d %.300s", code, body)
	}
	if n := len(e.det.calls()); n != 3 {
		t.Errorf("re-check calls %d, want 3 (no retry storm on 503)", n)
	}
	for _, it := range run.Items {
		if it.Outcome != "refused" || it.Code != "LEDGER_UNAVAILABLE" {
			t.Errorf("item %+v", it)
		}
	}
}

// ---------------------------------------------------------------------------------------------------------------
// idempotency across runs

func TestW2_RunningTheStepTwiceRecordsEachOutcomeOnce(t *testing.T) {
	// Spec: "running the step twice records each outcome once". Same tenant, same snapshot, same applied fixes:
	// the second run re-checks nothing new (detection-py replays), so the ledger must hold each (fix, snapshot)
	// outcome once, not once per run.
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 3)
	for i := 0; i < 2; i++ {
		if code, _, body := e.recheck(t, "acme", acme.findings); code != http.StatusOK {
			t.Fatalf("run %d = %d %.300s", i+1, code, body)
		}
	}
	perFix := map[string]int{}
	for _, ev := range e.runEvents()["rr_recheck_run_item"] {
		perFix[fmt.Sprint(ev["subject_id"])]++
	}
	for _, p := range acme.plans {
		if perFix[p] != 1 {
			t.Errorf("fix %s: its outcome on snapshot %s is recorded %d times on the ledger, want 1",
				p[:14], w2Snap(1), perFix[p])
		}
	}
}

// ---------------------------------------------------------------------------------------------------------------
// undone / voided

func TestW2_UndoneAndVoidedFixesAreNotRechecked(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 4)
	// fix 0: applied, then a person applied its undo plan (ledger + detection-py agree).
	e.led.undoApplied("acme", acme.plans[0], acme.fids[0])
	e.det.setPlan(acme.plans[0], w2Plan{"acme", acme.fids[0], "fix", "undone"})
	e.det.setPlan(w2PlanID("undo-of-"+acme.plans[0]), w2Plan{"acme", acme.fids[0], "undo", "applied"})
	// fix 1: a plan approved, then its approval voided by a newer plan (never applied; no applied record).
	voided := w2PlanID("voided-" + acme.fids[1])
	e.led.fixApproved("acme", voided, acme.fids[1])
	e.led.voided("acme", voided, acme.plans[1])
	e.det.setPlan(voided, w2Plan{"acme", acme.fids[1], "fix", "superseded"})
	// fix 2: applied and undone on the ledger, but detection-py restarted (Lane B keeps plans in process memory).
	e.led.undoApplied("acme", acme.plans[2], acme.fids[2])
	e.det.mu.Lock()
	delete(e.det.plans, acme.plans[2])
	e.det.mu.Unlock()

	code, run, body := e.recheck(t, "acme", acme.findings)
	if code != http.StatusOK {
		t.Fatalf("run = %d %.400s", code, body)
	}
	for _, c := range e.det.calls() {
		if c.FixID == acme.plans[0] || c.FixID == voided || c.FixID == acme.plans[2] ||
			c.FixID == w2PlanID("undo-of-"+acme.plans[0]) {
			t.Errorf("re-checked an undone / voided / undo plan: %s", c.FixID)
		}
	}
	got := map[string]w2Item{}
	for _, it := range run.Items {
		got[it.FixID] = it
	}
	if it := got[acme.plans[3]]; it.Outcome != "rechecked" {
		t.Errorf("the one live applied fix: %+v", it)
	}
	if it, ok := got[voided]; ok && it.Outcome == "rechecked" {
		t.Errorf("voided plan item: %+v", it)
	}
	for _, p := range []string{acme.plans[0], acme.plans[2]} {
		if it := got[p]; it.Outcome != "skipped" {
			t.Errorf("undone fix %s item: %+v", p[:14], it)
		}
	}
}

// ---------------------------------------------------------------------------------------------------------------
// scale

func TestW2_ThousandAppliedFixesStayBounded(t *testing.T) {
	if testing.Short() {
		t.Skip("1,000-fix run")
	}
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 1000)
	start := time.Now()
	code, run, body := e.recheck(t, "acme", acme.findings)
	took := time.Since(start)
	if code != http.StatusOK {
		t.Fatalf("1,000-fix run = %d %.300s", code, body)
	}
	if run.AppliedFixes != 1000 || len(run.Items) != 1000 {
		t.Fatalf("applied %d items %d", run.AppliedFixes, len(run.Items))
	}
	if n := len(e.det.calls()); n != 1000 {
		t.Errorf("re-check calls %d, want 1000", n)
	}
	e.det.mu.Lock()
	snaps, inFlight, sent := e.det.snapshotCalls["acme"], e.det.maxInFlight, e.det.recheckBytes
	e.det.mu.Unlock()
	if snaps != 2 { // one for the scan, one for the run
		t.Errorf("snapshot reads %d, want 2", snaps)
	}
	if inFlight > 8 {
		t.Errorf("re-checks in flight at once: %d", inFlight)
	}
	reads := 0
	for _, r := range e.det.requests() {
		if strings.HasPrefix(r, "GET /revenue-recovery/fix-plans/") {
			reads++
		}
	}
	if reads != 1000 {
		t.Errorf("plan reads %d, want 1000", reads)
	}
	if ev := e.runEvents(); len(ev["rr_recheck_run_item"]) != 1000 || len(ev["rr_recheck_run_completed"]) != 1 {
		t.Errorf("run events: items %d completed %d", len(ev["rr_recheck_run_item"]), len(ev["rr_recheck_run_completed"]))
	}
	t.Logf("1,000 applied fixes: %s on loopback fakes; %d bytes sent to the re-check route (%d per call); "+
		"answer %d bytes", took, sent, sent/1000, len(body))
	if took > handlerTimeout {
		t.Errorf("run took %s, over the %s handler budget", took, handlerTimeout)
	}
}

// ---------------------------------------------------------------------------------------------------------------
// coordinator's additions: tampered findings, scan reader, order cap, Lane B rrx2, the 60 s budget

func TestW2_TamperedFindingIsNeverRechecked(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	var fs []map[string]any
	if err := json.Unmarshal(acme.findings, &fs); err != nil {
		t.Fatal(err)
	}
	fs[0]["cause_description"] = "edited after the scan"
	tampered, _ := json.Marshal(fs)
	code, run, body := e.recheck(t, "acme", tampered)
	if code != http.StatusOK {
		t.Fatalf("run = %d %.300s", code, body)
	}
	for _, c := range e.det.calls() {
		if c.FindingID == fs[0]["finding_id"] {
			t.Fatalf("a tampered finding was sent to the re-check")
		}
	}
	for _, it := range run.Items {
		if it.FindingID == fs[0]["finding_id"] && it.Reason != "finding_not_on_ledger" {
			t.Errorf("tampered finding item %+v", it)
		}
	}
}

func TestW2_RunEventsDoNotChangeTheScanView(t *testing.T) {
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 2)
	_, before := do(t, http.MethodGet, e.srv.URL+"/revenue-recovery/findings?client_id=acme", routeTestToken)
	if code, _, body := e.recheck(t, "acme", acme.findings); code != http.StatusOK {
		t.Fatalf("run = %d %.300s", code, body)
	}
	_, after := do(t, http.MethodGet, e.srv.URL+"/revenue-recovery/findings?client_id=acme", routeTestToken)
	strip := func(s string) string { // the ledger-wide entry count moves with any append; nothing else may
		var m map[string]any
		_ = json.Unmarshal([]byte(s), &m)
		for _, k := range []string{"ledger_entries_read", "ledger_entries_total", "ledger_entries_source", "ledger_verify"} {
			delete(m, k)
		}
		b, _ := json.Marshal(m)
		return string(b)
	}
	if strip(before) != strip(after) {
		var bm, am map[string]json.RawMessage
		_ = json.Unmarshal([]byte(strip(before)), &bm)
		_ = json.Unmarshal([]byte(strip(after)), &am)
		for k := range am {
			if string(bm[k]) != string(am[k]) {
				t.Errorf("the scan view's %q changed after a re-check run:\nbefore %.400s\nafter  %.400s", k, bm[k], am[k])
			}
		}
	}
}

func TestW2_SnapshotOrderCap(t *testing.T) {
	for _, tc := range []struct {
		orders int
		ok     bool
	}{{500, true}, {501, false}} {
		e := newW2Env(t)
		acme := e.tenant(t, "acme", 1)
		e.det.mu.Lock()
		e.det.orders = tc.orders
		e.det.mu.Unlock()
		code, _, body := e.recheck(t, "acme", acme.findings)
		if tc.ok && code != http.StatusOK {
			t.Errorf("%d orders: %d %.300s", tc.orders, code, body)
		}
		if !tc.ok {
			if code != http.StatusUnprocessableEntity {
				t.Errorf("%d orders: %d %.300s", tc.orders, code, body)
			}
			e.assertNothingRechecked(t)
			if n := len(e.runEvents()["rr_recheck_run_started"]); n != 0 {
				t.Errorf("%d orders: a run was started", tc.orders)
			}
		}
	}
}

func TestW2_LaneBRrx2AppliedRecordIsFound(t *testing.T) {
	// Lane B's AEGIS branch (claude/rr-fix-3-20261208 @ 06eeeaf, rr_fix/state.py make) keeps the event id
	// rrx.<plan_id>.applied and type rr_fix_plan_applied_by_human, with an rrx2 summary.
	e := newW2Env(t)
	e.det.mu.Lock()
	e.det.snapshots["acme"] = w2Snap(1)
	e.det.mu.Unlock()
	fid := e.det.leak("acme", "shopify-menu-item-77")
	code, sb, body := scan(t, e.srv, "?client_id=acme")
	if code != http.StatusOK {
		t.Fatalf("scan %d %.300s", code, body)
	}
	plan := w2PlanID("rrx2")
	e.led.event("rr_fix", "rr_fix_plan_created", "acme", "rrx."+plan+".created",
		"rrx2 created k=fix f="+fid+" o=set_status_active par=- ik="+strings.Repeat("a", 64))
	e.led.event("rr_fix", "rr_fix_plan_approved", "acme", "rrx."+plan+".approved.1",
		"rrx2 approved n=1 by=op-1 at=2026-12-08T10:30:00Z")
	e.led.event("rr_fix", "rr_fix_plan_applied_by_human", "acme", "rrx."+plan+".applied",
		"rrx2 applied by=op-7 at=2026-12-08T11:00:00Z sk="+strings.Repeat("b", 64))
	e.det.addFix("acme", plan, fid)
	code, run, body := e.recheck(t, "acme", sb.Findings)
	if code != http.StatusOK || len(run.Items) != 1 || run.Items[0].Outcome != "rechecked" {
		t.Fatalf("rrx2 applied record: %d %.400s", code, body)
	}
}

func TestW2_ThousandFixesAtRealisticLatencyFinishOrResume(t *testing.T) {
	// 1,000 applied fixes, each re-check answering in 100 ms (a held snapshot of up to 500 orders and a catalog of up
	// to 25 MiB is validated by detection-py on every call, replay or not). The run cannot fit the 60 s handler
	// budget; a bounded step must then either finish across runs or record its progress. Expected: a later run gets
	// further than the first, i.e. some fix beyond the first run's reach is re-checked.
	if testing.Short() {
		t.Skip("waits out the 60 s handler budget twice")
	}
	e := newW2Env(t)
	acme := e.tenant(t, "acme", 1000)
	e.det.mu.Lock()
	e.det.delay = 100 * time.Millisecond
	e.det.mu.Unlock()
	code1, _, _ := e.recheck(t, "acme", acme.findings)
	first := map[string]bool{}
	for _, c := range e.det.calls() {
		first[c.FixID] = true
	}
	code2, _, body2 := e.recheck(t, "acme", acme.findings)
	reached := map[string]bool{}
	for _, c := range e.det.calls() {
		reached[c.FixID] = true
	}
	t.Logf("run 1: %d, %d fixes reached; run 2: %d, %d fixes reached in all", code1, len(first), code2, len(reached))
	if code2 != http.StatusOK && len(reached) == len(first) {
		t.Errorf("a second run re-did the same %d fixes and stopped again (%d %.200s): fixes past the budget are "+
			"never re-checked", len(first), code2, body2)
	}
}
