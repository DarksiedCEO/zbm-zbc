// Package boundary holds orchestrator-go's network import boundary (ADR 0055, creds-4 redesign #2).
//
// The rule, by construction: only internal/detectioncall (the choke point: one typed method per allowlisted
// detection-py route, plus the ledger-rust client that shares its transport) may send HTTP. Every other package is
// judged on what it IMPORTS and on the TYPES it uses, never on which lines a test happened to execute, so init(),
// goroutines, error paths, aliases, method values and interface dispatch (red-team G1-G4b, P1-P2) cannot hide a
// call: a package that cannot name net/http, and holds no value whose type is from it, cannot send a request.
//
// What is judged, for every non-test .go file of the module:
//   - imports, read from EVERY file whatever its build constraint (go/parser, constraints not evaluated), so a
//     build-tagged file (G7) is judged like any other;
//   - types, by go/types over the export data of `go list -export`, once with the default build and once per build
//     tag that appears anywhere in the module: every expression and every used object in a non-exempt package
//     whose type mentions a forbidden package (net, net/http, ... ) is named, so an exempt package cannot hand a
//     *http.Client (or a func that takes an *http.Request) to one that is not;
//   - //go:linkname and import "C" anywhere outside the exceptions.
//
// A package that does not build or type-check is a failure (fail closed), never skipped. No test of this package
// reads the environment or can skip (gate_test.go judges that on types); child go commands get childEnv().
//
// This is a LINT (defence in depth), not the guarantee: a static reading of Go cannot prove that no code reaches the
// network (round 4 found os.StartProcess, syscall in an exempt package, a nested module under testdata, assembly).
// What is guaranteed is detection-py's verifier allowlist per caller identity (ADR 0055).
//
// Not judged here (ADR 0055 says so): code inside an exempt package (each is listed in exemptPackages with its
// reason; the choke point's own shape is pinned by TestDetectionCallSurface), and _test.go files, which never ship.
package boundary

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"go/ast"
	"go/build/constraint"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"testing"
)

type pkgKind int

const (
	kindDefault  pkgKind = iota
	kindChoke            // the one package that sends HTTP to detection-py and ledger-rust
	kindServer           // may import net/http for SERVING; may not construct or use an outbound client
	kindOutbound         // a real outbound exception to a service that is not detection-py; listed with its reason
)

type exemptPackage struct {
	kind   pkgKind
	allow  []string // forbidden imports this package may still use
	reason string
}

// exemptPackages: every package that may import a forbidden package, by module-relative path, with why. Adding a
// package here is a security decision that ADR 0055 must record.
var exemptPackages = map[string]exemptPackage{
	"internal/detectioncall": {kindChoke, []string{"net", "net/http"},
		"the choke point: one typed method per allowlisted detection-py route (TestDetectionCallSurface) and the " +
			"ledger-rust client that shares the transport"},
	"cmd/orchestrator": {kindServer, []string{"net", "net/http", "syscall"},
		"serves the orchestrator API (net/http server, net listener) and handles SIGTERM (syscall); builds no client"},
	"internal/edge": {kindServer, []string{"net/http"},
		"inbound edge middleware (client IP, rate limit, allowlist) for the two servers; builds no client"},
	"cmd/stripe-gateway": {kindOutbound, []string{"net", "net/http"},
		"serves Stripe webhooks and forwards each verified event to finance (STRIPE_GATEWAY_FINANCE_URL); a " +
			"separate service that holds no detection-py credential (no bearer, no svcid key)"},
}

// forbiddenImport: what a package outside exemptPackages may never import.
func forbiddenImport(path, modPath string) (bool, string) {
	switch {
	case path == "C":
		return true, "cgo"
	case path == "net/url" || path == "net/netip":
		return false, "" // value types only: they cannot open a connection
	case path == "net" || strings.HasPrefix(path, "net/"):
		return true, "network"
	case path == "crypto/tls" || path == "log/syslog" || path == "expvar":
		return true, "network"
	case path == "os/exec" || path == "syscall" || strings.HasPrefix(path, "golang.org/x/sys"):
		return true, "process or raw system call (curl, sockets)"
	case path == "unsafe" || path == "plugin" || path == "reflect" || strings.HasPrefix(path, "runtime/cgo"):
		return true, "reaches code or values without naming their types"
	case path == modPath+"/internal/detectioncall":
		return false, "" // the typed choke point: anyone may call its route methods
	case strings.HasPrefix(path, modPath+"/"):
		return false, ""
	case strings.Contains(strings.SplitN(path, "/", 2)[0], "."):
		return true, "third-party module (an HTTP library or anything else not reviewed here)"
	}
	return false, ""
}

