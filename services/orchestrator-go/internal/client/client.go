package client

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"time"
)

// DetectionClient calls the Python detection-py REST service. Plain
// REST/JSON per the locked decision (voice session, Sep 21 2026) — no
// gRPC, no generated stubs, deliberately simple for a solo-builder team.
//
// The same plumbing also serves ledger-rust (NewLedgerClient); `service`
// names which upstream a client talks to, so every error names the service
// that actually failed (fix wave 3, AEGIS D3: ledger failures used to be
// labeled "detection-py").
type DetectionClient struct {
	service     string // "detection-py" or "ledger-rust"
	baseURL     string
	token       string  // bearer token sent as Authorization; empty means "send nothing"
	signer      *Signer // ADR 0055: when set, every request is signed and token is not sent
	httpClient  *http.Client
	maxResponse int64 // largest response body accepted from this service
}

// Outbound limits (fix wave 1, Sep 24 2026; ADR 0001 "Request limits").
// Response bodies used to be read with an unbounded io.ReadAll and the
// transport accepted Go's default 10 MB of response headers.
const (
	// upstreamCallTimeout bounds one whole call: connect, request, response
	// headers and body. (It existed before this fix; unchanged.)
	upstreamCallTimeout = 10 * time.Second
	// maxDetectionResponseBytes: detection-py accepts at most 1000 items per
	// request, and its largest response — one finding per item, or the
	// correlation map of those findings — is about 1.5 MiB since findings
	// carry a methodology note (~1.3 KB each, Oct 6 2026). 8 MiB is that
	// with generous headroom.
	maxDetectionResponseBytes = 8 << 20
	// maxLedgerResponseBytes: GET /ledger/entries returns the WHOLE ledger
	// (ledger-rust has no pagination). A finding entry is ~470-500 bytes, so
	// 64 MiB is ~130,000 entries (~13,000 fixture scans). Past that, reads
	// fail closed with a clear "exceeds" error in the log (502 to the
	// caller) instead of buffering without bound: a known limit until the
	// ledger paginates.
	maxLedgerResponseBytes = 64 << 20
	// maxResponseHeaderBytes: every upstream sends a handful of short headers.
	maxResponseHeaderBytes = 64 << 10
	// maxLoggedBodyBytes: how much of an upstream body an error carries into
	// the server log.
	maxLoggedBodyBytes = 2 << 10
)

func newTransport() *http.Transport {
	t := http.DefaultTransport.(*http.Transport).Clone()
	t.DialContext = (&net.Dialer{Timeout: 5 * time.Second, KeepAlive: 30 * time.Second}).DialContext
	t.TLSHandshakeTimeout = 5 * time.Second
	t.ResponseHeaderTimeout = upstreamCallTimeout
	t.MaxResponseHeaderBytes = maxResponseHeaderBytes
	return t
}

// readBody reads at most c.maxResponse bytes of a response body and fails
// (without reading further) on a longer one.
func (c *DetectionClient) readBody(method, path string, resp *http.Response) ([]byte, error) {
	b, err := io.ReadAll(io.LimitReader(resp.Body, c.maxResponse+1))
	if err != nil {
		return nil, c.upstreamErr(UpstreamBadResponse, method, path, resp.StatusCode, "read response body: "+err.Error())
	}
	if int64(len(b)) > c.maxResponse {
		return nil, c.upstreamErr(UpstreamBadResponse, method, path, resp.StatusCode,
			fmt.Sprintf("response body exceeds %d bytes", c.maxResponse))
	}
	return b, nil
}

// snippet is the part of an upstream body that goes into an error (and so
// the server log): at most maxLoggedBodyBytes.
func snippet(b []byte) string {
	if len(b) <= maxLoggedBodyBytes {
		return string(b)
	}
	return fmt.Sprintf("%s... (%d bytes total)", b[:maxLoggedBodyBytes], len(b))
}

