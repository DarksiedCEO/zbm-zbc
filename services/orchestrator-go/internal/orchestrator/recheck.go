package orchestrator

// The Revenue Recovery re-check step (wiring Lane W, Dec 9 2026; docs/rr/wiring-lane-w.md): for one client, re-check
// every fix a person recorded as applied, on the client's current store snapshot, and record the run.
//
// Where each input comes from (nothing is invented; every source is an existing route):
//
//   - Which fixes were applied: the evidence ledger (GET /ledger/entries, the same read RecordedFindings makes).
//     Lane B records each applied fix as event `rrx.<plan_id>.applied`, type rr_fix_plan_applied_by_human,
//     department rr_fix, subject the client id. Only the event id, type, department and subject are read: the
//     summary's format belongs to Lane B (rrx1 today, rrx2 on its AEGIS branch) and is not parsed here.
//   - The fix record: detection-py GET /revenue-recovery/fix-plans/{plan_id}?client_id= (`recheck_fix`), with the
//     plan's state (only `applied` fix plans are re-checked; an undone fix or an undo plan is skipped).
//   - The finding: the ledger keeps only each finding's payload SHA-256 and a summary, not the finding itself, and
//     no route serves a recorded finding. So the caller sends the findings exactly as the scan returned them, and a
//     finding is used only when its JSON hashes to the payload_sha256 of an rr_finding event of a COUNTED scan of
//     this client (the hash the scan itself recorded: ledger_record.go findingEvent). A finding the ledger does not
//     hold is never re-checked (`finding_not_on_ledger`); this also closes Lane H's open seam 8 for this path.
//   - The later snapshot: detection-py POST /stores/snapshot (held; the orchestrator never calls a store), exactly
//     as the scan reads it, with its coverage `taken_at`.
//
// The re-check itself is detection-py POST /revenue-recovery/recheck (Lane C), idempotent on (finding, fix,
// snapshot). A fix whose re-check on this snapshot is already recorded `rechecked` is not sent again while it is still
// applied, and any recorded outcome takes a fix out of the serial first phase of later runs (a run resumes and always
// gets further, W2-4; see recheckAll). Each run is recorded on the ledger, department revenue_recovery, with
// deterministic ids (started / completed under the run id; each item under its (client, fix, snapshot) key and
// outcome, W2-3):
//
//	rrk.<run_id>.started              rr_recheck_run_started    subject = client_id
//	rrk.i.<key>.<outcome>             rr_recheck_run_item       subject = plan_id   (one per fix, snapshot and
//	                                                                                  outcome, whichever run)
//	rrk.<run_id>.completed            rr_recheck_run_completed  subject = client_id (payload: manifest hash)
//	rrk.<run_id>.aborted              rr_recheck_run_aborted    best effort, when a run fails after it started
//	rrk.r.<key>.<run_id>              rr_recheck_resend_refused subject = plan_id   (one per phase-3 re-send that
//	                                                                                  detection-py refused, per run)
//
// The "rrk." prefix keeps these out of the scan fold (recorded.go reads only "rr.<scan_id>." ids). No dollar figure
// is added up anywhere: each item carries detection-py's result unchanged, one entry per evidence class.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
)

const (
	fixDepartment       = "rr_fix"
	fixAppliedEventType = "rr_fix_plan_applied_by_human"

	eventTypeRecheckStarted   = "rr_recheck_run_started"
	eventTypeRecheckItem      = "rr_recheck_run_item"
	eventTypeRecheckCompleted = "rr_recheck_run_completed"
	eventTypeRecheckAborted   = "rr_recheck_run_aborted"
	// eventTypeRecheckResend counts a phase-3 re-send detection-py refused (one per fix and run): the item outcome is
	// recorded once per (client, fix, snapshot, outcome), so a refusal that repeats leaves no other trace, and phase 3
	// orders its re-sends by these counts (WQ5-2 by construction, see resendOrder).
	eventTypeRecheckResend = "rr_recheck_resend_refused"
	recheckSummaryVersion  = "rrk1"

	// MaxRecheckFindings bounds the findings one request may send (detection-py's batch cap).
	MaxRecheckFindings = 1000
	// maxRecheckSnapshotOrders is detection-py rr_recheck.MAX_SNAPSHOT_ORDERS: the re-check route refuses a
	// snapshot with more orders (422, with no closed code). /stores/snapshot serves up to client.MaxSnapshotOrders.
	maxRecheckSnapshotOrders = 500
)

// Item outcomes.
const (
	RecheckOutcomeRechecked = "rechecked" // detection-py answered a result (Status set)
	RecheckOutcomeSkipped   = "skipped"   // not sent; Reason says why
	RecheckOutcomeRefused   = "refused"   // detection-py refused the re-check; Code is its closed code
)

// Skip reasons (closed set).
const (
	SkipFixPlanRefused        = "fix_plan_refused"         // detection-py refused to read the plan (Code set)
	SkipFixPlanOutOfContract  = "fix_plan_out_of_contract" // the plan view is not Lane B's contract
	SkipNotAFixPlan           = "not_a_fix_plan"           // an undo plan (its applied record undoes a fix)
	SkipFixUndone             = "fix_undone"               // the fix was undone by an applied undo plan
	SkipFixNotApplied         = "fix_not_applied"          // the plan's state is not `applied`
	SkipFindingNotSupplied    = "finding_not_supplied"     // the request did not carry the fix's finding
	SkipFindingNotOnTheLedger = "finding_not_on_ledger"    // the finding sent is not one a counted scan recorded
)

// ErrRecheckInProgress: another re-check run holds the lock (409); nothing was run or written.
var ErrRecheckInProgress = errors.New("a Revenue Recovery re-check run is already running; one runs at a time")

var appliedEventIDRE = regexp.MustCompile(`^rrx\.(rrfp1-[0-9a-f]{40})\.applied$`)

// RecheckRunRequest is what the caller sends: the tenant and the findings exactly as a scan of it returned them.
type RecheckRunRequest struct {
	ClientID string
	Findings []client.Finding
}

// RecheckItem is one applied fix's outcome in a run.
type RecheckItem struct {
	FixID     string          `json:"fix_id"`
	FindingID string          `json:"finding_id"`
	Outcome   string          `json:"outcome"`
	Reason    string          `json:"reason"`
	Code      string          `json:"code,omitempty"`
	Status    string          `json:"status,omitempty"`
	RecheckID string          `json:"recheck_id,omitempty"`
	Result    json.RawMessage `json:"result,omitempty"`
	// AlreadyRecorded: an earlier run recorded this fix's re-check on this snapshot (W2-4: a run resumes; the fix is
	// not re-checked again). Status and reason are the ledger's; the full result is in that run's answer and is
	// replayed by detection-py for the same (finding, fix, snapshot).
	AlreadyRecorded bool `json:"already_recorded,omitempty"`
}

