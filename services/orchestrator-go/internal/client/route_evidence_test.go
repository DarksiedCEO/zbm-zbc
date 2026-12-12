package client

// Route drift, judged on RUNTIME EVIDENCE (ADR 0055; creds-4 redesign under the Falcon redesign rule, Dec 11 2026).
//
// Two red-team rounds fooled detection-py's static reading of this package (tests/_svcid_routes.py) nine times with
// calls it could not read: a free function, an unexported method between comment-looking strings, url.JoinPath plus
// httpClient.Post, strings.Join, NewRequest outside the client type. The allowlist held every time; the promise that
// the reading sees every call did not. So the promise now rests on what this package actually sends:
//
//   TestRecordedRouteEvidence     every exported DetectionClient method (bearer and signed) and LedgerClient method
//                                 runs against recording fake upstreams. Each (METHOD, route template) sent to the
//                                 fake detection-py must be on the orchestrator's entry of
//                                 docs/security/service-identity-routes.json (= svc_identity.ROUTE_ALLOWLIST, held
//                                 equal by detection-py's tests) or public, and every allowlisted route must be sent.
//   TestRouteEvidenceCoverageGate runs ONLY TestRecordedRouteEvidence (this package) under
//                                 `go test -coverprofile -coverpkg=./...`, then finds every transport call site in the
//                                 module's non-test code with go/types (http.NewRequest*, (*http.Client).Do/Get/Post/
//                                 Head/PostForm, RoundTrip, and every call of a module function that contains one, such
//                                 as doJSON or rrCall, including method values). A site no recorded test ran fails the
//                                 gate, named by file:line. A call the recording never saw cannot pass unnoticed: either
//                                 it ran under the recording (and was judged) or it did not run (and is named here).
//
// A test elsewhere that calls a planted method against its own server does not count: only TestRecordedRouteEvidence
// feeds the coverage profile.

import (
	"bufio"
	"context"
	"fmt"
	"go/ast"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"runtime"
	"sort"
	"strings"
	"sync"
	"testing"
)

const (
	evidenceChildEnv = "ZBM_ROUTE_EVIDENCE_CHILD"
	evidenceTest     = "TestRecordedRouteEvidence" // the one test whose coverage is evidence
)

// --- recording upstreams ------------------------------------------------------------------------------------------

type recorder struct {
	srv   *httptest.Server
	mu    sync.Mutex
	calls []string            // "METHOD /path"
	by    map[string][]string // "METHOD /path" -> the methods that sent it
	cur   string
}

func newRecorder(t *testing.T, answer func(w http.ResponseWriter, r *http.Request)) *recorder {
	rec := &recorder{by: map[string][]string{}}
	rec.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		k := r.Method + " " + r.URL.Path
		rec.mu.Lock()
		rec.calls = append(rec.calls, k)
		rec.by[k] = append(rec.by[k], rec.cur)
		rec.mu.Unlock()
		answer(w, r)
	}))
	t.Cleanup(rec.srv.Close)
	return rec
}

func (r *recorder) as(name string) { r.mu.Lock(); r.cur = name; r.mu.Unlock() }

func (r *recorder) snapshot() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]string(nil), r.calls...)
}

func detectionAnswer(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	switch {
	case strings.HasPrefix(r.URL.Path, "/fixtures/"):
		_, _ = w.Write([]byte(`[]`))
	case strings.HasPrefix(r.URL.Path, "/agents/"):
		_, _ = w.Write([]byte(`{"findings":[]}`))
	default:
		_, _ = w.Write([]byte(`{}`))
	}
}

func ledgerAnswer(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	switch r.URL.Path {
	case "/ledger/verify":
		_, _ = w.Write([]byte(`{"valid":true,"entries":0}`))
	case "/ledger/entries":
		_, _ = w.Write([]byte(`[]`))
	case "/ledger/events":
		w.WriteHeader(http.StatusCreated)
		_, _ = w.Write([]byte(`{"event_id":"e","entry_hash":"h","duplicate":false}`))
	default:
		_, _ = w.Write([]byte(`{}`))
	}
}

