package main

// Lane W wiring-5 (Dec 11 2026), AEGIS red team at 544b6c2:
//   - rt-siphon (High): only a `rechecked` outcome counted as done, so every skipped fix went back to the serial
//     first phase of every run and a long enough prefix of them stalled every run before any still-applied fix. Any
//     recorded outcome now takes a fix out of that phase; `not_a_fix_plan` is final with no read.
//   - rt-blackout: phase-2 ledger writes had no deadline check and a write cut off by the run's own context was
//     reported as "ledger-rust is unreachable".
//   - rt-mutagen: tests that pin what the surviving mutants changed (each test names the mutant ids it kills).
// Scaled budgets as W4: a context of 12 s (the reserve) plus a little work time; latencies from proxies in front of
// the lane's own fakes (w2_recheck_fakes_test.go). Fake data only, loopback only.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

// w5Hook may answer a request itself (true) or delay it and let it through (false).
type w5Hook func(w http.ResponseWriter, r *http.Request) bool

type w5Rig struct {
	*w2Env
	orch    *orchestrator.Orchestrator
	mu      sync.Mutex
	detHook w5Hook
	ledHook w5Hook
	gets    []string // plan ids of GET /revenue-recovery/fix-plans/{id}, in arrival order
}

func w5Proxy(t *testing.T, target string, hook w5Hook) *httptest.Server {
	t.Helper()
	u, _ := url.Parse(target)
	rp := httputil.NewSingleHostReverseProxy(u)
	rp.ErrorLog = nil
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if hook(w, r) {
			return
		}
		rp.ServeHTTP(w, r)
	}))
	t.Cleanup(s.Close)
	return s
}

func newW5Rig(t *testing.T) *w5Rig {
	t.Helper()
	rig := &w5Rig{}
	det, led := newW2Detection(), newW2Ledger()
	dp := w5Proxy(t, det.server(t).URL, func(w http.ResponseWriter, r *http.Request) bool {
		rig.mu.Lock()
		if r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, "/revenue-recovery/fix-plans/") {
			rig.gets = append(rig.gets, strings.TrimPrefix(r.URL.Path, "/revenue-recovery/fix-plans/"))
		}
		h := rig.detHook
		rig.mu.Unlock()
		return h != nil && h(w, r)
	})
	lp := w5Proxy(t, led.server(t).URL, func(w http.ResponseWriter, r *http.Request) bool {
		rig.mu.Lock()
		h := rig.ledHook
		rig.mu.Unlock()
		return h != nil && h(w, r)
	})
	rig.orch = orchestrator.New(dp.URL, "d", lp.URL, "l")
	srv := httptest.NewServer(limitRequests(newMux(rig.orch, routeTestToken, true)))
	t.Cleanup(srv.Close)
	rig.w2Env = &w2Env{det: det, led: led, srv: srv}
	return rig
}

func (rig *w5Rig) setDet(h w5Hook) { rig.mu.Lock(); rig.detHook = h; rig.mu.Unlock() }
func (rig *w5Rig) setLed(h w5Hook) { rig.mu.Lock(); rig.ledHook = h; rig.mu.Unlock() }

// takeGets returns the plan reads since the last call, in arrival order.
func (rig *w5Rig) takeGets() []string {
	rig.mu.Lock()
	defer rig.mu.Unlock()
	g := rig.gets
	rig.gets = nil
	return g
}

func (rig *w5Rig) run(ctx context.Context, t *testing.T, tn *w2Tenant) (*orchestrator.RecheckRunResult, error) {
	t.Helper()
	var fs []client.Finding
	if err := json.Unmarshal(tn.findings, &fs); err != nil {
		t.Fatal(err)
	}
	return rig.orch.RunRecheck(ctx, orchestrator.RecheckRunRequest{ClientID: tn.client, Findings: fs})
}

