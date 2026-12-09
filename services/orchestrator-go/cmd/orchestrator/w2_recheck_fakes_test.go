package main

// Lane W tester fakes (eng-wiring-2, Dec 9 2026): written from the spec and the real upstream contracts, not from
// the builder's step.
//
//   - w2Ledger behaves like ledger-rust (services/ledger-rust/src/bin/server.rs): GET /ledger/entries with no query
//     returns every entry; with a query it takes only after_seq, limit (1-10,000, default 1,000), department and
//     event_type, each at most once (anything else is 400), filters events by department / event_type, returns
//     entries with seq > after_seq in seq order, at most limit of them (fewer than limit = the end). POST
//     /ledger/events is idempotent on event_id (201 new, 200 identical, 409 different). GET /ledger/verify and GET
//     /ledger/head answer for the whole chain. Faults can be injected per read.
//   - w2Detection behaves like detection-py for the routes the re-check step may call: POST /stores/snapshot,
//     POST /revenue-recovery/recheck (idempotent on finding_id/fix_id/snapshot_id; replays answer the stored
//     result with Idempotent-Replay: true) and GET /revenue-recovery/fix-plans/{plan_id}?client_id= (the plan view
//     with recheck_fix once applied). Faults can be injected on the re-check route.
//
// Event summaries are exactly the ones services/detection-py/src/rr_fix/service.py writes (department rr_fix,
// actor detection_py, subject the client id, event ids rrx.<plan_id>.<step>).

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

// w2PlanID is a deterministic Lane B plan id ("rrfp1-" + 40 hex, 46 chars).
func w2PlanID(seed string) string {
	sum := sha256.Sum256([]byte("plan\n" + seed))
	return "rrfp1-" + hex.EncodeToString(sum[:])[:40]
}

