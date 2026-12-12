package main

// Wiring-9 rule tests (falcon: rules before code; AEGIS red team at 15b52342, classified STRUCTURAL: redesign the
// phase-3 rotation). Round 8 kept fairness state as one ledger event per refused re-send per run (rrk.r.<key>.<run>):
// the ledger grew by O(refused fixes) per run (rt-siphon), the writes queued after every re-send answered and were cut
// at the same ledger position on every run (rt-siphon R1, a regression), forged counts buried a fix (rt-revenant) and
// a fix whose re-send failed was never counted, so it started first on every run and halted the pool (rt-blackout).
// Rules here, end to end through the lane's fakes (fake data, loopback only):
//   - W9-1 a run adds O(1) ledger entries beyond its item outcomes: started + completed, at 50 and at 1,000 fixes;
//   - W9-2 an answer received in a run is recorded in that run: the last of 60 fixes is recorded the first run it
//     can be (R1);
//   - W9-3 old rrk.r.* events are ignored: 50 forged counts for a fix do not hold it back;
//   - W9-4 a fix whose re-send fails on every run does not hold back the others (R5);
//   - W9-5 a fixed phase-3 set: every fix is started within ceil(S/4) runs (the stated deterministic bound);
//   - W9-6 a caller cancel during phase-3 re-sends or during a phase-3 item write is RUN_CANCELLED (kills S09, C03).
// Helpers are w9* so the red team's zz_ probe copies still compile next to this file.

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

// w9Mode is how detection-py answers one fix's re-check: after delay, status (0 = a result, `fixed`).
type w9Mode struct {
	delay  time.Duration
	status int
}

type w9Env struct {
	*w5Rig
	mu         sync.Mutex
	modes      map[string]w9Mode
	calls      []string // re-check fix ids of the current run, in arrival order
	inFlight   int      // re-checks in flight at the proxy (refusals are answered there)
	maxIn      int
	appendWait atomic.Int64
	appends    atomic.Int64
}

func newW9Env(t *testing.T) *w9Env {
	t.Helper()
	e := &w9Env{w5Rig: newW5Rig(t), modes: map[string]w9Mode{}}
	e.setDet(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodPost || r.URL.Path != "/revenue-recovery/recheck" {
			return false
		}
		fix := w7FixIDOf(r)
		e.mu.Lock()
		e.calls = append(e.calls, fix)
		m := e.modes[fix]
		e.inFlight++
		e.maxIn = max(e.maxIn, e.inFlight)
		e.mu.Unlock()
		defer func() { e.mu.Lock(); e.inFlight--; e.mu.Unlock() }()
		time.Sleep(m.delay)
		switch m.status {
		case 0:
			return false
		case http.StatusConflict:
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusConflict)
			_, _ = w.Write([]byte(`{"detail":{"code":"RECHECK_IN_PROGRESS","message":"one re-check of a finding runs at a time"}}`))
		default:
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(m.status)
			_, _ = w.Write([]byte(`{"detail":"boom"}`))
		}
		return true
	})
	e.setLed(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method == http.MethodPost && r.URL.Path == "/ledger/events" {
			e.appends.Add(1)
			time.Sleep(time.Duration(e.appendWait.Load()))
		}
		return false
	})
	return e
}

func (e *w9Env) setAll(tn *w2Tenant, m w9Mode) {
	e.mu.Lock()
	defer e.mu.Unlock()
	for _, p := range tn.plans {
		e.modes[p] = m
	}
}

func (e *w9Env) set(plan string, m w9Mode) { e.mu.Lock(); e.modes[plan] = m; e.mu.Unlock() }

