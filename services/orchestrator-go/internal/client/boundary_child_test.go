package client

// The network import boundary lint and the gate rule (internal/boundary, ADR 0055) also run as part of this
// package's suite. The child gets a scrubbed environment (childEnv: a fixed list of names; GOFLAGS set here, so a
// parent GOFLAGS=-run=... cannot empty it) and is judged on its -json events: each named test must report "pass".

import (
	"bufio"
	"bytes"
	"encoding/json"
	"os"
	"os/exec"
	"strings"
	"testing"
)

var childEnvNames = []string{"PATH", "HOME", "GOCACHE", "GOMODCACHE", "GOPATH", "GOROOT", "TMPDIR", "GOTMPDIR"}

// childEnv: the only place this package reads the environment (internal/boundary's gate rule allows os.LookupEnv
// here and nowhere else).
func childEnv() []string {
	env := []string{"GOFLAGS=-mod=mod", "GOPROXY=off", "GOTELEMETRY=off", "GOTOOLCHAIN=local"}
	for _, n := range childEnvNames {
		if v, ok := os.LookupEnv(n); ok {
			env = append(env, n+"="+v)
		}
	}
	return env
}

var boundaryGateTests = []string{"TestNetworkImportBoundary", "TestDetectionCallSurface",
	"TestGatesCannotBeSkippedFromTheEnvironment"}

// childResults runs `go test -json` and returns the final action of each top-level test it reports.
func childResults(root string, args ...string) (map[string]string, []byte, error) {
	cmd := exec.Command(goTool(), append([]string{"test", "-count=1", "-json"}, args...)...)
	cmd.Dir = root
	cmd.Env = childEnv()
	out, err := cmd.Output()
	res := map[string]string{}
	sc := bufio.NewScanner(bytes.NewReader(out))
	sc.Buffer(make([]byte, 1<<20), 1<<24)
	for sc.Scan() {
		var ev struct{ Action, Test string }
		if json.Unmarshal(sc.Bytes(), &ev) != nil || ev.Test == "" || strings.Contains(ev.Test, "/") {
			continue
		}
		if ev.Action == "pass" || ev.Action == "fail" || ev.Action == "skip" {
			res[ev.Test] = ev.Action
		}
	}
	return res, out, err
}

func TestNetworkBoundaryHoldsFromThisPackage(t *testing.T) {
	root, _ := moduleRootAndPath(t)
	res, out, err := childResults(root, "-run", "^("+strings.Join(boundaryGateTests, "|")+")$", "./internal/boundary/")
	for _, name := range boundaryGateTests {
		if res[name] != "pass" {
			t.Fatalf("%s: %q, want pass (err %v)\n%s", name, res[name], err, out)
		}
	}
	if err != nil {
		t.Fatalf("the child go test failed: %v\n%s", err, out)
	}
}
