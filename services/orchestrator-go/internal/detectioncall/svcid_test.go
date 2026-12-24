package detectioncall

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// Fixed, public test-vector key: bytes 0x00..0x1f. Every other key in these tests is generated per run.
const vectorKeyHex = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"

func genKey(t *testing.T) string {
	t.Helper()
	var b [32]byte
	if _, err := rand.Read(b[:]); err != nil {
		t.Fatal(err)
	}
	return hex.EncodeToString(b[:])
}

// TestKnownVector: the same value as detection-py tests/test_svc_identity.py::test_known_vector and as
// `openssl dgst -sha256 -mac HMAC -macopt hexkey:000102...1f` over the ADR 0055 canonical string.
func TestKnownVector(t *testing.T) {
	s, err := NewSigner(DetectionAudience, "orchestrator", "orch-2026-12a", vectorKeyHex)
	if err != nil {
		t.Fatal(err)
	}
	got := s.signature("1765400000", "00112233445566778899aabbccddeeff", "POST", "/agents/discount-misuse/detect",
		[]byte(`{"client_id":"demo","orders":[]}`))
	const want = "v1=0a62675240342de7ce260baef31182906b45034ef0cf667f04b0ae598cd914e6"
	if got != want {
		t.Fatalf("signature = %s, want %s", got, want)
	}
}

// verifyLikeDetection recomputes the signature independently of Signer, from what actually arrived.
func verifyLikeDetection(t *testing.T, r *http.Request, keyHex string) []byte {
	t.Helper()
	body, _ := io.ReadAll(r.Body)
	sum := sha256.Sum256(body)
	key, _ := hex.DecodeString(keyHex)
	canon := strings.Join([]string{"ZBM-SVCID-HMAC-SHA256-v1", "detection-py", r.Header.Get("X-ZBM-Caller"),
		r.Header.Get("X-ZBM-Key-Id"), r.Header.Get("X-ZBM-Timestamp"), r.Header.Get("X-ZBM-Nonce"), r.Method,
		r.RequestURI, hex.EncodeToString(sum[:])}, "\n")
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(canon))
	if want := "v1=" + hex.EncodeToString(mac.Sum(nil)); !hmac.Equal([]byte(want), []byte(r.Header.Get("X-ZBM-Signature"))) {
		t.Errorf("signature does not verify for %s %s", r.Method, r.RequestURI)
	}
	return body
}

func TestSignedClientSignsEveryCallAndSendsNoBearer(t *testing.T) {
	key := genKey(t)
	var nonces []string
	var sawBody bool
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "" {
			t.Errorf("signed request carried an Authorization header")
		}
		if r.Header.Get("X-ZBM-Caller") != "orchestrator" || r.Header.Get("X-ZBM-Key-Id") != "orch-a" {
			t.Errorf("caller/kid = %q/%q", r.Header.Get("X-ZBM-Caller"), r.Header.Get("X-ZBM-Key-Id"))
		}
		nonces = append(nonces, r.Header.Get("X-ZBM-Nonce"))
		if body := verifyLikeDetection(t, r, key); len(body) > 0 {
			sawBody = true
		}
		w.Header().Set("Content-Type", "application/json")
		if r.Method == http.MethodGet {
			_, _ = w.Write([]byte(`[]`))
			return
		}
		_, _ = w.Write([]byte(`{"findings": []}`))
	}))
	defer srv.Close()
	s, err := NewSigner(DetectionAudience, "orchestrator", "orch-a", key)
	if err != nil {
		t.Fatal(err)
	}
	c := NewDetectionClientSigned(srv.URL, s)
	if _, err := c.FixtureOrders(context.Background()); err != nil {
		t.Fatal(err)
	}
	if _, err := c.DetectDiscountMisuse(context.Background(), "demo", nil); err != nil {
		t.Fatal(err)
	}
	if !sawBody {
		t.Fatal("POST body was not signed/received")
	}
	if len(nonces) != 2 || nonces[0] == nonces[1] || len(nonces[0]) != 32 {
		t.Fatalf("nonces = %q: want two distinct 32-hex nonces", nonces)
	}
}