// run runs the step once with the given budget (0: no deadline) and returns its answer and the fixes re-checked.
func (e *w9Env) run(t *testing.T, tn *w2Tenant, budget time.Duration) (*orchestrator.RecheckRunResult, error, []string) {
	t.Helper()
	e.mu.Lock()
	e.calls = nil
	e.mu.Unlock()
	ctx, cancel := context.Background(), context.CancelFunc(func() {})
	if budget > 0 {
		ctx, cancel = context.WithTimeout(ctx, budget)
	}
	defer cancel()
	res, err := e.w5Rig.run(ctx, t, tn)
	e.mu.Lock()
	calls := append([]string(nil), e.calls...)
	e.mu.Unlock()
	return res, err, calls
}

func (e *w9Env) entries() int { return e.led.entryCount() }

// fixedRecorded: the ledger holds a `fixed` item for plan.
func (e *w9Env) fixedRecorded(plan string) bool {
	for _, ev := range e.runEvents()["rr_recheck_run_item"] {
		if fmt.Sprint(ev["subject_id"]) == plan && strings.Contains(fmt.Sprint(ev["summary"]), " s=fixed ") {
			return true
		}
	}
	return false
}

// W9-1 (H1): with every fix refused on every run (fast, deterministic closed code: detection-py writes nothing on a
// refusal), a run adds exactly two ledger entries once each refusal is recorded: its started and completed events.
// Round 8 added one rr_recheck_resend_refused entry per refused fix per run (52 per run at 50 fixes), so a 64 MiB
// whole-ledger read was reached after ~1,870 runs of one 50-fix tenant and every ledger read failed from then on.
func TestW9_LedgerGrowthPerRunIsConstant(t *testing.T) {
	for _, c := range []struct{ fixes, runs int }{{50, 5}, {1000, 3}} {
		t.Run(fmt.Sprintf("fixes%d", c.fixes), func(t *testing.T) {
			e := newW9Env(t)
			tn := e.tenant(t, "acme", c.fixes)
			e.setAll(tn, w9Mode{status: http.StatusConflict})
			if _, err, _ := e.run(t, tn, 0); err != nil { // phase 1: each refusal recorded once (item outcome)
				t.Fatalf("run 1: %v", err)
			}
			var perRun []int
			for r := 0; r < c.runs; r++ {
				n0 := e.entries()
				res, err, calls := e.run(t, tn, 0)
				if err != nil {
					t.Fatalf("run %d: %v", r+2, err)
				}
				if len(calls) != c.fixes || len(res.Items) != c.fixes {
					t.Fatalf("run %d re-sent %d and answered %d items, want every one of %d", r+2, len(calls),
						len(res.Items), c.fixes)
				}
				perRun = append(perRun, e.entries()-n0)
			}
			for i, n := range perRun {
				if n != 2 {
					t.Fatalf("entries added per run %v (run %d added %d), want 2 each: started + completed; the "+
						"refusals are already on the ledger and fairness must not write per attempt", perRun, i+2, n)
				}
			}
			if n := len(e.runEvents()["rr_recheck_resend_refused"]); n != 0 {
				t.Fatalf("%d rr_recheck_resend_refused events written, want none", n)
			}
		})
	}
}

// W9-2 (R1): 60 fixes refused fast on two runs; then the LAST fix in ledger order is fixable and every ledger append
// takes 150 ms; budget 15 s (the route's 60 s scaled, 12 s reserve kept, as W4-W8). The fix's answer arrives in run 3
// and must be recorded in run 3, which answers 200. Round 8 wrote item + count for every refused answer after all
// answers were back, so the deadline cut the writes at the same place every run and fix 59 was never recorded.
func TestW9_TailFixIsRecordedTheFirstRunItCanBe(t *testing.T) {
	const n = 60
	e := newW9Env(t)
	tn := e.tenant(t, "acme", n)
	e.setAll(tn, w9Mode{status: http.StatusConflict})
	for r := 1; r <= 2; r++ {
		if _, err, _ := e.run(t, tn, 0); err != nil {
			t.Fatalf("run %d: %v", r, err)
		}
	}
	last := tn.plans[n-1]
	e.set(last, w9Mode{})
	e.appendWait.Store(int64(150 * time.Millisecond))
	a0 := e.appends.Load()
	_, err, calls := e.run(t, tn, 15*time.Second)
	if err != nil {
		t.Fatalf("run 3 answered %v after %d appends, want 200", err, e.appends.Load()-a0)
	}
	if len(calls) != n || !e.fixedRecorded(last) {
		t.Fatalf("run 3 re-sent %d of %d and recorded the last fix fixed=%v; want it recorded in run 3", len(calls), n,
			e.fixedRecorded(last))
	}
}

