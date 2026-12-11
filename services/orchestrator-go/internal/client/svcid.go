package client

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// Per-service identity, caller side (ADR 0055): HMAC-SHA-256 signed requests with a key id. Standard library
// primitives only. The wire format must match detection-py src/svc_identity.py exactly; TestKnownVector and
// detection-py's test_known_vector check the same value.

const (
	svcidScheme = "ZBM-SVCID-HMAC-SHA256-v1"
	// DetectionAudience is detection-py's name in the canonical string.
	DetectionAudience = "detection-py"
)

var (
	svcidKidRE    = regexp.MustCompile(`^[a-z0-9][a-z0-9._-]{0,63}$`)
	svcidKeyRE    = regexp.MustCompile(`^[0-9a-f]{64}$`)
	svcidCallerRE = regexp.MustCompile(`^[a-z][a-z0-9_]{0,31}$`)
)

// Signer signs outbound requests as one caller with one key. Its key never leaves this struct: String, GoString
// and Format are redacted on the VALUE receiver, so a Signer and a *Signer print the same redacted text under every
// verb (%v, %+v, %#v, %s, %x, %d, ...), including a dereferenced copy. No error built here contains the key.
type Signer struct {
	audience string
	caller   string
	kid      string
	key      []byte
	now      func() time.Time
	rand     io.Reader
}

// NewSigner validates and builds a signer. keyHex is 64 lowercase hex characters (`openssl rand -hex 32`).
func NewSigner(audience, caller, kid, keyHex string) (*Signer, error) {
	if !svcidCallerRE.MatchString(caller) {
		return nil, errors.New("service identity: malformed caller name")
	}
	if !svcidKidRE.MatchString(kid) {
		return nil, errors.New("service identity: key id must match [a-z0-9][a-z0-9._-]{0,63}")
	}
	if !svcidKeyRE.MatchString(keyHex) {
		return nil, errors.New("service identity: key must be 64 lowercase hex characters (`openssl rand -hex 32`)")
	}
	key, _ := hex.DecodeString(keyHex)
	return &Signer{audience: audience, caller: caller, kid: kid, key: key, now: time.Now, rand: rand.Reader}, nil
}

func (s Signer) String() string {
	return "<svcid signer " + s.caller + "/" + s.kid + " redacted>"
}

// GoString is redacted too (%#v).
func (s Signer) GoString() string { return s.String() }

// Format makes every verb print the redacted form; without it %d or %x of a Signer value would walk its fields.
func (s Signer) Format(f fmt.State, _ rune) { _, _ = io.WriteString(f, s.String()) }

func svcidCanonical(audience, caller, kid, ts, nonce, method, target, bodySHA256Hex string) []byte {
	return []byte(strings.Join([]string{svcidScheme, audience, caller, kid, ts, nonce, strings.ToUpper(method),
		target, bodySHA256Hex}, "\n"))
}

func (s *Signer) signature(ts, nonce, method, target string, body []byte) string {
	sum := sha256.Sum256(body)
	mac := hmac.New(sha256.New, s.key)
	mac.Write(svcidCanonical(s.audience, s.caller, s.kid, ts, nonce, method, target, hex.EncodeToString(sum[:])))
	return "v1=" + hex.EncodeToString(mac.Sum(nil))
}

// Sign sets the five X-ZBM-* headers on req for body (the exact bytes req sends; nil for none). It removes any
// Authorization header: a signed request never carries the shared bearer too.
func (s *Signer) Sign(req *http.Request, body []byte) error {
	var n [16]byte
	if _, err := io.ReadFull(s.rand, n[:]); err != nil {
		return errors.New("service identity: no randomness for the request nonce")
	}
	nonce := hex.EncodeToString(n[:])
	ts := strconv.FormatInt(s.now().Unix(), 10)
	req.Header.Del("Authorization")
	req.Header.Set("X-ZBM-Caller", s.caller)
	req.Header.Set("X-ZBM-Key-Id", s.kid)
	req.Header.Set("X-ZBM-Timestamp", ts)
	req.Header.Set("X-ZBM-Nonce", nonce)
	req.Header.Set("X-ZBM-Signature", s.signature(ts, nonce, req.Method, req.URL.RequestURI(), body))
	return nil
}

// authorize is the one place a request to this client's service gets its credential (doJSON and StoreSnapshot both
// call it): a signature when the client has a signer (ADR 0055), else the bearer, else nothing.
func (c *DetectionClient) authorize(req *http.Request, body []byte) error {
	if c.signer != nil {
		return c.signer.Sign(req, body)
	}
	if c.token != "" {
		req.Header.Set("Authorization", "Bearer "+c.token)
	}
	return nil
}

// NewDetectionClientSigned builds a detection-py client that signs every request as signer and sends no bearer.
func NewDetectionClientSigned(baseURL string, signer *Signer) *DetectionClient {
	c := newServiceClient("detection-py", baseURL, "", maxDetectionResponseBytes)
	c.signer = signer
	return c
}
