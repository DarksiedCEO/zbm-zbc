package client

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/detectioncall"
)

// HTTP names this package needs without importing net/http (it may not: internal/boundary). The values are fixed
// by RFC 9110.
const (
	httpOK           = 200
	httpCreated      = 201
	httpNotFound     = 404
	httpConflict     = 409
	methodGet        = "GET"
	methodPost       = "POST"
	detectionService = "detection-py"
	ledgerService    = "ledger-rust"
)

// StoreSnapshot is detection-py's held snapshot of a connected store (ADR
// 0020): the orders, already minimised and in zbm_schema.Order shape, and
// the coverage note (window, counts, which agents the source feeds). The
// orchestrator never talks to a store: detection-py read it earlier, in a
// sync that it recorded on the ledger itself (department rr_store).
type StoreSnapshot struct {
	ClientID   string          `json:"client_id"`
	SnapshotID string          `json:"snapshot_id"`
	DataSource string          `json:"data_source"`
	Orders     []Order         `json:"orders"`
	Coverage   json.RawMessage `json:"coverage"`
	// Catalog is the store's minimised catalog and navigation (Lane A,
	// docs/rr/broken-store-flows.md), present only when detection-py read
	// it (the PROPOSED ADR 0020 catalog amendment, off by default). The
	// orchestrator does not interpret it: it is passed, unchanged, to
	// /agents/broken-store-flows/detect, which validates it.
	Catalog json.RawMessage `json:"catalog,omitempty"`
	// Refunds are the store's refund records (Lane J,
	// docs/rr/refund-anomalies.md), present only when detection-py was started
	// with RR_STORE_REFUND_CHECKS_ENABLED=1. The orchestrator does not
	// interpret them: they go, unchanged, to /agents/refund-anomalies/detect,
	// which validates them.
	Refunds json.RawMessage `json:"refunds,omitempty"`
	// ShippingFee and ShippingFeeRules (Lane N, docs/rr/shipping-and-fee-leaks.md)
	// are present only when detection-py runs with
	// RR_STORE_SHIPPING_FEE_CHECKS_ENABLED=1: the store's shipping-fee records
	// and the client's rules. The orchestrator does not interpret them: they
	// go, unchanged, to /agents/shipping-fee-leaks/detect, which validates them.
	ShippingFee      json.RawMessage `json:"shipping_fee,omitempty"`
	ShippingFeeRules json.RawMessage `json:"shipping_fee_rules,omitempty"`
	// Payments are the store's payment-state records (Lane I,
	// docs/rr/failed-payments.md), present only when detection-py was started
	// with RR_STORE_PAYMENT_CHECKS_ENABLED=1. The orchestrator does not
	// interpret them: they go, unchanged, to /agents/failed-payments/detect,
	// which validates them.
	Payments json.RawMessage `json:"payments,omitempty"`
	// Accounts (docs/rr/contracts/check-account.md): check id -> the accounts
	// the store reader opened for it: what was read and what was left out,
	// with the reasons. The orchestrator does not interpret them: each goes,
	// unchanged, to its check, which closes it. Absent: no check has any.
	Accounts map[string]json.RawMessage `json:"accounts,omitempty"`
	// PaymentsAsOf is the coverage note's taken_at (RFC 3339), the instant
	// the payment states were read; set only when Payments is. Never on the wire.
	PaymentsAsOf string `json:"-"`
	// CouponUses (Lane L, docs/rr/coupon-leaks.md) and RevenueOrders (Lane M,
	// docs/rr/revenue-anomalies.md) are present only when detection-py runs
	// with that check's switch on. The orchestrator does not interpret them:
	// they go, unchanged, to the check's detect route, which validates them.
	CouponUses    json.RawMessage `json:"coupon_uses,omitempty"`
	RevenueOrders json.RawMessage `json:"revenue_orders,omitempty"`
	// CouponsAsOf (the coverage note's taken_at) and Revenue are set only when
	// the note marks the check covered and its records are there: the scan
	// runs a check exactly then. Never on the wire.
	CouponsAsOf string       `json:"-"`
	Revenue     *RevenueRead `json:"-"`
	// CoveredAgents: the agent ids the coverage note marks covered (AEGIS
	// golive-rr L5). Parsed from Coverage; never on the wire.
	CoveredAgents map[string]bool `json:"-"`
}

