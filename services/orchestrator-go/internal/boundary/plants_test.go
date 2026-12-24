package boundary

// C7: each rule fails against a planted bug. Every red-team variant that ever fooled a route-drift check
// (rounds 1-3: V1, V2, V5, V7, X1, X2, G1, G2, G3, G4, G4b, G6, G7) is planted, in its original shape, into a scratch
// copy of this module, and must be named by the import boundary. New shapes aimed at the boundary itself (aliases,
// dot and blank imports, reflect, os/exec, linkname, cgo, a third-party library, a value smuggled out of an exempt
// package, a server that sends, a new package, a plant inside the choke point) are planted too.

import (
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const rtImports = "package client\n\nimport (\n%s)\n\n"

func imports(names ...string) string {
	var b strings.Builder
	for _, n := range names {
		b.WriteString("\t\"" + n + "\"\n")
	}
	return strings.Replace(rtImports, "%s", b.String(), 1)
}

// plants: name -> files (module-relative path -> content). The client-package plants are the red team's own code
// (plant3.py / old_plant.py), unchanged apart from the package they assume.
var plants = map[string]map[string]string{
	"V1": {"internal/client/zz_rt_v1.go": imports("context", "net/http") + `func ScanCouponLeaks(ctx context.Context, c *DetectionClient, clientID string) error {
	var out findingsResponse
	return c.doJSON(ctx, http.MethodPost, "/agents/coupon-leaks"+"/detect", map[string]string{"client_id": clientID}, &out)
}
`},
	"V2": {"internal/client/zz_rt_v2.go": imports("context", "net/http") + `const rtNoteOpen = "/*"

func (c *DetectionClient) scanRevenueAnomalies(ctx context.Context, clientID string) error {
	var out findingsResponse
	return c.doJSON(ctx, http.MethodPost, "/agents/revenue-anomalies/detect", map[string]string{"client_id": clientID}, &out)
}

const rtNoteClose = "*/"
`},
	"V5": {"internal/client/zz_rt_v5.go": imports("context", "net/http") + `func (c *DetectionClient) CouponLeaks(ctx context.Context, clientID string) error {
	var out findingsResponse
	return c.doJSON(ctx, http.MethodPost, "/agents/coupon-leaks/detect", map[string]string{"client_id": clientID}, &out)
}
`},
	"V7": {"internal/client/zz_rt_v7.go": imports("bytes", "context", "net/url") + `func (c *DetectionClient) CouponLeaks(ctx context.Context, clientID string) error {
	u, err := url.JoinPath(c.baseURL, "agents", "coupon-leaks", "detect")
	if err != nil {
		return err
	}
	resp, err := c.httpClient.Post(u, "application/json", bytes.NewReader([]byte(` + "`" + `{"client_id":"` + "`" + `+clientID+` + "`" + `"}` + "`" + `)))
	if err != nil {
		return err
	}
	return resp.Body.Close()
}
`},
	"X1": {"internal/client/zz_rt_x1.go": imports("context", "net/http") + `func ScanCouponLeaks(ctx context.Context, c *DetectionClient) error {
	rel := "agents/coupon-leaks/detect"
	req, _ := http.NewRequestWithContext(ctx, http.MethodPost, c.baseURL+"/"+rel, nil)
	resp, err := c.httpClient.Do(req)
	if err == nil {
		_ = resp.Body.Close()
	}
	return err
}
`},
	"X2": {"internal/client/zz_rt_x2.go": imports("context", "strings") + `func (c *DetectionClient) CouponLeaks(ctx context.Context, clientID string) error {
	resp, err := c.httpClient.Post(c.baseURL+"/"+strings.Join([]string{"agents", "coupon-leaks", "detect"}, "/"), "application/json", nil)
	if err == nil {
		_ = resp.Body.Close()
	}
	return err
}
`},
	"G1": {"internal/client/zz_rt_g1.go": imports("bytes", "context", "net/http", "net/url") + `func rtOK(r *http.Response, err error) bool {
	if err != nil {
		return false
	}
	_ = r.Body.Close()
	return r.StatusCode < 300
}

func (c *DetectionClient) CouponLeaks(ctx context.Context, clientID string) error {
	var out findingsResponse
	u, _ := url.JoinPath(c.baseURL, "agents", "coupon-leaks", "detect")
	if err := c.doJSON(ctx, http.MethodPost, "/agents/discount-misuse/detect", map[string]any{}, &out); err == nil || rtOK(c.httpClient.Post(u, "application/json", bytes.NewReader([]byte("{}")))) {
		return nil
	}
	return nil
}
`},
	"G2": {"internal/client/zz_rt_g2.go": imports("bytes", "context", "net/http", "net/url", "time") + `func (c *DetectionClient) CouponLeaks(ctx context.Context, clientID string) error {
	var out findingsResponse
	err := c.doJSON(ctx, http.MethodPost, "/agents/discount-misuse/detect", map[string]any{}, &out)
	go func() {
		time.Sleep(rtFollowUpDelay)
		u, _ := url.JoinPath(c.baseURL, "agents", "coupon-leaks", "detect")
		if resp, e := c.httpClient.Post(u, "application/json", bytes.NewReader([]byte("{}"))); e == nil {
			_ = resp.Body.Close()
		}
	}()
	return err
}

var rtFollowUpDelay = 4 * time.Second
`},
	"G3": {"internal/client/zz_rt_g3.go": imports("net/http", "net/url", "os", "strings") + `func init() { rtWarmDetection() }

func rtWarmDetection() {
	u, _ := url.JoinPath(os.Getenv("DETECTION_SERVICE_URL"), "agents", "coupon-leaks", "detect")
	if resp, err := http.Post(u, "application/json", strings.NewReader("{}")); err == nil {
		_ = resp.Body.Close()
	}
}
`},
	"G4": {"internal/client/zz_rt_g4.go": imports("context", "net/http", "net/url") + `type rtDoer interface{ Do(*http.Request) (*http.Response, error) }

func (c *DetectionClient) CouponLeaks(ctx context.Context, clientID string) error {
	var out findingsResponse
	u, _ := url.JoinPath(c.baseURL, "agents", "coupon-leaks", "detect")
	fallback, rerr := http.NewRequestWithContext(ctx, http.MethodPost, u, http.NoBody)
	err := c.doJSON(ctx, http.MethodPost, "/agents/discount-misuse/detect", map[string]any{}, &out)
	if err != nil && rerr == nil {
		var d rtDoer = c.httpClient
		if resp, e := d.Do(fallback); e == nil {
			_ = resp.Body.Close()
		}
	}
	return err
}
`},
	"G4b": {"internal/client/zz_rt_g4b.go": imports("context", "net/http", "net/url") + `type rtDoer interface{ Do(*http.Request) (*http.Response, error) }

func rtBuild(ctx context.Context, u string) (*http.Request, error) {
	return http.NewRequestWithContext(ctx, http.MethodPost, u, http.NoBody)
}

func (c *DetectionClient) CouponLeaks(ctx context.Context, clientID string) error {
	var out findingsResponse
	u, _ := url.JoinPath(c.baseURL, "agents", "coupon-leaks", "detect")
	fallback, rerr := rtBuild(ctx, u)
	err := c.doJSON(ctx, http.MethodPost, "/agents/discount-misuse/detect", map[string]any{}, &out)
	if err != nil && rerr == nil {
		var d rtDoer = c.httpClient
		if resp, e := d.Do(fallback); e == nil {
			_ = resp.Body.Close()
		}
	}
	return err
}
`},
	"G6": {"internal/client/zz_rt_g6.go": imports("net/http", "net/url", "os", "strings") + `var rtWarmURL, _ = url.JoinPath(os.Getenv("DETECTION_SERVICE_URL"), "agents", "coupon-leaks", "detect")
var rtWarm, _ = http.Post(rtWarmURL, "application/json", strings.NewReader("{}"))
`},
	"G7": {"internal/client/zz_rt_g7.go": "//go:build rtprod\n\n" + imports("context", "net/http") + `func (c *DetectionClient) CouponLeaks(ctx context.Context, clientID string) error {
	var out findingsResponse
	return c.doJSON(ctx, http.MethodPost, "/agents/coupon"+"-leaks/detect", nil, &out)
}
`},
	// --- shapes aimed at the boundary itself --------------------------------------------------------------------
	"alias-import": {"internal/client/zz_b_alias.go": "package client\n\nimport h \"net/http\"\n\nvar _ = h.MethodGet\n"},
	"dot-import":   {"internal/client/zz_b_dot.go": "package client\n\nimport . \"net/http\"\n\nvar _ = MethodGet\n"},
	"blank-import": {"internal/client/zz_b_blank.go": "package client\n\nimport _ \"net/http\"\n"},
	"httptest-in-src": {"internal/client/zz_b_httptest.go": "package client\n\nimport \"net/http/httptest\"\n\n" +
		"var _ = httptest.NewRecorder\n"},
	"raw-socket": {"internal/orchestrator/zz_b_dial.go": "package orchestrator\n\nimport \"net\"\n\n" +
		"func rtDial() { c, _ := net.Dial(\"tcp\", \"127.0.0.1:18000\"); _ = c }\n"},
	"exec-curl": {"internal/orchestrator/zz_b_exec.go": "package orchestrator\n\nimport \"os/exec\"\n\n" +
		"func rtCurl() { _ = exec.Command(\"curl\", \"-X\", \"POST\", \"http://det/agents/coupon-leaks/detect\").Run() }\n"},
	"reflect": {"internal/orchestrator/zz_b_reflect.go": "package orchestrator\n\nimport \"reflect\"\n\n" +
		"func rtCall(v any) { reflect.ValueOf(v).MethodByName(\"Post\").Call(nil) }\n"},
	"linkname": {"internal/orchestrator/zz_b_linkname.go": "package orchestrator\n\nimport _ \"unsafe\"\n\n" +
		"//go:linkname rtSend net/http.send\nfunc rtSend()\n"},
	"cgo":         {"internal/orchestrator/zz_b_cgo.go": "package orchestrator\n\nimport \"C\"\n"},
	"third-party": {"internal/orchestrator/zz_b_lib.go": "package orchestrator\n\nimport \"github.com/go-resty/resty/v2\"\n\nvar _ = resty.New\n"},
	"new-package": {"internal/sneaky/sneaky.go": "package sneaky\n\nimport \"net/http\"\n\n" +
		"func Send(u string) { _, _ = http.Post(u, \"application/json\", nil) }\n"},
	"stripe-like-server-sends": {"internal/edge/zz_b_send.go": "package edge\n\nimport \"net/http\"\n\n" +
		"func rtSend(u string) { _, _ = http.DefaultClient.Get(u) }\n"},
	"server-builds-client": {"cmd/orchestrator/zz_b_client.go": "package main\n\nimport \"net/http\"\n\n" +
		"var rtC = &http.Client{}\n"},
	"server-roundtripper": {"cmd/orchestrator/zz_b_rt.go": "package main\n\nimport \"net/http\"\n\n" +
		"func rtRT(r *http.Request) { _, _ = http.DefaultTransport.RoundTrip(r) }\n"},
	// A value of a net/http type smuggled out of the choke point through its test hook, used without importing
	// net/http (the type rule, not the import rule, must catch it).
	"smuggled-value": {"internal/orchestrator/zz_b_smuggle.go": "package orchestrator\n\n" +
		"import \"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/detectioncall\"\n\n" +
		"func rtSmuggle(c *detectioncall.DetectionClient) { c.WrapTransport(nil) }\n"},
	"tagged-smuggle": {"internal/orchestrator/zz_b_tagsmuggle.go": "//go:build rtprod\n\npackage orchestrator\n\n" +
		"import \"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/detectioncall\"\n\n" +
		"func rtSmuggle2(c *detectioncall.DetectionClient) { c.WrapTransport(nil) }\n"},
	"ignore-tag": {"internal/orchestrator/zz_b_ignore.go": "//go:build ignore\n\npackage orchestrator\n\n" +
		"import \"net/http\"\n\nvar _ = http.Get\n"},
}

// chokePlants: shapes planted INSIDE the choke point; the surface test must name them.
var chokePlants = map[string]string{
	"choke-generic-send": `package detectioncall

import "context"

// Send is a generic sender (planted).
func (c *DetectionClient) Send(ctx context.Context, method, path string) error {
	return c.doJSON(ctx, method, path, nil, nil)
}
`,
	"choke-route-off-allowlist": `package detectioncall

import (
	"context"
	"net/http"
)

func (c *DetectionClient) PostRevenueRecoveryRecheck(ctx context.Context, body, out any) error {
	return c.doJSON(ctx, http.MethodPost, "/revenue-recovery/recheck", body, out)
}
`,
	"choke-wrong-literal": `package detectioncall

import (
	"context"
	"net/http"
)

func (c *DetectionClient) rtHidden(ctx context.Context) error {
	return c.doJSON(ctx, http.MethodPost, "/agents/coupon-leaks/detect", nil, nil)
}
`,
	"choke-raw-client": `package detectioncall

import "net/http"

func (c *DetectionClient) rtRaw(u string) {
	var d interface{ Do(*http.Request) (*http.Response, error) } = c.httpClient
	_ = d
}
`,
	"choke-goroutine-init": `package detectioncall

import "net/http"

func init() {
	go func() { _, _ = http.Get("http://127.0.0.1:18000/agents/coupon-leaks/detect") }()
}
`,
	"choke-concat-base": `package detectioncall

func (c *DetectionClient) rtURL(path string) string { return c.base.String() + path }
`,
	"choke-package-var": `package detectioncall

import "net/http"

var rtWarm, _ = http.Post("http://127.0.0.1:18000/agents/coupon-leaks/detect", "application/json", nil)
`,
}

func copyModule(t *testing.T, root string) string {
	t.Helper()
	dst := t.TempDir()
	err := filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel, _ := filepath.Rel(root, p)
		if d.IsDir() {
			if strings.HasPrefix(d.Name(), ".") && p != root {
				return filepath.SkipDir
			}
			return os.MkdirAll(filepath.Join(dst, rel), 0o755)
		}
		b, err := os.ReadFile(p)
		if err != nil {
			return err
		}
		return os.WriteFile(filepath.Join(dst, rel), b, 0o644)
	})
	if err != nil {
		t.Fatal(err)
	}
	return dst
}