func w2Hash(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

// ---------------------------------------------------------------------------------------------------------------
// ledger

type w2Ledger struct {
	mu      sync.Mutex
	entries []map[string]any
	byEvent map[string]int
	// reads counts GET /ledger/entries requests; queries keeps their raw query strings.
	reads   int
	queries []string
	writes  []map[string]any // POST /ledger/events bodies, in order (also the 200 replays)
	// down: every request is answered by closing the connection (the ledger is unreachable).
	down bool
	// entriesStatus: answer every GET /ledger/entries with this status (0 = normal).
	entriesStatus int
	// truncateRead: the n-th GET /ledger/entries (1-based) sends a cut-off body (a partial page).
	truncateRead int
	// failReadFrom: the n-th and every later GET /ledger/entries answers 500 (a later page is lost).
	failReadFrom int
	// overrideBody: raw body for every GET /ledger/entries (malformed shapes).
	overrideBody string
	// failEventPrefix / failEventAfter: POST /ledger/events of an event id with this prefix answers 500 (nothing
	// committed) once failEventAfter such events have been committed.
	failEventPrefix string
	failEventAfter  int
	failEventSeen   int
	// beforeRead, if set, runs (under the lock) before the next GET /ledger/entries is served, then is cleared: a
	// writer appending between the caller's /ledger/verify and its entries read.
	beforeRead func(l *w2Ledger)
	// hideDept: a caller-scoped read (ledger-rust F-4 read_departments without it): GET /ledger/entries leaves this
	// department's events out, while /ledger/head and /ledger/verify still count the whole chain.
	hideDept string
}

func newW2Ledger() *w2Ledger { return &w2Ledger{byEvent: map[string]int{}} }

func (l *w2Ledger) push(e map[string]any) {
	seq := len(l.entries)
	prev := strings.Repeat("0", 64)
	if seq > 0 {
		prev = l.entries[seq-1]["hash"].(string)
	}
	e["kind"], e["seq"], e["prev_hash"] = "event", seq, prev
	if _, ok := e["recorded_at"]; !ok {
		e["recorded_at"] = "2026-12-08T10:00:00Z"
	}
	e["hash"] = w2Hash(fmt.Sprintf("%d|%s|%v|%v", seq, prev, e["event_id"], e["summary"]))
	l.entries = append(l.entries, e)
	if id, ok := e["event_id"].(string); ok {
		l.byEvent[id] = seq
	}
}

// event appends one event entry as a writer would have recorded it.
func (l *w2Ledger) event(dept, etype, subject, eventID, summary string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.push(map[string]any{
		"event_id": eventID, "department": dept, "event_type": etype, "actor": "detection_py",
		"subject_id": subject, "payload_sha256": w2Hash(eventID), "summary": summary,
	})
}

// fixApplied records Lane B's whole lifecycle of one fix plan for finding fid, applied by a person.
func (l *w2Ledger) fixApplied(client, plan, fid string) {
	l.fixApproved(client, plan, fid)
	l.event("rr_fix", "rr_fix_plan_applied_by_human", client, "rrx."+plan+".applied",
		fmt.Sprintf("rrx1 applied by human client=%s plan=%s kind=fix by=op-7 at=2026-12-08T11:00:00Z steps=1",
			client, plan))
}

// fixApproved records a fix plan created and approved, not (yet) applied.
func (l *w2Ledger) fixApproved(client, plan, fid string) {
	l.event("rr_fix", "rr_fix_plan_created", client, "rrx."+plan+".created",
		fmt.Sprintf("rrx1 fix planned client=%s plan=%s finding=%s case=BSF-2 steps=1 open_decisions=0 executes=0",
			client, plan, fid))
	l.event("rr_fix", "rr_fix_plan_approved", client, "rrx."+plan+".approved.1",
		fmt.Sprintf("rrx1 approved client=%s plan=%s approver=op-1 at=2026-12-08T10:30:00Z", client, plan))
}

// voided records that the plan's approval was voided by a newer plan.
func (l *w2Ledger) voided(client, plan, by string) {
	l.event("rr_fix", "rr_fix_approval_voided", client, "rrx."+plan+".voided.1",
		fmt.Sprintf("rrx1 approval voided client=%s plan=%s by=%s", client, plan, by))
}

// undoApplied records an undo plan of fix plan `plan` (finding fid) planned, approved and applied by a person.
func (l *w2Ledger) undoApplied(client, plan, fid string) {
	undo := w2PlanID("undo-of-" + plan)
	l.event("rr_fix", "rr_fix_undo_planned", client, "rrx."+undo+".created",
		fmt.Sprintf("rrx1 undo planned client=%s plan=%s finding=%s case=BSF-2 steps=1 open_decisions=0 executes=0",
			client, undo, fid))
	l.event("rr_fix", "rr_fix_plan_approved", client, "rrx."+undo+".approved.1",
		fmt.Sprintf("rrx1 approved client=%s plan=%s approver=op-1 at=2026-12-08T12:00:00Z", client, undo))
	l.event("rr_fix", "rr_fix_plan_applied_by_human", client, "rrx."+undo+".applied",
		fmt.Sprintf("rrx1 applied by human client=%s plan=%s kind=undo by=op-7 at=2026-12-08T12:30:00Z steps=1",
			client, undo))
}

func (l *w2Ledger) recordedWrites() []map[string]any {
	l.mu.Lock()
	defer l.mu.Unlock()
	return append([]map[string]any(nil), l.writes...)
}

func (l *w2Ledger) entryCount() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return len(l.entries)
}

