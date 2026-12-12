package main

// Lane W wiring-7 (Dec 11 2026), falcon rules first. Pins for the mutants that survived round 6 and the red team
// at 0f7c1b4, plus the rule for undo parking (rt-gremlin, info):
//   - M02 / M03 (C3, C7): after a phase-3 re-send fails, no further re-send starts (halt.Load / halt.Store).
//   - X39 (C2): a ledger write that fails records the run's abort, naming the fix.
//   - X03 (C5): fixes recorded not_a_fix_plan by earlier runs are counted in the 503 text's "had an outcome
//     recorded by earlier runs".
//   - Undo parking: ONE detection-py answer of kind "undo" for a plan the ledger records as an applied FIX is not
//     final: it is recorded fix_plan_out_of_contract (decided again on the next run), like every other hostile kind,
//     so a later kind=fix answer un-parks the fix. Only an undo the ledger's own applied record also calls an undo
//     (kind=undo) is final.
// Fake data only, loopback only.

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/orchestrator"
)

func w7FixIDOf(r *http.Request) string {
	raw, _ := io.ReadAll(r.Body)
	r.Body = io.NopCloser(bytes.NewReader(raw))
	var b struct {
		Fix struct {
			FixID string `json:"fix_id"`
		} `json:"fix"`
	}
	_ = json.Unmarshal(raw, &b)
	return b.Fix.FixID
}

// M02, M03 (edited in wiring-9 for the new write rule): a phase-3 re-send that fails (500, no closed code) halts the
// pool. The first wave (at most 8 calls, started before the orchestrator has the failure's answer) finishes, but no
// worker starts another re-send once it is back: no call arrives later than 300 ms after the failure was answered
// (every other re-send takes 600 ms) and the calls stay within the pool's 8. The run names the failed fix; every
// answer received is recorded (the 7 slow ones), the failed fix is not.
func TestW7_NoResendStartsAfterAFailedResend(t *testing.T) {
	const nFix = 20
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", nFix)
	rig.det.mu.Lock()
	rig.det.recheckStatus = http.StatusConflict // run 1: every re-check refused (closed code): all go to phase 3
	rig.det.mu.Unlock()
	rig.mustRun(t, acme, "refused run")
	rig.det.mu.Lock()
	rig.det.recheckStatus = 0
	rig.det.mu.Unlock()
	items := rig.count("rr_recheck_run_item")
	var mu sync.Mutex
	var failedAt time.Time
	var failed string
	var calls, after atomic.Int64
	rig.setDet(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodPost || r.URL.Path != "/revenue-recovery/recheck" {
			return false
		}
		calls.Add(1)
		fix := w7FixIDOf(r)
		mu.Lock()
		if !failedAt.IsZero() && time.Since(failedAt) > 300*time.Millisecond {
			after.Add(1)
		}
		first := failed == ""
		if first {
			failed = fix
		}
		mu.Unlock()
		if first { // the first re-send to arrive fails at once, not a refusal
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusInternalServerError)
			_, _ = w.Write([]byte(`{"detail":"boom"}`))
			mu.Lock()
			failedAt = time.Now()
			mu.Unlock()
			return true
		}
		time.Sleep(600 * time.Millisecond) // every other re-send is slow: its worker sees the failure when it is back
		return false
	})
	_, err := rig.run(context.Background(), t, acme)
	if msg := orchestrator.PublicMessage(err); err == nil || !strings.Contains(msg, "re-check of "+failed) {
		t.Fatalf("answer %v (%q), want the failed re-check of %s", err, msg, failed)
	}
	if after.Load() != 0 || calls.Load() > 8 {
		t.Errorf("re-sends started more than 300 ms after the failure %d (want 0), in all %d (want <= 8, the pool)", after.Load(),
			calls.Load())
	}
	if n := rig.count("rr_recheck_run_item") - items; int64(n) != calls.Load()-1 {
		t.Errorf("a run halted by a failed re-send wrote %d items, want %d: every answer received, not the failure", n,
			calls.Load()-1)
	}
	for _, ev := range rig.runEvents()["rr_recheck_run_item"][items:] {
		if ev["subject_id"] == failed {
			t.Errorf("the failed re-send of %s was recorded", failed)
		}
	}
}

// X39: a ledger write of an item that fails (500, the run's context still live) records the run's abort, naming the
// fix whose write failed, and the answer names it too.
func TestW7_AFailedItemWriteRecordsTheAbort(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 2)
	aborted := rig.count("rr_recheck_run_aborted")
	rig.setLed(func(w http.ResponseWriter, r *http.Request) bool {
		if r.Method != http.MethodPost || r.URL.Path != "/ledger/events" {
			return false
		}
		b, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(bytes.NewReader(b))
		if !bytes.Contains(b, []byte(`"rr_recheck_run_item"`)) {
			return false
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusInternalServerError)
		_, _ = w.Write([]byte(`{"detail":"disk full"}`))
		return true
	})
	_, err := rig.run(context.Background(), t, acme)
	if msg := orchestrator.PublicMessage(err); err == nil || !strings.Contains(msg, "ledger append for "+acme.plans[0]) {
		t.Fatalf("answer %v (%q), want the failed ledger append of the first fix", err, msg)
	}
	rig.setLed(nil)
	if n := rig.count("rr_recheck_run_aborted"); n != aborted+1 {
		t.Fatalf("aborted records %d -> %d, want one more", aborted, n)
	}
	if sum := rig.lastSummary("rr_recheck_run_aborted"); !strings.Contains(sum, "ledger append for "+acme.plans[0]) {
		t.Errorf("aborted record %q does not name the failed ledger append", sum)
	}
}

