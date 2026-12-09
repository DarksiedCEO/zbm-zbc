package client

// Revenue Recovery re-check calls (wiring Lane W, Dec 9 2026; docs/rr/wiring-lane-w.md). Two detection-py routes,
// both existing and both read through this client exactly as their own services define them:
//
//   - GET /revenue-recovery/fix-plans/{plan_id}?client_id=<tenant> (Lane B, rr_fix): one plan with its state and,
//     once a person recorded it applied, `recheck_fix` (Lane C's FixRecord shape).
//   - POST /revenue-recovery/recheck (Lane C, rr_recheck): one finding, one applied fix record, one later snapshot ->
//     fixed / not_fixed / recurred / inconclusive. Idempotent on (finding_id, fix_id, snapshot_id).
//
// Both answer a refusal as {"detail": {"code"|"reason": <CLOSED_CODE>, "message": <fixed text>}}; that is a
// *RRRefusal here. Anything else that is not a 2xx is an *UpstreamError, as for every other call.

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"strings"
)

// RRRefusal is detection-py's closed-code refusal of a fix-plan read or a re-check (rr_fix/errors.py,
// rr_recheck.RecheckError, store_connector/reasons.py). Code and Message come from closed sets on that side; they
// carry no store text.
type RRRefusal struct {
	Status  int
	Code    string
	Message string
}

func (e *RRRefusal) Error() string {
	return fmt.Sprintf("detection-py refused (%d): %s (%s)", e.Status, e.Code, e.Message)
}

