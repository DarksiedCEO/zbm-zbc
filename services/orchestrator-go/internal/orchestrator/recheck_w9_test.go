package orchestrator

// Lane W wiring-9 (Dec 12 2026) rule tests for the phase-3 rotation redesign (AEGIS red team at 15b52342: STRUCTURAL).
// Fairness keeps no per-attempt state: the start order of a run's phase-3 re-sends is a pure function of the set's
// size S, the number of this tenant's earlier runs on the ledger (their rrk.<run>.started events, already written
// before this round) and this run's own random run id:
//
//	positions 0..h-1      the deterministic window: S-positions d, d+1, ... (cyclic), d = (priorRuns x h) mod S
//	positions h..2h-1     the random window: from r = sha256("rrk-rot\n" + run_id)[:8] mod S, cyclic, skipping placed
//	the rest              cyclic from d+h, skipping placed
//
// h = recheckVerifyWorkers/2 = 4, so the first 2h = 8 positions are the 8 workers' first starts. End-to-end rules are in
// cmd/orchestrator/w9_rotation_rules_test.go.

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"slices"
	"strings"
	"testing"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
)

// R05 successor: the order is pinned exactly, ledger order breaking every tie (cyclic S-positions), so any change to
// the windows, the walk or the tiebreak fails here. Expected values worked by hand from the rule above.
func TestW9_StartOrderPinned(t *testing.T) {
	cases := []struct {
		s, prior int
		run      string
		want     []int
	}{
		{0, 0, strings.Repeat("1", 32), []int{}},
		{1, 9, strings.Repeat("1", 32), []int{0}},
		{3, 5, strings.Repeat("a", 32), []int{2, 0, 1}},                                   // d = 20 mod 3
		{10, 0, strings.Repeat("1", 32), []int{0, 1, 2, 3, 7, 8, 9, 4, 5, 6}},             // r = 7
		{10, 3, "0123456789abcdef0123456789abcdef", []int{2, 3, 4, 5, 1, 6, 7, 8, 9, 0}},  // d = 2, r = 1
		{13, 1, strings.Repeat("a", 32), []int{4, 5, 6, 7, 8, 9, 10, 11, 12, 0, 1, 2, 3}}, // d = 4, r = 4
		{20, 2, strings.Repeat("1", 32), []int{8, 9, 10, 11, 17, 18, 19, 0, 12, 13, 14, 15, 16, 1, 2, 3, 4, 5, 6, 7}},
	}
	for _, c := range cases {
		if got := resendStartOrder(c.s, c.prior, c.run); !slices.Equal(got, c.want) {
			t.Errorf("resendStartOrder(%d, %d, %s) = %v, want %v", c.s, c.prior, c.run[:4], got, c.want)
		}
	}
}

// The random offset is exactly sha256("rrk-rot\n" + run_id)[:8], big-endian, mod S: unforgeable by a ledger writer
// (the run id is drawn by this process after the ledger read) and within 2^-50 of uniform for S <= 1,000.
func TestW9_RotationOffsetIsTheRunIDsHash(t *testing.T) {
	spec := func(run string, s int) int {
		h := sha256.Sum256([]byte("rrk-rot\n" + run))
		return int(binary.BigEndian.Uint64(h[:8]) % uint64(s))
	}
	if got := rotationOffset(strings.Repeat("1", 32), 10); got != 7 {
		t.Fatalf("rotationOffset(1..1, 10) = %d, want 7", got)
	}
	if got := rotationOffset("0123456789abcdef0123456789abcdef", 13); got != 5 {
		t.Fatalf("rotationOffset(0123.., 13) = %d, want 5", got)
	}
	hit := map[int]bool{}
	for i := 0; i < 2000; i++ {
		run := fmt.Sprintf("%032x", i*7919)
		for _, s := range []int{1, 2, 7, 60, 1000} {
			if got := rotationOffset(run, s); got != spec(run, s) {
				t.Fatalf("rotationOffset(%s, %d) = %d, want %d", run, s, got, spec(run, s))
			}
		}
		hit[rotationOffset(run, 7)] = true
	}
	if len(hit) != 7 {
		t.Fatalf("offsets mod 7 over 2000 run ids hit %d residues", len(hit))
	}
}

// Every order is a permutation of 0..S-1 whose first min(h, S) positions are the deterministic window and whose next
// positions are the random window's walk.
func TestW9_StartOrderShape(t *testing.T) {
	h := resendWindow
	if h != 4 || 2*h != recheckVerifyWorkers {
		t.Fatalf("window %d with %d workers: the two windows must be the workers' first starts", h, recheckVerifyWorkers)
	}
	for s := 0; s <= 64; s++ {
		for d := 0; d < max(s, 1); d++ {
			for r := 0; r < max(s, 1); r++ {
				o := resendStartOrderAt(s, d, r)
				seen := make([]bool, s)
				for _, p := range o {
					if p < 0 || p >= s || seen[p] {
						t.Fatalf("S=%d d=%d r=%d: %v is not a permutation", s, d, r, o)
					}
					seen[p] = true
				}
				if len(o) != s {
					t.Fatalf("S=%d d=%d r=%d: %d positions", s, d, r, len(o))
				}
				for k := 0; k < min(h, s); k++ {
					if o[k] != (d+k)%s {
						t.Fatalf("S=%d d=%d r=%d: position %d is %d, want the window's %d", s, d, r, k, o[k], (d+k)%s)
					}
				}
			}
		}
	}
}