// RecheckRunResult is the answer of a re-check run. There is no total: each item's result keeps its figures per
// evidence class, never added together (ADR 0001 decision 3).
type RecheckRunResult struct {
	RunID                      string                     `json:"run_id"`
	ClientID                   string                     `json:"client_id"`
	SnapshotID                 string                     `json:"snapshot_id"`
	SnapshotTakenAt            string                     `json:"snapshot_taken_at"`
	AppliedFixes               int                        `json:"applied_fixes"`
	Items                      []RecheckItem              `json:"items"`
	LedgerEventsCreated        int                        `json:"ledger_events_created"`
	LedgerEventsAlreadyPresent int                        `json:"ledger_events_already_present"`
	LedgerAppendRetries        int                        `json:"ledger_append_retries"`
	LedgerVerify               *client.LedgerVerifyResult `json:"ledger_verify"`
}

// recheckInputs is what every item of one run reads.
type recheckInputs struct {
	tenant   string
	findings map[string]client.Finding // finding_id -> the finding the caller sent
	recorded map[string]map[string]bool
	snap     client.RecheckSnapshot
	// ledgerUndo: plans whose own applied record on the ledger says kind=undo. A detection-py view of kind "undo"
	// is final (not_a_fix_plan) only for these; for any other plan it is one answer against the ledger's own
	// record, so it is out of contract and decided again on the next run (rt-gremlin undo parking).
	ledgerUndo map[string]bool
}

// RunRecheck re-checks every fix applied for req.ClientID (see the package comment above for every source).
// Refused before anything is written: a malformed tenant or finding, a store with no fresh snapshot, a ledger whose
// chain does not verify, a ledger read that cannot be shown to be whole (W2-1), an applied record this step cannot
// read (W2-2, recorded aborted). A detection-py or ledger failure that is not a closed-code refusal stops the run
// (recorded aborted); a closed-code refusal of one re-check is that item's outcome and the run goes on. A fix whose
// re-check on this snapshot an earlier run recorded is not re-checked again, so a run cut off by the orchestrator's
// own deadline (503 RUN_DEADLINE_REACHED) is continued by running it again (W2-4): each re-run takes the fixes with
// no recorded outcome first (a skip or a refusal recorded on this snapshot counts as recorded), then reads the plans
// of the recorded ones up to recheckVerifyWorkers at a time, so it reaches fixes the earlier runs did not (see
// recheckAll).
func (o *Orchestrator) RunRecheck(ctx context.Context, req RecheckRunRequest) (*RecheckRunResult, error) {
	if !o.recheckMu.TryLock() {
		return nil, ErrRecheckInProgress
	}
	defer o.recheckMu.Unlock()
	in, err := checkRecheckRequest(req)
	if err != nil {
		return nil, err
	}
	snap, err := o.recheckSnapshot(ctx, in.tenant)
	if err != nil {
		return nil, err
	}
	in.snap = *snap
	pre, err := o.ledger.Verify(ctx)
	if err != nil {
		return nil, stepErr("ledger check before re-check", err)
	}
	if !pre.Valid {
		return nil, &IntegrityError{When: "before re-check (nothing was run or written)", Verdict: pre.Error}
	}
	runID, err := o.newScanID()
	if err != nil {
		return nil, stepErr("re-check run id", err)
	}
	view, err := o.readRecheckLedger(ctx, in.tenant, snap.SnapshotID, pre.Entries)
	if errors.Is(err, ErrLedgerStateInvalid) {
		o.abortRecheck(ctx, runID, in.tenant, "ledger read", err)
		return nil, &RequestError{Status: 503, Reason: "LEDGER_STATE_INVALID", Msg: err.Error() +
			"; nothing was re-checked (the run is recorded aborted)"}
	}
	if err != nil {
		return nil, err
	}
	in.recorded, in.ledgerUndo = view.recorded, view.undoKind
	res := &RecheckRunResult{RunID: runID, ClientID: in.tenant, SnapshotID: snap.SnapshotID,
		SnapshotTakenAt: snap.TakenAt, AppliedFixes: len(view.plans), Items: []RecheckItem{}}
	w := &runWriter{o: o, res: res}
	if err := w.write(ctx, recheckStartedEvent(runID, in.tenant, snap, view.plans)); err != nil {
		o.abortRecheck(ctx, runID, in.tenant, "ledger append re-check started", err)
		return nil, stepErr("ledger append re-check started", err)
	}
	manifest, err := o.recheckAll(ctx, in, view, runID, w)
	if err != nil {
		return nil, err
	}
	if err := w.write(ctx, recheckCompletedEvent(runID, in.tenant, manifest)); err != nil {
		o.abortRecheck(ctx, runID, in.tenant, "ledger append re-check completed", err)
		return nil, stepErr("ledger append re-check completed", err)
	}
	verify, err := o.ledger.Verify(ctx)
	if err != nil {
		return nil, stepErr("ledger verify", err)
	}
	if !verify.Valid {
		return nil, &IntegrityError{When: "after re-check", Verdict: verify.Error}
	}
	res.LedgerVerify = verify
	return res, nil
}

// recheckReserve is the time a run keeps in hand: it starts no further fix once less than this is left before its
// deadline (one fix is a fix-plan read and a re-check, each bounded by the client's 10 s, plus two ledger writes).
const recheckReserve = 12 * time.Second

// deadlineStop is the truthful answer of a run that stopped at the orchestrator's own deadline (W2-4). decided: the
// fixes whose outcome this run put in its answer (each is on the ledger); recordedBefore: the fixes with an outcome
// earlier runs recorded on this snapshot; newLeft: the fixes with none that this run did not reach. A re-run takes
// those first, so while newLeft > 0 running the step again always gets further.
func deadlineStop(decided, total, recordedBefore, newLeft int) error {
	next := fmt.Sprintf("%d applied fixes with no outcome recorded on this snapshot were not reached: run the step "+
		"again to continue (a re-run takes those first)", newLeft)
	if newLeft == 0 {
		next = "every applied fix has an outcome recorded on this snapshot; the run stopped while checking those " +
			"outcomes again (each is honoured only after a fresh plan read, and a refused re-check or a changed plan " +
			"is decided again), so it is not recorded completed; running the step again repeats that check and does " +
			"not write again an outcome already recorded"
	}
	return &RequestError{Status: 503, Reason: "RUN_DEADLINE_REACHED", Msg: fmt.Sprintf("the run stopped at the "+
		"orchestrator's own time budget with %d of %d applied fixes decided (%d had an outcome recorded by earlier "+
		"runs on this snapshot); every outcome decided is on the ledger; %s", decided, total, recordedBefore, next)}
}

