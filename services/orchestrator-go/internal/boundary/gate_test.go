package boundary

// Gate integrity (ADR 0055). Round 3 (X1env): the coverage gate skipped itself on an environment variable. Round 4
// (G-main, G-helper): a TestMain that exits on an environment variable, and a helper that reads the environment
// through an aliased import and calls SkipNow, switched the gate off without touching a listed gate function.
//
// Rule, judged on TYPES over every test file of the gate packages (internal/boundary, internal/client), not on names
// in a few functions: no TestMain; no external test package; no use (call or method value, through any alias or
// helper) of (*testing.common).Skip/Skipf/SkipNow, os.Exit, or an environment read (os.Getenv, os.LookupEnv,
// os.Environ, os.ExpandEnv, syscall.Getenv, syscall.Environ) - except os.LookupEnv inside childEnv, which builds a
// child go command's environment from a fixed list of names and sets GOFLAGS itself. Child runs are judged on their
// -json result, never on text.
//
// Not judged (ADR 0055): the environment of the CI job that runs `go test` itself (GOFLAGS there is CI config).

import (
	"bytes"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

var gatePackages = []string{"internal/boundary", "internal/client"}

// forbiddenInGates: functions a gate test may not use, by types.Func.FullName().
var forbiddenInGates = map[string]string{
	"(*testing.common).Skip":    "skips a test",
	"(*testing.common).Skipf":   "skips a test",
	"(*testing.common).SkipNow": "skips a test",
	"os.Exit":                   "ends the test binary",
	"os.Getenv":                 "reads the environment",
	"os.LookupEnv":              "reads the environment",
	"os.Environ":                "reads the environment",
	"os.ExpandEnv":              "reads the environment",
	"syscall.Getenv":            "reads the environment",
	"syscall.Environ":           "reads the environment",
}

// childEnvNames: what childEnv passes through from the parent; everything else (GOFLAGS, ZBM_*, ...) is dropped.
var childEnvNames = []string{"PATH", "HOME", "GOCACHE", "GOMODCACHE", "GOPATH", "GOROOT", "TMPDIR", "GOTMPDIR"}

// childEnv: the environment of a child go command run by a gate: a fixed list of names from the parent, and the go
// settings set here (a parent GOFLAGS such as -run=^$ could otherwise switch the child's tests off).
func childEnv() []string {
	env := []string{"GOFLAGS=-mod=mod", "GOPROXY=off", "GOTELEMETRY=off", "GOTOOLCHAIN=local"}
	for _, n := range childEnvNames {
		if v, ok := os.LookupEnv(n); ok {
			env = append(env, n+"="+v)
		}
	}
	return env
}

type testListed struct {
	ImportPath   string
	Dir          string
	Export       string
	GoFiles      []string
	TestGoFiles  []string
	XTestGoFiles []string
	Error        *struct{ Err string }
}

// gateProblems type-checks the test variant of every gate package under root and judges what it uses.
func gateProblems(root string) ([]string, error) {
	modPath, err := modulePath(root)
	if err != nil {
		return nil, err
	}
	var args []string
	for _, p := range gatePackages {
		args = append(args, "./"+p)
	}
	cmd := exec.Command(goTool(), append([]string{"list", "-e", "-test", "-export", "-deps", "-json"}, args...)...)
	cmd.Dir = root
	cmd.Env = childEnv()
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		return nil, fmt.Errorf("go list -test: %v\n%s", err, stderr.String())
	}
	var pkgs []testListed
	dec := json.NewDecoder(bytes.NewReader(out))
	for {
		var p testListed
		if err := dec.Decode(&p); err == io.EOF {
			break
		} else if err != nil {
			return nil, err
		}
		pkgs = append(pkgs, p)
	}
	var probs []string
	for _, rel := range gatePackages {
		full := modPath + "/" + rel
		suffix := " [" + full + ".test]"
		exports := map[string]string{}
		for _, p := range pkgs {
			if p.Export == "" {
				continue
			}
			plain, isVariant := p.ImportPath, false
			if i := strings.Index(plain, " ["); i >= 0 {
				if !strings.HasSuffix(plain, suffix) {
					continue
				}
				plain, isVariant = plain[:i], true
			}
			if _, ok := exports[plain]; !ok || isVariant {
				exports[plain] = p.Export
			}
		}
		var target, plainPkg *testListed
		for i := range pkgs {
			switch pkgs[i].ImportPath {
			case full + suffix:
				target = &pkgs[i]
			case full:
				plainPkg = &pkgs[i]
			}
		}
		if target == nil {
			target = plainPkg // no internal test files: nothing of this package's tests to type-check but its files
		}
		if target == nil {
			probs = append(probs, rel+": gate package not found (fail closed)")
			continue
		}
		if target.Error != nil {
			probs = append(probs, fmt.Sprintf("%s: gate package does not build (fail closed): %s", rel, target.Error.Err))
			continue
		}
		xtests := target.XTestGoFiles
		if plainPkg != nil && len(xtests) == 0 {
			xtests = plainPkg.XTestGoFiles
		}
		for _, name := range xtests {
			probs = append(probs, fmt.Sprintf("%s/%s: external test package in a gate package (not judged here; "+
				"refused)", rel, name))
		}
		fset := token.NewFileSet()
		var files []*ast.File
		seenFile := map[string]bool{}
		for _, name := range append(append([]string{}, target.GoFiles...), target.TestGoFiles...) {
			if seenFile[name] {
				continue // the test variant lists its test files under GoFiles too
			}
			seenFile[name] = true
			f, err := parser.ParseFile(fset, filepath.Join(target.Dir, name), nil, parser.SkipObjectResolution)
			if err != nil {
				return nil, err
			}
			files = append(files, f)
		}
		imp := importer.ForCompiler(fset, "gc", func(path string) (io.ReadCloser, error) {
			e, ok := exports[path]
			if !ok {
				return nil, fmt.Errorf("no export data for %s", path)
			}
			return os.Open(e)
		})
		info := &types.Info{Uses: map[*ast.Ident]types.Object{}, Defs: map[*ast.Ident]types.Object{}}
		var tErrs []string
		conf := types.Config{Importer: imp, Error: func(err error) { tErrs = append(tErrs, err.Error()) }}
		_, _ = conf.Check(full, fset, files, info)
		if len(tErrs) > 0 {
			probs = append(probs, fmt.Sprintf("%s: gate package does not type-check (fail closed): %s", rel,
				strings.Join(tErrs, "; ")))
			continue
		}
		encl := func(pos token.Pos) string {
			for _, f := range files {
				for _, d := range f.Decls {
					if fd, ok := d.(*ast.FuncDecl); ok && pos >= fd.Pos() && pos <= fd.End() {
						return fd.Name.Name
					}
				}
			}
			return ""
		}
		at := func(pos token.Pos) string {
			p := fset.Position(pos)
			return fmt.Sprintf("%s/%s:%d", rel, filepath.Base(p.Filename), p.Line)
		}
		for id, obj := range info.Uses {
			fn, ok := obj.(*types.Func)
			if !ok {
				continue
			}
			why, bad := forbiddenInGates[fn.FullName()]
			if !bad || (fn.FullName() == "os.LookupEnv" && encl(id.Pos()) == "childEnv") {
				continue
			}
			probs = append(probs, fmt.Sprintf("%s: uses %s (%s): a gate must not be switchable from the "+
				"environment", at(id.Pos()), fn.FullName(), why))
		}
		for id, obj := range info.Defs {
			if fn, ok := obj.(*types.Func); ok && fn.Name() == "TestMain" && fn.Parent() == fn.Pkg().Scope() {
				probs = append(probs, fmt.Sprintf("%s: TestMain in a gate package (it decides whether any test runs)",
					at(id.Pos())))
			}
		}
	}
	sort.Strings(probs)
	return probs, nil
}

