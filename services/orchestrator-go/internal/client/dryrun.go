package client

import (
	"context"
	"encoding/json"
	"time"
)

// dryRunClient is the client_id a dry run names. It only labels empty lists: no store is connected under it.
const dryRunClient = "dry-run"

// DryRun calls every detection route a store scan calls (orchestrator.RunFullScan), with the scan's own methods and so
// its own identity, on empty lists. Nothing is read from a store: /stores/snapshot, which hands out a held read, is not
// asked. It stops at the first refusal.
func (c *DetectionClient) DryRun(ctx context.Context, now time.Time) error {
	asOf := now.UTC().Format(time.RFC3339Nano)
	none := json.RawMessage(`[]`)
	noCatalog := json.RawMessage(`{"products_complete":true,"collections_complete":true,"menus_complete":true,` +
		`"products":[],"collections":[],"menu_items":[]}`)
	noRevenue := RevenueRead{Orders: none, AsOf: asOf, CompleteFrom: asOf, StoreTimezone: "UTC"}
	found := func(a Answer, err error) ([]Finding, error) { return a.Findings, err }
	for _, ask := range []func() ([]Finding, error){
		func() ([]Finding, error) { return c.DetectAffiliateCouponExtension(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectDiscountMisuse(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectAbandonedCartCoverage(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectRenewalNeverTriggered(ctx, dryRunClient, asOf, nil) },
		func() ([]Finding, error) { return c.DetectServerSideAttribution(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectCrossChannelAttribution(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectPlatformIntegration(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectContractPricingTermDrift(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return found(c.DetectBrokenStoreFlows(ctx, dryRunClient, noCatalog, nil)) },
		func() ([]Finding, error) { return c.DetectRefundAnomalies(ctx, dryRunClient, none) },
		func() ([]Finding, error) { return c.DetectShippingFeeLeaks(ctx, dryRunClient, none, nil) },
		func() ([]Finding, error) { return found(c.DetectFailedPayments(ctx, dryRunClient, asOf, none, nil)) },
		func() ([]Finding, error) { return c.DetectRevenueAnomalies(ctx, dryRunClient, noRevenue) },
		func() ([]Finding, error) { return c.DetectCouponLeaks(ctx, dryRunClient, asOf, none) },
	} {
		if _, err := ask(); err != nil {
			return err
		}
	}
	_, err := c.CorrelationOverlaps(ctx, nil)
	return err
}

// DryRun asks whether this token is one that a scan may use: a token of another service is good at the ledger and has
// no part in this department. One entry at most is read, nothing is written.
func (l *LedgerClient) DryRun(ctx context.Context) error {
	var got []json.RawMessage
	return l.call.GetLedgerEntriesOne(ctx, &got)
}
