package boundary

// rt-counterfeit X1env: TestRouteEvidenceCoverageGate skipped itself when ZBM_ROUTE_EVIDENCE_CHILD was set, and that
// variable could be set from the PARENT environment, so the whole gate could be switched off from outside. The
// child run selects only TestRecordedRouteEvidence with -run, so the gate never runs inside its own child and needs
// no skip at all. Rule: no route-drift or boundary test reads the environment to decide whether to run.

import (
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"path/filepath"
	"strings"
	"testing"
)

// gateTests: the drift/boundary tests that must never skip, by file (module-relative) and function.
var gateTests = map[string][]string{
	"internal/client/route_evidence_test.go":  {"TestRecordedRouteEvidence", "TestRouteEvidenceCoverageGate"},
	"internal/client/route_inventory_test.go": {"TestDetectionClientCallsExactlyTheInventoriedRoutes"},
	"internal/client/boundary_child_test.go":  {"TestNetworkBoundaryHoldsFromThisPackage"},
	"internal/boundary/boundary_test.go":      {"TestNetworkImportBoundary"},
	"internal/boundary/surface_test.go":       {"TestDetectionCallSurface"},
}

func skipProblems(file string, src any, funcs []string) []string {
	fset := token.NewFileSet()
	f, err := parser.ParseFile(fset, file, src, 0)
	if err != nil {
		return []string{err.Error()}
	}
	var probs []string
	found := map[string]bool{}
	for _, d := range f.Decls {
		fd, ok := d.(*ast.FuncDecl)
		if !ok || fd.Body == nil || !contains(funcs, fd.Name.Name) {
			continue
		}
		found[fd.Name.Name] = true
		ast.Inspect(fd.Body, func(n ast.Node) bool {
			sel, ok := n.(*ast.SelectorExpr)
			if !ok {
				return true
			}
			name := sel.Sel.Name
			if name == "Skip" || name == "Skipf" || name == "SkipNow" ||
				(fmt.Sprint(sel.X) == "os" && (name == "Getenv" || name == "LookupEnv" || name == "Environ")) {
				// os.Environ() passed through to a child process is fine; reading it to branch is not. Only the
				// gate's child command may use it, and only as cmd.Env = append(os.Environ(), ...).
				if name == "Environ" {
					return true
				}
				probs = append(probs, fmt.Sprintf("%s:%d: %s uses %s.%s (a gate must not be switchable from the "+
					"environment)", filepath.Base(file), fset.Position(sel.Pos()).Line, fd.Name.Name, sel.X, name))
			}
			return true
		})
	}
	for _, fn := range funcs {
		if !found[fn] {
			probs = append(probs, fmt.Sprintf("%s: gate test %s is missing", filepath.Base(file), fn))
		}
	}
	return probs
}

func TestGatesCannotBeSkippedFromTheEnvironment(t *testing.T) {
	root := moduleRoot(t)
	var probs []string
	for rel, funcs := range gateTests {
		probs = append(probs, skipProblems(filepath.Join(root, filepath.FromSlash(rel)), nil, funcs)...)
	}
	if len(probs) != 0 {
		t.Fatalf("%s", strings.Join(probs, "\n"))
	}
}

func TestSkipRuleNamesThePlantedSelfSkip(t *testing.T) {
	planted := `package client
import ("os"; "testing")
func TestRouteEvidenceCoverageGate(t *testing.T) {
	if os.Getenv("ZBM_ROUTE_EVIDENCE_CHILD") != "" {
		t.Skip("inside the gate's own recorded run")
	}
}
`
	if probs := skipProblems("x_test.go", planted, []string{"TestRouteEvidenceCoverageGate"}); len(probs) != 2 {
		t.Fatalf("the X1env self-skip must be named twice (Getenv, Skip): %v", probs)
	}
}