func (rig *w5Rig) mustRun(t *testing.T, tn *w2Tenant, what string) *orchestrator.RecheckRunResult {
	t.Helper()
	res, err := rig.run(context.Background(), t, tn)
	if err != nil {
		t.Fatalf("%s: %v", what, err)
	}
	return res
}

// undo: a person applied the undo plan of fix i (ledger and detection-py agree).
func (rig *w5Rig) undo(tn *w2Tenant, i int) string {
	p := tn.plans[i]
	rig.led.undoApplied(tn.client, p, tn.fids[i])
	rig.det.setPlan(p, w2Plan{tn.client, tn.fids[i], "fix", "undone"})
	u := w2PlanID("undo-of-" + p)
	rig.det.setPlan(u, w2Plan{tn.client, tn.fids[i], "undo", "applied"})
	return u
}

// forget: detection-py restarted and no longer holds plan p (its plan read is 404 PLAN_NOT_FOUND).
func (rig *w5Rig) forget(p string) {
	rig.det.mu.Lock()
	delete(rig.det.plans, p)
	rig.det.mu.Unlock()
}

// addFixes: n more leaks found by a new counted scan, each with a fix plan a person applied. Returns the new plans.
func (rig *w5Rig) addFixes(t *testing.T, tn *w2Tenant, n int) []string {
	t.Helper()
	var fids []string
	for i := 0; i < n; i++ {
		fids = append(fids, rig.det.leak(tn.client, fmt.Sprintf("shopify-menu-item-%d", 6000+len(tn.fids)+i)))
	}
	code, sb, body := scan(t, rig.srv, "?client_id="+w2Q(tn.client))
	if code != http.StatusOK {
		t.Fatalf("re-scan = %d %.300s", code, body)
	}
	tn.findings = sb.Findings
	var plans []string
	for _, fid := range fids {
		p := w2PlanID(tn.client + "|" + fid)
		tn.fids, tn.plans, plans = append(tn.fids, fid), append(tn.plans, p), append(plans, p)
		rig.led.fixApplied(tn.client, p, fid)
		rig.det.addFix(tn.client, p, fid)
	}
	return plans
}

// itemWrites counts POST /ledger/events bodies of item events (created or replayed) so far.
func (rig *w5Rig) itemWrites() int {
	n := 0
	for _, w := range rig.led.recordedWrites() {
		if w["event_type"] == "rr_recheck_run_item" {
			n++
		}
	}
	return n
}

func (rig *w5Rig) count(etype string) int { return len(rig.runEvents()[etype]) }

func (rig *w5Rig) lastSummary(etype string) string {
	ev := rig.runEvents()[etype]
	if len(ev) == 0 {
		return ""
	}
	return fmt.Sprint(ev[len(ev)-1]["summary"])
}

var (
	w5StopRE = regexp.MustCompile(`with (\d+) of (\d+) applied fixes decided \((\d+) had an outcome recorded`)
	w5LeftRE = regexp.MustCompile(`; (\d+) applied fixes with no outcome recorded on this snapshot were not reached: ` +
		`run the step again to continue`)
)

// w5Stop checks err is the deadline stop and returns its counts (newLeft -1 when the text says none are left).
func w5Stop(t *testing.T, err error) (decided, total, before, newLeft int) {
	t.Helper()
	var re *orchestrator.RequestError
	if !errors.As(err, &re) || re.Status != 503 || re.Reason != "RUN_DEADLINE_REACHED" {
		t.Fatalf("answer = %v, want 503 RUN_DEADLINE_REACHED", err)
	}
	m := w5StopRE.FindStringSubmatch(re.Msg)
	if m == nil {
		t.Fatalf("deadline stop text has no counts: %q", re.Msg)
	}
	decided, _ = strconv.Atoi(m[1])
	total, _ = strconv.Atoi(m[2])
	before, _ = strconv.Atoi(m[3])
	newLeft = -1
	if l := w5LeftRE.FindStringSubmatch(re.Msg); l != nil {
		newLeft, _ = strconv.Atoi(l[1])
	} else if !strings.Contains(re.Msg, "every applied fix has an outcome recorded on this snapshot") {
		t.Fatalf("deadline stop text says neither what is left nor that nothing is: %q", re.Msg)
	}
	return
}