func w2ParseQuery(raw string) (after int, hasAfter bool, limit int, dept, etype string, err error) {
	limit = 1000
	seen := map[string]bool{}
	for _, pair := range strings.Split(raw, "&") {
		k, v, ok := strings.Cut(pair, "=")
		if !ok {
			return 0, false, 0, "", "", fmt.Errorf("query parameter %q has no value", pair)
		}
		if seen[k] {
			return 0, false, 0, "", "", fmt.Errorf("query parameter %q given twice", k)
		}
		seen[k] = true
		switch k {
		case "after_seq":
			n, e := strconv.Atoi(v)
			if e != nil || n < 0 {
				return 0, false, 0, "", "", fmt.Errorf("after_seq must be a non-negative integer")
			}
			after, hasAfter = n, true
		case "limit":
			n, e := strconv.Atoi(v)
			if e != nil || n < 1 || n > 10000 {
				return 0, false, 0, "", "", fmt.Errorf("limit must be 1-10000")
			}
			limit = n
		case "department":
			dept = v
		case "event_type":
			etype = v
		default:
			return 0, false, 0, "", "", fmt.Errorf("unknown query parameter %q", k)
		}
	}
	return after, hasAfter, limit, dept, etype, nil
}

func (l *w2Ledger) server(t *testing.T) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		l.mu.Lock()
		defer l.mu.Unlock()
		if l.down {
			if hj, ok := w.(http.Hijacker); ok {
				c, _, _ := hj.Hijack()
				_ = c.Close()
				return
			}
		}
		w.Header().Set("Content-Type", "application/json")
		switch {
		case r.Method == http.MethodGet && r.URL.Path == "/ledger/verify":
			_, _ = fmt.Fprintf(w, `{"valid":true,"entries":%d}`, len(l.entries))
		case r.Method == http.MethodGet && r.URL.Path == "/ledger/head":
			if len(l.entries) == 0 {
				_, _ = fmt.Fprintf(w, `{"entries":0,"head_seq":null,"head_hash":"%s"}`, strings.Repeat("0", 64))
				return
			}
			_, _ = fmt.Fprintf(w, `{"entries":%d,"head_seq":%d,"head_hash":"%s"}`, len(l.entries), len(l.entries)-1,
				l.entries[len(l.entries)-1]["hash"])
		case r.Method == http.MethodGet && r.URL.Path == "/ledger/entries":
			l.entriesRead(w, r)
		case r.Method == http.MethodPost && r.URL.Path == "/ledger/events":
			l.appendEvent(w, r)
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	t.Cleanup(srv.Close)
	return srv
}

func (l *w2Ledger) entriesRead(w http.ResponseWriter, r *http.Request) {
	if f := l.beforeRead; f != nil {
		l.beforeRead = nil
		f(l)
	}
	l.reads++
	l.queries = append(l.queries, r.URL.RawQuery)
	n := l.reads
	if l.entriesStatus != 0 {
		w.WriteHeader(l.entriesStatus)
		_, _ = w.Write([]byte(`{"error":"injected"}`))
		return
	}
	if l.failReadFrom > 0 && n >= l.failReadFrom {
		w.WriteHeader(http.StatusInternalServerError)
		_, _ = w.Write([]byte(`{"error":"injected: page lost"}`))
		return
	}
	if l.overrideBody != "" {
		_, _ = w.Write([]byte(l.overrideBody))
		return
	}
	sel := l.entries
	if l.hideDept != "" {
		sel = []map[string]any{}
		for _, e := range l.entries {
			if e["department"] != l.hideDept {
				sel = append(sel, e)
			}
		}
	}
	if r.URL.RawQuery != "" {
		after, hasAfter, limit, dept, etype, err := w2ParseQuery(r.URL.RawQuery)
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			_ = json.NewEncoder(w).Encode(map[string]string{"error": err.Error()})
			return
		}
		all := sel
		sel = []map[string]any{}
		for _, e := range all {
			if hasAfter && e["seq"].(int) <= after {
				continue
			}
			if dept != "" && e["department"] != dept {
				continue
			}
			if etype != "" && e["event_type"] != etype {
				continue
			}
			sel = append(sel, e)
			if len(sel) == limit {
				break
			}
		}
	}
	body, _ := json.Marshal(sel)
	if l.truncateRead == n {
		// The answer is cut off mid-page: declared length, half the bytes, connection closed.
		w.Header().Set("Content-Length", strconv.Itoa(len(body)))
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(body[:len(body)/2])
		if hj, ok := w.(http.Hijacker); ok {
			c, _, err := hj.Hijack()
			if err == nil {
				_ = c.Close()
			}
		}
		return
	}
	_, _ = w.Write(body)
}