// recheckVerifyWorkers bounds the fix-plan reads a run makes at once when it checks that fixes an earlier run already
// re-checked on this snapshot are still applied (W2-5). The reads are GETs with no side effect; the bound keeps a
// resumed run's load on detection-py small while its cost stays well under the run's budget.
const recheckVerifyWorkers = 8

// recheckAll decides every applied fix and records each outcome, returning the completion manifest. Items are
// answered in ledger order. A run must make forward progress when it is run again after a deadline stop (W2-4), so
// a fix leaves the serial first phase for good once ANY outcome of it is recorded on this snapshot (a skip or a
// refusal included, not only `rechecked`):
//
//  0. a fix recorded `not_a_fix_plan` whose own applied record on the ledger also says kind=undo is final with no
//     read: a Lane B plan id is the hash of the plan body, kind included (detection-py rr_fix/plan.py), so an undo
//     plan's id never names a fix plan. A `not_a_fix_plan` for a plan the ledger records as anything else is read
//     again in phase 2 (one detection-py answer never parks a fix the ledger calls a fix);
//  1. fixes with no outcome recorded on this snapshot go first, one at a time, in ledger order, each fully decided
//     (plan read, re-check, item written): a re-run always reaches the fixes the earlier runs did not, and whatever a
//     run records there never comes back to this phase;
//  2. then every other fix with a recorded outcome has its plan read again (W2-5: an outcome can change - undone,
//     detection-py restarted, the caller now sends the finding), up to recheckVerifyWorkers reads at once, so the
//     cost of resuming does not grow one read at a time with the number of fixes already done. A `rechecked`
//     outcome is honoured while the fix is still applied; an outcome the ledger already holds is not written again;
//     a changed outcome is written;
//  3. last, the fixes whose fresh read needs a re-check call (a refusal, possibly transient, or a fix applied again)
//     are sent up to recheckVerifyWorkers at once, started fewest refused re-sends on this snapshot first, then
//     oldest refused re-send first, then ledger order (resendOrder). Each re-send detection-py refuses is counted on
//     the ledger (rr_recheck_resend_refused), so the fixes a run re-sent go behind the ones it did not reach, and
//     every refused fix is re-sent within ceil(S/recheckVerifyWorkers)+1 runs that reach phase 3, whatever S
//     persistent slow refusals hold the head of the ledger (WQ5-2, by construction). Answers are recorded in ledger
//     order (settleResends): with no failure, every answered re-send is recorded and an unsent one ends the run at
//     the deadline afterwards; a failure that is not the deadline is named, the first in ledger order, after the
//     answers before it and before the first unsent re-send are recorded.
//
// The deadline is checked before every plan read, every phase-2 ledger write and every re-check call; a failure
// while the run's context is done is the deadline, never the dependency that was being called.
func (o *Orchestrator) recheckAll(ctx context.Context, in *recheckInputs, view *recheckLedger, runID string,
	w *runWriter) ([][3]string, error) {
	manifest := make([][3]string, 0, len(view.plans))
	items := make(map[string]RecheckItem, len(view.plans))
	decided, recordedBefore := 0, 0
	accept := func(pid string, item RecheckItem, ev [3]string) {
		manifest = append(manifest, ev)
		items[pid] = item
		decided++
	}
	var pending, earlier []string
	for _, pid := range view.plans {
		r, ok := view.done[pid]
		switch {
		case !ok:
			pending = append(pending, pid)
		case r.undoPlan != nil && view.undoKind[pid]: // final only when the ledger's applied record is an undo too
			recordedBefore++
			accept(pid, r.undoPlan.item, r.undoPlan.event)
		default:
			recordedBefore++
			earlier = append(earlier, pid)
		}
	}
	newLeft := len(pending)
	stop := func() error {
		if errors.Is(ctx.Err(), context.Canceled) { // the caller went away: not the orchestrator's own budget
			o.abortRecheck(ctx, runID, in.tenant, "caller cancelled", errRunCancelled)
			return &RequestError{Status: 503, Reason: "RUN_CANCELLED", Msg: fmt.Sprintf("the caller cancelled the "+
				"run with %d of %d applied fixes decided; every outcome decided is on the ledger; run the step again "+
				"to continue", decided, len(view.plans))}
		}
		o.abortRecheck(ctx, runID, in.tenant, "orchestrator deadline", errRunDeadline)
		return deadlineStop(decided, len(view.plans), recordedBefore, newLeft)
	}
	record := func(pid string, item RecheckItem) error {
		ev, err := recheckItemEvent(in.tenant, in.snap.SnapshotID, item)
		if err == nil {
			err = w.write(ctx, ev)
		}
		if err != nil && ctx.Err() != nil {
			return stop()
		}
		if err != nil {
			o.abortRecheck(ctx, runID, in.tenant, "ledger append for "+pid, err)
			return stepErr("ledger append for "+pid, err)
		}
		accept(pid, item, [3]string{ev.EventID, ev.PayloadSHA256, ev.Summary})
		return nil
	}
	settle := func(pid string, item RecheckItem, err error) error {
		if err != nil && ctx.Err() != nil {
			return stop()
		}
		if err != nil {
			o.abortRecheck(ctx, runID, in.tenant, "re-check of "+pid, err)
			return stepErr("re-check of "+pid, err)
		}
		return record(pid, item)
	}
	for _, pid := range pending {
		if deadlineNear(ctx) {
			return nil, stop()
		}
		item, err := o.recheckOne(ctx, in, pid)
		if err := settle(pid, item, err); err != nil {
			return nil, err
		}
		newLeft--
	}
	checks := o.verifyEarlier(ctx, in, view, earlier)
	for i, c := range checks { // a failure that is not the deadline is reported first, whatever its place
		if c.err != nil && ctx.Err() == nil {
			pid := earlier[i]
			o.abortRecheck(ctx, runID, in.tenant, "re-check of "+pid, c.err)
			return nil, stepErr("re-check of "+pid, c.err)
		}
	}
	for _, c := range checks {
		if c.stopped || c.err != nil {
			return nil, stop()
		}
	}
	var changed, resend []int
	for i, c := range checks { // outcomes the ledger already holds first: no write, nothing to wait for
		pid := earlier[i]
		ev, held := view.done[pid].onLedger(in.tenant, in.snap.SnapshotID, c.item)
		switch {
		case c.send != nil:
			resend = append(resend, i)
		case held:
			accept(pid, c.item, ev)
		default:
			changed = append(changed, i)
		}
	}
	for _, i := range changed {
		if deadlineNear(ctx) {
			return nil, stop()
		}
		if err := record(earlier[i], checks[i].item); err != nil {
			return nil, err
		}
	}
	countResend := func(pid, code string) error { // a refused re-send is counted after its item is recorded
		ev, err := resendRefusedEvent(in.tenant, in.snap.SnapshotID, pid, runID, code)
		if err == nil {
			err = w.write(ctx, ev)
		}
		if err != nil && ctx.Err() != nil {
			return stop()
		}
		if err != nil {
			o.abortRecheck(ctx, runID, in.tenant, "ledger append for "+pid, err)
			return stepErr("ledger append for "+pid, err)
		}
		return nil
	}
	pids := make([]string, len(resend))
	for k, i := range resend {
		pids[k] = earlier[i]
	}
	sends := o.resendEarlier(ctx, checks, resend, resendOrder(pids, view.resends))
	write, fail, halted := settleResends(sends, ctx.Err() != nil)
	for _, k := range write { // recorded in ledger order, whatever order the calls started or answered in
		if err := record(pids[k], sends[k].item); err != nil {
			return nil, err
		}
		if sends[k].item.Outcome == RecheckOutcomeRefused {
			if err := countResend(pids[k], sends[k].item.Code); err != nil {
				return nil, err
			}
		}
	}
	if fail >= 0 {
		o.abortRecheck(ctx, runID, in.tenant, "re-check of "+pids[fail], sends[fail].err)
		return nil, stepErr("re-check of "+pids[fail], sends[fail].err)
	}
	if halted {
		return nil, stop()
	}
	for _, pid := range view.plans {
		w.res.Items = append(w.res.Items, items[pid])
	}
	return manifest, nil
}