func (rig *w5Rig) assertAbortIsTheBudget(t *testing.T) {
	t.Helper()
	sum := rig.lastSummary("rr_recheck_run_aborted")
	if !strings.Contains(sum, "orchestrator deadline failed: the orchestrator's own time budget ran out") ||
		strings.Contains(sum, "unreachable") {
		t.Errorf("aborted record does not name the run's own deadline: %q", sum)
	}
}

// rt-siphon cause (and M19): a fix with ANY recorded outcome leaves the serial first phase. The plans read in a run
// start with the fixes that have no recorded outcome, in ledger order; an undo plan recorded not_a_fix_plan is never
// read again; an outcome the ledger already holds is not written again; items keep ledger order.
func TestW5_RecordedOutcomesLeaveTheSerialPhase(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 6)
	u0, u1 := rig.undo(acme, 0), rig.undo(acme, 1)
	rig.forget(acme.plans[2])
	rig.mustRun(t, acme, "run 1")
	fresh := rig.addFixes(t, acme, 2)
	rig.takeGets()
	writes, calls := rig.itemWrites(), len(rig.det.calls())

	rig.mustRun(t, acme, "run 2")
	gets := rig.takeGets()
	if len(gets) != 8 || gets[0] != fresh[0] || gets[1] != fresh[1] {
		t.Fatalf("run 2 plan reads %d, first %v; want 8, the 2 fixes with no outcome first, in ledger order",
			len(gets), gets[:min(2, len(gets))])
	}
	read := map[string]int{}
	for _, g := range gets {
		read[g]++
	}
	for _, p := range acme.plans {
		if read[p] != 1 {
			t.Errorf("run 2 read plan %s %d times, want 1", p[:14], read[p])
		}
	}
	if read[u0]+read[u1] != 0 {
		t.Errorf("run 2 read an undo plan recorded not_a_fix_plan again (%d reads)", read[u0]+read[u1])
	}
	if n := rig.itemWrites() - writes; n != 2 {
		t.Errorf("run 2 item writes %d, want 2 (the new fixes only; recorded outcomes are not written again)", n)
	}
	if n := len(rig.det.calls()) - calls; n != 2 {
		t.Errorf("run 2 re-checks %d, want 2", n)
	}

	writes, calls = rig.itemWrites(), len(rig.det.calls())
	res := rig.mustRun(t, acme, "run 3")
	if n := len(rig.takeGets()); n != 8 {
		t.Errorf("run 3 plan reads %d, want 8 (every fix with a changeable outcome, never the undo plans)", n)
	}
	if rig.itemWrites() != writes || len(rig.det.calls()) != calls {
		t.Errorf("run 3 wrote %d items and sent %d re-checks, want 0 and 0", rig.itemWrites()-writes,
			len(rig.det.calls())-calls)
	}
	order := append(append(append([]string{}, acme.plans[:6]...), u0, u1), fresh...)
	want := map[string]string{acme.plans[0]: "skipped/fix_undone//false", acme.plans[1]: "skipped/fix_undone//false",
		acme.plans[2]: "skipped/fix_plan_refused//false", u0: "skipped/not_a_fix_plan//true",
		u1: "skipped/not_a_fix_plan//true"}
	if len(res.Items) != len(order) || res.AppliedFixes != len(order) {
		t.Fatalf("run 3 items %d, applied %d, want %d", len(res.Items), res.AppliedFixes, len(order))
	}
	for i, it := range res.Items {
		if it.FixID != order[i] {
			t.Errorf("item %d is %s, want %s (ledger order)", i, it.FixID[:14], order[i][:14])
		}
		got := fmt.Sprintf("%s/%s/%s/%v", it.Outcome, it.Reason, it.Status, it.AlreadyRecorded)
		w, ok := want[it.FixID]
		if !ok {
			w = "rechecked/leak_absent_catalog_read_whole/fixed/true"
		}
		if got != w {
			t.Errorf("run 3 item %s = %s, want %s", it.FixID[:14], got, w)
		}
	}
	if sum := rig.lastSummary("rr_recheck_run_completed"); sum != fmt.Sprintf("rrk1 completed n=%d", len(order)) {
		t.Errorf("run 3 completed %q, want every item in the manifest", sum)
	}
}