var (
	planIDRE        = regexp.MustCompile(`^rrfp1-[0-9a-f]{40}$`)
	rrFindingIDRE   = regexp.MustCompile(`^rrf1-[0-9a-f]{40}$`)
	operatorRefRE   = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$`)
	recheckStatus   = map[string]bool{"fixed": true, "not_fixed": true, "recurred": true, "inconclusive": true}
	recheckReasonRE = regexp.MustCompile(`^[a-z][a-z0-9_]{0,63}$`)
)

// ValidPlanID: Lane B's plan id, "rrfp1-" + 40 lowercase hex (rr_fix/models.py PlanId).
func ValidPlanID(s string) bool { return planIDRE.MatchString(s) }

// FixRecord is Lane C's FixRecord (rr_recheck.FixRecord) as Lane B's `recheck_fix` carries it.
type FixRecord struct {
	FixID          string   `json:"fix_id"`
	FindingID      string   `json:"finding_id"`
	Mode           string   `json:"mode"`
	PlanSteps      []string `json:"plan_steps"`
	AppliedByHuman bool     `json:"applied_by_human"`
	AppliedBy      string   `json:"applied_by"`
	AppliedAt      string   `json:"applied_at"`
}

// FixPlanView is the part of GET /revenue-recovery/fix-plans/{plan_id} the re-check step reads. RecheckFixRaw is
// `recheck_fix` exactly as detection-py sent it (forwarded unchanged to the re-check route; nil when absent).
type FixPlanView struct {
	State string `json:"state"`
	Plan  struct {
		PlanID    string `json:"plan_id"`
		ClientID  string `json:"client_id"`
		FindingID string `json:"finding_id"`
		Kind      string `json:"kind"`
	} `json:"plan"`
	RecheckFixRaw json.RawMessage `json:"recheck_fix"`
	RecheckFix    *FixRecord      `json:"-"`
}

// ErrBadFixPlan: the fix-plan view is not the contract (another plan or tenant, or a recheck_fix out of shape).
var ErrBadFixPlan = fmt.Errorf("detection-py sent a fix plan that is not the contract")

// rrCall makes one call to a Revenue Recovery route and returns the status and body. A transport failure or an
// unreadable body is an *UpstreamError; the status is the caller's to judge.
func (c *DetectionClient) rrCall(ctx context.Context, method, path string, body any) (int, []byte, error) {
	var rd *bytes.Reader
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return 0, nil, fmt.Errorf("marshal request body for %s %s: %w", c.service, path, err)
		}
		rd = bytes.NewReader(b)
	}
	var req *http.Request
	var err error
	if rd != nil {
		req, err = http.NewRequestWithContext(ctx, method, c.baseURL+path, rd)
	} else {
		req, err = http.NewRequestWithContext(ctx, method, c.baseURL+path, nil)
	}
	logPath := strings.SplitN(path, "?", 2)[0]
	if err != nil {
		return 0, nil, c.upstreamErr(UpstreamBadRequest, method, logPath, 0, err.Error())
	}
	if rd != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if c.token != "" {
		req.Header.Set("Authorization", "Bearer "+c.token)
	}
	resp, err := c.httpClient.Do(req)
	if err != nil {
		return 0, nil, c.upstreamErr(UpstreamUnreachable, method, logPath, 0, err.Error())
	}
	defer resp.Body.Close()
	b, err := c.readBody(method, logPath, resp)
	if err != nil {
		return 0, nil, err
	}
	return resp.StatusCode, b, nil
}

// refusalOf reads detection-py's closed-code refusal body, or returns nil when the body is not one.
func refusalOf(status int, body []byte) *RRRefusal {
	var ref struct {
		Detail struct {
			Code    string `json:"code"`
			Reason  string `json:"reason"`
			Message string `json:"message"`
		} `json:"detail"`
	}
	if status < 400 || status >= 600 || json.Unmarshal(body, &ref) != nil {
		return nil
	}
	code := ref.Detail.Code
	if code == "" {
		code = ref.Detail.Reason
	}
	if !reasonCodeRE.MatchString(code) || len(ref.Detail.Message) > 300 {
		return nil
	}
	return &RRRefusal{Status: status, Code: code, Message: ref.Detail.Message}
}

// FixPlan reads one plan of the tenant (GET /revenue-recovery/fix-plans/{plan_id}?client_id=). The view must be the
// plan asked for and the tenant's; a `recheck_fix`, when present, must be that plan's applied, dry-run, human record.
func (c *DetectionClient) FixPlan(ctx context.Context, clientID, planID string) (*FixPlanView, error) {
	if !ValidPlanID(planID) {
		return nil, fmt.Errorf("%w: plan id %.60q", ErrBadFixPlan, planID)
	}
	path := "/revenue-recovery/fix-plans/" + planID + "?client_id=" + url.QueryEscape(clientID)
	status, body, err := c.rrCall(ctx, http.MethodGet, path, nil)
	if err != nil {
		return nil, err
	}
	if status != http.StatusOK {
		if ref := refusalOf(status, body); ref != nil {
			return nil, ref
		}
		return nil, c.upstreamErr(UpstreamStatus, http.MethodGet, "/revenue-recovery/fix-plans/"+planID, status,
			snippet(body))
	}
	var v FixPlanView
	if err := json.Unmarshal(body, &v); err != nil {
		return nil, c.upstreamErr(UpstreamBadResponse, http.MethodGet, "/revenue-recovery/fix-plans/"+planID, status,
			"unmarshal fix plan: "+err.Error())
	}
	if v.Plan.PlanID != planID || v.Plan.ClientID != clientID || !rrFindingIDRE.MatchString(v.Plan.FindingID) {
		return nil, fmt.Errorf("%w: the answer is for another plan or tenant", ErrBadFixPlan)
	}
	if len(v.RecheckFixRaw) == 0 || string(v.RecheckFixRaw) == "null" {
		v.RecheckFixRaw = nil
		return &v, nil
	}
	rec, err := decodeFixRecord(v.RecheckFixRaw)
	if err != nil {
		return nil, fmt.Errorf("%w: recheck_fix: %v", ErrBadFixPlan, err)
	}
	if rec.FixID != planID || rec.FindingID != v.Plan.FindingID {
		return nil, fmt.Errorf("%w: recheck_fix names another plan or finding", ErrBadFixPlan)
	}
	v.RecheckFix = rec
	return &v, nil
}

// decodeFixRecord decodes `recheck_fix` strictly (unknown fields refused) and checks what the orchestrator relies on:
// a dry-run fix a person applied, with an operator reference (never a name) and at least one step.
func decodeFixRecord(raw json.RawMessage) (*FixRecord, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	var r FixRecord
	if err := dec.Decode(&r); err != nil {
		return nil, err
	}
	switch {
	case r.Mode != "dry_run":
		return nil, fmt.Errorf("mode %.20q is not dry_run", r.Mode)
	case !r.AppliedByHuman:
		return nil, fmt.Errorf("not applied by a person")
	case !operatorRefRE.MatchString(r.AppliedBy):
		return nil, fmt.Errorf("applied_by is not an operator reference")
	case r.AppliedAt == "" || len(r.PlanSteps) == 0:
		return nil, fmt.Errorf("applied_at or plan_steps missing")
	}
	return &r, nil
}

// RecheckSnapshot is the later snapshot as POST /revenue-recovery/recheck takes it (rr_recheck.RecheckSnapshot):
// /stores/snapshot's id, its coverage `taken_at`, its client, orders and catalog, unchanged.
type RecheckSnapshot struct {
	SnapshotID string          `json:"snapshot_id"`
	TakenAt    string          `json:"taken_at"`
	ClientID   string          `json:"client_id"`
	Orders     []Order         `json:"orders"`
	Catalog    json.RawMessage `json:"catalog,omitempty"`
}

// RecheckRequest is the body of POST /revenue-recovery/recheck (no pricing or revenue inputs: the orchestrator has
// none, so ESTIMATED and MODELED give no figure, as the route documents).
type RecheckRequest struct {
	ClientID string          `json:"client_id"`
	Finding  Finding         `json:"finding"`
	Fix      json.RawMessage `json:"fix"`
	Snapshot RecheckSnapshot `json:"snapshot"`
	// FixID is the fix record's fix_id (not sent separately: it is inside Fix); the answer must name it.
	FixID string `json:"-"`
}

// RecheckResult is the part of the re-check result the orchestrator checks and records; Raw is the whole result as
// detection-py sent it (passed on unchanged).
type RecheckResult struct {
	RecheckID  string          `json:"recheck_id"`
	ClientID   string          `json:"client_id"`
	FindingID  string          `json:"finding_id"`
	FixID      string          `json:"fix_id"`
	SnapshotID string          `json:"snapshot_id"`
	Status     string          `json:"status"`
	Reason     string          `json:"reason"`
	Raw        json.RawMessage `json:"-"`
}

// ErrBadRecheckResult: the re-check answer is not the contract (another key, an unknown status).
var ErrBadRecheckResult = fmt.Errorf("detection-py sent a re-check result that is not the contract")

// Recheck posts one re-check. A closed-code refusal (409 RECHECK_IN_PROGRESS, 422 FIX_OF_ANOTHER_FINDING, 503
// LEDGER_UNAVAILABLE, ...) is an *RRRefusal; the answer must name the same client, finding, fix and snapshot.
func (c *DetectionClient) Recheck(ctx context.Context, req RecheckRequest) (*RecheckResult, error) {
	const path = "/revenue-recovery/recheck"
	req.Snapshot.Orders = nonNil(req.Snapshot.Orders)
	status, body, err := c.rrCall(ctx, http.MethodPost, path, req)
	if err != nil {
		return nil, err
	}
	if status != http.StatusOK {
		if ref := refusalOf(status, body); ref != nil {
			return nil, ref
		}
		return nil, c.upstreamErr(UpstreamStatus, http.MethodPost, path, status, snippet(body))
	}
	var r RecheckResult
	if err := json.Unmarshal(body, &r); err != nil {
		return nil, c.upstreamErr(UpstreamBadResponse, http.MethodPost, path, status, "unmarshal re-check: "+err.Error())
	}
	switch {
	case r.ClientID != req.ClientID || r.FindingID != req.Finding.FindingID || r.SnapshotID != req.Snapshot.SnapshotID ||
		r.FixID != req.FixID:
		return nil, fmt.Errorf("%w: the answer is for another client, finding, fix or snapshot", ErrBadRecheckResult)
	case !recheckStatus[r.Status] || !recheckReasonRE.MatchString(r.Reason):
		return nil, fmt.Errorf("%w: status %.20q reason %.64q", ErrBadRecheckResult, r.Status, r.Reason)
	case !strings.HasPrefix(r.RecheckID, "rrc-") || len(r.RecheckID) > 64:
		return nil, fmt.Errorf("%w: recheck_id", ErrBadRecheckResult)
	}
	r.Raw = json.RawMessage(body)
	return &r, nil
}