// The deterministic bound (property): for a fixed set of S fixes and consecutive prior-run counts (no forged run
// starts), every fix is in some run's deterministic window within ceil(S/h) runs, from any starting count.
func TestW9_DeterministicWindowCoversEveryFixWithinCeilSOverH(t *testing.T) {
	h := resendWindow
	for s := 1; s <= 200; s++ {
		bound := (s + h - 1) / h
		for _, p0 := range []int{0, 1, 2, 7, s, 3*s + 1, 1 << 20} {
			covered := make([]bool, s)
			for k := 0; k < bound; k++ {
				for _, p := range resendStartOrder(s, p0+k, "")[:min(h, s)] {
					covered[p] = true
				}
			}
			for f, ok := range covered {
				if !ok {
					t.Fatalf("S=%d from prior %d: fix %d not in a deterministic window within %d runs", s, p0, f, bound)
				}
			}
		}
	}
}

// The unforgeable bound (property, exhaustive over the random offset): whatever the prior-run count says (forged run
// starts can set d to anything), every fix is among the first 2h starts for at least min(h, S) of the S equally likely
// random offsets, so in each run independently with probability >= h/S.
func TestW9_RandomWindowBoundsForgedCounts(t *testing.T) {
	h := resendWindow
	for s := 1; s <= 80; s++ {
		for d := 0; d < s; d++ {
			hits := make([]int, s)
			for r := 0; r < s; r++ {
				for _, p := range resendStartOrderAt(s, d, r)[:min(2*h, s)] {
					hits[p]++
				}
			}
			for f, n := range hits {
				if n < min(h, s) {
					t.Fatalf("S=%d d=%d: fix %d among the first %d starts for %d of %d offsets, want >= %d", s, d, f,
						2*h, n, s, min(h, s))
				}
			}
		}
	}
}

// A persistently failing fix (R5) holds no state: the order never depends on outcomes, so the failing fix moves with
// the rotation, and (writes skip failures, settlePhase3) every other fix is started in its deterministic window and
// its answer written within ceil(S/h) runs. Simulated with the writer's rule: fixes started = the first 2h, a failure
// halts further starts.
func TestW9_FailingFixIsNotPinned(t *testing.T) {
	h := resendWindow
	for s := 2; s <= 60; s++ {
		bound := (s + h - 1) / h
		for g := 0; g < s; g++ {
			written := make([]bool, s)
			firstAt := map[int]bool{}
			for k := 0; k < bound; k++ {
				o := resendStartOrder(s, k, fmt.Sprintf("%032x", k))
				firstAt[o[0]] = true
				sends := make([]resendResult, s)
				for i := range sends {
					sends[i].stopped = true
				}
				for _, p := range o[:min(2*h, s)] { // the first wave starts before any answer is back
					sends[p] = resendResult{item: RecheckItem{FixID: fmt.Sprint(p)}}
				}
				gStarted := !sends[g].stopped
				if gStarted {
					sends[g] = resendResult{err: errors.New("boom")}
				}
				w, fail, halted := settlePhase3(sends, o)
				if (gStarted && fail != g) || (!gStarted && fail != -1) || (s > 2*h || gStarted) && !halted {
					t.Fatalf("S=%d g=%d started=%v: fail %d halted %v", s, g, gStarted, fail, halted)
				}
				for _, p := range w {
					written[p] = true
				}
			}
			for f := range written {
				if f != g && !written[f] {
					t.Fatalf("S=%d failing %d: fix %d never written within %d runs", s, g, f, bound)
				}
			}
			if s > h && len(firstAt) == 1 && firstAt[g] {
				t.Fatalf("S=%d: the failing fix %d starts first on every run", s, g)
			}
		}
	}
}