// escapeGuard records every request a client sends through its transport, or through http.DefaultTransport (an
// http.DefaultClient or a fresh &http.Client{}), whatever its host. A request to any host but the recording upstreams
// is refused and named: a planted call with a hard-coded URL cannot run under the recording without being seen.
type escapeGuard struct {
	next    http.RoundTripper
	allowed map[string]bool // host:port of the recording upstreams
	mu      sync.Mutex
	escaped []string
}

func (g *escapeGuard) RoundTrip(r *http.Request) (*http.Response, error) {
	if !g.allowed[r.URL.Host] {
		g.mu.Lock()
		g.escaped = append(g.escaped, r.Method+" "+r.URL.Scheme+"://"+r.URL.Host+r.URL.Path)
		g.mu.Unlock()
		return nil, fmt.Errorf("route evidence: request to %s escaped the recording", r.URL.Host)
	}
	return g.next.RoundTrip(r)
}

func (g *escapeGuard) list() []string {
	g.mu.Lock()
	defer g.mu.Unlock()
	return append([]string(nil), g.escaped...)
}

// callEveryExported calls each exported method of v once with zero-ish arguments; errors do not matter, only which
// requests were sent. It returns the methods that sent nothing.
func callEveryExported(rec *recorder, v reflect.Value, prefix string) []string {
	var silent []string
	for i := 0; i < v.NumMethod(); i++ {
		m := v.Type().Method(i)
		fn := v.Method(i)
		args := make([]reflect.Value, fn.Type().NumIn())
		for j := range args {
			in := fn.Type().In(j)
			switch {
			case in == reflect.TypeOf((*context.Context)(nil)).Elem():
				args[j] = reflect.ValueOf(context.Background())
			case in.Kind() == reflect.String:
				args[j] = reflect.ValueOf("2026-10-24T12:00:00+00:00").Convert(in)
			default:
				args[j] = reflect.Zero(in)
			}
		}
		before := len(rec.snapshot())
		rec.as(prefix + m.Name)
		fn.Call(args)
		if len(rec.snapshot()) == before {
			silent = append(silent, prefix+m.Name)
		}
	}
	return silent
}

// --- the two-way judge ---------------------------------------------------------------------------------------------

func templateMatches(tmpl, path string) bool {
	ts, ps := strings.Split(tmpl, "/"), strings.Split(path, "/")
	if len(ts) != len(ps) {
		return false
	}
	for i := range ts {
		if strings.HasPrefix(ts[i], "{") && strings.HasSuffix(ts[i], "}") {
			if ps[i] == "" {
				return false
			}
			continue
		}
		if ts[i] != ps[i] {
			return false
		}
	}
	return true
}

// judgeEvidence: records ("METHOD /path") that match neither an allowed nor a public (METHOD, template), and allowed
// routes no record matched.
func judgeEvidence(records []string, allowed, public [][2]string) (violations, unused []string) {
	hit := map[[2]string]bool{}
	seenViol := map[string]bool{}
	for _, rec := range records {
		method, path, _ := strings.Cut(rec, " ")
		path, _, _ = strings.Cut(path, "?")
		ok := false
		for _, a := range allowed {
			if a[0] == method && templateMatches(a[1], path) {
				hit[a] = true
				ok = true
			}
		}
		for _, p := range public {
			if p[0] == method && templateMatches(p[1], path) {
				ok = true
			}
		}
		if !ok && !seenViol[rec] {
			seenViol[rec] = true
			violations = append(violations, method+" "+path)
		}
	}
	for _, a := range allowed {
		if !hit[a] {
			unused = append(unused, a[0]+" "+a[1])
		}
	}
	sort.Strings(violations)
	sort.Strings(unused)
	return violations, unused
}

