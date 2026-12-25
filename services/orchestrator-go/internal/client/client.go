package client

import (
	"context"
	"encoding/json"
	"fmt"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/detectioncall"
)

// DetectionClient calls the Python detection-py REST service. Plain
// REST/JSON per the locked decision (voice session, Sep 21 2026) — no
// gRPC, no generated stubs, deliberately simple for a solo-builder team.
//
// Every request goes through internal/detectioncall, the module's one network choke point (ADR 0055, creds-4
// redesign #2): this package does not import net/http and cannot send anything itself (internal/boundary). Each
// method below calls the typed route method of its route; request bodies, headers, signing, limits and errors are
// exactly what they were when the transport lived here.
type DetectionClient struct {
	call *detectioncall.DetectionClient
}

// NewDetectionClient builds a client for detection-py. token must match
// that service's ZBM_SERVICE_TOKEN — detection-py fails closed and
// rejects every non-/health request without it. Passing "" against a
// token-requiring service will fail every call with 401, loudly, not silently.
func NewDetectionClient(baseURL, token string) *DetectionClient {
	return &DetectionClient{call: detectioncall.NewDetectionClient(baseURL, token)}
}

// NewDetectionClientSigned builds a detection-py client that signs every request as signer and sends no bearer.
func NewDetectionClientSigned(baseURL string, signer *Signer) *DetectionClient {
	return &DetectionClient{call: detectioncall.NewDetectionClientSigned(baseURL, signer)}
}

func (c *DetectionClient) Health(ctx context.Context) error {
	var out map[string]any
	return c.call.GetHealth(ctx, &out)
}

func (c *DetectionClient) FixtureOrders(ctx context.Context) ([]Order, error) {
	var out []Order
	err := c.call.GetFixturesOrders(ctx, &out)
	return out, err
}

func (c *DetectionClient) FixtureSubscriptions(ctx context.Context) ([]Subscription, error) {
	var out []Subscription
	err := c.call.GetFixturesSubscriptions(ctx, &out)
	return out, err
}

// nonNil returns s, or an empty slice when s is nil: Go marshals a nil
// slice as JSON null, and detection-py (correctly) refuses null for a list
// field — sweep finding E-1, probe_nil_findings.py.
func nonNil[T any](s []T) []T {
	if s == nil {
		return []T{}
	}
	return s
}

func detectOrders(ctx context.Context, route func(context.Context, any, any) error, clientID string, orders []Order) ([]Finding, error) {
	var out findingsResponse
	err := route(ctx, ordersRequest{ClientID: clientID, Orders: nonNil(orders)}, &out)
	return out.Findings, err
}

func (c *DetectionClient) DetectAffiliateCouponExtension(ctx context.Context, clientID string, orders []Order) ([]Finding, error) {
	return detectOrders(ctx, c.call.PostAgentsAffiliateCouponExtensionDetect, clientID, orders)
}

func (c *DetectionClient) DetectDiscountMisuse(ctx context.Context, clientID string, orders []Order) ([]Finding, error) {
	return detectOrders(ctx, c.call.PostAgentsDiscountMisuseDetect, clientID, orders)
}

// Answer is what a check that keeps accounts says: its findings, and what it
// judged, left out and found for each question it answers.
type Answer struct {
	Findings []Finding
	Accounts []json.RawMessage
}

// answered refuses an answer whose accounts are missing although the request
// carried them, or there although it did not.
func answered(out findingsResponse, sent json.RawMessage) (Answer, error) {
	if (len(sent) > 0) != (len(out.Accounts) > 0) {
		return Answer{}, fmt.Errorf("%w: %d accounts in the answer, %d bytes of them in the request",
			ErrBadAccounts, len(out.Accounts), len(sent))
	}
	return Answer{Findings: out.Findings, Accounts: out.Accounts}, nil
}

