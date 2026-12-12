package detectioncall

// Test-only adapters with the names svcid_test.go used when it lived in internal/client (creds-4 redesign #2 moved
// the signer and the transport here). They call the typed route methods, the only way this package sends.

import (
	"context"
	"encoding/json"
	"fmt"
)

func (c *DetectionClient) FixtureOrders(ctx context.Context) ([]map[string]any, error) {
	var out []map[string]any
	err := c.GetFixturesOrders(ctx, &out)
	return out, err
}

// StoreRefusal mirrors internal/client.StoreRefusal for the signing test (status and reason only).
type StoreRefusal struct {
	Status int
	Reason string
}

func (e *StoreRefusal) Error() string { return fmt.Sprintf("store snapshot refused: %s", e.Reason) }

func (c *DetectionClient) StoreSnapshot(ctx context.Context, clientID string) (json.RawMessage, error) {
	b, _ := json.Marshal(map[string]string{"client_id": clientID})
	status, body, err := c.PostStoresSnapshot(ctx, b)
	if err != nil {
		return nil, err
	}
	if status != 200 {
		var ref struct {
			Detail struct {
				Reason string `json:"reason"`
			} `json:"detail"`
		}
		_ = json.Unmarshal(body, &ref)
		return nil, &StoreRefusal{Status: status, Reason: ref.Detail.Reason}
	}
	return body, nil
}

func (c *DetectionClient) DetectDiscountMisuse(ctx context.Context, clientID string, orders []map[string]any) (
	[]map[string]any, error) {
	if orders == nil {
		orders = []map[string]any{}
	}
	var out struct {
		Findings []map[string]any `json:"findings"`
	}
	err := c.PostAgentsDiscountMisuseDetect(ctx, map[string]any{"client_id": clientID, "orders": orders}, &out)
	return out.Findings, err
}