// w9OldResendCount is the exact event round 8 wrote for a refused re-send (rrk.r.<itemKey>.<run_id>), as any ledger
// caller with revenue_recovery write access could append it, run ids included.
func w9OldResendCount(tenant, snap, plan, run, code string) map[string]any {
	key := w2Hash("rrk-item\n" + tenant + "\n" + plan + "\n" + snap)[:40]
	payload := fmt.Sprintf(`{"client_id":%q,"snapshot_id":%q,"fix_id":%q,"run_id":%q,"code":%q}`, tenant, snap, plan,
		run, code)
	return map[string]any{"event_id": "rrk.r." + key + "." + run, "department": "revenue_recovery",
		"event_type": "rr_recheck_resend_refused", "actor": "orchestrator_go", "subject_id": plan,
		"payload_sha256": w2Hash(payload), "summary": "rrk1 resend_refused fix=" + plan + " run=" + run + " c=" + code}
}

// W9-3 (R3): old rrk.r.* events left in a ledger are ignored. Fix 0 (head of the ledger, now fixable) carries 50 counts
// for runs that never happened (and every other fix one each); fixes 1..8 refuse slowly (4 s, past the 3 s usable
// window: one start per worker, 8 starts per run). With no forged run starts the deterministic window reaches fix 0
// within ceil(9/4) = 3 runs; it must be re-sent and recorded `fixed` by then. Round 8 did not re-send it in 4 runs.
func TestW9_OldResendCountEventsAreIgnored(t *testing.T) {
	e := newW9Env(t)
	tn := e.tenant(t, "acme", 9)
	e.setAll(tn, w9Mode{status: http.StatusConflict})
	res, err, _ := e.run(t, tn, 0)
	if err != nil {
		t.Fatalf("run 1: %v", err)
	}
	e.led.mu.Lock()
	for i := 0; i < 50; i++ {
		e.led.push(w9OldResendCount("acme", res.SnapshotID, tn.plans[0], fmt.Sprintf("never-ran-%d", i),
			"RECHECK_IN_PROGRESS"))
	}
	for _, p := range tn.plans[1:] {
		e.led.push(w9OldResendCount("acme", res.SnapshotID, p, strings.Repeat("7", 32), "RECHECK_IN_PROGRESS"))
	}
	e.led.mu.Unlock()
	e.set(tn.plans[0], w9Mode{})
	for _, p := range tn.plans[1:] {
		e.set(p, w9Mode{delay: 4 * time.Second, status: http.StatusConflict})
	}
	var answers []string
	for r := 1; r <= 3 && !e.fixedRecorded(tn.plans[0]); r++ {
		_, err, _ := e.run(t, tn, 15*time.Second)
		answers = append(answers, w6Answer(err))
	}
	if !e.fixedRecorded(tn.plans[0]) {
		t.Fatalf("fix 0 not recorded within 3 runs (answers %v): old rrk.r counts still hold it back", answers)
	}
}