func (l *w2Ledger) appendEvent(w http.ResponseWriter, r *http.Request) {
	raw, _ := io.ReadAll(r.Body)
	var body map[string]any
	if err := json.Unmarshal(raw, &body); err != nil {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	l.writes = append(l.writes, body)
	id := fmt.Sprint(body["event_id"])
	if l.failEventPrefix != "" && strings.HasPrefix(id, l.failEventPrefix) {
		if _, dup := l.byEvent[id]; !dup {
			if l.failEventSeen >= l.failEventAfter {
				w.WriteHeader(http.StatusInternalServerError)
				_, _ = w.Write([]byte(`{"error":"injected: not committed"}`))
				return
			}
			l.failEventSeen++
		}
	}
	if i, ok := l.byEvent[id]; ok {
		prior := l.entries[i]
		for _, k := range []string{"department", "event_type", "actor", "subject_id", "payload_sha256", "summary"} {
			if fmt.Sprint(prior[k]) != fmt.Sprint(body[k]) {
				w.WriteHeader(http.StatusConflict)
				_, _ = w.Write([]byte(`{"error":"conflict"}`))
				return
			}
		}
		_, _ = fmt.Fprintf(w, `{"seq":%d,"hash":"h","prev_hash":"p"}`, i)
		return
	}
	l.push(body)
	w.WriteHeader(http.StatusCreated)
	_, _ = fmt.Fprintf(w, `{"seq":%d,"hash":"h","prev_hash":"p"}`, len(l.entries)-1)
}

// ---------------------------------------------------------------------------------------------------------------
// detection-py

type w2RecheckCall struct {
	ClientID   string
	FindingID  string
	FixID      string
	SnapshotID string
	Body       map[string]any
}

type w2Plan struct{ client, finding, kind, state string }

type w2Detection struct {
	mu sync.Mutex
	// snapshots: client -> snapshot id served by POST /stores/snapshot; absent = 409 NOT_CONNECTED.
	snapshots map[string]string
	// plans: plan id -> its client, finding, kind and state (GET /revenue-recovery/fix-plans/{id}); applied and
	// undone fix plans carry recheck_fix (Lane B _applied_view).
	plans map[string]w2Plan
	// findings: finding id -> the full finding as detection-py wrote it.
	findings map[string]map[string]any
	leaks    map[string][]string // client -> finding ids the broken-store-flows agent returns
	reqs     []string
	rechecks []w2RecheckCall
	results  map[string]string // idempotency key -> stored result body
	// recheckStatus: answer every re-check with this status (0 = normal). recheckFailFirst: only the first n.
	recheckStatus    int
	recheckFailFirst int
	// hang: every re-check blocks until the test ends (a detection-py that never answers).
	hang    bool
	hangEnd chan struct{}
	// inFlight / maxInFlight measure concurrency on the re-check route.
	inFlight, maxInFlight int
	// snapshotCalls counts POST /stores/snapshot per client.
	snapshotCalls map[string]int
	// recheckBytes: the total request body bytes the re-check route received.
	recheckBytes int
	// orders: how many orders /stores/snapshot serves. delay: how long each re-check takes to answer.
	orders int
	delay  time.Duration
}

func newW2Detection() *w2Detection {
	return &w2Detection{snapshots: map[string]string{}, plans: map[string]w2Plan{},
		findings: map[string]map[string]any{}, leaks: map[string][]string{}, results: map[string]string{},
		snapshotCalls: map[string]int{},
		hangEnd:       make(chan struct{})}
}

// leak registers a broken-store-flow leak the scan finds for client on menu item eid; returns its finding id.
func (d *w2Detection) leak(client, eid string) string {
	d.mu.Lock()
	defer d.mu.Unlock()
	f := w2Finding(client, eid)
	fid := f["finding_id"].(string)
	d.findings[fid] = f
	d.leaks[client] = append(d.leaks[client], fid)
	return fid
}

// addFix registers a plan the detection-py process holds (Lane B's view): an applied fix plan by default.
func (d *w2Detection) addFix(client, plan, fid string) {
	d.setPlan(plan, w2Plan{client, fid, "fix", "applied"})
}

func (d *w2Detection) setPlan(plan string, p w2Plan) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.plans[plan] = p
}