// Checks that run only on a read their coverage note calls covered.
const (
	CouponLeaksAgent      = "coupon-leaks-v1"
	RevenueAnomaliesAgent = "revenue-anomalies-v1"
)

// RevenueRead is what the revenue-anomaly check needs of a store read: the
// records, when they were read, from when every order was read, and the time
// zone that draws the store's days.
type RevenueRead struct {
	Orders        json.RawMessage
	AsOf          string
	CompleteFrom  string
	StoreTimezone string
}

// StoreRefusal is detection-py's answer that no snapshot can be served:
// a closed reason code (detection-py store_connector/reasons.py) and its
// fixed message. Nothing was read from any store to produce it.
type StoreRefusal struct {
	Status  int
	Reason  string
	Message string
}

func (e *StoreRefusal) Error() string {
	return fmt.Sprintf("store snapshot refused: %s (%s)", e.Reason, e.Message)
}

var (
	reasonCodeRE = regexp.MustCompile(`^[A-Z][A-Z_]{1,63}$`)
	snapshotIDRE = regexp.MustCompile(`^snap-[0-9a-f]{24}$`)
	// ErrBadSnapshot: the snapshot is not the contract (wrong tenant,
	// malformed id, missing coverage, too many orders).
	ErrBadSnapshot = errors.New("detection-py sent a store snapshot that is not the contract")
	// ErrBadAccounts: a check's answer does not carry the accounts it was
	// asked to close, or carries some nobody opened.
	ErrBadAccounts = errors.New("detection-py answered without the check's accounts")
)

// MaxSnapshotOrders is detection-py's hard ceiling on orders per snapshot
// (store_connector/config.py HARD_MAX_ORDERS).
const MaxSnapshotOrders = 1000