// DetectDiscountMisuseAccounted is DetectDiscountMisuse for one store
// snapshot's orders with the check's opened accounts.
func (c *DetectionClient) DetectDiscountMisuseAccounted(ctx context.Context, clientID string, orders []Order, accounts json.RawMessage) (Answer, error) {
	var out findingsResponse
	if err := c.call.PostAgentsDiscountMisuseDetect(ctx,
		ordersRequest{ClientID: clientID, Orders: nonNil(orders), Accounts: accounts}, &out); err != nil {
		return Answer{}, err
	}
	return answered(out, accounts)
}

func (c *DetectionClient) DetectAbandonedCartCoverage(ctx context.Context, clientID string, orders []Order) ([]Finding, error) {
	return detectOrders(ctx, c.call.PostAgentsAbandonedCartCoverageDetect, clientID, orders)
}

// brokenStoreFlowsRequest carries one store's whole catalog: a navigation
// link is checked against the full product and collection lists, so it is
// never batched (Lane A, docs/rr/broken-store-flows.md).
type brokenStoreFlowsRequest struct {
	ClientID string          `json:"client_id"`
	Catalog  json.RawMessage `json:"catalog"`
	Accounts json.RawMessage `json:"accounts,omitempty"`
}

// DetectBrokenStoreFlows runs the broken-store-flows agent on a store
// snapshot's catalog, passed through unchanged (detection-py validates it).
func (c *DetectionClient) DetectBrokenStoreFlows(ctx context.Context, clientID string, catalog, accounts json.RawMessage) (Answer, error) {
	var out findingsResponse
	if err := c.call.PostAgentsBrokenStoreFlowsDetect(ctx,
		brokenStoreFlowsRequest{ClientID: clientID, Catalog: catalog, Accounts: accounts}, &out); err != nil {
		return Answer{}, err
	}
	return answered(out, accounts)
}

// refundAnomaliesRequest carries a store snapshot's refund records unchanged
// (Lane J, docs/rr/refund-anomalies.md).
type refundAnomaliesRequest struct {
	ClientID string          `json:"client_id"`
	Refunds  json.RawMessage `json:"refunds"`
}

// DetectRefundAnomalies runs the refund-anomaly agent on a snapshot's refund
// records (at most 1,000, the snapshot's own order cap). One request: the
// agent's rates are over the whole read, so the records are never batched.
func (c *DetectionClient) DetectRefundAnomalies(ctx context.Context, clientID string, refunds json.RawMessage) ([]Finding, error) {
	var out findingsResponse
	err := c.call.PostAgentsRefundAnomaliesDetect(ctx,
		refundAnomaliesRequest{ClientID: clientID, Refunds: refunds}, &out)
	return out.Findings, err
}

// shippingFeeLeaksRequest carries a store snapshot's shipping-fee records and
// the client's rules unchanged (Lane N, docs/rr/shipping-and-fee-leaks.md).
type shippingFeeLeaksRequest struct {
	ClientID    string          `json:"client_id"`
	ShippingFee json.RawMessage `json:"shipping_fee"`
	Rules       json.RawMessage `json:"rules,omitempty"`
}

// DetectShippingFeeLeaks runs the shipping-fee agent on a snapshot's records
// (at most 1,000, the snapshot's own order cap) with the client's rules (nil:
// detection-py's defaults, under which no rule is configured). One request:
// the free-shipping-threshold rule counts a pattern over the whole read.
func (c *DetectionClient) DetectShippingFeeLeaks(ctx context.Context, clientID string, records, rules json.RawMessage) ([]Finding, error) {
	var out findingsResponse
	err := c.call.PostAgentsShippingFeeLeaksDetect(ctx,
		shippingFeeLeaksRequest{ClientID: clientID, ShippingFee: records, Rules: rules}, &out)
	return out.Findings, err
}

// failedPaymentsRequest carries a store snapshot's payment records unchanged
// (Lane I, docs/rr/failed-payments.md); asOf is the snapshot's taken_at.
type failedPaymentsRequest struct {
	ClientID string          `json:"client_id"`
	AsOf     string          `json:"as_of"`
	Payments json.RawMessage `json:"payments"`
	Accounts json.RawMessage `json:"accounts,omitempty"`
}