// TestRecordedRouteEvidence is the primary drift check for the orchestrator (see the file comment).
func TestRecordedRouteEvidence(t *testing.T) {
	inv := loadRouteInventory(t)
	orch, ok := inv.Callers["orchestrator"]
	if !ok || len(orch.Routes) == 0 {
		t.Fatal("inventory has no orchestrator routes")
	}
	det := newRecorder(t, detectionAnswer)
	led := newRecorder(t, ledgerAnswer)
	s, err := NewSigner(DetectionAudience, "orchestrator", "orch-evidence", strings.Repeat("cd", 32)) // fake key
	if err != nil {
		t.Fatal(err)
	}
	hostOf := func(u string) string { return strings.TrimPrefix(strings.TrimPrefix(u, "http://"), "https://") }
	allowed := map[string]bool{hostOf(det.srv.URL): true, hostOf(led.srv.URL): true}
	plain, signed := NewDetectionClient(det.srv.URL, "fake-token"), NewDetectionClientSigned(det.srv.URL, s)
	ledger := NewLedgerClient(led.srv.URL, "fake-token")
	guards := []*escapeGuard{}
	// The transports live in internal/detectioncall (creds-4 redesign #2); its test hook wraps them.
	for _, wrap := range []func(func(http.RoundTripper) http.RoundTripper){plain.call.WrapTransport,
		signed.call.WrapTransport, ledger.call.WrapTransport} {
		g := &escapeGuard{allowed: allowed}
		wrap(func(next http.RoundTripper) http.RoundTripper { g.next = next; return g })
		guards = append(guards, g)
	}
	dflt := &escapeGuard{next: http.DefaultTransport, allowed: allowed}
	guards = append(guards, dflt)
	http.DefaultTransport = dflt // clients are built above: newTransport clones the real one first
	defer func() { http.DefaultTransport = dflt.next }()
	var silent []string
	silent = append(silent, callEveryExported(det, reflect.ValueOf(plain), "DetectionClient.")...)
	silent = append(silent, callEveryExported(det, reflect.ValueOf(signed), "signed DetectionClient.")...)
	silent = append(silent, callEveryExported(led, reflect.ValueOf(ledger), "LedgerClient.")...)
	http.DefaultTransport = dflt.next
	var escaped []string
	for _, g := range guards {
		escaped = append(escaped, g.list()...)
	}
	if len(escaped) != 0 {
		t.Fatalf("requests that escaped the recording upstreams (a hard-coded or foreign URL; never judged): %v", escaped)
	}
	if len(silent) != 0 {
		t.Fatalf("exported client methods that sent no request under the recording (cannot be judged): %v", silent)
	}
	records := det.snapshot()
	viol, unused := judgeEvidence(records, orch.Routes, inv.Public)
	if len(viol) != 0 || len(unused) != 0 {
		var named []string
		for _, v := range viol {
			named = append(named, fmt.Sprintf("%s (sent by %v)", v, det.by[v]))
		}
		t.Fatalf("orchestrator runtime evidence vs ROUTE_ALLOWLIST[\"orchestrator\"] (docs/security/service-identity-"+
			"routes.json):\n  sent, NOT allowed (403 in signed mode): %v\n  allowed, never sent (least privilege): %v",
			named, unused)
	}
}

// --- transport call sites (go/types) ---------------------------------------------------------------------------

type transportSite struct {
	Pkg  string
	File string // base name
	Line int
	Col  int
	Func string // Recv.Method or Func, "<init>" outside any function
	Desc string
}

var netHTTPFuncs = map[string]bool{"Get": true, "Post": true, "Head": true, "PostForm": true, "NewRequest": true,
	"NewRequestWithContext": true}
var netHTTPClientMethods = map[string]bool{"Do": true, "Get": true, "Post": true, "Head": true, "PostForm": true}