// X03: the 503 deadline text counts fixes an earlier run recorded not_a_fix_plan (phase 0) among the fixes "with an
// outcome recorded by earlier runs on this snapshot".
func TestW7_DeadlineTextCountsUndoPlansRecordedBefore(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 4)
	rig.undo(acme, 0)
	rig.undo(acme, 1)
	res := rig.mustRun(t, acme, "run 1") // 4 fixes + 2 undo plans, every one recorded
	undo := 0
	for _, it := range res.Items {
		if it.Reason == "not_a_fix_plan" {
			undo++
		}
	}
	if len(res.Items) != 6 || undo != 2 {
		t.Fatalf("run 1 items %d (%d not_a_fix_plan), want 6 (2)", len(res.Items), undo)
	}
	rig.addFixes(t, acme, 3)
	rig.det.mu.Lock()
	rig.det.delay = time.Second
	rig.det.mu.Unlock()
	ctx, cancel := context.WithTimeout(context.Background(), 13500*time.Millisecond)
	defer cancel()
	_, err := rig.run(ctx, t, acme)
	decided, total, before, left := w5Stop(t, err)
	if before != 6 || total != 9 || decided < 2 || decided+left != total-4 {
		t.Errorf("stop counts decided=%d total=%d before=%d left=%d, want before=6 (2 of them undo plans), total=9",
			decided, total, before, left)
	}
}

// Undo parking (rule): one detection-py answer of kind "undo" for a plan whose ledger applied record says kind=fix
// is out of contract, not final: the next run reads the plan again and a kind=fix answer is re-checked.
func TestW7_OneUndoAnswerForALedgerFixIsNotFinal(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 2)
	p := acme.plans[0]
	rig.det.setPlan(p, w2Plan{acme.client, acme.fids[0], "undo", "applied"})
	res := rig.mustRun(t, acme, "run 1")
	if it := res.Items[0]; it.FixID != p || it.Outcome != "skipped" || it.Reason != "fix_plan_out_of_contract" {
		t.Fatalf("run 1 item %+v, want skipped fix_plan_out_of_contract (one answer is not final)", it)
	}
	rig.det.setPlan(p, w2Plan{acme.client, acme.fids[0], "fix", "applied"})
	rig.takeGets()
	res = rig.mustRun(t, acme, "run 2")
	read := false
	for _, g := range rig.takeGets() {
		read = read || g == p
	}
	if it := res.Items[0]; !read || it.Outcome != "rechecked" || it.Status != "fixed" {
		t.Errorf("run 2: plan read %v, item %+v; want the plan read again and the fix re-checked fixed", read, it)
	}
}

// Undo parking (rule): a not_a_fix_plan outcome already on the ledger (exact id, hash and summary) for a plan whose
// ledger applied record says kind=fix is not taken as final either: the plan is read again and decided.
func TestW7_RecordedNotAFixPlanForALedgerFixIsReadAgain(t *testing.T) {
	rig := newW5Rig(t)
	acme := rig.tenant(t, "acme", 2)
	p, fid, snap := acme.plans[0], acme.fids[0], w2Snap(1)
	payload, _ := json.Marshal(struct {
		ClientID   string `json:"client_id"`
		SnapshotID string `json:"snapshot_id"`
		FixID      string `json:"fix_id"`
		FindingID  string `json:"finding_id"`
		Outcome    string `json:"outcome"`
		Reason     string `json:"reason"`
		Code       string `json:"code"`
		Status     string `json:"status"`
		RecheckID  string `json:"recheck_id"`
	}{"acme", snap, p, fid, "skipped", "not_a_fix_plan", "", "", ""})
	sum := sha256.Sum256(payload)
	h := hex.EncodeToString(sum[:])
	key := w2Hash("rrk-item\nacme\n" + p + "\n" + snap)[:40]
	rig.led.mu.Lock()
	rig.led.push(map[string]any{"event_id": "rrk.i." + key + "." + h[:16], "department": "revenue_recovery",
		"event_type": "rr_recheck_run_item", "actor": "orchestrator_go", "subject_id": p, "payload_sha256": h,
		"summary": "rrk1 fix=" + p + " finding=" + fid + " o=skipped s=- r=not_a_fix_plan c=-"})
	rig.led.mu.Unlock()
	rig.takeGets()
	res := rig.mustRun(t, acme, "run 1")
	read := false
	for _, g := range rig.takeGets() {
		read = read || g == p
	}
	if it := res.Items[0]; !read || it.Outcome != "rechecked" || it.Status != "fixed" {
		t.Errorf("plan read %v, item %+v; want the ledger fix read again and re-checked fixed", read, it)
	}
}