// StoreSnapshot fetches the tenant's snapshot. A refusal with a reason code
// (NOT_CONNECTED, NOT_SYNCED, SNAPSHOT_STALE, STORE_READS_DISABLED, ...) is a
// *StoreRefusal; anything else that is not a 200 is an *UpstreamError.
func (c *DetectionClient) StoreSnapshot(ctx context.Context, clientID string) (*StoreSnapshot, error) {
	const path = "/stores/snapshot"
	b, _ := json.Marshal(map[string]string{"client_id": clientID})
	status, body, err := c.call.PostStoresSnapshot(ctx, b)
	if err != nil {
		return nil, err
	}
	if status != httpOK {
		var ref struct {
			Detail struct {
				Reason  string `json:"reason"`
				Message string `json:"message"`
			} `json:"detail"`
		}
		if json.Unmarshal(body, &ref) == nil && reasonCodeRE.MatchString(ref.Detail.Reason) &&
			len(ref.Detail.Message) <= 200 && status >= 400 && status < 600 {
			return nil, &StoreRefusal{Status: status, Reason: ref.Detail.Reason, Message: ref.Detail.Message}
		}
		return nil, upstreamErr(detectionService, UpstreamStatus, methodPost, path, status, detectioncall.Snippet(body))
	}
	var snap StoreSnapshot
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.UseNumber()
	if err := dec.Decode(&snap); err != nil {
		return nil, upstreamErr(detectionService, UpstreamBadResponse, methodPost, path, status, "unmarshal snapshot: "+err.Error())
	}
	switch {
	case snap.ClientID != clientID:
		return nil, fmt.Errorf("%w: snapshot is for another tenant", ErrBadSnapshot)
	case !snapshotIDRE.MatchString(snap.SnapshotID):
		return nil, fmt.Errorf("%w: snapshot_id %.40q", ErrBadSnapshot, snap.SnapshotID)
	case snap.DataSource != "shopify":
		return nil, fmt.Errorf("%w: data_source %.20q", ErrBadSnapshot, snap.DataSource)
	case len(snap.Orders) > MaxSnapshotOrders:
		return nil, fmt.Errorf("%w: %d orders", ErrBadSnapshot, len(snap.Orders))
	case len(snap.Coverage) == 0 || snap.Coverage[0] != '{':
		return nil, fmt.Errorf("%w: coverage missing", ErrBadSnapshot)
	case len(snap.Catalog) > 0 && snap.Catalog[0] != '{' && string(snap.Catalog) != "null":
		return nil, fmt.Errorf("%w: catalog is not an object", ErrBadSnapshot)
	}
	if string(snap.Catalog) == "null" {
		snap.Catalog = nil
	}
	var cov struct {
		Agents map[string]struct {
			Covered *bool `json:"covered"`
		} `json:"agents"`
		TakenAt string `json:"taken_at"`
		Revenue struct {
			CompleteFrom  any `json:"complete_from"`
			StoreTimezone any `json:"store_timezone"`
		} `json:"revenue"`
	}
	if err := json.Unmarshal(snap.Coverage, &cov); err != nil || cov.Agents == nil {
		return nil, fmt.Errorf("%w: coverage lists no agents", ErrBadSnapshot)
	}
	snap.CoveredAgents = map[string]bool{}
	for id, a := range cov.Agents {
		if a.Covered == nil {
			return nil, fmt.Errorf("%w: coverage of %.64q has no covered flag", ErrBadSnapshot, id)
		}
		if *a.Covered {
			snap.CoveredAgents[id] = true
		}
	}
	if snap.Orders == nil {
		snap.Orders = []Order{}
	}
	for id, a := range snap.Accounts {
		if len(a) == 0 || a[0] != '[' {
			return nil, fmt.Errorf("%w: accounts of %.64q are not a list", ErrBadSnapshot, id)
		}
	}
	if err := checkRefunds(&snap); err != nil {
		return nil, err
	}
	if err := checkShippingFee(&snap); err != nil {
		return nil, err
	}
	if err := checkPayments(&snap, cov.TakenAt); err != nil {
		return nil, err
	}
	if err := checkCoupons(&snap, cov.TakenAt); err != nil {
		return nil, err
	}
	if err := checkRevenue(&snap, cov.TakenAt, cov.Revenue.CompleteFrom, cov.Revenue.StoreTimezone); err != nil {
		return nil, err
	}
	return &snap, nil
}

// recordList is a snapshot's list of one check's records: nil when absent or
// null, otherwise a JSON array of at most MaxSnapshotOrders items.
func recordList(raw json.RawMessage, name string) (json.RawMessage, error) {
	if len(raw) == 0 || string(raw) == "null" {
		return nil, nil
	}
	var items []json.RawMessage
	if raw[0] != '[' || json.Unmarshal(raw, &items) != nil {
		return nil, fmt.Errorf("%w: %s is not a list", ErrBadSnapshot, name)
	}
	if len(items) > MaxSnapshotOrders {
		return nil, fmt.Errorf("%w: %d %s records", ErrBadSnapshot, len(items), name)
	}
	return raw, nil
}

func isInstant(s string) bool {
	_, err := time.Parse(time.RFC3339Nano, s)
	return err == nil
}

// checkCoupons decides whether the coupon-leak check runs on this snapshot.
func checkCoupons(snap *StoreSnapshot, takenAt string) (err error) {
	if snap.CouponUses, err = recordList(snap.CouponUses, "coupon_uses"); err != nil {
		return err
	}
	if snap.CouponUses == nil || !snap.CoveredAgents[CouponLeaksAgent] {
		return nil
	}
	if !isInstant(takenAt) {
		return fmt.Errorf("%w: coupon_uses without a coverage taken_at", ErrBadSnapshot)
	}
	snap.CouponsAsOf = takenAt
	return nil
}