// A refusal (possibly transient) is decided again on a later run, but after every fix with no recorded outcome.
func TestW5_RefusedFixesAreRetriedAfterNewWork(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 3)
	rig.det.mu.Lock()
	rig.det.recheckStatus = http.StatusConflict
	rig.det.mu.Unlock()
	rig.mustRun(t, acme, "refused run")
	rig.det.mu.Lock()
	rig.det.recheckStatus = 0
	rig.det.mu.Unlock()
	fresh := rig.addFixes(t, acme, 1)
	before := len(rig.det.calls())
	res := rig.mustRun(t, acme, "run 2")
	calls := rig.det.calls()[before:]
	want := []string{fresh[0], acme.plans[0], acme.plans[1], acme.plans[2]}
	if len(calls) != len(want) {
		t.Fatalf("run 2 re-checks %d, want %d", len(calls), len(want))
	}
	// Wiring-6 (WQ5-2): the refused ones are re-sent by the bounded pool, so they arrive in any order, but always
	// after the new fix; they are recorded in ledger order (TestW6_ResendRecordsInLedgerOrder).
	if calls[0].FixID != fresh[0] {
		t.Errorf("re-check 0 is %s, want the new fix %s first", calls[0].FixID[:14], fresh[0][:14])
	}
	got := map[string]bool{}
	for _, c := range calls[1:] {
		got[c.FixID] = true
	}
	for _, p := range want[1:] {
		if !got[p] {
			t.Errorf("refused fix %s not re-sent after the new fix", p[:14])
		}
	}
	for _, it := range res.Items {
		if it.Outcome != "rechecked" || it.AlreadyRecorded {
			t.Errorf("run 2 item %+v", it)
		}
	}
	before = len(rig.det.calls())
	rig.mustRun(t, acme, "run 3")
	if n := len(rig.det.calls()) - before; n != 0 {
		t.Errorf("run 3 re-checks %d, want 0", n)
	}
}

// M02, M12, M17: the deadline reached while phase 2 reads plans. No read starts inside the reserve, nothing of
// phase 2 is decided or written, the stop says nothing is left that a re-run would reach first, and the aborted
// record names the budget.
func TestW5_DeadlineDuringPhase2ReadsStopsBeforeDecidingAny(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 20)
	rig.mustRun(t, acme, "run 1")
	items, comp := rig.count("rr_recheck_run_item"), rig.count("rr_recheck_run_completed")
	rig.takeGets()
	ctx, cancel := context.WithTimeout(context.Background(), 13*time.Second) // 1 s of work
	defer cancel()
	dl, _ := ctx.Deadline()
	var late atomic.Int64
	rig.setDet(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, "/revenue-recovery/fix-plans/") {
			if time.Until(dl) < 12*time.Second {
				late.Add(1)
			}
			time.Sleep(1200 * time.Millisecond)
		}
		return false
	})
	_, err := rig.run(ctx, t, acme)
	decided, total, before, left := w5Stop(t, err)
	if decided != 0 || total != 20 || before != 20 || left != -1 {
		t.Errorf("stop counts decided=%d total=%d before=%d left=%d, want 0/20/20/none", decided, total, before, left)
	}
	if n := len(rig.takeGets()); n > 8 || late.Load() != 0 {
		t.Errorf("plan reads %d (want <= 8 in flight), %d started inside the reserve (want 0)", n, late.Load())
	}
	if rig.count("rr_recheck_run_item") != items || rig.count("rr_recheck_run_completed") != comp {
		t.Errorf("a stopped run wrote items or a completed event")
	}
	rig.assertAbortIsTheBudget(t)
}