// NewDetectionClient builds a client for detection-py. token must match
// that service's ZBM_SERVICE_TOKEN — detection-py fails closed and
// rejects every non-/health request without it. Pass "" only for a
// service (like ledger-rust, via NewLedgerClient) that does not require
// auth; passing "" against a token-requiring service will fail every
// call with 401, loudly, not silently.
func NewDetectionClient(baseURL, token string) *DetectionClient {
	return newServiceClient("detection-py", baseURL, token, maxDetectionResponseBytes)
}

func newServiceClient(service, baseURL, token string, maxResponse int64) *DetectionClient {
	return &DetectionClient{
		service: service,
		baseURL: baseURL,
		token:   token,
		httpClient: &http.Client{
			Timeout:   upstreamCallTimeout,
			Transport: newTransport(),
		},
		maxResponse: maxResponse,
	}
}

// upstreamErr builds the error for a failed call to this client's service.
// Its Error() text (logged) may contain the base URL; Public() never does.
func (c *DetectionClient) upstreamErr(kind UpstreamFailure, method, path string, status int, detail string) *UpstreamError {
	return &UpstreamError{Service: c.service, Method: method, Path: path, StatusCode: status, Kind: kind, Detail: detail}
}

func (c *DetectionClient) doJSON(ctx context.Context, method, path string, body any, out any) error {
	var reqBody io.Reader
	var sent []byte
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return fmt.Errorf("marshal request body for %s %s: %w", c.service, path, err)
		}
		reqBody = bytes.NewReader(b)
		sent = b
	}

	req, err := http.NewRequestWithContext(ctx, method, c.baseURL+path, reqBody)
	if err != nil {
		return c.upstreamErr(UpstreamBadRequest, method, path, 0, err.Error())
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if err := c.authorize(req, sent); err != nil {
		return c.upstreamErr(UpstreamBadRequest, method, path, 0, err.Error())
	}

	resp, err := c.httpClient.Do(req)
	if err != nil {
		return c.upstreamErr(UpstreamUnreachable, method, path, 0, err.Error())
	}
	defer resp.Body.Close()

	respBody, err := c.readBody(method, path, resp)
	if err != nil {
		return err
	}

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return c.upstreamErr(UpstreamStatus, method, path, resp.StatusCode, snippet(respBody))
	}

	if out != nil {
		// UseNumber: loosely-typed pass-through payloads (Order,
		// Subscription and the Tier 2 maps are map[string]any) must never
		// round-trip a JSON number through float64 on their way back to
		// detection-py. json.Number keeps the original literal text.
		dec := json.NewDecoder(bytes.NewReader(respBody))
		dec.UseNumber()
		if err := dec.Decode(out); err != nil {
			return &wrappedUpstreamError{
				UpstreamError: c.upstreamErr(UpstreamBadResponse, method, path, resp.StatusCode,
					fmt.Sprintf("unmarshal response: %v (body=%s)", err, snippet(respBody))),
				cause: err,
			}
		}
	}

	return nil
}

// wrappedUpstreamError keeps the decode error reachable through errors.Is /
// errors.As (e.g. ErrInvalidMoney from a finding with a float amount).
type wrappedUpstreamError struct {
	*UpstreamError
	cause error
}

func (e *wrappedUpstreamError) Unwrap() []error { return []error{e.UpstreamError, e.cause} }

func (c *DetectionClient) Health(ctx context.Context) error {
	var out map[string]any
	return c.doJSON(ctx, http.MethodGet, "/health", nil, &out)
}

func (c *DetectionClient) FixtureOrders(ctx context.Context) ([]Order, error) {
	var out []Order
	err := c.doJSON(ctx, http.MethodGet, "/fixtures/orders", nil, &out)
	return out, err
}