// typeForbidden: packages whose types a non-exempt package may not hold or use at all.
func typeForbidden(pkgPath string) bool {
	if pkgPath == "net/url" || pkgPath == "net/netip" {
		return false
	}
	return pkgPath == "net" || strings.HasPrefix(pkgPath, "net/") || pkgPath == "crypto/tls" ||
		pkgPath == "os/exec" || pkgPath == "syscall" || pkgPath == "reflect" || pkgPath == "unsafe"
}

// outboundObjects: what a kindServer package may not use (it serves; it does not send).
var outboundObjects = map[string]map[string]bool{
	"net/http": {"Client": true, "Transport": true, "DefaultClient": true, "DefaultTransport": true, "Get": true,
		"Post": true, "Head": true, "PostForm": true, "NewRequest": true, "NewRequestWithContext": true,
		"RoundTripper": true, "NewFileTransport": true, "NewFileTransportFS": true, "ProxyFromEnvironment": true,
		"ProxyURL": true},
	"net": {"Dial": true, "DialTimeout": true, "DialIP": true, "DialTCP": true, "DialUDP": true, "DialUnix": true,
		"Dialer": true, "Resolver": true, "DefaultResolver": true},
}

type problem struct {
	Pos  string
	What string
}

func (p problem) String() string { return p.Pos + ": " + p.What }

type fileInfo struct {
	rel     string // module-relative path
	imports []string
	tags    []string
}

// moduleRoot: services/orchestrator-go, two levels up from internal/boundary.
func moduleRoot(t *testing.T) string {
	t.Helper()
	root, err := filepath.Abs(filepath.Join("..", ".."))
	if err != nil {
		t.Fatal(err)
	}
	return root
}

func modulePath(root string) (string, error) {
	raw, err := os.ReadFile(filepath.Join(root, "go.mod"))
	if err != nil {
		return "", err
	}
	for _, ln := range strings.Split(string(raw), "\n") {
		if strings.HasPrefix(ln, "module ") {
			return strings.TrimSpace(strings.TrimPrefix(ln, "module ")), nil
		}
	}
	return "", errors.New("go.mod has no module line")
}

// scanFiles parses every non-test .go file (all build constraints) for its imports, tags and directives.
func scanFiles(root string) (map[string][]fileInfo, []problem, error) {
	byDir := map[string][]fileInfo{}
	var probs []problem
	fset := token.NewFileSet()
	err := filepath.WalkDir(root, func(p string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			if n := d.Name(); p != root && (n == "testdata" || n == "vendor" || strings.HasPrefix(n, ".") ||
				strings.HasPrefix(n, "_")) {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(p, ".go") || strings.HasSuffix(p, "_test.go") {
			return nil
		}
		rel, _ := filepath.Rel(root, p)
		rel = filepath.ToSlash(rel)
		src, err := os.ReadFile(p)
		if err != nil {
			return err
		}
		f, err := parser.ParseFile(fset, p, src, parser.ImportsOnly|parser.ParseComments)
		if err != nil {
			probs = append(probs, problem{rel, "does not parse (fail closed): " + err.Error()})
			return nil
		}
		fi := fileInfo{rel: rel}
		for _, im := range f.Imports {
			path, _ := strconv.Unquote(im.Path.Value)
			fi.imports = append(fi.imports, path)
		}
		for _, ln := range strings.Split(string(src), "\n") {
			s := strings.TrimSpace(ln)
			if strings.HasPrefix(s, "//go:linkname") {
				probs = append(probs, problem{rel, "//go:linkname reaches another package's internals"})
			}
			if constraint.IsGoBuild(s) || constraint.IsPlusBuild(s) {
				if x, err := constraint.Parse(s); err == nil {
					x.Eval(func(tag string) bool { fi.tags = append(fi.tags, tag); return false })
				}
			}
		}
		dir := filepath.ToSlash(filepath.Dir(rel))
		byDir[dir] = append(byDir[dir], fi)
		return nil
	})
	return byDir, probs, err
}

// importProblems: the syntactic rule, over every file whatever its build constraint.
func importProblems(byDir map[string][]fileInfo, modPath string) []problem {
	var probs []problem
	for dir, files := range byDir {
		ex, exempt := exemptPackages[dir]
		for _, f := range files {
			for _, path := range f.imports {
				bad, why := forbiddenImport(path, modPath)
				if exempt && contains(ex.allow, path) {
					bad = false
				}
				if path == modPath+"/internal/boundary" {
					bad, why = true, "test-only package"
				}
				if bad {
					probs = append(probs, problem{f.rel, fmt.Sprintf("imports %q (%s); only %s may (ADR 0055)", path,
						why, exemptList(path))})
				}
			}
		}
	}
	return probs
}

func exemptList(path string) string {
	var who []string
	for dir, ex := range exemptPackages {
		if contains(ex.allow, path) {
			who = append(who, dir)
		}
	}
	sort.Strings(who)
	if len(who) == 0 {
		return "no package"
	}
	return strings.Join(who, ", ")
}

func contains(xs []string, x string) bool {
	for _, y := range xs {
		if y == x {
			return true
		}
	}
	return false
}

// --- types -------------------------------------------------------------------------------------------------------

type listedPkg struct {
	ImportPath string
	Dir        string
	Export     string
	GoFiles    []string
	CgoFiles   []string
	Standard   bool
	Module     *struct{ Path string }
	Error      *struct{ Err string }
	DepsErrors []*struct{ Err string }
}

func goTool() string {
	if p := filepath.Join(runtime.GOROOT(), "bin", "go"); fileExists(p) {
		return p
	}
	return "go"
}

func fileExists(p string) bool { _, err := os.Stat(p); return err == nil }

func goList(root, tags string) ([]listedPkg, error) {
	args := []string{"list", "-e", "-export", "-deps", "-json"}
	if tags != "" {
		args = append(args, "-tags", tags)
	}
	cmd := exec.Command(goTool(), append(args, "./...")...)
	cmd.Dir = root
	cmd.Env = childEnv()
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		return nil, fmt.Errorf("go list (tags %q): %v\n%s", tags, err, stderr.String())
	}
	var pkgs []listedPkg
	dec := json.NewDecoder(bytes.NewReader(out))
	for {
		var p listedPkg
		if err := dec.Decode(&p); err == io.EOF {
			break
		} else if err != nil {
			return nil, err
		}
		pkgs = append(pkgs, p)
	}
	return pkgs, nil
}