// deadlineNear: less than recheckReserve is left before the run's deadline, so no further plan read is started.
func deadlineNear(ctx context.Context) bool {
	dl, ok := ctx.Deadline()
	return ok && time.Until(dl) < recheckReserve
}

// earlierCheck is the result of reading again the plan of a fix with an outcome an earlier run recorded on this
// snapshot.
type earlierCheck struct {
	item    RecheckItem
	send    *client.RecheckRequest // set when the fix needs a re-check call: item is not decided yet
	err     error
	stopped bool // not read: the deadline was near, or another read of this run failed
}

// verifyEarlier reads the plan of every fix in pids (each has an outcome an earlier run recorded on this snapshot)
// with at most recheckVerifyWorkers reads in flight, checking the deadline before each read. It returns once every
// read it started has answered (nothing is left in flight). It writes nothing and sends no re-check.
func (o *Orchestrator) verifyEarlier(ctx context.Context, in *recheckInputs, view *recheckLedger,
	pids []string) []earlierCheck {
	out := make([]earlierCheck, len(pids))
	var next atomic.Int64
	var halt atomic.Bool
	var wg sync.WaitGroup
	for range min(recheckVerifyWorkers, len(pids)) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for {
				i := int(next.Add(1) - 1)
				if i >= len(pids) {
					return
				}
				if halt.Load() || deadlineNear(ctx) {
					out[i].stopped = true
					halt.Store(true)
					continue
				}
				item, send, err := o.decideOne(ctx, in, pids[i], view.done[pids[i]])
				out[i] = earlierCheck{item: item, send: send, err: err}
				if err != nil {
					halt.Store(true)
				}
			}
		}()
	}
	wg.Wait()
	return out
}

// resendResult is the answer of one phase-3 re-send.
type resendResult struct {
	item    RecheckItem
	err     error
	stopped bool // not sent: the deadline was near, or another re-send of this run failed
}

// resendEarlier sends the re-check of every fix checks[idx[k]] needs (WQ5-2), with at most recheckVerifyWorkers
// calls in flight and the deadline checked before each call starts. Calls start in the order given (order is a
// permutation of the positions of idx: resendOrder), out[k] is the answer of idx[k]. It returns once every call it
// started has answered and writes nothing: recheckAll records the answers in ledger order. A call that fails stops
// further calls.
func (o *Orchestrator) resendEarlier(ctx context.Context, checks []earlierCheck, idx, order []int) []resendResult {
	out := make([]resendResult, len(idx))
	var next atomic.Int64
	var halt atomic.Bool
	var wg sync.WaitGroup
	for range min(recheckVerifyWorkers, len(order)) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for {
				n := int(next.Add(1) - 1)
				if n >= len(order) {
					return
				}
				k := order[n]
				if halt.Load() || deadlineNear(ctx) {
					out[k].stopped = true
					halt.Store(true)
					continue
				}
				c := checks[idx[k]]
				item, err := o.sendRecheck(ctx, c.item, c.send)
				out[k] = resendResult{item: item, err: err}
				if err != nil {
					halt.Store(true)
				}
			}
		}()
	}
	wg.Wait()
	return out
}

// resendHistory is what the ledger holds of one fix's refused phase-3 re-sends on this snapshot.
type resendHistory struct {
	count int // rr_recheck_resend_refused events of this fix on this snapshot
	last  int // read position of the latest one
}

// resendOrder is the order phase 3 starts its re-sends in (positions into pids, which is in ledger order): fewest
// refused re-sends recorded on this snapshot first, then the oldest latest refused re-send first, then ledger order.
// A run that reaches phase 3 before its reserve starts the first re-sends of this order, at least one per worker,
// and (the reserve outlasting the client's timeout) records their answers; each refusal among them is counted, so
// they go behind every fix that was not reached. So with S persistent slow refusals ahead of a fix, it is started
// within ceil(S/recheckVerifyWorkers)+1 such runs (a fast answer frees its worker at once).
func resendOrder(pids []string, hist map[string]resendHistory) []int {
	order := make([]int, len(pids))
	for i := range order {
		order[i] = i
	}
	key := func(i int) (int, int) {
		if h, ok := hist[pids[i]]; ok {
			return h.count, h.last
		}
		return 0, -1
	}
	sort.SliceStable(order, func(a, b int) bool {
		ca, la := key(order[a])
		cb, lb := key(order[b])
		if ca != cb {
			return ca < cb
		}
		return la < lb
	})
	return order
}

// settleResends decides, from the phase-3 answers (ledger order) and whether the run's context was done when they
// were all back, which answers recheckAll records (positions, ledger order), the first failure that is not the
// deadline (-1: none) and whether the run stops after the writes. With a failure, only the answers before it and
// before the first re-send that was not sent are recorded (a halted pool: nothing after it is told as decided), and
// the failure is named even when an unsent re-send comes before it in ledger order. With no failure, every answered
// re-send is recorded and any re-send not sent (or cut by the deadline) stops the run at the deadline: answers a run
// had are never thrown away because a re-send earlier in ledger order was not reached (WQ5-2).
func settleResends(sends []resendResult, deadline bool) (write []int, fail int, halted bool) {
	fail = -1
	if !deadline {
		for k, s := range sends {
			if !s.stopped && s.err != nil {
				fail = k
				break
			}
		}
	}
	for k, s := range sends {
		if fail >= 0 && (k >= fail || s.stopped) {
			break
		}
		if s.stopped || s.err != nil {
			halted = true
			continue
		}
		write = append(write, k)
	}
	return write, fail, halted || fail >= 0
}