// settlePhase3 (exhaustive over every state of up to 5 re-sends and every start order): every answer is written, in
// start order, and nothing else (no outcome without detection-py's answer); the named failure is the first in ledger
// order among failures that happened while the run's context was live; a cut (context done) is never named; any
// failure, cut or unsent re-send halts the run.
func TestW9_SettlePhase3Rules(t *testing.T) {
	states := []resendResult{
		{item: RecheckItem{Outcome: RecheckOutcomeRechecked}},
		{item: RecheckItem{Outcome: RecheckOutcomeRefused}},
		{err: errors.New("boom")},
		{err: context.Canceled, cut: true},
		{stopped: true},
	}
	var perms func([]int, int, func([]int))
	perms = func(a []int, k int, fn func([]int)) {
		if k == len(a) {
			fn(a)
			return
		}
		for i := k; i < len(a); i++ {
			a[k], a[i] = a[i], a[k]
			perms(a, k+1, fn)
			a[k], a[i] = a[i], a[k]
		}
	}
	checked := 0
	for n := 0; n <= 5; n++ {
		total := 1
		for i := 0; i < n; i++ {
			total *= len(states)
		}
		for code := 0; code < total; code++ {
			sends := make([]resendResult, n)
			c := code
			for i := range sends {
				sends[i] = states[c%len(states)]
				c /= len(states)
			}
			base := make([]int, n)
			for i := range base {
				base[i] = i
			}
			perms(base, 0, func(order []int) {
				checked++
				w, fail, halted := settlePhase3(sends, order)
				var want []int
				wantFail, wantHalt := -1, false
				for _, p := range order {
					if !sends[p].stopped && sends[p].err == nil {
						want = append(want, p)
					}
				}
				for p, x := range sends {
					if x.err != nil && !x.cut && !x.stopped && wantFail < 0 {
						wantFail = p
					}
					wantHalt = wantHalt || x.stopped || x.err != nil
				}
				if !slices.Equal(w, want) || fail != wantFail || halted != wantHalt {
					t.Fatalf("sends %+v order %v: write %v fail %d halted %v; want %v %d %v", sends, order, w, fail,
						halted, want, wantFail, wantHalt)
				}
			})
		}
	}
	if checked < 300000 {
		t.Fatalf("only %d cases checked", checked)
	}
}

// The ledger read counts this tenant's earlier runs: distinct rrk.<32 hex>.started events of type rr_recheck_run_started,
// department revenue_recovery, subject the tenant. Another tenant's runs, other departments or types, malformed ids
// and old rrk.r.* refused re-send counts (round 8, removed) do not count, and old counts change nothing else either.
func TestW9_LedgerReadCountsThisTenantsRunsAndIgnoresOldCounts(t *testing.T) {
	c := &chain{}
	started := func(run, tenant string) client.EventInput {
		return recheckStartedEvent(run, tenant, &client.RecheckSnapshot{SnapshotID: w5Snap, TakenAt: "t"}, nil)
	}
	c.event(started(strings.Repeat("1", 32), w5Tenant))
	c.event(started(strings.Repeat("2", 32), w5Tenant))
	c.event(started(strings.Repeat("2", 32), w5Tenant)) // the same run twice counts once
	c.event(started(strings.Repeat("3", 32), w5Tenant))
	c.event(started(strings.Repeat("4", 32), "other-tenant"))
	odd := started(strings.Repeat("5", 32), w5Tenant)
	odd.Department = "seo"
	c.event(odd)
	odd = started(strings.Repeat("6", 32), w5Tenant)
	odd.EventType = eventTypeRecheckCompleted
	c.event(odd)
	for _, id := range []string{"rrk.XYZ.started", "rrk." + strings.Repeat("A", 32) + ".started",
		"rrk." + strings.Repeat("7", 31) + ".started", "rrk.r." + strings.Repeat("8", 40) + "." + strings.Repeat("8", 32),
		"rrk." + strings.Repeat("9", 32) + ".started.x"} {
		ev := started(strings.Repeat("9", 32), w5Tenant)
		ev.EventID = id
		c.event(ev)
	}
	for i := 0; i < 30; i++ { // round 8's exact count events, valid and forged run ids alike
		run := fmt.Sprintf("never-ran-%d", i)
		if i%2 == 0 {
			run = fmt.Sprintf("%032x", i)
		}
		payload := fmt.Sprintf(`{"client_id":%q,"snapshot_id":%q,"fix_id":%q,"run_id":%q,"code":"RECHECK_IN_PROGRESS"}`,
			w5Tenant, w5Snap, w5Plan, run)
		c.event(client.EventInput{EventID: "rrk.r." + itemKey(w5Tenant, w5Plan, w5Snap) + "." + run,
			Department: ledgerDepartment, EventType: "rr_recheck_resend_refused", Actor: ledgerActor, SubjectID: w5Plan,
			PayloadSHA256: sha256Hex([]byte(payload)),
			Summary:       "rrk1 resend_refused fix=" + w5Plan + " run=" + run + " c=RECHECK_IN_PROGRESS"})
	}
	fl := &fakeLedger{entries: c.json(t)}
	o := New(failingDetection(t).URL, "d", fl.server(t).URL, "l")
	v, err := o.readRecheckLedger(context.Background(), w5Tenant, w5Snap, len(c.entries))
	if err != nil {
		t.Fatal(err)
	}
	if v.priorRuns != 3 {
		t.Fatalf("prior runs %d, want 3 (this tenant's distinct, well-formed started events)", v.priorRuns)
	}
	if len(v.done) != 0 || len(v.plans) != 0 {
		t.Fatalf("old counts were read as outcomes or plans: done %v plans %v", v.done, v.plans)
	}
}