func (c *DetectionClient) FixtureSubscriptions(ctx context.Context) ([]Subscription, error) {
	var out []Subscription
	err := c.doJSON(ctx, http.MethodGet, "/fixtures/subscriptions", nil, &out)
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

func (c *DetectionClient) detectOrders(ctx context.Context, path, clientID string, orders []Order) ([]Finding, error) {
	var out findingsResponse
	err := c.doJSON(ctx, http.MethodPost, path, ordersRequest{ClientID: clientID, Orders: nonNil(orders)}, &out)
	return out.Findings, err
}

func (c *DetectionClient) DetectAffiliateCouponExtension(ctx context.Context, clientID string, orders []Order) ([]Finding, error) {
	return c.detectOrders(ctx, "/agents/affiliate-coupon-extension/detect", clientID, orders)
}

func (c *DetectionClient) DetectDiscountMisuse(ctx context.Context, clientID string, orders []Order) ([]Finding, error) {
	return c.detectOrders(ctx, "/agents/discount-misuse/detect", clientID, orders)
}

func (c *DetectionClient) DetectAbandonedCartCoverage(ctx context.Context, clientID string, orders []Order) ([]Finding, error) {
	return c.detectOrders(ctx, "/agents/abandoned-cart-coverage/detect", clientID, orders)
}

// brokenStoreFlowsRequest carries one store's whole catalog: a navigation
// link is checked against the full product and collection lists, so it is
// never batched (Lane A, docs/rr/broken-store-flows.md).
type brokenStoreFlowsRequest struct {
	ClientID string          `json:"client_id"`
	Catalog  json.RawMessage `json:"catalog"`
}

// DetectBrokenStoreFlows runs the broken-store-flows agent on a store
// snapshot's catalog, passed through unchanged (detection-py validates it).
func (c *DetectionClient) DetectBrokenStoreFlows(ctx context.Context, clientID string, catalog json.RawMessage) ([]Finding, error) {
	var out findingsResponse
	err := c.doJSON(ctx, http.MethodPost, "/agents/broken-store-flows/detect",
		brokenStoreFlowsRequest{ClientID: clientID, Catalog: catalog}, &out)
	return out.Findings, err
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
	err := c.doJSON(ctx, http.MethodPost, "/agents/refund-anomalies/detect",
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
	err := c.doJSON(ctx, http.MethodPost, "/agents/shipping-fee-leaks/detect",
		shippingFeeLeaksRequest{ClientID: clientID, ShippingFee: records, Rules: rules}, &out)
	return out.Findings, err
}

// failedPaymentsRequest carries a store snapshot's payment records unchanged
// (Lane I, docs/rr/failed-payments.md); asOf is the snapshot's taken_at.
type failedPaymentsRequest struct {
	ClientID string          `json:"client_id"`
	AsOf     string          `json:"as_of"`
	Payments json.RawMessage `json:"payments"`
}

// DetectFailedPayments runs the failed-payments agent on a snapshot's
// payment records (at most 1,000, the snapshot's own order cap: one request).
func (c *DetectionClient) DetectFailedPayments(ctx context.Context, clientID, asOf string, payments json.RawMessage) ([]Finding, error) {
	var out findingsResponse
	err := c.doJSON(ctx, http.MethodPost, "/agents/failed-payments/detect",
		failedPaymentsRequest{ClientID: clientID, AsOf: asOf, Payments: payments}, &out)
	return out.Findings, err
}

// DetectRenewalNeverTriggered: asOf is the scan's instant (RFC 3339 with an
// offset). A renewal counts as missed only if it was due at or before it
// (E-13).
func (c *DetectionClient) DetectRenewalNeverTriggered(ctx context.Context, clientID, asOf string, subs []Subscription) ([]Finding, error) {
	var out findingsResponse
	err := c.doJSON(ctx, http.MethodPost, "/agents/renewal-never-triggered/detect",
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
	err := c.doJSON(ctx, http.MethodPost, "/correlation/overlaps", findingsRequest{Findings: nonNil(findings)}, &out)
	if out == nil && err == nil {
		out = map[string][]Finding{}
	}
	return out, err
}