// mentions: t names a type declared in a package for which bad is true (through pointers, slices, maps, channels,
// arrays, func signatures, tuples, anonymous structs and interfaces, aliases and type arguments). A named type from
// another package is judged by its own name only: a struct of the choke point that keeps an *http.Client in an
// unexported field is not "an *http.Client" to its holder.
func mentions(t types.Type, bad func(string) bool, seen map[types.Type]bool) bool {
	if t == nil || seen[t] {
		return false
	}
	seen[t] = true
	switch x := t.(type) {
	case *types.Alias:
		if o := x.Obj(); o.Pkg() != nil && bad(o.Pkg().Path()) {
			return true
		}
		return mentions(types.Unalias(x), bad, seen)
	case *types.Named:
		if o := x.Obj(); o.Pkg() != nil && bad(o.Pkg().Path()) {
			return true
		}
		if ta := x.TypeArgs(); ta != nil {
			for i := 0; i < ta.Len(); i++ {
				if mentions(ta.At(i), bad, seen) {
					return true
				}
			}
		}
		return false
	case *types.Pointer:
		return mentions(x.Elem(), bad, seen)
	case *types.Slice:
		return mentions(x.Elem(), bad, seen)
	case *types.Array:
		return mentions(x.Elem(), bad, seen)
	case *types.Chan:
		return mentions(x.Elem(), bad, seen)
	case *types.Map:
		return mentions(x.Key(), bad, seen) || mentions(x.Elem(), bad, seen)
	case *types.Signature:
		return mentions(x.Params(), bad, seen) || mentions(x.Results(), bad, seen) ||
			(x.Recv() != nil && mentions(x.Recv().Type(), bad, seen))
	case *types.Tuple:
		for i := 0; i < x.Len(); i++ {
			if mentions(x.At(i).Type(), bad, seen) {
				return true
			}
		}
	case *types.Struct:
		for i := 0; i < x.NumFields(); i++ {
			if mentions(x.Field(i).Type(), bad, seen) {
				return true
			}
		}
	case *types.Interface:
		for i := 0; i < x.NumMethods(); i++ {
			if mentions(x.Method(i).Type(), bad, seen) {
				return true
			}
		}
		for i := 0; i < x.NumEmbeddeds(); i++ {
			if mentions(x.EmbeddedType(i), bad, seen) {
				return true
			}
		}
	case *types.TypeParam:
		return mentions(x.Constraint(), bad, seen)
	}
	return false
}