// resendRefusedEvent counts one refused phase-3 re-send of planID in run runID (one per fix and run: a run re-sends a
// fix at most once):
//
//	rrk.r.<itemKey 40 hex>.<run_id>   rr_recheck_resend_refused   subject = plan_id
//	rrk1 resend_refused fix=<plan_id> run=<run_id> c=<code>
func resendRefusedEvent(tenant, snapshotID, planID, runID, code string) (client.EventInput, error) {
	payload, _ := json.Marshal(struct { // strings only: cannot fail
		ClientID   string `json:"client_id"`
		SnapshotID string `json:"snapshot_id"`
		FixID      string `json:"fix_id"`
		RunID      string `json:"run_id"`
		Code       string `json:"code"`
	}{tenant, snapshotID, planID, runID, code})
	s := strings.Join([]string{recheckSummaryVersion, "resend_refused", "fix=" + planID, "run=" + runID,
		"c=" + dashIfEmpty(code)}, " ")
	if len(s) > maxSummaryChars {
		return client.EventInput{}, fmt.Errorf("refused re-send of %s: ledger summary is %d characters (max %d)",
			planID, len(s), maxSummaryChars)
	}
	return client.EventInput{
		EventID: "rrk.r." + itemKey(tenant, planID, snapshotID) + "." + runID, Department: ledgerDepartment,
		EventType: eventTypeRecheckResend, Actor: ledgerActor, SubjectID: planID, PayloadSHA256: sha256Hex(payload),
		Summary: s,
	}, nil
}

// priorResend reads a refused re-send an earlier run counted for this tenant, fix and snapshot: honoured only when it
// is exactly the event resendRefusedEvent writes for its fix, run and code (id, payload hash and summary).
func priorResend(ev client.LedgerEvent, tenant, snapshotID string) bool {
	parts := strings.Split(ev.Summary, " ")
	if !client.ValidPlanID(ev.SubjectID) || len(parts) != 5 || parts[1] != "resend_refused" ||
		!strings.HasPrefix(parts[3], "run=") || !strings.HasPrefix(parts[4], "c=") {
		return false
	}
	code := strings.TrimPrefix(parts[4], "c=")
	if code == "-" {
		code = ""
	}
	want, err := resendRefusedEvent(tenant, snapshotID, ev.SubjectID, strings.TrimPrefix(parts[3], "run="), code)
	return err == nil && want.EventID == ev.EventID && want.PayloadSHA256 == ev.PayloadSHA256 &&
		want.Summary == ev.Summary
}

// checkRecheckRequest validates the tenant and every finding sent (the scan contract: checkFinding), refusing 400 /
// 422 before anything is read. The same finding id twice is accepted only with the same content.
func checkRecheckRequest(req RecheckRunRequest) (*recheckInputs, error) {
	if !ValidClientID(req.ClientID) {
		return nil, &RequestError{Status: 400,
			Msg: "client_id must be 1-64 characters of [A-Za-z0-9._:-], starting with a letter or digit"}
	}
	if len(req.Findings) > MaxRecheckFindings {
		return nil, &RequestError{Status: 422, Msg: fmt.Sprintf("at most %d findings per re-check run", MaxRecheckFindings)}
	}
	in := &recheckInputs{tenant: req.ClientID, findings: map[string]client.Finding{}}
	for _, f := range req.Findings {
		if err := checkFinding(f, req.ClientID, f.AgentID); err != nil {
			return nil, &RequestError{Status: 422, Msg: "a finding sent is not a finding of this client as a scan " +
				"returns it: " + err.Error()}
		}
		if prior, dup := in.findings[f.FindingID]; dup && contentKey(prior) != contentKey(f) {
			return nil, &RequestError{Status: 422, Msg: "finding " + f.FindingID + " was sent twice with different content"}
		}
		in.findings[f.FindingID] = f
	}
	return in, nil
}

// recheckSnapshot is the tenant's held snapshot (POST /stores/snapshot, as the scan reads it) in the re-check
// route's shape. A refusal (NOT_CONNECTED, SNAPSHOT_STALE, ...) is a RequestError with its reason; nothing is written.
func (o *Orchestrator) recheckSnapshot(ctx context.Context, tenant string) (*client.RecheckSnapshot, error) {
	s, err := o.detection.StoreSnapshot(ctx, tenant)
	var ref *client.StoreRefusal
	if errors.As(err, &ref) {
		return nil, &RequestError{Status: storeRefusalStatus(ref.Status), Reason: ref.Reason, Msg: fmt.Sprintf(
			"no store snapshot to re-check on for client_id=%s: %s (%s); nothing was run or written",
			tenant, ref.Reason, ref.Message)}
	}
	if err != nil {
		return nil, stepErr("fetch store snapshot", err)
	}
	var cov struct {
		TakenAt string `json:"taken_at"`
	}
	if json.Unmarshal(s.Coverage, &cov) != nil {
		return nil, stepErr("fetch store snapshot", fmt.Errorf("%w: coverage is unreadable", client.ErrBadSnapshot))
	}
	if _, err := time.Parse(time.RFC3339Nano, cov.TakenAt); err != nil {
		return nil, stepErr("fetch store snapshot", fmt.Errorf("%w: coverage taken_at %.40q is not RFC 3339",
			client.ErrBadSnapshot, cov.TakenAt))
	}
	if len(s.Orders) > maxRecheckSnapshotOrders {
		return nil, &RequestError{Status: 422, Msg: fmt.Sprintf("the store snapshot holds %d orders; detection-py's "+
			"re-check takes at most %d, so nothing was run or written", len(s.Orders), maxRecheckSnapshotOrders)}
	}
	return &client.RecheckSnapshot{SnapshotID: s.SnapshotID, TakenAt: cov.TakenAt, ClientID: s.ClientID,
		Orders: s.Orders, Catalog: s.Catalog}, nil
}

// ErrLedgerStateInvalid: an rr_fix applied record of this tenant whose event id is not Lane B's
// rrx.<plan_id>.applied. Lane B never writes one (its ids are deterministic) and its own reader refuses it
// (LEDGER_STATE_INVALID); the step cannot tell which fix it records, so it re-checks nothing (W2-2).
var ErrLedgerStateInvalid = errors.New("the ledger holds an rr_fix applied record of this client whose event id " +
	"is not rrx.<plan_id>.applied")

// errRunCancelled is the abort reason of a run whose caller cancelled it (never told as the deadline).
var errRunCancelled = errors.New("the caller cancelled the run; outcomes so far are recorded")

// errRunDeadline is the abort reason of a run stopped by the orchestrator's own deadline (never "unreachable").
var errRunDeadline = errors.New("the orchestrator's own time budget ran out; outcomes so far are recorded")