// W9-4 (R5): fix 0 (head of the ledger) fails (500 after 1 s, no closed code) on every run from run 2; fixes 1..19 are
// fixable from run 3. Every run is a named failure of fix 0 (fails loud, recorded aborted), and the others' answers are
// still recorded: every one of them within ceil(20/4) = 5 runs. Round 8 started the never-counted failing fix first on
// every run and wrote only the answers before it in ledger order: none, on every run.
func TestW9_PersistentlyFailingFixDoesNotHoldBackTheOthers(t *testing.T) {
	const n = 20
	e := newW9Env(t)
	tn := e.tenant(t, "acme", n)
	e.setAll(tn, w9Mode{status: http.StatusConflict})
	if _, err, _ := e.run(t, tn, 0); err != nil {
		t.Fatalf("run 1: %v", err)
	}
	bad := tn.plans[0]
	e.set(bad, w9Mode{delay: time.Second, status: http.StatusInternalServerError})
	if _, err, _ := e.run(t, tn, 0); err == nil || !strings.Contains(orchestrator.PublicMessage(err), bad) {
		t.Fatalf("run 2 answered %v, want the named failure of fix 0", err)
	}
	e.setAll(tn, w9Mode{})
	e.set(bad, w9Mode{delay: time.Second, status: http.StatusInternalServerError})
	recorded := func() int {
		k := 0
		for _, p := range tn.plans[1:] {
			if e.fixedRecorded(p) {
				k++
			}
		}
		return k
	}
	var per []int
	for r := 3; r <= 7 && recorded() < n-1; r++ {
		_, err, _ := e.run(t, tn, 0)
		if err == nil || !strings.Contains(orchestrator.PublicMessage(err), "re-check of "+bad) {
			t.Fatalf("run %d answered %v, want the named failure of fix 0", r, err)
		}
		per = append(per, recorded())
	}
	if got := recorded(); got != n-1 {
		t.Fatalf("fixes recorded fixed after each run %v: %d of %d within 5 runs; a failing fix must not hold back "+
			"the others", per, got, n-1)
	}
}

// W9-5: a fixed phase-3 set. 16 fixes refused slowly (4 s) on every run: each run starts one re-send per worker (8),
// none is answered with a result, so the set never changes. Every fix must be started within ceil(16/4) = 4 runs (the
// deterministic window alone covers the set; the random window only adds). At most 8 in flight.
func TestW9_FixedSetEveryFixStartedWithinTheBound(t *testing.T) {
	const n, h = 16, 4
	e := newW9Env(t)
	tn := e.tenant(t, "acme", n)
	e.setAll(tn, w9Mode{status: http.StatusConflict})
	if _, err, _ := e.run(t, tn, 0); err != nil {
		t.Fatalf("run 1: %v", err)
	}
	e.setAll(tn, w9Mode{delay: 4 * time.Second, status: http.StatusConflict})
	first := map[string]int{}
	for r := 1; r <= (n+h-1)/h; r++ {
		_, _, calls := e.run(t, tn, 15*time.Second)
		if len(calls) < 8 {
			t.Fatalf("run %d started %d re-sends, want at least one per worker (8)", r, len(calls))
		}
		for _, f := range calls {
			if _, ok := first[f]; !ok {
				first[f] = r
			}
		}
	}
	for i, p := range tn.plans {
		if _, ok := first[p]; !ok {
			t.Fatalf("fix %d not started within %d runs (first starts %v)", i, (n+h-1)/h, first)
		}
	}
	e.mu.Lock()
	inFlight := e.maxIn
	e.mu.Unlock()
	if inFlight > 8 {
		t.Fatalf("%d re-checks in flight, bound 8", inFlight)
	}
}

// W9-6a (kills S09): the caller cancels while phase-3 re-sends are in flight. Told and recorded as the caller's cancel
// (503 RUN_CANCELLED, abort "caller cancelled"), never as detection-py being unreachable; no completed event.
func TestW9_CallerCancelDuringPhase3ResendsIsRunCancelled(t *testing.T) {
	e := newW9Env(t)
	tn := e.tenant(t, "acme", 12)
	e.setAll(tn, w9Mode{status: http.StatusConflict})
	if _, err, _ := e.run(t, tn, 0); err != nil {
		t.Fatalf("run 1: %v", err)
	}
	e.setAll(tn, w9Mode{delay: 400 * time.Millisecond})
	comp := e.count("rr_recheck_run_completed")
	ctx, cancel := context.WithCancel(context.Background())
	time.AfterFunc(200*time.Millisecond, cancel)
	_, err := e.w5Rig.run(ctx, t, tn)
	var re *orchestrator.RequestError
	if !errors.As(err, &re) || re.Reason != "RUN_CANCELLED" {
		t.Fatalf("answer %v, want 503 RUN_CANCELLED", err)
	}
	if s := e.lastSummary("rr_recheck_run_aborted"); !strings.Contains(s, "caller cancelled") {
		t.Fatalf("abort %q, want the caller's cancel", s)
	}
	if e.count("rr_recheck_run_completed") != comp {
		t.Fatalf("a cancelled run wrote a completed event")
	}
}