func isNetHTTPTransport(fn *types.Func) bool {
	if fn.Pkg() == nil || fn.Pkg().Path() != "net/http" {
		return false
	}
	sig, _ := fn.Type().(*types.Signature)
	if sig == nil || sig.Recv() == nil {
		return netHTTPFuncs[fn.Name()]
	}
	if fn.Name() == "RoundTrip" {
		return true
	}
	rt := sig.Recv().Type()
	if p, ok := rt.(*types.Pointer); ok {
		rt = p.Elem()
	}
	named, _ := rt.(*types.Named)
	return named != nil && named.Obj().Name() == "Client" && netHTTPClientMethods[fn.Name()]
}

var (
	srcImporterOnce sync.Once
	srcImporter     types.Importer
	srcFset         = token.NewFileSet()
)

// findTransportSites type-checks the non-test Go files of one package directory and returns every reference (call
// or method value) to a transport function: net/http's request functions and client methods, and, to a fixpoint,
// the package's own functions that contain one.
func findTransportSites(dir, pkgPath string) ([]transportSite, error) {
	srcImporterOnce.Do(func() { srcImporter = importer.ForCompiler(srcFset, "source", nil) })
	ents, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	var files []*ast.File
	for _, e := range ents {
		n := e.Name()
		if e.IsDir() || !strings.HasSuffix(n, ".go") || strings.HasSuffix(n, "_test.go") {
			continue
		}
		f, err := parser.ParseFile(srcFset, filepath.Join(dir, n), nil, parser.SkipObjectResolution)
		if err != nil {
			return nil, err
		}
		files = append(files, f)
	}
	if len(files) == 0 {
		return nil, nil
	}
	info := &types.Info{Uses: map[*ast.Ident]types.Object{}, Selections: map[*ast.SelectorExpr]*types.Selection{},
		Defs: map[*ast.Ident]types.Object{}}
	var typeErrs []string
	conf := types.Config{Importer: srcImporter, Error: func(e error) { typeErrs = append(typeErrs, e.Error()) }}
	_, _ = conf.Check(pkgPath, srcFset, files, info)

	type ref struct {
		node ast.Expr
		fn   *types.Func
		in   string
		obj  *types.Func // the enclosing function's object (nil outside one)
	}
	var refs []ref
	for _, f := range files {
		for _, d := range f.Decls {
			name, encl := "<init>", (*types.Func)(nil)
			if fd, ok := d.(*ast.FuncDecl); ok {
				name = fd.Name.Name
				if fd.Recv != nil && len(fd.Recv.List) == 1 {
					rt := fd.Recv.List[0].Type
					if s, ok := rt.(*ast.StarExpr); ok {
						rt = s.X
					}
					if ix, ok := rt.(*ast.IndexExpr); ok {
						rt = ix.X
					}
					if id, ok := rt.(*ast.Ident); ok {
						name = id.Name + "." + name
					}
				}
				encl, _ = info.Defs[fd.Name].(*types.Func)
			}
			skip := map[*ast.Ident]bool{}
			ast.Inspect(d, func(n ast.Node) bool {
				switch x := n.(type) {
				case *ast.SelectorExpr:
					skip[x.Sel] = true
					var fn *types.Func
					if sel, ok := info.Selections[x]; ok {
						fn, _ = sel.Obj().(*types.Func)
					} else {
						fn, _ = info.Uses[x.Sel].(*types.Func)
					}
					if fn != nil {
						refs = append(refs, ref{x, fn, name, encl})
					}
				case *ast.Ident:
					if skip[x] {
						return true
					}
					if fn, ok := info.Uses[x].(*types.Func); ok {
						refs = append(refs, ref{x, fn, name, encl})
					}
				}
				return true
			})
		}
	}
	transport := map[*types.Func]bool{}
	isT := func(fn *types.Func) bool { return transport[fn.Origin()] || isNetHTTPTransport(fn) }
	for changed := true; changed; {
		changed = false
		for _, r := range refs {
			if r.obj != nil && !transport[r.obj] && isT(r.fn) {
				transport[r.obj] = true
				changed = true
			}
		}
	}
	var out []transportSite
	for _, r := range refs {
		if !isT(r.fn) {
			continue
		}
		p := srcFset.Position(r.node.Pos())
		out = append(out, transportSite{Pkg: pkgPath, File: filepath.Base(p.Filename), Line: p.Line, Col: p.Column,
			Func: r.in, Desc: types.ExprString(r.node)})
	}
	if len(out) == 0 && len(typeErrs) != 0 && strings.Contains(strings.Join(typeErrs, "\n"), "net/http") {
		return nil, fmt.Errorf("%s: type-check could not resolve net/http, sites cannot be found: %v", pkgPath, typeErrs[0])
	}
	return out, nil
}