// recordedItem is a re-check outcome an earlier run recorded for this (client, fix, snapshot).
type recordedItem struct {
	item  RecheckItem
	event [3]string // event id, payload hash, summary
}

// recordedFix is every outcome earlier runs recorded for one fix on this snapshot (W2-3: each outcome is one event).
type recordedFix struct {
	rechecked *recordedItem        // the latest `rechecked` outcome: honoured while the fix is still applied (W2-5)
	undoPlan  *recordedItem        // a `not_a_fix_plan` outcome: final when the ledger's applied record is an undo
	events    map[string][3]string // event id -> (event id, payload hash, summary) of every outcome recorded
}

// onLedger is the recorded event of it when the ledger already holds exactly the event this step would write for it
// (or, for an honoured `rechecked` outcome, the event it replays).
func (r *recordedFix) onLedger(tenant, snapshotID string, it RecheckItem) ([3]string, bool) {
	if it.AlreadyRecorded && r.rechecked != nil {
		return r.rechecked.event, true
	}
	ev, err := recheckItemEvent(tenant, snapshotID, it)
	if err != nil {
		return [3]string{}, false
	}
	got, ok := r.events[ev.EventID]
	return got, ok && got[1] == ev.PayloadSHA256 && got[2] == ev.Summary
}

// recheckLedger is what one ledger read gives a run.
type recheckLedger struct {
	plans    []string                   // the tenant's applied fix plans, ledger order, each once
	recorded map[string]map[string]bool // finding id -> payload hashes counted scans recorded
	done     map[string]*recordedFix    // plan id -> outcomes already recorded on this snapshot
	undoKind map[string]bool            // plan id -> its applied record on the ledger says kind=undo
	resends  map[string]resendHistory   // plan id -> refused phase-3 re-sends counted on this snapshot
}

func (v *recheckLedger) addRecorded(pid string, it recordedItem) {
	r := v.done[pid]
	if r == nil {
		r = &recordedFix{events: map[string][3]string{}}
		v.done[pid] = r
	}
	r.events[it.event[0]] = it.event
	c := it
	switch {
	case it.item.Outcome == RecheckOutcomeRechecked:
		r.rechecked = &c
	case it.item.Reason == SkipNotAFixPlan:
		r.undoPlan = &c
	}
}

// addResend counts a refused re-send an earlier run recorded for this tenant and snapshot (priorResend), at read
// position pos (later events have larger positions).
func (v *recheckLedger) addResend(ev client.LedgerEvent, tenant, snapshotID string, pos int) {
	if priorResend(ev, tenant, snapshotID) {
		h := v.resends[ev.SubjectID]
		v.resends[ev.SubjectID] = resendHistory{count: h.count + 1, last: pos}
	}
}

// readRecheckLedger reads the ledger once. The read must be the whole ledger (W2-1): a caller-scoped read (ledger-rust
// F-4, orchestrator-go's caller without read access to rr_fix) leaves departments out, and "no fix applied" must
// never be told from "cannot see the fixes" by an empty list. So the entries read must be every seq from 0 with no
// gap, and at least as many as the ledger's own verify verdict counted before the read; otherwise 503
// LEDGER_READ_INCOMPLETE and nothing is written.
func (o *Orchestrator) readRecheckLedger(ctx context.Context, tenant, snapshotID string, before int) (*recheckLedger,
	error) {
	fold := &ledgerFold{scans: map[string]*scanEvents{}, legacyRows: []client.LegacyFindingEntry{}}
	v := &recheckLedger{plans: []string{}, recorded: map[string]map[string]bool{}, done: map[string]*recordedFix{},
		undoKind: map[string]bool{}, resends: map[string]resendHistory{}}
	seen := map[string]bool{}
	read, gap, malformed, pos := 0, false, false, 0
	err := o.entryPages(ctx, func(p *client.LedgerEntriesPage) {
		fold.add(p)
		read += p.Entries
		gap = gap || (p.Entries > 0 && uint64(read) != p.LastSeq+1)
		for _, ev := range p.Events {
			pos++
			switch {
			case ev.Department == fixDepartment && ev.EventType == fixAppliedEventType && ev.SubjectID == tenant:
				m := appliedEventIDRE.FindStringSubmatch(ev.EventID)
				if m == nil {
					malformed = true
				} else if !seen[m[1]] {
					seen[m[1]] = true
					v.plans = append(v.plans, m[1])
					v.undoKind[m[1]] = appliedKindIsUndo(ev.Summary, m[1])
				}
			case ev.Department == ledgerDepartment && ev.EventType == eventTypeRecheckItem:
				if it, ok := priorItem(ev, tenant, snapshotID); ok {
					v.addRecorded(ev.SubjectID, it)
				}
			case ev.Department == ledgerDepartment && ev.EventType == eventTypeRecheckResend:
				v.addResend(ev, tenant, snapshotID, pos)
			}
		}
	})
	if err != nil {
		return nil, stepErr("ledger entries", err)
	}
	if gap || read < before {
		return nil, &RequestError{Status: 503, Reason: "LEDGER_READ_INCOMPLETE", Msg: fmt.Sprintf("the ledger read "+
			"returned %d entries of a ledger of at least %d (or with gaps): this caller cannot be shown to see every "+
			"applied fix (department rr_fix), so nothing was re-checked or written", read, before)}
	}
	if malformed {
		return nil, ErrLedgerStateInvalid
	}
	for _, id := range fold.order {
		s := fold.scans[id]
		sum, _, reason, _ := s.validate()
		if reason != "" || sum.ClientID != tenant {
			continue
		}
		for _, ev := range s.findings {
			if v.recorded[ev.SubjectID] == nil {
				v.recorded[ev.SubjectID] = map[string]bool{}
			}
			v.recorded[ev.SubjectID][ev.PayloadSHA256] = true
		}
	}
	return v, nil
}

// appliedKindIsUndo: Lane B's applied record of plan says kind=undo (detection-py rr_fix/service.py writes
// "rrx1 applied by human client=<c> plan=<id> kind=<kind> by=... at=... steps=<n>"): exactly one plan= token naming
// this plan and exactly one kind= token, equal to "undo". Anything else is not an undo by the ledger's record.
func appliedKindIsUndo(summary, planID string) bool {
	plan, kind := 0, 0
	undo := false
	for _, f := range strings.Fields(summary) {
		switch {
		case strings.HasPrefix(f, "plan="):
			plan++
			if f != "plan="+planID {
				return false
			}
		case strings.HasPrefix(f, "kind="):
			kind++
			undo = f == "kind=undo"
		}
	}
	return plan == 1 && kind == 1 && undo
}