// w2Finding is a broken-store-flows-v1 finding exactly as detection-py serializes one (derived id).
func w2Finding(client, eid string) map[string]any {
	const agent = "broken-store-flows-v1"
	return map[string]any{
		"finding_id": findingID(client, agent, "menu_item", eid, ""), "client_id": client, "agent_id": agent,
		"leak_category": "broken_store_flow", "entity_type": "menu_item", "entity_id": eid,
		"period_label": nil, "customer_id": "not-collected", "cause_certainty": "named",
		"cause_description": "menu links to a draft product", "recoverable_value": nil, "evidence_class": "UNKNOWN",
		"methodology_id": "bsf_v1", "methodology": "catalog link check", "detected_at": "2026-12-08T09:00:00Z",
	}
}

func (d *w2Detection) calls() []w2RecheckCall {
	d.mu.Lock()
	defer d.mu.Unlock()
	return append([]w2RecheckCall(nil), d.rechecks...)
}

func (d *w2Detection) requests() []string {
	d.mu.Lock()
	defer d.mu.Unlock()
	return append([]string(nil), d.reqs...)
}

func (d *w2Detection) server(t *testing.T) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		d.mu.Lock()
		d.reqs = append(d.reqs, r.Method+" "+r.URL.Path)
		d.mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		switch {
		case r.Method == http.MethodPost && r.URL.Path == "/stores/snapshot":
			d.snapshot(w, r)
		case r.Method == http.MethodPost && r.URL.Path == "/revenue-recovery/recheck":
			d.recheck(w, r)
		case r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, "/revenue-recovery/fix-plans/"):
			d.plan(w, r)
		case r.Method == http.MethodPost && r.URL.Path == "/agents/broken-store-flows/detect":
			d.bsf(w, r)
		case r.Method == http.MethodPost && strings.HasPrefix(r.URL.Path, "/agents/"):
			_, _ = w.Write([]byte(`{"findings":[]}`))
		default:
			w.WriteHeader(http.StatusNotFound)
			_, _ = w.Write([]byte(`{"detail":"Not Found"}`))
		}
	}))
	t.Cleanup(func() {
		close(d.hangEnd)
		srv.Close()
	})
	return srv
}

func (d *w2Detection) snapshot(w http.ResponseWriter, r *http.Request) {
	var req struct {
		ClientID string `json:"client_id"`
	}
	raw, _ := io.ReadAll(r.Body)
	_ = json.Unmarshal(raw, &req)
	d.mu.Lock()
	d.snapshotCalls[req.ClientID]++
	snap, ok := d.snapshots[req.ClientID]
	d.mu.Unlock()
	if !ok {
		w.WriteHeader(http.StatusConflict)
		_, _ = w.Write([]byte(`{"detail":{"reason":"NOT_CONNECTED","message":"no store connection is registered"}}`))
		return
	}
	d.mu.Lock()
	n := d.orders
	d.mu.Unlock()
	orders := make([]map[string]any, n)
	for i := range orders {
		orders[i] = map[string]any{"order_id": fmt.Sprintf("shopify-order-%d", i), "customer_id": "not-collected",
			"placed_at": "2026-12-01T00:00:00Z", "status": "paid", "line_items": []any{}, "discounts": []any{},
			"affiliate": nil, "source_platform": "shopify", "recovery_attempted": false}
	}
	_ = json.NewEncoder(w).Encode(map[string]any{
		"client_id": req.ClientID, "snapshot_id": snap, "data_source": "shopify", "orders": orders,
		"coverage": map[string]any{"data_source": "shopify", "taken_at": "2026-12-09T08:00:00+00:00",
			"agents": map[string]any{"broken-store-flows-v1": map[string]any{"covered": true, "why": "catalog"}}},
		"catalog": json.RawMessage(catalogJSON),
	})
}

