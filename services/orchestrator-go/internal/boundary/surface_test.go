package boundary

// The choke point's own shape (ADR 0055, creds-4 redesign #2). internal/detectioncall is the only package that may
// send HTTP, so what it exposes IS the set of requests orchestrator-go can make to detection-py:
//   - its exported surface is closed: one method per route of the orchestrator's entry (plus public routes) in
//     docs/security/service-identity-routes.json, named from the route, the five ledger-rust methods, and a fixed
//     list of constructors, types and test hooks. A generic "send this path" can not be added without this test
//     changing;
//   - every route method is exactly `return <recv>.doJSON|exchange(ctx, http.MethodX, "<its route>", ...)`;
//   - inside the package, only the two transports reference the http.Client field, build a request, or reach any
//     outbound net/http object, and every call of a transport passes a string literal route from a route method.
// All of this is judged on the syntax tree and the types, never on what ran.

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
	"unicode"
)

// routeMethodName: ("POST", "/agents/discount-misuse/detect") -> "PostAgentsDiscountMisuseDetect".
func routeMethodName(method, path string) string {
	var b strings.Builder
	b.WriteString(strings.ToUpper(method[:1]) + strings.ToLower(method[1:]))
	path = strings.NewReplacer("{", "By", "}", "").Replace(path)
	for _, seg := range strings.FieldsFunc(path, func(r rune) bool { return r == '/' || r == '-' || r == '_' }) {
		rs := []rune(seg)
		rs[0] = unicode.ToUpper(rs[0])
		b.WriteString(string(rs))
	}
	return b.String()
}

type routeSpec struct{ method, path string }

func inventoryRoutes(t *testing.T) map[string]routeSpec {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(moduleRoot(t), "..", "..", "docs", "security", "service-identity-routes.json"))
	if err != nil {
		t.Fatal(err)
	}
	var inv struct {
		Callers map[string]struct {
			Routes [][2]string `json:"routes"`
		} `json:"callers"`
		Public [][2]string `json:"public"`
	}
	if err := json.Unmarshal(raw, &inv); err != nil {
		t.Fatal(err)
	}
	out := map[string]routeSpec{}
	for _, r := range append(append([][2]string{}, inv.Callers["orchestrator"].Routes...), inv.Public...) {
		out[routeMethodName(r[0], r[1])] = routeSpec{r[0], r[1]}
	}
	if len(out) < 10 {
		t.Fatalf("inventory lists only %d orchestrator routes", len(out))
	}
	return out
}

// ledgerRoutes: the ledger-rust client in the choke point (not detection-py; its own allowlist is ledger-rust's).
var ledgerRoutes = map[string]routeSpec{
	"PostLedgerEvents": {"POST", "/ledger/events"}, "GetLedgerVerify": {"GET", "/ledger/verify"},
	"GetLedgerEntries": {"GET", "/ledger/entries"}, "GetLedgerHead": {"GET", "/ledger/head"},
	"GetLedgerEntriesOne": {"GET", "/ledger/entries?limit=1&department=revenue_recovery"},
}

// chokeFixedSurface: every exported identifier of the choke point that is not a route method, with why.
var chokeFixedSurface = map[string]string{
	"DetectionClient":               "the detection-py client type",
	"LedgerClient":                  "the ledger-rust client type",
	"NewDetectionClient":            "bearer-mode constructor",
	"NewDetectionClientSigned":      "signed-mode constructor (ADR 0055)",
	"NewLedgerClient":               "ledger-rust constructor",
	"Signer":                        "request signer (ADR 0055)",
	"NewSigner":                     "signer constructor",
	"DetectionAudience":             "detection-py's audience name",
	"UpstreamError":                 "error type",
	"UpstreamFailure":               "error kind type",
	"UpstreamUnreachable":           "error kind",
	"UpstreamStatus":                "error kind",
	"UpstreamBadResponse":           "error kind",
	"UpstreamBadRequest":            "error kind",
	"Snippet":                       "bounded body text for error details",
	"DetectionClient.WrapTransport": "test hook; its signature names net/http, so no non-exempt package can call it",
	"LedgerClient.WrapTransport":    "test hook; its signature names net/http, so no non-exempt package can call it",
	"DetectionClient.SetTimeout":    "test hook (a size test must not time out)",
	"LedgerClient.SetTimeout":       "test hook (a size test must not time out)",
	"DetectionClient.Timeout":       "test hook (reads the configured call timeout)",
	"Signer.Sign":                   "sets the five X-ZBM-* headers",
	"Signer.String":                 "redacted",
	"Signer.GoString":               "redacted",
	"Signer.Format":                 "redacted",
	"UpstreamError.Error":           "error text",
	"UpstreamError.Public":          "public error text",
}