// priorItem reads an item event an earlier run recorded for this tenant, fix and snapshot. Every outcome of the
// closed sets counts (recheckAll decides what each one is worth): a `rechecked` outcome with a status of the closed
// set (its payload holds detection-py's recheck_id, which the summary does not, so it is checked field by field), or
// a skip / refusal that is exactly the event this step writes for its fields (id, payload hash and summary). Anything
// else (another version, an unknown status, reason or outcome, a forged id) is not honoured: the fix is decided again.
func priorItem(ev client.LedgerEvent, tenant, snapshotID string) (recordedItem, bool) {
	if !client.ValidPlanID(ev.SubjectID) ||
		!strings.HasPrefix(ev.EventID, "rrk.i."+itemKey(tenant, ev.SubjectID, snapshotID)+".") {
		return recordedItem{}, false
	}
	f := map[string]string{}
	parts := strings.Split(ev.Summary, " ")
	if len(parts) != 7 || parts[0] != recheckSummaryVersion {
		return recordedItem{}, false
	}
	for _, kv := range parts[1:] {
		k, val, _ := strings.Cut(kv, "=")
		if val != "-" {
			f[k] = val
		}
	}
	it := RecheckItem{FixID: ev.SubjectID, FindingID: f["finding"], Outcome: f["o"], Status: f["s"], Reason: f["r"],
		Code: f["c"]}
	if f["fix"] != ev.SubjectID || !validRecordedOutcome(it) {
		return recordedItem{}, false
	}
	if it.Outcome != RecheckOutcomeRechecked {
		want, err := recheckItemEvent(tenant, snapshotID, it)
		if err != nil || want.EventID != ev.EventID || want.PayloadSHA256 != ev.PayloadSHA256 ||
			want.Summary != ev.Summary {
			return recordedItem{}, false
		}
	}
	it.AlreadyRecorded = true
	return recordedItem{item: it, event: [3]string{ev.EventID, ev.PayloadSHA256, ev.Summary}}, true
}

// validRecordedOutcome: the item's outcome, status, reason and code are a combination recheckOne produces.
func validRecordedOutcome(it RecheckItem) bool {
	switch it.Outcome {
	case RecheckOutcomeRechecked:
		return recheckStatuses[it.Status] && it.Code == ""
	case RecheckOutcomeSkipped:
		return skipReasons[it.Reason] && it.Status == "" && (it.Code == "" || it.Reason == SkipFixPlanRefused)
	case RecheckOutcomeRefused:
		return it.Reason == reasonRecheckRefused && it.Status == ""
	}
	return false
}

var recheckStatuses = map[string]bool{"fixed": true, "not_fixed": true, "recurred": true, "inconclusive": true}

var skipReasons = map[string]bool{SkipFixPlanRefused: true, SkipFixPlanOutOfContract: true, SkipNotAFixPlan: true,
	SkipFixUndone: true, SkipFixNotApplied: true, SkipFindingNotSupplied: true, SkipFindingNotOnTheLedger: true}

// reasonRecheckRefused is the reason of a `refused` item (its Code is detection-py's closed code).
const reasonRecheckRefused = "recheck_refused"

// itemKey is the item event's key: (client, fix, snapshot). One outcome of one fix on one snapshot is one event,
// whichever run writes it (W2-3).
func itemKey(tenant, planID, snapshotID string) string {
	return sha256Hex([]byte("rrk-item\n" + tenant + "\n" + planID + "\n" + snapshotID))[:40]
}

// recheckOne decides one applied fix's outcome with no earlier outcome to honour (decideOne, then sendRecheck when
// the fix needs a re-check call). An error is a failure that stops the run (detection-py unreachable, a non-refusal
// status, an answer out of contract); a closed-code refusal is the item's outcome.
func (o *Orchestrator) recheckOne(ctx context.Context, in *recheckInputs, planID string) (RecheckItem, error) {
	item, send, err := o.decideOne(ctx, in, planID, nil)
	if err != nil || send == nil {
		return item, err
	}
	return o.sendRecheck(ctx, item, send)
}

// decideOne reads the fix's plan and decides every outcome that needs no re-check call. send is set (and item not
// decided yet) when the fix needs detection-py's re-check. prior holds the outcomes earlier runs recorded for this
// fix on this snapshot: a `rechecked` one is returned (AlreadyRecorded) only once the plan read shows the fix still
// applied (W2-5); a plan refused, out of contract, undone or not applied is skipped as usual.
func (o *Orchestrator) decideOne(ctx context.Context, in *recheckInputs, planID string,
	prior *recordedFix) (RecheckItem, *client.RecheckRequest, error) {
	item := RecheckItem{FixID: planID, Outcome: RecheckOutcomeSkipped}
	v, err := o.detection.FixPlan(ctx, in.tenant, planID)
	var ref *client.RRRefusal
	switch {
	case errors.As(err, &ref):
		item.Reason, item.Code = SkipFixPlanRefused, ref.Code
		return item, nil, nil
	case errors.Is(err, client.ErrBadFixPlan):
		item.Reason = SkipFixPlanOutOfContract
		return item, nil, nil
	case err != nil:
		return item, nil, err
	}
	item.FindingID = v.Plan.FindingID
	switch {
	case v.Plan.Kind == "undo" && in.ledgerUndo[planID]: // final on later runs: detection-py and the ledger agree
		item.Reason = SkipNotAFixPlan
		return item, nil, nil
	case v.Plan.Kind != "fix": // Lane B writes only "fix" and "undo" (rr_fix/plan.py); an "undo" the ledger's own
		// applied record does not confirm is one answer against the ledger: out of contract, decided again next run
		item.Reason = SkipFixPlanOutOfContract
		return item, nil, nil
	case v.State == "undone":
		item.Reason = SkipFixUndone
		return item, nil, nil
	case v.State != "applied" || v.RecheckFix == nil:
		item.Reason = SkipFixNotApplied
		return item, nil, nil
	case prior != nil && prior.rechecked != nil:
		return prior.rechecked.item, nil, nil
	}
	f, ok := in.findings[item.FindingID]
	if !ok {
		item.Reason = SkipFindingNotSupplied
		return item, nil, nil
	}
	payload, err := json.Marshal(f)
	if err != nil || !in.recorded[f.FindingID][sha256Hex(payload)] {
		item.Reason = SkipFindingNotOnTheLedger
		return item, nil, nil
	}
	return item, &client.RecheckRequest{ClientID: in.tenant, Finding: f, Fix: v.RecheckFixRaw, Snapshot: in.snap,
		FixID: planID}, nil
}

// sendRecheck sends the re-check decideOne asked for and decides the item from detection-py's answer.
func (o *Orchestrator) sendRecheck(ctx context.Context, item RecheckItem, req *client.RecheckRequest) (RecheckItem,
	error) {
	r, err := o.detection.Recheck(ctx, *req)
	var ref *client.RRRefusal
	if errors.As(err, &ref) {
		item.Outcome, item.Reason, item.Code = RecheckOutcomeRefused, reasonRecheckRefused, ref.Code
		return item, nil
	}
	if err != nil {
		return item, err
	}
	item.Outcome, item.Reason, item.Status = RecheckOutcomeRechecked, r.Reason, r.Status
	item.RecheckID, item.Result = r.RecheckID, r.Raw
	return item, nil
}