// W9-6b (kills C03's successor, M21, M24): the caller cancels exactly while a phase-3 item is being appended, after
// every re-send was answered (so only the write is cut). Told and recorded as the caller's cancel; the next run
// completes and every fix has exactly one `fixed` item.
func TestW9_CallerCancelDuringAPhase3WriteIsRunCancelled(t *testing.T) {
	const n = 6
	e := newW9Env(t)
	tn := e.tenant(t, "acme", n)
	e.setAll(tn, w9Mode{status: http.StatusConflict})
	if _, err, _ := e.run(t, tn, 0); err != nil {
		t.Fatalf("run 1: %v", err)
	}
	e.setAll(tn, w9Mode{})
	var fired atomic.Bool
	var cancelRun atomic.Pointer[context.CancelFunc]
	e.setLed(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodPost || r.URL.Path != "/ledger/events" {
			return false
		}
		raw, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(bytes.NewReader(raw))
		if bytes.Contains(raw, []byte(`"rr_recheck_run_item"`)) && bytes.Contains(raw, []byte(`o=rechecked`)) {
			if c := cancelRun.Load(); c != nil && fired.CompareAndSwap(false, true) {
				for i := 0; i < 200; i++ { // every re-send answered first: only the write is cut (kills M24)
					e.mu.Lock()
					k := len(e.calls)
					e.mu.Unlock()
					if k >= n {
						break
					}
					time.Sleep(10 * time.Millisecond)
				}
				time.Sleep(150 * time.Millisecond)
				(*c)()
				time.Sleep(50 * time.Millisecond)
			}
		}
		return false
	})
	ctx, cancel := context.WithCancel(context.Background())
	cancelRun.Store(&cancel)
	_, err := e.w5Rig.run(ctx, t, tn)
	cancel()
	var re *orchestrator.RequestError
	if !fired.Load() || !errors.As(err, &re) || re.Reason != "RUN_CANCELLED" {
		t.Fatalf("fired=%v answer %v, want 503 RUN_CANCELLED", fired.Load(), err)
	}
	if s := e.lastSummary("rr_recheck_run_aborted"); !strings.Contains(s, "caller cancelled") ||
		strings.Contains(s, "ledger-rust") {
		t.Fatalf("abort %q, want the caller's cancel (not the ledger)", s)
	}
	cancelRun.Store(nil)
	res, err, _ := e.run(t, tn, 0)
	if err != nil {
		t.Fatalf("run 3: %v", err)
	}
	per := map[string]int{}
	for _, ev := range e.runEvents()["rr_recheck_run_item"] {
		if strings.Contains(fmt.Sprint(ev["summary"]), " s=fixed ") {
			per[fmt.Sprint(ev["subject_id"])]++
		}
	}
	for _, p := range tn.plans {
		if per[p] != 1 {
			t.Fatalf("fix %s has %d fixed items, want exactly 1 (items %d)", p, per[p], len(res.Items))
		}
	}
}