var transports = map[string]bool{"doJSON": true, "exchange": true}

// clientFieldUsers: the only functions of the choke point that may reference the http.Client field.
var clientFieldUsers = map[string]bool{"doJSON": true, "exchange": true, "newServiceClient": true,
	"WrapTransport": true, "SetTimeout": true, "Timeout": true}

// outboundUsers: the only functions that may use an outbound net/http or net object, by name.
var outboundUsers = map[string]map[string]bool{
	"newTransport":     {"DefaultTransport": true, "Transport": true, "Dialer": true},
	"newServiceClient": {"Client": true},
	"doJSON":           {"NewRequestWithContext": true},
	"exchange":         {"NewRequestWithContext": true},
	"authorize":        {"Request": true},
	"readBody":         {"Response": true},
	"WrapTransport":    {"RoundTripper": true},
}

type chokeDecl struct {
	recv, name string
	fn         *ast.FuncDecl
	file       string
}

func parseChoke(t *testing.T, dir string) (*token.FileSet, []*ast.File, []string) {
	t.Helper()
	fset := token.NewFileSet()
	ents, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("choke point: %v", err)
	}
	var files []*ast.File
	var names []string
	for _, e := range ents {
		n := e.Name()
		if !strings.HasSuffix(n, ".go") || strings.HasSuffix(n, "_test.go") {
			continue
		}
		f, err := parser.ParseFile(fset, filepath.Join(dir, n), nil, parser.ParseComments)
		if err != nil {
			t.Fatal(err)
		}
		files = append(files, f)
		names = append(names, n)
	}
	if len(files) == 0 {
		t.Fatalf("choke point %s has no Go files", dir)
	}
	return fset, files, names
}

func recvName(fd *ast.FuncDecl) string {
	if fd.Recv == nil || len(fd.Recv.List) == 0 {
		return ""
	}
	x := fd.Recv.List[0].Type
	if s, ok := x.(*ast.StarExpr); ok {
		x = s.X
	}
	if id, ok := x.(*ast.Ident); ok {
		return id.Name
	}
	return "?"
}