func TestSignerUsesClockForTimestamp(t *testing.T) {
	s, _ := NewSigner(DetectionAudience, "orchestrator", "o", genKey(t))
	s.now = func() time.Time { return time.Unix(1765400000, 0) }
	req, _ := http.NewRequest(http.MethodGet, "http://detection.invalid/fixtures/orders", nil)
	if err := s.Sign(req, nil); err != nil {
		t.Fatal(err)
	}
	if got := req.Header.Get("X-ZBM-Timestamp"); got != "1765400000" {
		t.Fatalf("timestamp = %q", got)
	}
}

type failingReader struct{}

func (failingReader) Read([]byte) (int, error) { return 0, errors.New("entropy gone") }

func TestNoRandomnessFailsClosedWithoutSending(t *testing.T) {
	called := false
	srv := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { called = true }))
	defer srv.Close()
	s, _ := NewSigner(DetectionAudience, "orchestrator", "o", genKey(t))
	s.rand = failingReader{}
	if _, err := NewDetectionClientSigned(srv.URL, s).FixtureOrders(context.Background()); err == nil {
		t.Fatal("want an error when no nonce can be made")
	}
	if called {
		t.Fatal("request was sent without a nonce")
	}
}

func TestNewSignerRefusesBadInputWithoutEchoingKey(t *testing.T) {
	good := genKey(t)
	cases := []struct{ caller, kid, key string }{
		{"orchestrator", "o", strings.ToUpper(good)},
		{"orchestrator", "o", good[:62]},
		{"orchestrator", "o", good + "00"},
		{"orchestrator", "O!", good},
		{"orchestrator", "", good},
		{"", "o", good},
		{"orchestrator", "o", ""},
	}
	for _, c := range cases {
		_, err := NewSigner(DetectionAudience, c.caller, c.kid, c.key)
		if err == nil {
			t.Errorf("NewSigner(%q, %q, <key>) accepted", c.caller, c.kid)
			continue
		}
		if strings.Contains(strings.ToLower(err.Error()), good[:16]) {
			t.Errorf("error echoes key material: %v", err)
		}
	}
}

func TestSignerNeverPrintsItsKey(t *testing.T) {
	key := genKey(t)
	s, _ := NewSigner(DetectionAudience, "orchestrator", "o", key)
	raw, _ := hex.DecodeString(key)
	for _, f := range []string{"%v", "%+v", "%#v", "%s"} {
		out := fmt.Sprintf(f, s)
		if strings.Contains(out, key[:16]) || bytes.Contains([]byte(out), raw[:8]) || strings.Contains(out, fmt.Sprint(raw[:4])) {
			t.Errorf("%s prints key material: %s", f, out)
		}
	}
}

func TestBearerClientUnchanged(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer tok" || r.Header.Get("X-ZBM-Signature") != "" {
			t.Errorf("bearer client headers changed: auth=%q sig=%q", r.Header.Get("Authorization"),
				r.Header.Get("X-ZBM-Signature"))
		}
		_, _ = w.Write([]byte(`[]`))
	}))
	defer srv.Close()
	if _, err := NewDetectionClient(srv.URL, "tok").FixtureOrders(context.Background()); err != nil {
		t.Fatal(err)
	}
}

// Every outbound request path goes through authorize: StoreSnapshot builds its own request (store.go), and was
// found sending no signature in the Dec 11 live run before this test existed.
func TestStoreSnapshotIsSigned(t *testing.T) {
	key := genKey(t)
	got := false
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got = r.URL.Path == "/stores/snapshot" && r.Header.Get("Authorization") == ""
		if body := verifyLikeDetection(t, r, key); len(body) == 0 {
			t.Error("snapshot body not received")
		}
		w.WriteHeader(http.StatusConflict)
		_, _ = w.Write([]byte(`{"detail": {"reason": "NOT_CONNECTED", "message": "x"}}`))
	}))
	defer srv.Close()
	s, _ := NewSigner(DetectionAudience, "orchestrator", "orch-a", key)
	_, err := NewDetectionClientSigned(srv.URL, s).StoreSnapshot(context.Background(), "demo")
	var ref *StoreRefusal
	if !errors.As(err, &ref) || ref.Reason != "NOT_CONNECTED" || !got {
		t.Fatalf("err=%v got=%v", err, got)
	}
}