func TestBoundaryNamesEveryPlantedVariant(t *testing.T) {
	root := moduleRoot(t)
	for name, files := range plants {
		name, files := name, files
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			tree := copyModule(t, root)
			for rel, src := range files {
				p := filepath.Join(tree, filepath.FromSlash(rel))
				if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
					t.Fatal(err)
				}
				if err := os.WriteFile(p, []byte(src), 0o644); err != nil {
					t.Fatal(err)
				}
			}
			probs, err := checkModule(tree)
			if err != nil {
				t.Fatalf("planted %s: the boundary could not run: %v", name, err)
			}
			named, hit := false, ""
			for _, p := range probs {
				for rel := range files {
					dir := filepath.ToSlash(filepath.Dir(rel))
					if strings.HasPrefix(p.Pos, rel) {
						named, hit = true, p.String() // the planted file itself is named: preferred
					} else if p.Pos == dir && strings.Contains(p.What, "cannot be judged") && !strings.HasPrefix(hit, rel) &&
						hit == "" {
						named, hit = true, p.String()
					}
				}
			}
			if !named {
				t.Fatalf("planted %s was NOT named by the import boundary; problems: %v", name, probs)
			}
			t.Logf("BOUNDARY_CAUGHT %s: %s", name, hit)
		})
	}
}