// checkRevenue decides whether the revenue-anomaly check runs on this
// snapshot. A read detection-py could not use for it is marked not covered
// and carries no facts; one marked covered must carry them.
func checkRevenue(snap *StoreSnapshot, takenAt string, completeFrom, timezone any) (err error) {
	if snap.RevenueOrders, err = recordList(snap.RevenueOrders, "revenue_orders"); err != nil {
		return err
	}
	if snap.RevenueOrders == nil || !snap.CoveredAgents[RevenueAnomaliesAgent] {
		return nil
	}
	from, _ := completeFrom.(string)
	tz, _ := timezone.(string)
	if !isInstant(takenAt) || !isInstant(from) || tz == "" {
		return fmt.Errorf("%w: revenue_orders without taken_at, complete_from and store_timezone", ErrBadSnapshot)
	}
	snap.Revenue = &RevenueRead{Orders: snap.RevenueOrders, AsOf: takenAt, CompleteFrom: from, StoreTimezone: tz}
	return nil
}

// checkRefunds validates the shape the scan relies on when a snapshot
// carries refund records (Lane J): a JSON array of at most MaxSnapshotOrders
// items. The records themselves are detection-py's to check.
func checkRefunds(snap *StoreSnapshot) error {
	if len(snap.Refunds) == 0 || string(snap.Refunds) == "null" {
		snap.Refunds = nil
		return nil
	}
	var items []json.RawMessage
	if snap.Refunds[0] != '[' || json.Unmarshal(snap.Refunds, &items) != nil {
		return fmt.Errorf("%w: refunds is not a list", ErrBadSnapshot)
	}
	if len(items) > MaxSnapshotOrders {
		return fmt.Errorf("%w: %d refund records", ErrBadSnapshot, len(items))
	}
	return nil
}

// checkShippingFee validates the shape the scan relies on when a snapshot
// carries shipping-fee records (Lane N): a JSON array of at most
// MaxSnapshotOrders items, and rules that are absent, null or an object.
// Rules without records are dropped (nothing runs on them). The records and
// rules themselves are detection-py's to check.
func checkShippingFee(snap *StoreSnapshot) error {
	if string(snap.ShippingFeeRules) == "null" {
		snap.ShippingFeeRules = nil
	}
	if len(snap.ShippingFee) == 0 || string(snap.ShippingFee) == "null" {
		snap.ShippingFee, snap.ShippingFeeRules = nil, nil
		return nil
	}
	var items []json.RawMessage
	if snap.ShippingFee[0] != '[' || json.Unmarshal(snap.ShippingFee, &items) != nil {
		return fmt.Errorf("%w: shipping_fee is not a list", ErrBadSnapshot)
	}
	if len(items) > MaxSnapshotOrders {
		return fmt.Errorf("%w: %d shipping-fee records", ErrBadSnapshot, len(items))
	}
	if len(snap.ShippingFeeRules) > 0 && snap.ShippingFeeRules[0] != '{' {
		return fmt.Errorf("%w: shipping_fee_rules is not an object", ErrBadSnapshot)
	}
	return nil
}

// checkPayments validates the shape the scan relies on when a snapshot
// carries payment records (Lane I): a JSON array of at most
// MaxSnapshotOrders items, and a coverage taken_at with a UTC offset to pass
// as the check's as_of. The records themselves are detection-py's to check.
func checkPayments(snap *StoreSnapshot, takenAt string) error {
	if len(snap.Payments) == 0 || string(snap.Payments) == "null" {
		snap.Payments = nil
		return nil
	}
	var items []json.RawMessage
	if snap.Payments[0] != '[' || json.Unmarshal(snap.Payments, &items) != nil {
		return fmt.Errorf("%w: payments is not a list", ErrBadSnapshot)
	}
	if len(items) > MaxSnapshotOrders {
		return fmt.Errorf("%w: %d payment records", ErrBadSnapshot, len(items))
	}
	if _, err := time.Parse(time.RFC3339Nano, takenAt); err != nil {
		return fmt.Errorf("%w: payments without a coverage taken_at", ErrBadSnapshot)
	}
	snap.PaymentsAsOf = takenAt
	return nil
}