func TestGatesCannotBeSkippedFromTheEnvironment(t *testing.T) {
	probs, err := gateProblems(moduleRoot(t))
	if err != nil {
		t.Fatalf("the gate rule could not run (fail closed): %v", err)
	}
	if len(probs) != 0 {
		t.Fatalf("%s", strings.Join(probs, "\n"))
	}
}

// gatePlants: the round-3 and round-4 shapes, planted in a scratch copy; each must be named at its own file.
var gatePlants = map[string]map[string]string{
	"X1env-self-skip": {"internal/client/zz_rt_skip_test.go": "package client\n\nimport (\n\t\"os\"\n\t\"testing\"\n)\n\n" +
		"func rtGate(t *testing.T) {\n\tif os.Getenv(\"ZBM_ROUTE_EVIDENCE_CHILD\") != \"\" {\n\t\tt.Skip(\"x\")\n\t}\n}\n"},
	"G-main": {"internal/boundary/zz_rt_main_test.go": "package boundary\n\nimport (\n\t\"os\"\n\t\"testing\"\n)\n\n" +
		"func TestMain(m *testing.M) {\n\tif os.Getenv(\"ZBM_RT_FAST\") != \"\" {\n\t\tos.Exit(0)\n\t}\n\tos.Exit(m.Run())\n}\n"},
	"G-helper": {"internal/boundary/zz_rt_helper_test.go": "package boundary\n\nimport (\n\txos \"os\"\n\t\"testing\"\n)\n\n" +
		"func gateGuard(t *testing.T) {\n\tif _, ok := xos.LookupEnv(\"ZBM_RT_FAST\"); ok {\n\t\tt.SkipNow()\n\t}\n}\n"},
	"skipnow-only": {"internal/client/zz_rt_skipnow_test.go": "package client\n\nimport \"testing\"\n\n" +
		"func rtS(t *testing.T) { f := t.SkipNow; f() }\n"},
	"lookupenv-only": {"internal/client/zz_rt_lookup_test.go": "package client\n\nimport e \"os\"\n\n" +
		"var rtFast, _ = e.LookupEnv(\"ZBM_RT_FAST\")\n"},
	"syscall-getenv": {"internal/boundary/zz_rt_sys_test.go": "package boundary\n\nimport \"syscall\"\n\n" +
		"var rtFast, _ = syscall.Getenv(\"ZBM_RT_FAST\")\n"},
	"lookupenv-outside-childenv": {"internal/boundary/zz_rt_ce_test.go": "package boundary\n\nimport \"os\"\n\n" +
		"func notChildEnv() bool { _, ok := os.LookupEnv(\"ZBM_RT_FAST\"); return ok }\n"},
	"testmain-only": {"internal/client/zz_rt_tm_test.go": "package client\n\nimport \"testing\"\n\n" +
		"func TestMain(m *testing.M) { _ = m }\n"},
	"xtest-package": {"internal/boundary/zz_rt_x_test.go": "package boundary_test\n\nimport \"testing\"\n\n" +
		"func TestRTX(t *testing.T) {}\n"},
}