// typeProblems type-checks every module package of one build configuration and judges what it uses.
// listPackages is goList; the fail-closed test replaces it to hand the checker a package that does not type-check.
var listPackages = goList

func typeProblems(root, modPath, tags string) ([]problem, error) {
	pkgs, err := listPackages(root, tags)
	if err != nil {
		return nil, err
	}
	exports := map[string]string{}
	for _, p := range pkgs {
		if p.Export != "" {
			exports[p.ImportPath] = p.Export
		}
	}
	cfgName := "default build"
	if tags != "" {
		cfgName = "-tags " + tags
	}
	var probs []problem
	for _, p := range pkgs {
		if p.Standard || p.Module == nil || p.Module.Path != modPath {
			continue
		}
		rel := strings.TrimPrefix(strings.TrimPrefix(p.ImportPath, modPath), "/")
		if rel == "" {
			rel = "."
		}
		if p.Error != nil || len(p.DepsErrors) > 0 {
			msg := ""
			if p.Error != nil {
				msg = p.Error.Err
			}
			for _, e := range p.DepsErrors {
				msg += "; " + e.Err
			}
			probs = append(probs, problem{rel, fmt.Sprintf("does not build (%s), so it cannot be judged (fail closed): %s",
				cfgName, msg)})
			continue
		}
		if len(p.CgoFiles) > 0 {
			probs = append(probs, problem{rel, "uses cgo"})
			continue
		}
		ex, exempt := exemptPackages[rel]
		if exempt && (ex.kind == kindChoke || ex.kind == kindOutbound) {
			continue // judged by its own pinned shape (choke) or recorded as an exception (outbound)
		}
		fset := token.NewFileSet()
		var files []*ast.File
		for _, name := range p.GoFiles {
			f, err := parser.ParseFile(fset, filepath.Join(p.Dir, name), nil, parser.SkipObjectResolution)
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
		info := &types.Info{Types: map[ast.Expr]types.TypeAndValue{}, Uses: map[*ast.Ident]types.Object{},
			Defs: map[*ast.Ident]types.Object{}, Selections: map[*ast.SelectorExpr]*types.Selection{}}
		var tErrs []string
		conf := types.Config{Importer: imp, Error: func(err error) { tErrs = append(tErrs, err.Error()) }}
		_, _ = conf.Check(p.ImportPath, fset, files, info)
		if len(tErrs) > 0 {
			probs = append(probs, problem{rel, fmt.Sprintf("does not type-check (%s), so it cannot be judged (fail "+
				"closed): %s", cfgName, strings.Join(tErrs, "; "))})
			continue
		}
		pos := func(n ast.Node) string {
			ps := fset.Position(n.Pos())
			r, _ := filepath.Rel(root, ps.Filename)
			return fmt.Sprintf("%s:%d:%d", filepath.ToSlash(r), ps.Line, ps.Column)
		}
		if exempt && ex.kind == kindServer {
			probs = append(probs, serverProblems(info, pos, cfgName)...)
			continue
		}
		seenPos := map[string]bool{}
		add := func(n ast.Node, what string) {
			k := pos(n)
			if !seenPos[k] {
				seenPos[k] = true
				probs = append(probs, problem{k, what + " (" + cfgName + ")"})
			}
		}
		for id, obj := range info.Uses {
			if obj.Pkg() != nil && typeForbidden(obj.Pkg().Path()) {
				add(id, fmt.Sprintf("uses %s.%s", obj.Pkg().Path(), obj.Name()))
			} else if mentions(obj.Type(), typeForbidden, map[types.Type]bool{}) {
				add(id, fmt.Sprintf("uses %s, whose type %s is from a network/process package", id.Name, obj.Type()))
			}
		}
		for e, tv := range info.Types {
			if mentions(tv.Type, typeForbidden, map[types.Type]bool{}) {
				add(e, fmt.Sprintf("holds a value of type %s (from a network/process package)", tv.Type))
			}
		}
		for id, obj := range info.Defs {
			if obj != nil && mentions(obj.Type(), typeForbidden, map[types.Type]bool{}) {
				add(id, fmt.Sprintf("declares %s of type %s (from a network/process package)", id.Name, obj.Type()))
			}
		}
	}
	return probs, nil
}

// serverProblems: a server package may use net/http to serve, never to send.
func serverProblems(info *types.Info, pos func(ast.Node) string, cfgName string) []problem {
	var probs []problem
	isOutbound := func(o types.Object) bool {
		if o == nil || o.Pkg() == nil {
			return false
		}
		if o.Parent() != nil && o.Parent() == o.Pkg().Scope() && outboundObjects[o.Pkg().Path()][o.Name()] {
			return true // a package-level outbound object (http.Get, http.Client, net.Dial, ...)
		}
		if fn, ok := o.(*types.Func); ok {
			if sig, ok := fn.Type().(*types.Signature); ok && sig.Recv() != nil {
				rt := sig.Recv().Type()
				if p, ok := rt.(*types.Pointer); ok {
					rt = p.Elem()
				}
				if n, ok := rt.(*types.Named); ok && n.Obj().Pkg() != nil &&
					outboundObjects[n.Obj().Pkg().Path()][n.Obj().Name()] {
					return true
				}
			}
		}
		return false
	}
	for id, obj := range info.Uses {
		if isOutbound(obj) {
			probs = append(probs, problem{pos(id), fmt.Sprintf("a server package uses outbound %s.%s (%s)",
				obj.Pkg().Path(), obj.Name(), cfgName)})
		}
	}
	for e, tv := range info.Types {
		if namedOutbound(tv.Type) {
			probs = append(probs, problem{pos(e), fmt.Sprintf("a server package holds an outbound %s (%s)", tv.Type,
				cfgName)})
		}
	}
	return probs
}

func namedOutbound(t types.Type) bool {
	for {
		switch x := t.(type) {
		case *types.Pointer:
			t = x.Elem()
			continue
		case *types.Alias:
			t = types.Unalias(x)
			continue
		case *types.Named:
			o := x.Obj()
			return o.Pkg() != nil && outboundObjects[o.Pkg().Path()][o.Name()]
		}
		return false
	}
}

// checkModule runs every rule over the module at root and returns what it found, sorted.
func checkModule(root string) ([]problem, error) {
	modPath, err := modulePath(root)
	if err != nil {
		return nil, err
	}
	byDir, probs, err := scanFiles(root)
	if err != nil {
		return nil, err
	}
	probs = append(probs, importProblems(byDir, modPath)...)
	tagSet := map[string]bool{}
	for _, files := range byDir {
		for _, f := range files {
			for _, tg := range f.tags {
				tagSet[tg] = true
			}
		}
	}
	configs := []string{""}
	for tg := range tagSet {
		if tg == "ignore" || isKnownOSArch(tg) {
			continue // `ignore` files are judged by imports only; GOOS/GOARCH files likewise
		}
		configs = append(configs, tg)
	}
	sort.Strings(configs)
	for _, tags := range configs {
		tp, err := typeProblems(root, modPath, tags)
		if err != nil {
			return nil, err
		}
		probs = append(probs, tp...)
	}
	sort.Slice(probs, func(i, j int) bool { return probs[i].String() < probs[j].String() })
	return probs, nil
}

func isKnownOSArch(tag string) bool {
	switch tag {
	case "linux", "darwin", "windows", "freebsd", "netbsd", "openbsd", "plan9", "solaris", "illumos", "aix",
		"android", "ios", "js", "wasip1", "dragonfly", "hurd", "zos", "unix", "amd64", "arm64", "386", "arm",
		"wasm", "riscv64", "ppc64", "ppc64le", "s390x", "mips", "mipsle", "mips64", "mips64le", "loong64", "cgo",
		"gc", "gccgo", "race", "purego":
		return true
	}
	return strings.HasPrefix(tag, "go1.")
}

// TestNetworkImportBoundary: the real module holds the boundary. No skip of any kind.
func TestNetworkImportBoundary(t *testing.T) {
	root := moduleRoot(t)
	probs, err := checkModule(root)
	if err != nil {
		t.Fatalf("the boundary could not be judged (fail closed): %v", err)
	}
	if len(probs) != 0 {
		var lines []string
		for _, p := range probs {
			lines = append(lines, p.String())
		}
		t.Fatalf("network import boundary (ADR 0055): only internal/detectioncall may send HTTP; send every "+
			"detection-py request through its typed route methods.\n  %s", strings.Join(lines, "\n  "))
	}
}

// TestExemptPackagesExist: an exception for a package that is gone is a stale grant; remove it.
func TestExemptPackagesExist(t *testing.T) {
	root := moduleRoot(t)
	for dir, ex := range exemptPackages {
		if ex.reason == "" {
			t.Errorf("%s: exemption without a reason", dir)
		}
		if !fileExists(filepath.Join(root, filepath.FromSlash(dir))) {
			t.Errorf("%s: exempt package does not exist", dir)
		}
	}
}