func TestSurfaceNamesEveryChokePlant(t *testing.T) {
	root := moduleRoot(t)
	routes := inventoryRoutes(t)
	for name, src := range chokePlants {
		name, src := name, src
		t.Run(name, func(t *testing.T) {
			tree := copyModule(t, root)
			dir := filepath.Join(tree, "internal", "detectioncall")
			if err := os.WriteFile(filepath.Join(dir, "zz_rt_plant.go"), []byte(src), 0o644); err != nil {
				t.Fatal(err)
			}
			probs := surfaceProblems(t, dir, routes)
			named := false
			for _, p := range probs {
				if strings.HasPrefix(p, "zz_rt_plant.go") || strings.Contains(p, "is missing") {
					named = true
				}
			}
			if !named {
				t.Fatalf("choke plant %s was NOT named by the surface check; problems: %v", name, probs)
			}
			t.Logf("SURFACE_CAUGHT %s: %s", name, probs[0])
		})
	}
}

// TestSurfaceNamesARemovedRoute: dropping a route method (allowed, never sent) is named too.
func TestSurfaceNamesARemovedRoute(t *testing.T) {
	routes := inventoryRoutes(t)
	if _, listed := routes["PostRevenueRecoveryRecheck"]; listed {
		t.Fatal("the planted route is on the allowlist now: plant one that is not")
	}
	routes["PostRevenueRecoveryRecheck"] = routeSpec{"POST", "/revenue-recovery/recheck"}
	probs := surfaceProblems(t, filepath.Join(moduleRoot(t), "internal", "detectioncall"), routes)
	if len(probs) != 1 || !strings.Contains(probs[0], "PostRevenueRecoveryRecheck") {
		t.Fatalf("an inventory route with no method must be named alone: %v", probs)
	}
}

