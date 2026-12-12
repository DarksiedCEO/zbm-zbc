package client

import "github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/detectioncall"

// Per-service identity, caller side (ADR 0055). The signer lives in internal/detectioncall, the module's network
// choke point (creds-4 redesign #2); these names keep internal/client's API unchanged for its callers.

// Signer signs outbound requests as one caller with one key (redacted under every fmt verb).
type Signer = detectioncall.Signer

// DetectionAudience is detection-py's name in the canonical string.
const DetectionAudience = detectioncall.DetectionAudience

// NewSigner validates and builds a signer. keyHex is 64 lowercase hex characters (`openssl rand -hex 32`).
func NewSigner(audience, caller, kid, keyHex string) (*Signer, error) {
	return detectioncall.NewSigner(audience, caller, kid, keyHex)
}