// TestSignerNeverFormatsItsKey (aegis-security, Dec 11): with pointer-receiver String/GoString, fmt "%+v" of a
// dereferenced Signer printed the key bytes. Every verb, on the pointer and on a value copy, must print only the
// redacted form, and a struct holding a Signer value must not leak it either.
func TestSignerNeverFormatsItsKey(t *testing.T) {
	k := genKey(t)
	s, err := NewSigner(DetectionAudience, "orchestrator", "orch-a", k)
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := hex.DecodeString(k)
	want := "<svcid signer orchestrator/orch-a redacted>"
	type holder struct{ S Signer }
	for _, verb := range []string{"%v", "%+v", "%#v", "%s", "%q", "%x", "%X", "%d", "%T"} {
		for _, operand := range []any{s, *s, holder{*s}, []Signer{*s}} {
			out := fmt.Sprintf(verb, operand)
			if strings.Contains(out, k) || strings.Contains(strings.ToLower(out), k[:16]) ||
				strings.Contains(out, fmt.Sprint(raw[:4])[1:8]) || strings.Contains(out, fmt.Sprintf("%x", raw[:8])) {
				t.Fatalf("verb %s on %T printed key material: %.80s", verb, operand, out)
			}
		}
	}
	if got := fmt.Sprintf("%+v", *s); got != want {
		t.Fatalf("value %%+v = %q, want %q", got, want)
	}
	if got := fmt.Sprintf("%#v", s); got != want {
		t.Fatalf("pointer %%#v = %q, want %q", got, want)
	}
}

// TestSignerInUnexportedFieldNeverFormatsItsKey (red team r2, Dec 11): fmt cannot call String/Format on a value reached
// through an UNEXPORTED struct field and walks its fields instead. The key bytes live only inside the mac closure, which
// fmt prints as an address, so no verb on such a holder (value or pointer, nested or in a slice) prints the key. %s and
// %q matter most: on a pointer, fmt's bad-verb path re-prints from the top and follows it.
func TestSignerInUnexportedFieldNeverFormatsItsKey(t *testing.T) {
	k := genKey(t)
	s, err := NewSigner(DetectionAudience, "orchestrator", "orch-a", k)
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := hex.DecodeString(k)
	dec := strings.Trim(fmt.Sprint(raw[:8]), "[]")
	hx := fmt.Sprintf("0x%x, 0x%x, 0x%x", raw[0], raw[1], raw[2])
	type holder struct{ s Signer }
	type pholder struct{ s *Signer }
	type nested struct{ h holder }
	type many struct{ ss []Signer }
	operands := []any{holder{*s}, &holder{*s}, pholder{s}, nested{holder{*s}}, many{[]Signer{*s, *s}}, s.mac}
	for _, verb := range []string{"%v", "%+v", "%#v", "%s", "%q", "%x", "%X", "%d", "%o", "%b"} {
		for i, operand := range operands {
			out := fmt.Sprintf(verb, operand)
			low := strings.ToLower(out)
			if strings.Contains(out, dec) || strings.Contains(out, hx) || strings.Contains(low, k[:16]) ||
				strings.Contains(low, fmt.Sprintf("%x", raw[:8])) || strings.Contains(out, string(raw[:8])) {
				t.Fatalf("verb %s on operand %d (%T) printed key material: %.120s", verb, i, operand, out)
			}
		}
	}
	// The closure signs with this key (TestKnownVector pins the full signature; this pins the closure alone).
	mac := hmac.New(sha256.New, raw)
	mac.Write([]byte("m"))
	if got := hex.EncodeToString(s.mac([]byte("m"))); got != hex.EncodeToString(mac.Sum(nil)) {
		t.Fatalf("mac closure does not use the configured key: %s", got)
	}
}