// M03, M04: one phase-2 plan read fails (500, no closed code). The other readers stop taking plans, the run answers
// that failure naming the fix (never the deadline), and nothing of phase 2 is written.
func TestW5_Phase2ReadFailureHaltsReadersAndNamesTheFix(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 40)
	rig.mustRun(t, acme, "run 1")
	items, comp := rig.count("rr_recheck_run_item"), rig.count("rr_recheck_run_completed")
	rig.takeGets()
	bad := acme.plans[0]
	rig.setDet(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodGet || !strings.HasPrefix(r.URL.Path, "/revenue-recovery/fix-plans/") {
			return false
		}
		if strings.HasSuffix(r.URL.Path, "/"+bad) {
			w.WriteHeader(http.StatusInternalServerError)
			_, _ = w.Write([]byte("Internal Server Error"))
			return true
		}
		time.Sleep(50 * time.Millisecond)
		return false
	})
	_, err := rig.run(context.Background(), t, acme)
	var re *orchestrator.RequestError
	if err == nil || errors.As(err, &re) {
		t.Fatalf("answer = %v, want the plan read failure (not a request error, not the deadline)", err)
	}
	if msg := orchestrator.PublicMessage(err); !strings.Contains(msg, "re-check of "+bad) {
		t.Errorf("answer %q does not name the fix whose read failed", msg)
	}
	if sum := rig.lastSummary("rr_recheck_run_aborted"); !strings.Contains(sum, "re-check of "+bad+" failed") ||
		strings.Contains(sum, "deadline") {
		t.Errorf("aborted record %q does not name the failed read", sum)
	}
	if n := len(rig.takeGets()); n > 16 {
		t.Errorf("plan reads after one failed: %d of 40, want the readers halted (<= 16)", n)
	}
	if rig.count("rr_recheck_run_item") != items || rig.count("rr_recheck_run_completed") != comp {
		t.Errorf("a failed run wrote items or a completed event")
	}
}

// M11, M16: exactly one fix an earlier run recorded is still read (once), replayed, and in the completed manifest.
func TestW5_OneEarlierFixIsReadOnceAndInTheManifest(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 1)
	rig.mustRun(t, acme, "run 1")
	rig.takeGets()
	res := rig.mustRun(t, acme, "run 2")
	if g := rig.takeGets(); len(g) != 1 || g[0] != acme.plans[0] {
		t.Errorf("run 2 plan reads %v, want exactly the one fix", g)
	}
	if len(res.Items) != 1 || res.Items[0].FixID != acme.plans[0] || !res.Items[0].AlreadyRecorded ||
		res.Items[0].Status != "fixed" {
		t.Fatalf("run 2 items %+v", res.Items)
	}
	if sum := rig.lastSummary("rr_recheck_run_completed"); sum != "rrk1 completed n=1" {
		t.Errorf("run 2 completed %q, want the replayed item in the manifest", sum)
	}
}

// M09: the caller goes away while a phase-1 re-check is in flight. Whatever the answer, it is not blamed on
// detection-py (the call failed because this run's own context ended), and the run is not completed.
func TestW5_ContextEndingDuringAPhase1RecheckIsNotBlamedOnDetection(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 3)
	rig.det.mu.Lock()
	rig.det.hang = true
	rig.det.mu.Unlock()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go func() {
		for {
			rig.det.mu.Lock()
			n := rig.det.inFlight
			rig.det.mu.Unlock()
			if n > 0 {
				cancel()
				return
			}
			time.Sleep(5 * time.Millisecond)
		}
	}()
	_, err := rig.run(ctx, t, acme)
	if err == nil {
		t.Fatal("a run whose context ended answered 200")
	}
	msg, sum := orchestrator.PublicMessage(err), rig.lastSummary("rr_recheck_run_aborted")
	for _, s := range []string{msg, sum} {
		if strings.Contains(s, "unreachable") || strings.Contains(s, "detection-py") {
			t.Errorf("the run's own context ending was blamed on detection-py: %q", s)
		}
	}
	if rig.count("rr_recheck_run_completed") != 0 {
		t.Errorf("completed event written")
	}
}