// surfaceProblems judges the choke point at dir against the inventory's routes.
func surfaceProblems(t *testing.T, dir string, routes map[string]routeSpec) []string {
	fset, files, names := parseChoke(t, dir)
	var probs []string
	at := func(n ast.Node) string {
		p := fset.Position(n.Pos())
		return fmt.Sprintf("%s:%d", filepath.Base(p.Filename), p.Line)
	}
	seenRoute := map[string]bool{}
	for i, f := range files {
		_ = names[i]
		for _, d := range f.Decls {
			switch d := d.(type) {
			case *ast.GenDecl:
				for _, s := range d.Specs {
					var ids []*ast.Ident
					switch s := s.(type) {
					case *ast.TypeSpec:
						ids = []*ast.Ident{s.Name}
					case *ast.ValueSpec:
						ids = s.Names
					}
					for _, id := range ids {
						if id.IsExported() && chokeFixedSurface[id.Name] == "" {
							probs = append(probs, fmt.Sprintf("%s: exported %s is not on the choke point's fixed surface",
								at(id), id.Name))
						}
					}
				}
			case *ast.FuncDecl:
				recv := recvName(d)
				key := d.Name.Name
				if recv != "" {
					key = recv + "." + d.Name.Name
				}
				if !d.Name.IsExported() {
					continue
				}
				if recv != "" && !ast.IsExported(recv) {
					if d.Name.Name != "Unwrap" && d.Name.Name != "Error" {
						probs = append(probs, fmt.Sprintf("%s: exported method %s on unexported type %s (only Error "+
							"and Unwrap, for the error interfaces)", at(d), d.Name.Name, recv))
					}
					continue
				}
				var want routeSpec
				var isRoute bool
				switch recv {
				case "DetectionClient":
					want, isRoute = routes[d.Name.Name]
				case "LedgerClient":
					want, isRoute = ledgerRoutes[d.Name.Name]
				}
				if !isRoute {
					if chokeFixedSurface[key] == "" {
						probs = append(probs, fmt.Sprintf("%s: exported %s is neither a route of the inventory nor on the "+
							"fixed surface", at(d), key))
					}
					continue
				}
				seenRoute[key] = true
				if msg := routeBodyProblem(d, want); msg != "" {
					probs = append(probs, fmt.Sprintf("%s: %s %s: %s", at(d), key, want.method+" "+want.path, msg))
				}
			}
		}
	}
	for name := range routes {
		if !seenRoute["DetectionClient."+name] {
			probs = append(probs, fmt.Sprintf("route method DetectionClient.%s (%s %s) is missing", name,
				routes[name].method, routes[name].path))
		}
	}
	for name := range ledgerRoutes {
		if !seenRoute["LedgerClient."+name] {
			probs = append(probs, fmt.Sprintf("ledger method LedgerClient.%s is missing", name))
		}
	}
	probs = append(probs, internalUseProblems(fset, files)...)
	sort.Strings(probs)
	return probs
}

// routeBodyProblem: the body is exactly `return <x>.<transport>(ctx, http.Method<M>, "<path>", ...)` (or the
// ledger form `<x>.base.<transport>(...)`).
func routeBodyProblem(fd *ast.FuncDecl, want routeSpec) string {
	if fd.Body == nil || len(fd.Body.List) != 1 {
		return "body must be one return statement"
	}
	ret, ok := fd.Body.List[0].(*ast.ReturnStmt)
	if !ok || len(ret.Results) != 1 {
		return "body must be `return <transport call>`"
	}
	call, ok := ret.Results[0].(*ast.CallExpr)
	if !ok {
		return "must return a transport call"
	}
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok || !transports[sel.Sel.Name] {
		return "must call doJSON or exchange"
	}
	if len(call.Args) < 3 {
		return "transport call needs ctx, method, path"
	}
	m, ok := call.Args[1].(*ast.SelectorExpr)
	if !ok || fmt.Sprint(m.X) != "http" || m.Sel.Name != "Method"+strings.ToUpper(want.method[:1])+
		strings.ToLower(want.method[1:]) {
		return "method argument must be http.Method" + strings.ToUpper(want.method[:1]) + strings.ToLower(want.method[1:])
	}
	lit, ok := call.Args[2].(*ast.BasicLit)
	if !ok || lit.Kind != token.STRING {
		return "path argument must be a string literal"
	}
	if p, _ := strconv.Unquote(lit.Value); p != want.path {
		return fmt.Sprintf("path literal %q is not the route %q", p, want.path)
	}
	return ""
}

