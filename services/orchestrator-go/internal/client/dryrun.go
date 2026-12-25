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
	for _, ask := range []func() ([]Finding, error){
		func() ([]Finding, error) { return c.DetectAffiliateCouponExtension(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectDiscountMisuse(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectAbandonedCartCoverage(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectRenewalNeverTriggered(ctx, dryRunClient, asOf, nil) },
		func() ([]Finding, error) { return c.DetectServerSideAttribution(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectCrossChannelAttribution(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectPlatformIntegration(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectContractPricingTermDrift(ctx, dryRunClient, nil) },
		func() ([]Finding, error) { return c.DetectBrokenStoreFlows(ctx, dryRunClient, noCatalog) },
		func() ([]Finding, error) { return c.DetectRefundAnomalies(ctx, dryRunClient, none) },
		func() ([]Finding, error) { return c.DetectShippingFeeLeaks(ctx, dryRunClient, none, nil) },
		func() ([]Finding, error) { return c.DetectFailedPayments(ctx, dryRunClient, asOf, none) },
	} {
		if _, err := ask(); err != nil {
			return err
		}
	}
	_, err := c.CorrelationOverlaps(ctx, nil)
	return err
}
