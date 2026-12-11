package client

// Q-I7-1 / Falcon C6 (ADR 0055): every route this client actually requests from detection-py, observed at run time,
// must be exactly the orchestrator's entry in docs/security/service-identity-routes.json (plus its public routes).
// detection-py's tests hold svc_identity.ROUTE_ALLOWLIST["orchestrator"] equal to that same entry, and derive it from
// this package's source (tests/_svcid_routes.py), so a new DetectionClient call that is not on the allowlist fails
// here AND there, before signed mode could turn it into a 403.
//
// Every exported *DetectionClient method is found by reflection and called against a recording server: a new method
// is covered without anyone remembering to list it.

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"sync"
	"testing"
)

// inventoryPath: repository root is four levels up from services/orchestrator-go/internal/client.
var inventoryPath = filepath.Join("..", "..", "..", "..", "docs", "security", "service-identity-routes.json")

type routeInventory struct {
	Audience string `json:"audience"`
	Callers  map[string]struct {
		Routes [][2]string `json:"routes"`
	} `json:"callers"`
	Public [][2]string `json:"public"`
}

func loadRouteInventory(t *testing.T) routeInventory {
	t.Helper()
	raw, err := os.ReadFile(inventoryPath)
	if err != nil {
		t.Fatalf("route inventory: %v", err)
	}
	var inv routeInventory
	if err := json.Unmarshal(raw, &inv); err != nil {
		t.Fatalf("route inventory: %v", err)
	}
	if inv.Audience != DetectionAudience {
		t.Fatalf("inventory audience %q, want %q", inv.Audience, DetectionAudience)
	}
	return inv
}

func routeSet(rows ...[][2]string) map[string]bool {
	out := map[string]bool{}
	for _, rs := range rows {
		for _, r := range rs {
			out[r[0]+" "+r[1]] = true
		}
	}
	return out
}

// recordedCalls calls every exported *DetectionClient method once, with zero-ish arguments, against a server that
// records METHOD + path and answers each route with a minimal valid shape. It returns route -> methods that sent it,
// and the methods that sent no request at all.
func recordedCalls(t *testing.T, c func(baseURL string) *DetectionClient) (map[string][]string, []string) {
	t.Helper()
	var mu sync.Mutex
	var seen []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		seen = append(seen, r.Method+" "+r.URL.Path)
		mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		switch {
		case strings.HasPrefix(r.URL.Path, "/fixtures/"):
			_, _ = w.Write([]byte(`[]`))
		case strings.HasPrefix(r.URL.Path, "/agents/"):
			_, _ = w.Write([]byte(`{"findings":[]}`))
		default:
			_, _ = w.Write([]byte(`{}`))
		}
	}))
	defer srv.Close()
	client := c(srv.URL)
	v := reflect.ValueOf(client)
	byRoute := map[string][]string{}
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
				args[j] = reflect.ValueOf("2026-10-24T12:00:00+00:00").Convert(in) // a valid client id and as_of
			default:
				args[j] = reflect.Zero(in)
			}
		}
		mu.Lock()
		before := len(seen)
		mu.Unlock()
		fn.Call(args) // errors are irrelevant here: only which request was sent
		mu.Lock()
		sent := append([]string(nil), seen[before:]...)
		mu.Unlock()
		if len(sent) == 0 {
			silent = append(silent, m.Name)
		}
		for _, s := range sent {
			byRoute[s] = append(byRoute[s], m.Name)
		}
	}
	return byRoute, silent
}

func TestDetectionClientCallsExactlyTheInventoriedRoutes(t *testing.T) {
	inv := loadRouteInventory(t)
	orch, ok := inv.Callers["orchestrator"]
	if !ok {
		t.Fatal("inventory has no orchestrator entry")
	}
	want := routeSet(orch.Routes, inv.Public)
	byRoute, silent := recordedCalls(t, func(u string) *DetectionClient { return NewDetectionClient(u, "t") })
	if len(silent) != 0 {
		t.Fatalf("exported DetectionClient methods that sent no request (cannot be checked): %v", silent)
	}
	var missing, unused []string
	for r, who := range byRoute {
		if !want[r] {
			missing = append(missing, r+" (from "+strings.Join(who, ",")+")")
		}
	}
	for r := range want {
		if _, ok := byRoute[r]; !ok {
			unused = append(unused, r)
		}
	}
	sort.Strings(missing)
	sort.Strings(unused)
	if len(missing) != 0 || len(unused) != 0 {
		t.Fatalf("DetectionClient routes drifted from docs/security/service-identity-routes.json (= detection-py's "+
			"ROUTE_ALLOWLIST[\"orchestrator\"]):\n  called, not inventoried (403 in signed mode): %v\n  inventoried, "+
			"never called (least privilege): %v\nre-render the inventory from detection-py "+
			"(tests/_svcid_routes.py --write) and widen or narrow the allowlist in svc_identity.py", missing, unused)
	}
}

// The signed client must request the same routes as the bearer client (signing changes headers, never the route).
func TestSignedDetectionClientCallsTheSameRoutes(t *testing.T) {
	s, err := NewSigner(DetectionAudience, "orchestrator", "orch-inv", strings.Repeat("ab", 32))
	if err != nil {
		t.Fatal(err)
	}
	plain, _ := recordedCalls(t, func(u string) *DetectionClient { return NewDetectionClient(u, "t") })
	signed, silent := recordedCalls(t, func(u string) *DetectionClient { return NewDetectionClientSigned(u, s) })
	if len(silent) != 0 || !reflect.DeepEqual(keys(plain), keys(signed)) {
		t.Fatalf("signed client routes %v (silent %v) != bearer client routes %v", keys(signed), silent, keys(plain))
	}
}

func keys(m map[string][]string) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// Falcon C7: the comparison fails when the inventory lacks a called route or lists an uncalled one.
func TestRouteInventoryCheckCanFail(t *testing.T) {
	inv := loadRouteInventory(t)
	byRoute, _ := recordedCalls(t, func(u string) *DetectionClient { return NewDetectionClient(u, "t") })
	rows := inv.Callers["orchestrator"].Routes
	if len(rows) < 2 {
		t.Fatal("inventory too small to plant a drift")
	}
	dropped := routeSet(rows[1:], inv.Public)
	foundMissing := false
	for r := range byRoute {
		if !dropped[r] {
			foundMissing = true
		}
	}
	if !foundMissing {
		t.Fatal("dropping a route from the inventory was not detected")
	}
	extra := routeSet(rows, inv.Public, [][2]string{{"POST", "/stores/sync"}})
	if _, called := byRoute["POST /stores/sync"]; called || !extra["POST /stores/sync"] {
		t.Fatal("an uncalled inventoried route was not detected")
	}
}