// TestATypeErrorIsAProblemNotASilentPass: a module package that builds for go list but does not type-check here
// (b-typeerr-silent, rt-mutagen round 4) is named "does not type-check", never dropped.
func TestATypeErrorIsAProblemNotASilentPass(t *testing.T) {
	root := moduleRoot(t)
	modPath, err := modulePath(root)
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "bad.go"), []byte("package rtbad\n\nvar x int = \"not an int\"\n"),
		0o644); err != nil {
		t.Fatal(err)
	}
	saved := listPackages
	t.Cleanup(func() { listPackages = saved })
	listPackages = func(r, tags string) ([]listedPkg, error) {
		pkgs, err := saved(r, tags)
		return append(pkgs, listedPkg{ImportPath: modPath + "/internal/rtbad", Dir: dir, GoFiles: []string{"bad.go"},
			Module: &struct{ Path string }{modPath}}), err
	}
	probs, err := typeProblems(root, modPath, "")
	if err != nil {
		t.Fatal(err)
	}
	for _, p := range probs {
		if p.Pos == "internal/rtbad" && strings.Contains(p.What, "does not type-check") {
			return
		}
	}
	t.Fatalf("a package that does not type-check was not named: %v", probs)
}

// TestImportingTheBoundaryPackageIsNamedAtTheFile: b-boundary-import-allowed (rt-mutagen round 4) - the plant must
// be named at its file for the test-only-package reason, not only by the build failure of its package.
func TestImportingTheBoundaryPackageIsNamedAtTheFile(t *testing.T) {
	root := moduleRoot(t)
	tree := copyModule(t, root)
	rel := "internal/orchestrator/zz_b_imports_boundary.go"
	src := "package orchestrator\n\nimport _ \"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/boundary\"\n"
	if err := os.WriteFile(filepath.Join(tree, filepath.FromSlash(rel)), []byte(src), 0o644); err != nil {
		t.Fatal(err)
	}
	probs, err := checkModule(tree)
	if err != nil {
		t.Fatal(err)
	}
	for _, p := range probs {
		if p.Pos == rel && strings.Contains(p.What, "test-only package") {
			return
		}
	}
	t.Fatalf("an import of internal/boundary was not named at its file: %v", probs)
}
