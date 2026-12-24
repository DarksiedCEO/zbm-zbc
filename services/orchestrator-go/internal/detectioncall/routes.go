package detectioncall

// One method per route of the orchestrator's entry in docs/security/service-identity-routes.json, plus its public
// routes: the complete list of requests orchestrator-go can send to detection-py. internal/boundary's
// TestDetectionCallSurface holds this file to the inventory in both directions and holds each body to
// `return c.<transport>(ctx, http.Method<M>, "<its route>", ...)`. Adding a route here without the allowlist (or
// the reverse) fails that test; there is no method that takes a path.

import (
	"context"
	"net/http"
)

// PostAgentsAbandonedCartCoverageDetect sends POST /agents/abandoned-cart-coverage/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsAbandonedCartCoverageDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/abandoned-cart-coverage/detect", body, out)
}

// PostAgentsAffiliateCouponExtensionDetect sends POST /agents/affiliate-coupon-extension/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsAffiliateCouponExtensionDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/affiliate-coupon-extension/detect", body, out)
}

// PostAgentsBrokenStoreFlowsDetect sends POST /agents/broken-store-flows/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsBrokenStoreFlowsDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/broken-store-flows/detect", body, out)
}

// PostAgentsContractPricingTermDriftDetect sends POST /agents/contract-pricing-term-drift/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsContractPricingTermDriftDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/contract-pricing-term-drift/detect", body, out)
}

// PostAgentsCouponLeaksDetect sends POST /agents/coupon-leaks/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsCouponLeaksDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/coupon-leaks/detect", body, out)
}

// PostAgentsCrossChannelAttributionDetect sends POST /agents/cross-channel-attribution/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsCrossChannelAttributionDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/cross-channel-attribution/detect", body, out)
}

// PostAgentsDiscountMisuseDetect sends POST /agents/discount-misuse/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsDiscountMisuseDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/discount-misuse/detect", body, out)
}

// PostAgentsFailedPaymentsDetect sends POST /agents/failed-payments/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsFailedPaymentsDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/failed-payments/detect", body, out)
}

// PostAgentsPlatformIntegrationDetect sends POST /agents/platform-integration/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsPlatformIntegrationDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/platform-integration/detect", body, out)
}

// PostAgentsRefundAnomaliesDetect sends POST /agents/refund-anomalies/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsRefundAnomaliesDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/refund-anomalies/detect", body, out)
}

// PostAgentsRenewalNeverTriggeredDetect sends POST /agents/renewal-never-triggered/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsRenewalNeverTriggeredDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/renewal-never-triggered/detect", body, out)
}

// PostAgentsRevenueAnomaliesDetect sends POST /agents/revenue-anomalies/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsRevenueAnomaliesDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/revenue-anomalies/detect", body, out)
}

// PostAgentsServerSideAttributionDetect sends POST /agents/server-side-attribution/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsServerSideAttributionDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/server-side-attribution/detect", body, out)
}

// PostAgentsShippingFeeLeaksDetect sends POST /agents/shipping-fee-leaks/detect with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostAgentsShippingFeeLeaksDetect(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/shipping-fee-leaks/detect", body, out)
}

// PostCorrelationOverlaps sends POST /correlation/overlaps with body as JSON; the JSON answer is decoded into out.
func (c *DetectionClient) PostCorrelationOverlaps(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/correlation/overlaps", body, out)
}

// GetFixturesOrders sends GET /fixtures/orders; the JSON answer is decoded into out.
func (c *DetectionClient) GetFixturesOrders(ctx context.Context, out any) error {
	return c.doJSON(ctx, http.MethodGet, "/fixtures/orders", nil, out)
}

// GetFixturesSubscriptions sends GET /fixtures/subscriptions; the JSON answer is decoded into out.
func (c *DetectionClient) GetFixturesSubscriptions(ctx context.Context, out any) error {
	return c.doJSON(ctx, http.MethodGet, "/fixtures/subscriptions", nil, out)
}

// GetFixturesTier2ChannelTouchpoints sends GET /fixtures/tier2/channel-touchpoints; the JSON answer is decoded into out.
func (c *DetectionClient) GetFixturesTier2ChannelTouchpoints(ctx context.Context, out any) error {
	return c.doJSON(ctx, http.MethodGet, "/fixtures/tier2/channel-touchpoints", nil, out)
}

// GetFixturesTier2ContractTerms sends GET /fixtures/tier2/contract-terms; the JSON answer is decoded into out.
func (c *DetectionClient) GetFixturesTier2ContractTerms(ctx context.Context, out any) error {
	return c.doJSON(ctx, http.MethodGet, "/fixtures/tier2/contract-terms", nil, out)
}

// GetFixturesTier2PlatformConnections sends GET /fixtures/tier2/platform-connections; the JSON answer is decoded into out.
func (c *DetectionClient) GetFixturesTier2PlatformConnections(ctx context.Context, out any) error {
	return c.doJSON(ctx, http.MethodGet, "/fixtures/tier2/platform-connections", nil, out)
}

// GetFixturesTier2ServerSideEvents sends GET /fixtures/tier2/server-side-events; the JSON answer is decoded into out.
func (c *DetectionClient) GetFixturesTier2ServerSideEvents(ctx context.Context, out any) error {
	return c.doJSON(ctx, http.MethodGet, "/fixtures/tier2/server-side-events", nil, out)
}

// GetHealth sends GET /health; the JSON answer is decoded into out.
func (c *DetectionClient) GetHealth(ctx context.Context, out any) error {
	return c.doJSON(ctx, http.MethodGet, "/health", nil, out)
}

// PostStoresSnapshot sends POST /stores/snapshot and returns the status and body unjudged (a refusal with a reason code is data).
func (c *DetectionClient) PostStoresSnapshot(ctx context.Context, body []byte) (int, []byte, error) {
	return c.exchange(ctx, http.MethodPost, "/stores/snapshot", body)
}