// runWriter appends a run's events and counts what the ledger answered.
type runWriter struct {
	o   *Orchestrator
	res *RecheckRunResult
}

func (w *runWriter) write(ctx context.Context, ev client.EventInput) error {
	r, err := w.o.ledger.AppendEvent(ctx, ev)
	if err != nil {
		return err
	}
	if r.Created {
		w.res.LedgerEventsCreated++
	} else {
		w.res.LedgerEventsAlreadyPresent++
	}
	w.res.LedgerAppendRetries += r.Attempts - 1
	return nil
}

func recheckEventID(runID, suffix string) string { return "rrk." + runID + "." + suffix }

func recheckStartedEvent(runID, tenant string, snap *client.RecheckSnapshot, plans []string) client.EventInput {
	payload, _ := json.Marshal(struct { // strings only: cannot fail
		RunID      string   `json:"run_id"`
		ClientID   string   `json:"client_id"`
		SnapshotID string   `json:"snapshot_id"`
		TakenAt    string   `json:"snapshot_taken_at"`
		Plans      []string `json:"applied_fix_plan_ids"`
	}{runID, tenant, snap.SnapshotID, snap.TakenAt, plans})
	return client.EventInput{
		EventID: recheckEventID(runID, "started"), Department: ledgerDepartment, EventType: eventTypeRecheckStarted,
		Actor: ledgerActor, SubjectID: tenant, PayloadSHA256: sha256Hex(payload),
		Summary: fmt.Sprintf("%s started snap=%s fixes=%d", recheckSummaryVersion, snap.SnapshotID, len(plans)),
	}
}

// recheckItemEvent is keyed on (client, fix, snapshot) and the outcome, never on the run (W2-3):
//
//	rrk.i.<itemKey 40 hex>.<outcome 16 hex>   rr_recheck_run_item   subject = plan_id
//
// so a re-run that reaches the same outcome is the ledger's identical 200 (recorded once), and a different outcome
// (a refusal that later succeeded) is its own event. The payload is the outcome's fields, without the run id and
// without detection-py's result bytes, so it is the same in every run. Summary:
//
//	rrk1 fix=<plan_id> finding=<finding_id|-> o=<outcome> s=<status|-> r=<reason|-> c=<code|->
//
// at most 4+51+54+12+15+67+67+6 = 276 characters (every value's charset excludes space).
func recheckItemEvent(tenant, snapshotID string, it RecheckItem) (client.EventInput, error) {
	payload, err := json.Marshal(struct {
		ClientID   string `json:"client_id"`
		SnapshotID string `json:"snapshot_id"`
		FixID      string `json:"fix_id"`
		FindingID  string `json:"finding_id"`
		Outcome    string `json:"outcome"`
		Reason     string `json:"reason"`
		Code       string `json:"code"`
		Status     string `json:"status"`
		RecheckID  string `json:"recheck_id"`
	}{tenant, snapshotID, it.FixID, it.FindingID, it.Outcome, it.Reason, it.Code, it.Status, it.RecheckID})
	if err != nil {
		return client.EventInput{}, fmt.Errorf("marshal re-check item %s: %w", it.FixID, err)
	}
	s := strings.Join([]string{recheckSummaryVersion, "fix=" + it.FixID, "finding=" + dashIfEmpty(it.FindingID),
		"o=" + it.Outcome, "s=" + dashIfEmpty(it.Status), "r=" + dashIfEmpty(it.Reason), "c=" + dashIfEmpty(it.Code)}, " ")
	if len(s) > maxSummaryChars {
		return client.EventInput{}, fmt.Errorf("re-check item %s: ledger summary is %d characters (max %d)",
			it.FixID, len(s), maxSummaryChars)
	}
	id := "rrk.i." + itemKey(tenant, it.FixID, snapshotID) + "." + sha256Hex(payload)[:16]
	return client.EventInput{
		EventID: id, Department: ledgerDepartment, EventType: eventTypeRecheckItem,
		Actor: ledgerActor, SubjectID: it.FixID, PayloadSHA256: sha256Hex(payload), Summary: s,
	}, nil
}

// recheckManifestHash commits the completed event to every item event (id, payload hash, summary), sorted by id.
func recheckManifestHash(runID, tenant string, items [][3]string) string {
	sorted := append([][3]string{}, items...)
	sort.Slice(sorted, func(i, j int) bool { return sorted[i][0] < sorted[j][0] })
	b, _ := json.Marshal(struct {
		RunID    string      `json:"run_id"`
		ClientID string      `json:"client_id"`
		Items    [][3]string `json:"items"`
	}{runID, tenant, sorted})
	return sha256Hex(b)
}

func recheckCompletedEvent(runID, tenant string, items [][3]string) client.EventInput {
	return client.EventInput{
		EventID: recheckEventID(runID, "completed"), Department: ledgerDepartment, EventType: eventTypeRecheckCompleted,
		Actor: ledgerActor, SubjectID: tenant, PayloadSHA256: recheckManifestHash(runID, tenant, items),
		Summary: fmt.Sprintf("%s completed n=%d", recheckSummaryVersion, len(items)),
	}
}

// abortRecheck records, best effort, that a run which started writing did not complete. Re-check results
// detection-py already recorded (department rr_recheck) stand: they are its own records, idempotent on replay.
func (o *Orchestrator) abortRecheck(ctx context.Context, runID, tenant, step string, cause error) {
	actx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	ev := abortedEvent(runID, tenant, step+" failed: "+PublicMessage(cause))
	ev.EventID, ev.EventType = recheckEventID(runID, "aborted"), eventTypeRecheckAborted
	ev.Summary = recheckSummaryVersion + " " + strings.TrimPrefix(ev.Summary, abortSummaryVersion+" ")
	_, _ = o.ledger.AppendEvent(actx, ev)
}

// DecodeRecheckBody reads the route's body: {"findings": [...]}, nothing else, each finding exactly in the scan's
// shape (unknown fields refused). A malformed body is a 400 RequestError.
func DecodeRecheckBody(body []byte) ([]client.Finding, error) {
	var in struct {
		Findings *[]client.Finding `json:"findings"`
	}
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&in); err != nil || in.Findings == nil {
		return nil, &RequestError{Status: 400, Msg: `the body must be {"findings": [...]}: the findings exactly as ` +
			`POST /revenue-recovery/scan returned them for this client`}
	}
	if dec.More() {
		return nil, &RequestError{Status: 400, Msg: "the body must hold one JSON object"}
	}
	return *in.Findings, nil
}