func TestGateRuleNamesEveryPlantedSwitch(t *testing.T) {
	root := moduleRoot(t)
	for name, files := range gatePlants {
		name, files := name, files
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			tree := copyModule(t, root)
			for rel, src := range files {
				if err := os.WriteFile(filepath.Join(tree, filepath.FromSlash(rel)), []byte(src), 0o644); err != nil {
					t.Fatal(err)
				}
			}
			probs, err := gateProblems(tree)
			if err != nil {
				t.Fatalf("planted %s: rule could not run: %v", name, err)
			}
			hit := ""
			for _, p := range probs {
				for rel := range files {
					if strings.HasPrefix(p, rel) {
						hit = p
					}
				}
			}
			if hit == "" {
				t.Fatalf("planted %s was NOT named by the gate rule: %v", name, probs)
			}
			t.Logf("GATE_CAUGHT %s: %s", name, hit)
		})
	}
}

// TestChildEnvDropsEverythingButTheFixedList: a parent GOFLAGS or ZBM_* never reaches a child gate run.
func TestChildEnvDropsEverythingButTheFixedList(t *testing.T) {
	t.Setenv("GOFLAGS", "-run=^$")
	t.Setenv("ZBM_RT_FAST", "1")
	for _, kv := range childEnv() {
		k := kv[:strings.Index(kv, "=")]
		if k == "GOFLAGS" && kv != "GOFLAGS=-mod=mod" {
			t.Fatalf("GOFLAGS passed through: %s", kv)
		}
		if !contains(childEnvNames, k) && !contains([]string{"GOFLAGS", "GOPROXY", "GOTELEMETRY", "GOTOOLCHAIN"}, k) {
			t.Fatalf("childEnv passed %s", k)
		}
	}
}
