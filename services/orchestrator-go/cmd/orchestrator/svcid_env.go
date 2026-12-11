package main

import (
	"crypto/subtle"
	"fmt"
	"strings"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
)

// Per-service identity toward detection-py (ADR 0055), behind ORCHESTRATOR_SERVICE_IDENTITY:
//   - unset / "off": nil signer; main keeps the DETECTION_SERVICE_TOKEN bearer path unchanged and reads no
//     DETECTION_SVCID_* variable.
//   - "on": DETECTION_SVCID_KEY_ID and DETECTION_SVCID_KEY are required; every detection call is signed as caller
//     "orchestrator" and carries no bearer. DETECTION_SERVICE_TOKEN is then optional and never sent.
//   - anything else: refuse to start.
const (
	svcidModeEnv  = "ORCHESTRATOR_SERVICE_IDENTITY"
	svcidKidEnv   = "DETECTION_SVCID_KEY_ID"
	svcidKeyEnv   = "DETECTION_SVCID_KEY"
	svcidCallerID = "orchestrator"
)

func detectionSignerFromEnv(getenv func(string) string) (*client.Signer, error) {
	switch strings.ToLower(strings.TrimSpace(getenv(svcidModeEnv))) {
	case "", "off":
		return nil, nil
	case "on":
	default:
		return nil, fmt.Errorf("%s must be off or on", svcidModeEnv)
	}
	kid, key := strings.TrimSpace(getenv(svcidKidEnv)), strings.TrimSpace(getenv(svcidKeyEnv))
	if kid == "" || key == "" {
		return nil, fmt.Errorf("%s=on needs %s and %s (fail closed, not open)", svcidModeEnv, svcidKidEnv, svcidKeyEnv)
	}
	if err := checkRef(svcidKeyEnv, key); err != nil {
		return nil, err
	}
	for _, other := range []string{inboundTokenName, "LEDGER_SERVICE_TOKEN", "DETECTION_SERVICE_TOKEN"} {
		if v := getenv(other); v != "" && subtle.ConstantTimeCompare([]byte(v), []byte(key)) == 1 {
			return nil, fmt.Errorf("%s must differ from %s", svcidKeyEnv, other)
		}
	}
	s, err := client.NewSigner(client.DetectionAudience, svcidCallerID, kid, key)
	if err != nil {
		return nil, fmt.Errorf("%s/%s: %w", svcidKidEnv, svcidKeyEnv, err)
	}
	return s, nil
}