// --- coverage profile -------------------------------------------------------------------------------------------

type coverBlock struct {
	File                       string
	L0, C0, L1, C1, Stmts, Cnt int
}

func parseCoverProfile(text string) ([]coverBlock, error) {
	sc := bufio.NewScanner(strings.NewReader(text))
	sc.Buffer(make([]byte, 1<<20), 1<<24)
	var out []coverBlock
	first := true
	for sc.Scan() {
		line := sc.Text()
		if first {
			first = false
			if !strings.HasPrefix(line, "mode: ") {
				return nil, fmt.Errorf("not a coverage profile: %q", line)
			}
			continue
		}
		if line == "" {
			continue
		}
		colon := strings.LastIndex(line, ":")
		if colon < 0 {
			return nil, fmt.Errorf("bad profile line %q", line)
		}
		var b coverBlock
		b.File = line[:colon]
		if _, err := fmt.Sscanf(line[colon+1:], "%d.%d,%d.%d %d %d", &b.L0, &b.C0, &b.L1, &b.C1, &b.Stmts, &b.Cnt); err != nil {
			return nil, fmt.Errorf("bad profile line %q: %v", line, err)
		}
		out = append(out, b)
	}
	if first {
		return nil, fmt.Errorf("empty coverage profile")
	}
	return out, sc.Err()
}

func before(l0, c0, l1, c1 int) bool { return l0 < l1 || (l0 == l1 && c0 <= c1) }

// uncoveredSites: sites with no profile block that contains them and ran (count > 0). A site in no block at all is
// uncovered too (fail closed).
func uncoveredSites(sites []transportSite, blocks []coverBlock, fileKey func(transportSite) string) []string {
	var out []string
	for _, s := range sites {
		key := fileKey(s)
		ran := false
		for _, b := range blocks {
			if b.File == key && b.Cnt > 0 && before(b.L0, b.C0, s.Line, s.Col) && before(s.Line, s.Col, b.L1, b.C1) {
				ran = true
				break
			}
		}
		if !ran {
			out = append(out, fmt.Sprintf("%s/%s:%d:%d %s: %s", s.Pkg, s.File, s.Line, s.Col, s.Func, s.Desc))
		}
	}
	sort.Strings(out)
	return out
}

// Packages whose transport reaches OTHER services only. A package stays exempt only while it neither imports this
// client package nor mentions detection in its source (checked by the gate), so it holds no way to reach detection-py.
var evidenceNotDetection = map[string]string{
	"cmd/stripe-gateway": "the Stripe webhook gateway: forwards a verified delivery to finance-py (its own tests)",
}

func exemptPackageReachesDetection(dir string) (bool, error) {
	ents, err := os.ReadDir(dir)
	if err != nil {
		return false, err
	}
	for _, e := range ents {
		if e.IsDir() || !strings.HasSuffix(e.Name(), ".go") || strings.HasSuffix(e.Name(), "_test.go") {
			continue
		}
		b, err := os.ReadFile(filepath.Join(dir, e.Name()))
		if err != nil {
			return false, err
		}
		low := strings.ToLower(string(b))
		if strings.Contains(low, "/internal/client\"") || strings.Contains(low, "detection") {
			return true, nil
		}
	}
	return false, nil
}