// rt-blackout attribution: an item write cut off because the run's own context ended is not blamed on the ledger.
func TestW5_ContextEndingDuringAnItemWriteIsNotBlamedOnTheLedger(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 2)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	rig.setLed(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodPost || r.URL.Path != "/ledger/events" {
			return false
		}
		b, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(bytes.NewReader(b))
		if !bytes.Contains(b, []byte(`"rr_recheck_run_item"`)) {
			return false
		}
		cancel()
		<-r.Context().Done()
		return true
	})
	_, err := rig.run(ctx, t, acme)
	if err == nil {
		t.Fatal("a run whose context ended answered 200")
	}
	msg, sum := orchestrator.PublicMessage(err), rig.lastSummary("rr_recheck_run_aborted")
	for _, s := range []string{msg, sum} {
		if strings.Contains(s, "unreachable") || strings.Contains(s, "ledger append for") {
			t.Errorf("the run's own context ending was blamed on the ledger: %q", s)
		}
	}
}

// rt-blackout regression (TestRT_Phase2WritesPastDeadline in the short suite), M14: phase 2 writes changed outcomes
// one at a time with the deadline checked before each write. With 5 changed outcomes and 1 s writes the run stops at
// the reserve, no item write starts inside it, the 5 outcomes the ledger already held count as decided, and the
// aborted record names the budget. The next run finishes and records each changed outcome once.
func TestW5_Phase2WritesStopAtTheReserve(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 10)
	rig.mustRun(t, acme, "run 1")
	for i := 0; i < 5; i++ {
		rig.forget(acme.plans[i])
	}
	ctx, cancel := context.WithTimeout(context.Background(), 14*time.Second) // 2 s of work
	defer cancel()
	dl, _ := ctx.Deadline()
	var late, started atomic.Int64
	rig.setLed(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodPost || r.URL.Path != "/ledger/events" {
			return false
		}
		b, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(bytes.NewReader(b))
		if bytes.Contains(b, []byte(`"rr_recheck_run_item"`)) {
			started.Add(1)
			if time.Until(dl) < 12*time.Second {
				late.Add(1)
			}
			time.Sleep(time.Second)
		}
		return false
	})
	_, err := rig.run(ctx, t, acme)
	decided, total, before, left := w5Stop(t, err)
	if decided < 5 || decided >= 10 || total != 10 || before != 10 || left != -1 {
		t.Errorf("stop counts decided=%d total=%d before=%d left=%d, want 5..9/10/10/none", decided, total, before,
			left)
	}
	if late.Load() != 0 || started.Load() == 0 {
		t.Errorf("item writes started %d, inside the reserve %d; want some, none inside", started.Load(), late.Load())
	}
	rig.assertAbortIsTheBudget(t)
	rig.setLed(nil)
	res := rig.mustRun(t, acme, "run 3")
	for i, it := range res.Items {
		want := "rechecked/fixed/true"
		if i < 5 {
			want = "skipped//false"
		}
		if got := fmt.Sprintf("%s/%s/%v", it.Outcome, it.Status, it.AlreadyRecorded); got != want ||
			(i < 5 && it.Reason != "fix_plan_refused") {
			t.Errorf("run 3 item %d = %+v", i, it)
		}
	}
	for _, p := range acme.plans[:5] {
		n := 0
		for _, ev := range rig.itemsFor(p) {
			if strings.Contains(fmt.Sprint(ev["summary"]), "r=fix_plan_refused") {
				n++
			}
		}
		if n != 1 {
			t.Errorf("fix %s: fix_plan_refused events %d, want 1", p[:14], n)
		}
	}
}

