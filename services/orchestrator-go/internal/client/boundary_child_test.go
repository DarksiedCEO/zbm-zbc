package client

// The network import boundary (internal/boundary, ADR 0055 creds-4 redesign #2) also runs as part of this package's
// suite, so a run of this package alone cannot pass while the boundary fails: a child `go test` runs the boundary,
// surface and no-skip rules over the whole module. No skip of any kind.

import (
	"os"
	"os/exec"
	"strings"
	"testing"
)

func TestNetworkBoundaryHoldsFromThisPackage(t *testing.T) {
	root, _ := moduleRootAndPath(t)
	cmd := exec.Command(goTool(), "test", "-count=1", "-run",
		"^(TestNetworkImportBoundary|TestDetectionCallSurface|TestGatesCannotBeSkippedFromTheEnvironment)$",
		"./internal/boundary/")
	cmd.Dir = root
	cmd.Env = os.Environ()
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("the network import boundary fails (ADR 0055; only internal/detectioncall may send):\n%s", out)
	}
	if !strings.Contains(string(out), "ok") {
		t.Fatalf("the boundary did not run:\n%s", out)
	}
}