// internalUseProblems: inside the choke point, only the transports touch the client field, build requests or use
// outbound net/http objects; transports are called only from route methods (checked above) with literal paths.
func internalUseProblems(fset *token.FileSet, files []*ast.File) []string {
	var probs []string
	at := func(n ast.Node) string {
		p := fset.Position(n.Pos())
		return fmt.Sprintf("%s:%d", filepath.Base(p.Filename), p.Line)
	}
	for _, f := range files {
		ast.Inspect(f, func(n ast.Node) bool {
			if gd, ok := n.(*ast.GenDecl); ok && (gd.Tok == token.VAR || gd.Tok == token.CONST) {
				ast.Inspect(gd, func(m ast.Node) bool {
					if s, ok := m.(*ast.SelectorExpr); ok && fmt.Sprint(s.X) == "http" && outboundName(s.Sel.Name) {
						probs = append(probs, fmt.Sprintf("%s: package-level use of http.%s", at(s), s.Sel.Name))
					}
					if c, ok := m.(*ast.CallExpr); ok {
						if s, ok := c.Fun.(*ast.SelectorExpr); ok && transports[s.Sel.Name] {
							probs = append(probs, fmt.Sprintf("%s: transport call in a package-level declaration", at(c)))
						}
					}
					return true
				})
			}
			return true
		})
		for _, d := range f.Decls {
			fd, ok := d.(*ast.FuncDecl)
			if !ok || fd.Body == nil {
				continue
			}
			name := fd.Name.Name
			isRoute := fd.Name.IsExported() && (recvName(fd) == "DetectionClient" || recvName(fd) == "LedgerClient") &&
				chokeFixedSurface[recvName(fd)+"."+name] == ""
			ast.Inspect(fd.Body, func(n ast.Node) bool {
				switch x := n.(type) {
				case *ast.SelectorExpr:
					if x.Sel.Name == "httpClient" && !clientFieldUsers[name] {
						probs = append(probs, fmt.Sprintf("%s: %s references the http.Client field (only the transports may)",
							at(x), name))
					}
					if fmt.Sprint(x.X) == "http" && outboundName(x.Sel.Name) && !outboundUsers[name][x.Sel.Name] {
						probs = append(probs, fmt.Sprintf("%s: %s uses http.%s (only the transports may)", at(x), name,
							x.Sel.Name))
					}
					if fmt.Sprint(x.X) == "net" && x.Sel.Name != "Error" && !outboundUsers[name][x.Sel.Name] {
						probs = append(probs, fmt.Sprintf("%s: %s uses net.%s", at(x), name, x.Sel.Name))
					}
					if transports[x.Sel.Name] && !isRoute && !transports[name] {
						probs = append(probs, fmt.Sprintf("%s: %s calls or takes the transport %s (only route methods may)",
							at(x), name, x.Sel.Name))
					}
				case *ast.BinaryExpr:
					// GO-E: a request URL is the validated base with its path set (requestURL), never a concatenation.
					if x.Op == token.ADD {
						refersToBase := false
						for _, side := range []ast.Expr{x.X, x.Y} {
							ast.Inspect(side, func(m ast.Node) bool {
								if sel, ok := m.(*ast.SelectorExpr); ok && (sel.Sel.Name == "base" ||
									sel.Sel.Name == "baseURL") {
									refersToBase = true
								}
								return true
							})
						}
						if refersToBase {
							probs = append(probs, fmt.Sprintf("%s: %s concatenates the base URL (use requestURL)",
								at(x), name))
						}
					}
				case *ast.GoStmt:
					probs = append(probs, fmt.Sprintf("%s: %s starts a goroutine in the choke point", at(x), name))
				}
				return true
			})
			if name == "init" {
				probs = append(probs, fmt.Sprintf("%s: init() in the choke point", at(fd)))
			}
		}
	}
	return probs
}

func outboundName(n string) bool {
	return outboundObjects["net/http"][n] || n == "Request" || n == "Response" || n == "Do"
}

// TestDetectionCallSurface: the real choke point has exactly the inventory's routes and nothing else that sends.
func TestDetectionCallSurface(t *testing.T) {
	dir := filepath.Join(moduleRoot(t), "internal", "detectioncall")
	if probs := surfaceProblems(t, dir, inventoryRoutes(t)); len(probs) != 0 {
		t.Fatalf("internal/detectioncall surface vs ROUTE_ALLOWLIST[\"orchestrator\"] (docs/security/service-identity-"+
			"routes.json):\n  %s", strings.Join(probs, "\n  "))
	}
}

func TestRouteMethodNames(t *testing.T) {
	for in, want := range map[[2]string]string{
		{"POST", "/agents/discount-misuse/detect"}:    "PostAgentsDiscountMisuseDetect",
		{"GET", "/fixtures/tier2/server-side-events"}: "GetFixturesTier2ServerSideEvents",
		{"GET", "/health"}:                            "GetHealth",
		{"GET", "/stores/{client_id}/status"}:         "GetStoresByclientIdStatus",
	} {
		if got := routeMethodName(in[0], in[1]); got != want {
			t.Errorf("%v -> %s, want %s", in, got, want)
		}
	}
}