// DetectFailedPayments runs the failed-payments agent on a snapshot's
// payment records (at most 1,000, the snapshot's own order cap: one request).
func (c *DetectionClient) DetectFailedPayments(ctx context.Context, clientID, asOf string, payments, accounts json.RawMessage) (Answer, error) {
	var out findingsResponse
	if err := c.call.PostAgentsFailedPaymentsDetect(ctx,
		failedPaymentsRequest{ClientID: clientID, AsOf: asOf, Payments: payments, Accounts: accounts}, &out); err != nil {
		return Answer{}, err
	}
	return answered(out, accounts)
}

// couponLeaksRequest carries a store snapshot's discount-code uses unchanged
// (Lane L, docs/rr/coupon-leaks.md); asOf is the snapshot's taken_at.
type couponLeaksRequest struct {
	ClientID   string          `json:"client_id"`
	AsOf       string          `json:"as_of"`
	CouponUses json.RawMessage `json:"coupon_uses"`
}

// DetectCouponLeaks runs the coupon-leak agent on a snapshot's code uses (at
// most 1,000). One request, never batched: a code is judged against its own
// whole history. detection-py records a claim on the evidence ledger before
// it answers; asking again with the same records gives the same figures.
func (c *DetectionClient) DetectCouponLeaks(ctx context.Context, clientID, asOf string, uses json.RawMessage) ([]Finding, error) {
	var out findingsResponse
	err := c.call.PostAgentsCouponLeaksDetect(ctx,
		couponLeaksRequest{ClientID: clientID, AsOf: asOf, CouponUses: uses}, &out)
	return out.Findings, err
}

// revenueAnomaliesRequest carries a store snapshot's revenue records and the
// facts of its read unchanged (Lane M, docs/rr/revenue-anomalies.md).
type revenueAnomaliesRequest struct {
	ClientID      string          `json:"client_id"`
	AsOf          string          `json:"as_of"`
	RevenueOrders json.RawMessage `json:"revenue_orders"`
	CompleteFrom  string          `json:"complete_from"`
	StoreTimezone string          `json:"store_timezone"`
}

// DetectRevenueAnomalies runs the revenue-anomaly agent on a snapshot's
// revenue records (at most 1,000). One request: days are compared with days.
func (c *DetectionClient) DetectRevenueAnomalies(ctx context.Context, clientID string, r RevenueRead) ([]Finding, error) {
	var out findingsResponse
	err := c.call.PostAgentsRevenueAnomaliesDetect(ctx, revenueAnomaliesRequest{ClientID: clientID, AsOf: r.AsOf,
		RevenueOrders: r.Orders, CompleteFrom: r.CompleteFrom, StoreTimezone: r.StoreTimezone}, &out)
	return out.Findings, err
}

// DetectRenewalNeverTriggered: asOf is the scan's instant (RFC 3339 with an
// offset). A renewal counts as missed only if it was due at or before it
// (E-13).
func (c *DetectionClient) DetectRenewalNeverTriggered(ctx context.Context, clientID, asOf string, subs []Subscription) ([]Finding, error) {
	var out findingsResponse
	err := c.call.PostAgentsRenewalNeverTriggeredDetect(ctx,
		subscriptionsRequest{ClientID: clientID, AsOf: asOf, Subscriptions: nonNil(subs)}, &out)
	return out.Findings, err
}

// CorrelationOverlaps calls the Decision 3 / Failure Mode #2 safeguard
// endpoint: given a combined set of findings from multiple agents, returns
// correlation key ("client_id|entity_type|entity_id") -> findings for every
// entity more than one distinct agent claimed. At most 1,000 findings per
// call (detection-py's batch cap); the orchestrator batches by key.
func (c *DetectionClient) CorrelationOverlaps(ctx context.Context, findings []Finding) (map[string][]Finding, error) {
	var out map[string][]Finding
	err := c.call.PostCorrelationOverlaps(ctx, findingsRequest{Findings: nonNil(findings)}, &out)
	if out == nil && err == nil {
		out = map[string][]Finding{}
	}
	return out, err
}