// Phase 3: re-checks sent again for refused fixes stop at the reserve too (no call starts inside it).
func TestW5_ResendsStopAtTheReserve(t *testing.T) {
	rig := newW5Rig(t)
	// Wiring-6 (WQ5-2): phase 3 sends up to 8 at once, so 20 refused fixes (more than one batch) are needed for the
	// reserve to cut the re-sends.
	const nFix = 20
	acme := rig.tenant(t, "acme", nFix)
	rig.det.mu.Lock()
	rig.det.recheckStatus = http.StatusConflict
	rig.det.mu.Unlock()
	rig.mustRun(t, acme, "refused run")
	ctx, cancel := context.WithTimeout(context.Background(), 13500*time.Millisecond)
	defer cancel()
	dl, _ := ctx.Deadline()
	var late atomic.Int64
	rig.setDet(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method == http.MethodPost && r.URL.Path == "/revenue-recovery/recheck" && time.Until(dl) < 12*time.Second {
			late.Add(1)
		}
		return false
	})
	rig.det.mu.Lock()
	rig.det.recheckStatus, rig.det.delay = 0, time.Second
	rig.det.mu.Unlock()
	before := len(rig.det.calls())
	_, err := rig.run(ctx, t, acme)
	decided, _, recorded, left := w5Stop(t, err)
	sent := len(rig.det.calls()) - before
	if sent < 1 || sent >= nFix || late.Load() != 0 {
		t.Errorf("re-checks sent %d (want 1..%d), %d started inside the reserve (want 0)", sent, nFix-1, late.Load())
	}
	if decided != sent || recorded != nFix || left != -1 {
		t.Errorf("stop counts decided=%d recorded=%d left=%d, want %d/%d/none", decided, recorded, left, sent, nFix)
	}
	rig.assertAbortIsTheBudget(t)
}

// N14: a re-check sent again for a refused fix that fails without a closed code (500) stops the run, names the fix
// and records nothing for it: the failure is never written as the fix's outcome.
func TestW5_AFailedResendStopsTheRunAndIsNotRecorded(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 2)
	rig.det.mu.Lock()
	rig.det.recheckStatus = http.StatusConflict
	rig.det.mu.Unlock()
	rig.mustRun(t, acme, "refused run")
	items, comp := rig.count("rr_recheck_run_item"), rig.count("rr_recheck_run_completed")
	rig.det.mu.Lock()
	rig.det.recheckStatus = http.StatusInternalServerError
	rig.det.mu.Unlock()
	_, err := rig.run(context.Background(), t, acme)
	var re *orchestrator.RequestError
	if err == nil || errors.As(err, &re) {
		t.Fatalf("answer = %v, want the re-check failure", err)
	}
	if msg := orchestrator.PublicMessage(err); !strings.Contains(msg, "re-check of "+acme.plans[0]) {
		t.Errorf("answer %q does not name the fix whose re-check failed", msg)
	}
	if rig.count("rr_recheck_run_item") != items || rig.count("rr_recheck_run_completed") != comp {
		t.Errorf("a failed re-send wrote an item (%d -> %d) or a completed event", items,
			rig.count("rr_recheck_run_item"))
	}
}

// A phase-1 stop says truthfully how many fixes with no outcome a re-run will take first, and the re-run does.
func TestW5_PhaseOneStopCountsAreTruthful(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 10)
	rig.det.mu.Lock()
	rig.det.delay = time.Second
	rig.det.mu.Unlock()
	ctx, cancel := context.WithTimeout(context.Background(), 13500*time.Millisecond)
	defer cancel()
	_, err := rig.run(ctx, t, acme)
	decided, total, before, left := w5Stop(t, err)
	if decided < 1 || decided+left != total || total != 10 || before != 0 {
		t.Errorf("stop counts decided=%d left=%d total=%d before=%d: decided + left must be the 10 fixes", decided,
			left, total, before)
	}
	rig.assertAbortIsTheBudget(t)
	rig.det.mu.Lock()
	rig.det.delay = 0
	rig.det.mu.Unlock()
	if res := rig.mustRun(t, acme, "run 2"); len(res.Items) != 10 {
		t.Fatalf("run 2 items %d", len(res.Items))
	}
	if n := len(rig.det.calls()); n != 10 {
		t.Errorf("re-checks over both runs %d, want 10 (none sent twice)", n)
	}
}