func moduleRootAndPath(t *testing.T) (string, string) {
	t.Helper()
	root, err := filepath.Abs(filepath.Join("..", ".."))
	if err != nil {
		t.Fatal(err)
	}
	raw, err := os.ReadFile(filepath.Join(root, "go.mod"))
	if err != nil {
		t.Fatal(err)
	}
	for _, ln := range strings.Split(string(raw), "\n") {
		if strings.HasPrefix(ln, "module ") {
			return root, strings.TrimSpace(strings.TrimPrefix(ln, "module "))
		}
	}
	t.Fatal("go.mod has no module line")
	return "", ""
}

func goTool() string {
	if p := filepath.Join(runtime.GOROOT(), "bin", "go"); fileExists(p) {
		return p
	}
	return "go"
}

func fileExists(p string) bool { _, err := os.Stat(p); return err == nil }

// TestRouteEvidenceCoverageGate: every transport call site in the module ran under TestRecordedRouteEvidence.
func TestRouteEvidenceCoverageGate(t *testing.T) {
	// No skip of any kind (rt-counterfeit X1env: a skip keyed on an environment variable could be switched on from
	// the parent environment). The child below runs only TestRecordedRouteEvidence (-run), never this test.
	root, modPath := moduleRootAndPath(t)
	prof := filepath.Join(t.TempDir(), "evidence.cover")
	// Only the evidence test, only in this package: coverage from any other test (one with its own server, or another
	// package's TestRecorded* tests) must never count as evidence.
	cmd := exec.Command(goTool(), "test", "-count=1", "-v", "-run", "^"+evidenceTest+"$", "-covermode=set",
		"-coverpkg=./...", "-coverprofile="+prof, "./internal/client/")
	cmd.Dir = root
	cmd.Env = append(os.Environ(), evidenceChildEnv+"=1")
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("the recorded tests failed, so there is no evidence (fail closed): %v\n%s", err, out)
	}
	if !strings.Contains(string(out), "--- PASS: "+evidenceTest+" ") {
		t.Fatalf("%s did not run in the gate's child run, so there is no evidence (fail closed):\n%s", evidenceTest, out)
	}
	raw, err := os.ReadFile(prof)
	if err != nil {
		t.Fatal(err)
	}
	blocks, err := parseCoverProfile(string(raw))
	if err != nil {
		t.Fatal(err)
	}
	var sites []transportSite
	err = filepath.WalkDir(root, func(p string, d os.DirEntry, err error) error {
		if err != nil || !d.IsDir() {
			return err
		}
		if n := d.Name(); p != root && (n == "testdata" || n == "vendor" || strings.HasPrefix(n, ".")) {
			return filepath.SkipDir
		}
		rel, _ := filepath.Rel(root, p)
		pkg := modPath
		if rel != "." {
			pkg += "/" + filepath.ToSlash(rel)
		}
		if _, ok := evidenceNotDetection[filepath.ToSlash(rel)]; ok {
			reaches, err := exemptPackageReachesDetection(p)
			if err != nil {
				return err
			}
			if !reaches {
				return nil
			}
		}
		ss, err := findTransportSites(p, pkg)
		if err != nil {
			return err
		}
		sites = append(sites, ss...)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if len(sites) < 10 {
		t.Fatalf("the gate found only %d transport sites in the module: it cannot be checking the client", len(sites))
	}
	un := uncoveredSites(sites, blocks, func(s transportSite) string { return s.Pkg + "/" + s.File })
	if len(un) != 0 {
		t.Fatalf("transport call sites that TestRecordedRouteEvidence never ran, so their requests were never judged against "+
			"ROUTE_ALLOWLIST (fail closed; exercise each under the recording in route_evidence_test.go):\n  %s",
			strings.Join(un, "\n  "))
	}
	t.Logf("route evidence coverage gate: %d transport sites, all ran under the recording", len(sites))
}