func (d *w2Detection) plan(w http.ResponseWriter, r *http.Request) {
	pid := strings.TrimPrefix(r.URL.Path, "/revenue-recovery/fix-plans/")
	client := r.URL.Query().Get("client_id")
	d.mu.Lock()
	p, ok := d.plans[pid]
	d.mu.Unlock()
	if !ok || p.client != client {
		w.WriteHeader(http.StatusNotFound)
		_, _ = w.Write([]byte(`{"detail":{"code":"PLAN_NOT_FOUND","message":"no such plan for this client"}}`))
		return
	}
	v := map[string]any{
		"plan": map[string]any{"format": "zbm-rr-fix-plan/v1", "plan_id": pid, "client_id": client,
			"finding_id": p.finding, "kind": p.kind, "case": "dead_link_inactive_product", "executes": false},
		"state": p.state, "source_snapshot_id": "snap-000000000000000000000001", "approval": nil,
		"approval_void": false, "voided_approvals": []any{}, "applied": nil, "audit": []any{},
	}
	if p.state == "applied" || p.state == "undone" {
		v["recheck_fix"] = map[string]any{"fix_id": pid, "finding_id": p.finding, "mode": "dry_run",
			"plan_steps": []string{"In the Shopify admin, set product status to ACTIVE."}, "applied_by_human": true,
			"applied_by": "op-7", "applied_at": "2026-12-08T11:00:00+00:00"}
	}
	_ = json.NewEncoder(w).Encode(v)
}

func (d *w2Detection) bsf(w http.ResponseWriter, r *http.Request) {
	var req struct {
		ClientID string `json:"client_id"`
	}
	raw, _ := io.ReadAll(r.Body)
	_ = json.Unmarshal(raw, &req)
	d.mu.Lock()
	out := []map[string]any{}
	for _, fid := range d.leaks[req.ClientID] {
		out = append(out, d.findings[fid])
	}
	d.mu.Unlock()
	_ = json.NewEncoder(w).Encode(map[string]any{"findings": out})
}