// not_a_fix_plan is final on later runs, so it is decided only for Lane B's own undo kind: a plan view whose kind is
// neither "fix" nor "undo" (here "fix " with a trailing space) is out of contract and is read again next run.
func TestW5_OnlyAnUndoKindIsRecordedNotAFixPlan(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 2)
	odd := acme.plans[0]
	rig.setDet(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodGet || !strings.HasSuffix(r.URL.Path, "/"+odd) {
			return false
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = fmt.Fprintf(w, `{"plan":{"format":"zbm-rr-fix-plan/v1","plan_id":%q,"client_id":"acme","finding_id":%q,`+
			`"kind":"fix ","case":"dead_link_inactive_product","executes":false},"state":"applied"}`, odd, acme.fids[0])
		return true
	})
	res := rig.mustRun(t, acme, "run 1")
	if it := res.Items[0]; it.FixID != odd || it.Outcome != "skipped" || it.Reason != "fix_plan_out_of_contract" {
		t.Fatalf("odd kind item %+v, want skipped fix_plan_out_of_contract", it)
	}
	rig.setDet(nil)
	rig.takeGets()
	res = rig.mustRun(t, acme, "run 2")
	if g := rig.takeGets(); len(g) != 2 {
		t.Errorf("run 2 plan reads %v, want both fixes read (an out-of-contract view is not final)", g)
	}
	if it := res.Items[0]; it.Outcome != "rechecked" || it.Status != "fixed" {
		t.Errorf("run 2 item for the fix whose view was odd: %+v, want it re-checked", it)
	}
}

// M21 and forged records: an item event that is not an outcome this step writes is never honoured. A `rechecked`
// with a status outside the closed set, and a not_a_fix_plan whose id is not the one this step derives from its
// fields: the fix is decided again (re-checked), not replayed or skipped.
func TestW5_UnknownOrForgedRecordedOutcomesAreNotHonoured(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 3)
	key := func(p string) string { return w2Hash("rrk-item\nacme\n" + p + "\n" + w2Snap(1))[:40] }
	rig.led.event("revenue_recovery", "rr_recheck_run_item", acme.plans[0], "rrk.i."+key(acme.plans[0])+"."+
		strings.Repeat("a", 16), "rrk1 fix="+acme.plans[0]+" finding="+acme.fids[0]+" o=rechecked s=bogus r=x c=-")
	rig.led.event("revenue_recovery", "rr_recheck_run_item", acme.plans[1], "rrk.i."+key(acme.plans[1])+"."+
		strings.Repeat("b", 16), "rrk1 fix="+acme.plans[1]+" finding="+acme.fids[1]+" o=skipped s=- r=not_a_fix_plan c=-")
	rig.led.event("revenue_recovery", "rr_recheck_run_item", acme.plans[2], "rrk.i."+key(acme.plans[2])+"."+
		strings.Repeat("c", 16), "rrk1 fix="+acme.plans[2]+" finding="+acme.fids[2]+" o=skipped s=- r=made_up c=-")
	res := rig.mustRun(t, acme, "run 1")
	if n := len(rig.det.calls()); n != 3 {
		t.Errorf("re-checks %d, want 3 (no forged record honoured)", n)
	}
	for _, it := range res.Items {
		if it.Outcome != "rechecked" || it.Status != "fixed" || it.AlreadyRecorded {
			t.Errorf("item %+v, want a fresh re-check", it)
		}
	}
}
