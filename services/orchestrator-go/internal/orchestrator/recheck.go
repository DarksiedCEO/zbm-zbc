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
// snapshot): running the step again on the same snapshot replays every result. Each run is recorded on the ledger,
// department revenue_recovery, with deterministic ids under its own run id:
//
//	rrk.<run_id>.started              rr_recheck_run_started    subject = client_id
//	rrk.<run_id>.i.<plan_id>          rr_recheck_run_item       subject = plan_id   (one per applied fix)
//	rrk.<run_id>.completed            rr_recheck_run_completed  subject = client_id (payload: manifest hash)
//	rrk.<run_id>.aborted              rr_recheck_run_aborted    best effort, when a run fails after it started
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
	recheckSummaryVersion     = "rrk1"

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
}

// RunRecheck re-checks every fix applied for req.ClientID (see the package comment above for every source).
// Refused before anything is read or written: a malformed tenant or finding, a store with no fresh snapshot, a ledger
// whose chain does not verify. A detection-py or ledger failure that is not a closed-code refusal stops the run
// (recorded aborted); a closed-code refusal of one re-check is that item's outcome and the run goes on.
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
	plans, recorded, err := o.appliedFixes(ctx, in.tenant)
	if err != nil {
		return nil, stepErr("ledger entries", err)
	}
	in.recorded = recorded
	runID, err := o.newScanID()
	if err != nil {
		return nil, stepErr("re-check run id", err)
	}
	res := &RecheckRunResult{RunID: runID, ClientID: in.tenant, SnapshotID: snap.SnapshotID,
		SnapshotTakenAt: snap.TakenAt, AppliedFixes: len(plans), Items: []RecheckItem{}}
	w := &runWriter{o: o, res: res}
	if err := w.write(ctx, recheckStartedEvent(runID, in.tenant, snap, plans)); err != nil {
		o.abortRecheck(ctx, runID, in.tenant, "ledger append re-check started", err)
		return nil, stepErr("ledger append re-check started", err)
	}
	manifest := make([][3]string, 0, len(plans))
	for _, pid := range plans {
		item, err := o.recheckOne(ctx, in, pid)
		if err != nil {
			o.abortRecheck(ctx, runID, in.tenant, "re-check of "+pid, err)
			return nil, stepErr("re-check of "+pid, err)
		}
		ev, err := recheckItemEvent(runID, item)
		if err == nil {
			err = w.write(ctx, ev)
		}
		if err != nil {
			o.abortRecheck(ctx, runID, in.tenant, "ledger append for "+pid, err)
			return nil, stepErr("ledger append for "+pid, err)
		}
		manifest = append(manifest, [3]string{ev.EventID, ev.PayloadSHA256, ev.Summary})
		res.Items = append(res.Items, item)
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

// appliedFixes reads the ledger once: the plan ids of the tenant's applied-by-a-person records (ledger order,
// each once), and, for every finding of every COUNTED scan of the tenant, the payload hashes recorded for it.
func (o *Orchestrator) appliedFixes(ctx context.Context, tenant string) ([]string, map[string]map[string]bool, error) {
	fold := &ledgerFold{scans: map[string]*scanEvents{}, legacyRows: []client.LegacyFindingEntry{}}
	plans := []string{}
	seen := map[string]bool{}
	err := o.entryPages(ctx, func(p *client.LedgerEntriesPage) {
		fold.add(p)
		for _, ev := range p.Events {
			if ev.Department != fixDepartment || ev.EventType != fixAppliedEventType || ev.SubjectID != tenant {
				continue
			}
			m := appliedEventIDRE.FindStringSubmatch(ev.EventID)
			if m != nil && !seen[m[1]] {
				seen[m[1]] = true
				plans = append(plans, m[1])
			}
		}
	})
	if err != nil {
		return nil, nil, err
	}
	recorded := map[string]map[string]bool{}
	for _, id := range fold.order {
		s := fold.scans[id]
		sum, _, reason, _ := s.validate()
		if reason != "" || sum.ClientID != tenant {
			continue
		}
		for _, ev := range s.findings {
			if recorded[ev.SubjectID] == nil {
				recorded[ev.SubjectID] = map[string]bool{}
			}
			recorded[ev.SubjectID][ev.PayloadSHA256] = true
		}
	}
	return plans, recorded, nil
}

// recheckOne decides one applied fix's outcome. An error is a failure that stops the run (detection-py unreachable,
// a non-refusal status, an answer out of contract); a closed-code refusal is the item's outcome.
func (o *Orchestrator) recheckOne(ctx context.Context, in *recheckInputs, planID string) (RecheckItem, error) {
	item := RecheckItem{FixID: planID, Outcome: RecheckOutcomeSkipped}
	v, err := o.detection.FixPlan(ctx, in.tenant, planID)
	var ref *client.RRRefusal
	switch {
	case errors.As(err, &ref):
		item.Reason, item.Code = SkipFixPlanRefused, ref.Code
		return item, nil
	case errors.Is(err, client.ErrBadFixPlan):
		item.Reason = SkipFixPlanOutOfContract
		return item, nil
	case err != nil:
		return item, err
	}
	item.FindingID = v.Plan.FindingID
	switch {
	case v.Plan.Kind != "fix":
		item.Reason = SkipNotAFixPlan
		return item, nil
	case v.State == "undone":
		item.Reason = SkipFixUndone
		return item, nil
	case v.State != "applied" || v.RecheckFix == nil:
		item.Reason = SkipFixNotApplied
		return item, nil
	}
	f, ok := in.findings[item.FindingID]
	if !ok {
		item.Reason = SkipFindingNotSupplied
		return item, nil
	}
	payload, err := json.Marshal(f)
	if err != nil || !in.recorded[f.FindingID][sha256Hex(payload)] {
		item.Reason = SkipFindingNotOnTheLedger
		return item, nil
	}
	r, err := o.detection.Recheck(ctx, client.RecheckRequest{ClientID: in.tenant, Finding: f, Fix: v.RecheckFixRaw,
		Snapshot: in.snap, FixID: planID})
	if errors.As(err, &ref) {
		item.Outcome, item.Reason, item.Code = RecheckOutcomeRefused, "recheck_refused", ref.Code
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

// recheckItemEvent: payload hash of the item as answered (detection-py's result included); summary
//
//	rrk1 fix=<plan_id> finding=<finding_id|-> o=<outcome> s=<status|-> r=<reason|-> c=<code|->
//
// at most 4+51+54+12+15+67+67+6 = 276 characters (every value's charset excludes space).
func recheckItemEvent(runID string, it RecheckItem) (client.EventInput, error) {
	payload, err := json.Marshal(it)
	if err != nil {
		return client.EventInput{}, fmt.Errorf("marshal re-check item %s: %w", it.FixID, err)
	}
	s := strings.Join([]string{recheckSummaryVersion, "fix=" + it.FixID, "finding=" + dashIfEmpty(it.FindingID),
		"o=" + it.Outcome, "s=" + dashIfEmpty(it.Status), "r=" + dashIfEmpty(it.Reason), "c=" + dashIfEmpty(it.Code)}, " ")
	if len(s) > maxSummaryChars {
		return client.EventInput{}, fmt.Errorf("re-check item %s: ledger summary is %d characters (max %d)",
			it.FixID, len(s), maxSummaryChars)
	}
	return client.EventInput{
		EventID: recheckEventID(runID, "i."+it.FixID), Department: ledgerDepartment, EventType: eventTypeRecheckItem,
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