func (d *w2Detection) recheck(w http.ResponseWriter, r *http.Request) {
	raw, _ := io.ReadAll(r.Body)
	var body map[string]any
	if err := json.Unmarshal(raw, &body); err != nil {
		w.WriteHeader(http.StatusUnprocessableEntity)
		_, _ = w.Write([]byte(`{"detail":[{"msg":"not a JSON object"}]}`))
		return
	}
	call := w2RecheckCall{Body: body}
	call.ClientID, _ = body["client_id"].(string)
	if f, ok := body["finding"].(map[string]any); ok {
		call.FindingID, _ = f["finding_id"].(string)
	}
	if f, ok := body["fix"].(map[string]any); ok {
		call.FixID, _ = f["fix_id"].(string)
	}
	if s, ok := body["snapshot"].(map[string]any); ok {
		call.SnapshotID, _ = s["snapshot_id"].(string)
	}
	d.mu.Lock()
	d.recheckBytes += len(raw)
	d.rechecks = append(d.rechecks, call)
	n := len(d.rechecks)
	d.inFlight++
	if d.inFlight > d.maxInFlight {
		d.maxInFlight = d.inFlight
	}
	status, hang, delay := d.recheckStatus, d.hang, d.delay
	if d.recheckFailFirst > 0 && n <= d.recheckFailFirst {
		status = http.StatusServiceUnavailable
	}
	d.mu.Unlock()
	defer func() {
		d.mu.Lock()
		d.inFlight--
		d.mu.Unlock()
	}()
	if delay > 0 {
		time.Sleep(delay)
	}
	if hang {
		select {
		case <-d.hangEnd:
		case <-r.Context().Done():
		case <-time.After(30 * time.Second):
		}
		return
	}
	switch status {
	case 0:
	case http.StatusConflict:
		w.WriteHeader(status)
		_, _ = w.Write([]byte(`{"detail":{"code":"RECHECK_IN_PROGRESS",` +
			`"message":"one re-check of a finding runs at a time"}}`))
		return
	case http.StatusUnprocessableEntity:
		w.WriteHeader(status)
		_, _ = w.Write([]byte(`{"detail":[{"type":"value_error","msg":"snapshot.catalog: invalid"}]}`))
		return
	case http.StatusServiceUnavailable:
		w.WriteHeader(status)
		_, _ = w.Write([]byte(`{"detail":{"code":"LEDGER_UNAVAILABLE","message":"injected"}}`))
		return
	default: // an unhandled server error: no closed code
		w.WriteHeader(status)
		_, _ = w.Write([]byte(`Internal Server Error`))
		return
	}
	if call.ClientID == "" || call.FindingID == "" || call.FixID == "" || call.SnapshotID == "" {
		w.WriteHeader(http.StatusUnprocessableEntity)
		_, _ = w.Write([]byte(`{"detail":[{"msg":"client_id, finding, fix and snapshot are required"}]}`))
		return
	}
	if f, _ := body["finding"].(map[string]any); f["client_id"] != call.ClientID {
		w.WriteHeader(http.StatusUnprocessableEntity)
		_, _ = w.Write([]byte(`{"detail":[{"msg":"finding belongs to another client"}]}`))
		return
	}
	key := call.FindingID + "|" + call.FixID + "|" + call.SnapshotID
	d.mu.Lock()
	stored, replay := d.results[key]
	if !replay {
		none := func(c string) map[string]any {
			return map[string]any{"evidence_class": c, "figure": nil, "reason": "no_input_for_this_class"}
		}
		res, _ := json.Marshal(map[string]any{
			"recheck_id": "rrc-" + w2Hash(key)[:32], "agent_id": "rr-recheck-v1", "client_id": call.ClientID,
			"finding_id": call.FindingID, "fix_id": call.FixID, "snapshot_id": call.SnapshotID,
			"detector_id": "broken-store-flows-v1", "leak_category": "broken_store_flow",
			"status": "fixed", "reason": "leak_absent_catalog_read_whole", "recurred_after_snapshot_id": nil,
			"recovered": map[string]any{"OBSERVED": none("OBSERVED"), "ESTIMATED": none("ESTIMATED"),
				"MODELED": none("MODELED"), "UNKNOWN": map[string]any{"evidence_class": "UNKNOWN", "figure": nil,
					"reason":  "no_defensible_figure_in_these_classes",
					"classes": []string{"OBSERVED", "ESTIMATED", "MODELED"}}},
			"note": "Figures of different evidence classes are never added together; there is no total.",
		})
		stored = string(res)
		d.results[key] = stored
	}
	d.mu.Unlock()
	w.Header().Set("Idempotent-Replay", strconv.FormatBool(replay))
	_, _ = w.Write([]byte(stored))
}

// w2Snap is a detection-py snapshot id ("snap-" + 24 hex).
func w2Snap(n int) string { return fmt.Sprintf("snap-%024x", n) }

// w2Q url-escapes one query value.
func w2Q(v string) string { return url.QueryEscape(v) }