// End to end through the HTTP route (POST /revenue-recovery/recheck-applied-fixes, the bearer token, the body limit and
// the JSON answer): 10 fixes refused on run 1; run 2 re-sends all of them (phase 3) with the last one now fixable and
// answers 200 with that fix `fixed` and the other 9 still refused; the ledger grew by exactly started + completed +
// one changed item, and a third identical run grows it by started + completed only.
func TestW9_RouteEndToEnd(t *testing.T) {
	const n = 10
	e := newW9Env(t)
	tn := e.tenant(t, "acme", n)
	e.setAll(tn, w9Mode{status: http.StatusConflict})
	if code, _, body := e.recheck(t, "acme", tn.findings); code != http.StatusOK {
		t.Fatalf("run 1 = %d %.300s", code, body)
	}
	e.set(tn.plans[n-1], w9Mode{})
	n0, a0 := e.entries(), e.appends.Load()
	code, run, body := e.recheck(t, "acme", tn.findings)
	if code != http.StatusOK || len(run.Items) != n {
		t.Fatalf("run 2 = %d with %d items %.300s", code, len(run.Items), body)
	}
	for i, it := range run.Items {
		want := "refused"
		if i == n-1 {
			want = "rechecked"
		}
		if it.FixID != tn.plans[i] || it.Outcome != want {
			t.Fatalf("item %d = %s %s, want %s %s", i, it.FixID, it.Outcome, tn.plans[i], want)
		}
	}
	if run.Items[n-1].Status != "fixed" || e.entries()-n0 != 3 {
		t.Fatalf("last fix status %q; entries added %d, want 3 (started, one changed item, completed)",
			run.Items[n-1].Status, e.entries()-n0)
	}
	if a := e.appends.Load() - a0; a != 3 { // an answer the ledger already holds exactly is not sent to it again
		t.Fatalf("run 2 made %d ledger appends, want 3", a)
	}
	n1, a1 := e.entries(), e.appends.Load()
	if code, _, body := e.recheck(t, "acme", tn.findings); code != http.StatusOK || e.entries()-n1 != 2 ||
		e.appends.Load()-a1 != 2 {
		t.Fatalf("run 3 = %d, entries added %d, appends %d, want 200, 2 and 2 %.300s", code, e.entries()-n1,
			e.appends.Load()-a1, body)
	}
}

// A phase-3 item append the ledger refuses (500 on every attempt, the run's context live) stops the writer there: the
// run names that fix's ledger append, records its abort, and no later answer of the run is written (kills M22).
func TestW9_AFailedPhase3WriteStopsTheWriterAndIsNamed(t *testing.T) {
	const n = 10
	e := newW9Env(t)
	tn := e.tenant(t, "acme", n)
	e.setAll(tn, w9Mode{status: http.StatusConflict})
	if _, err, _ := e.run(t, tn, 0); err != nil {
		t.Fatalf("run 1: %v", err)
	}
	e.setAll(tn, w9Mode{})
	var mu sync.Mutex
	failing := ""
	e.setLed(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodPost || r.URL.Path != "/ledger/events" {
			return false
		}
		raw, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(bytes.NewReader(raw))
		if !bytes.Contains(raw, []byte(`o=rechecked`)) {
			return false
		}
		mu.Lock()
		defer mu.Unlock()
		for _, p := range tn.plans {
			if bytes.Contains(raw, []byte(`"subject_id":"`+p+`"`)) && (failing == "" || failing == p) {
				failing = p
				w.WriteHeader(http.StatusInternalServerError)
				_, _ = w.Write([]byte(`{"detail":"boom"}`))
				return true
			}
		}
		return false
	})
	_, err, _ := e.run(t, tn, 0)
	mu.Lock()
	f := failing
	mu.Unlock()
	if f == "" || err == nil || !strings.Contains(orchestrator.PublicMessage(err), "ledger append for "+f) {
		t.Fatalf("answer %v, want the failed ledger append of %s named", err, f)
	}
	for _, ev := range e.runEvents()["rr_recheck_run_item"] {
		if strings.Contains(fmt.Sprint(ev["summary"]), " s=fixed ") {
			t.Fatalf("an answer was written after the writer's ledger failure: %v", ev["subject_id"])
		}
	}
	if s := e.lastSummary("rr_recheck_run_aborted"); !strings.Contains(s, "ledger append for "+f) {
		t.Fatalf("abort %q does not name the failed append", s)
	}
}
