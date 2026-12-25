package detectioncall

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
)

// DetectionClient calls the Python detection-py REST service. Plain
// REST/JSON per the locked decision (voice session, Sep 21 2026) — no
// gRPC, no generated stubs, deliberately simple for a solo-builder team.
//
// The same plumbing also serves ledger-rust (NewLedgerClient); `service`
// names which upstream a client talks to, so every error names the service
// that actually failed (fix wave 3, AEGIS D3: ledger failures used to be
// labeled "detection-py").
type DetectionClient struct {
	service     string   // "detection-py" or "ledger-rust"
	base        *url.URL // scheme and host only, validated once (parseBase); nil when baseErr is set
	baseErr     error    // why the base was refused: every call then fails as request_build, sending nothing
	token       string   // bearer token sent as Authorization; empty means "send nothing"
	signer      *Signer  // ADR 0055: when set, every request is signed and token is not sent
	httpClient  *http.Client
	maxResponse int64 // largest response body accepted from this service
}

// Outbound limits (fix wave 1, Sep 24 2026; ADR 0001 "Request limits").
// Response bodies used to be read with an unbounded io.ReadAll and the
// transport accepted Go's default 10 MB of response headers.
const (
	// upstreamCallTimeout bounds one whole call: connect, request, response
	// headers and body. (It existed before this fix; unchanged.)
	upstreamCallTimeout = 10 * time.Second
	// maxDetectionResponseBytes: detection-py accepts at most 1000 items per
	// request, and its largest response — one finding per item, or the
	// correlation map of those findings — is about 1.5 MiB since findings
	// carry a methodology note (~1.3 KB each, Oct 6 2026). 8 MiB is that
	// with generous headroom.
	maxDetectionResponseBytes = 8 << 20
	// maxLedgerResponseBytes: GET /ledger/entries returns the WHOLE ledger
	// (ledger-rust has no pagination). A finding entry is ~470-500 bytes, so
	// 64 MiB is ~130,000 entries (~13,000 fixture scans). Past that, reads
	// fail closed with a clear "exceeds" error in the log (502 to the
	// caller) instead of buffering without bound: a known limit until the
	// ledger paginates.
	maxLedgerResponseBytes = 64 << 20
	// maxResponseHeaderBytes: every upstream sends a handful of short headers.
	maxResponseHeaderBytes = 64 << 10
	// maxLoggedBodyBytes: how much of an upstream body an error carries into
	// the server log.
	maxLoggedBodyBytes = 2 << 10
)

func newTransport() *http.Transport {
	t := http.DefaultTransport.(*http.Transport).Clone()
	t.DialContext = (&net.Dialer{Timeout: 5 * time.Second, KeepAlive: 30 * time.Second}).DialContext
	t.TLSHandshakeTimeout = 5 * time.Second
	t.ResponseHeaderTimeout = upstreamCallTimeout
	t.MaxResponseHeaderBytes = maxResponseHeaderBytes
	return t
}

// readBody reads at most c.maxResponse bytes of a response body and fails
// (without reading further) on a longer one.
func (c *DetectionClient) readBody(method, path string, resp *http.Response) ([]byte, error) {
	b, err := io.ReadAll(io.LimitReader(resp.Body, c.maxResponse+1))
	if err != nil {
		return nil, c.upstreamErr(UpstreamBadResponse, method, path, resp.StatusCode, "read response body: "+err.Error())
	}
	if int64(len(b)) > c.maxResponse {
		return nil, c.upstreamErr(UpstreamBadResponse, method, path, resp.StatusCode,
			fmt.Sprintf("response body exceeds %d bytes", c.maxResponse))
	}
	return b, nil
}

// Snippet is the part of an upstream body that goes into an error (and so
// the server log): at most maxLoggedBodyBytes.
func Snippet(b []byte) string { return snippet(b) }

func snippet(b []byte) string {
	if len(b) <= maxLoggedBodyBytes {
		return string(b)
	}
	return fmt.Sprintf("%s... (%d bytes total)", b[:maxLoggedBodyBytes], len(b))
}

// NewDetectionClient builds a client for detection-py. token must match
// that service's ZBM_SERVICE_TOKEN — detection-py fails closed and
// rejects every non-/health request without it. Pass "" only for a
// service (like ledger-rust, via NewLedgerClient) that does not require
// auth; passing "" against a token-requiring service will fail every
// call with 401, loudly, not silently.
func NewDetectionClient(baseURL, token string) *DetectionClient {
	return newServiceClient("detection-py", baseURL, token, maxDetectionResponseBytes)
}

func newServiceClient(service, baseURL, token string, maxResponse int64) *DetectionClient {
	base, baseErr := parseBase(baseURL)
	return &DetectionClient{
		service: service,
		base:    base,
		baseErr: baseErr,
		token:   token,
		httpClient: &http.Client{
			Timeout:   upstreamCallTimeout,
			Transport: newTransport(),
		},
		maxResponse: maxResponse,
	}
}

// upstreamErr builds the error for a failed call to this client's service.
// Its Error() text (logged) may contain the base URL; Public() never does.
func (c *DetectionClient) upstreamErr(kind UpstreamFailure, method, path string, status int, detail string) *UpstreamError {
	return &UpstreamError{Service: c.service, Method: method, Path: path, StatusCode: status, Kind: kind, Detail: detail}
}

func (c *DetectionClient) doJSON(ctx context.Context, method, path string, body any, out any) error {
	var reqBody io.Reader
	var sent []byte
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return fmt.Errorf("marshal request body for %s %s: %w", c.service, path, err)
		}
		reqBody = bytes.NewReader(b)
		sent = b
	}

	target, err := c.requestURL(path)
	if err != nil {
		return c.upstreamErr(UpstreamBadRequest, method, path, 0, err.Error())
	}
	req, err := http.NewRequestWithContext(ctx, method, target, reqBody)
	if err != nil {
		return c.upstreamErr(UpstreamBadRequest, method, path, 0, err.Error())
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if err := c.authorize(req, sent); err != nil {
		return c.upstreamErr(UpstreamBadRequest, method, path, 0, err.Error())
	}

	resp, err := c.httpClient.Do(req)
	if err != nil {
		return c.upstreamErr(UpstreamUnreachable, method, path, 0, err.Error())
	}
	defer resp.Body.Close()

	respBody, err := c.readBody(method, path, resp)
	if err != nil {
		return err
	}

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return c.upstreamErr(UpstreamStatus, method, path, resp.StatusCode, snippet(respBody))
	}

	if out != nil {
		// UseNumber: loosely-typed pass-through payloads (Order,
		// Subscription and the Tier 2 maps are map[string]any) must never
		// round-trip a JSON number through float64 on their way back to
		// detection-py. json.Number keeps the original literal text.
		dec := json.NewDecoder(bytes.NewReader(respBody))
		dec.UseNumber()
		if err := dec.Decode(out); err != nil {
			return &wrappedUpstreamError{
				UpstreamError: c.upstreamErr(UpstreamBadResponse, method, path, resp.StatusCode,
					fmt.Sprintf("unmarshal response: %v (body=%s)", err, snippet(respBody))),
				cause: err,
			}
		}
	}

	return nil
}

// wrappedUpstreamError keeps the decode error reachable through errors.Is /
// errors.As (e.g. ErrInvalidMoney from a finding with a float amount).
type wrappedUpstreamError struct {
	*UpstreamError
	cause error
}

func (e *wrappedUpstreamError) Unwrap() []error { return []error{e.UpstreamError, e.cause} }

// parseBase validates a service base URL once, at construction (rt-labyrinth GO-E, round 4: a base ending in
// "<route>#" turned an allowlisted route method into a request for <route>). Accepted: http or https, a host, an
// optional numeric port, an empty path (or "/"), no query, no fragment, no userinfo. Only scheme and host are kept.
// The error never quotes the base (it may carry a token-like value in its userinfo).
func parseBase(raw string) (*url.URL, error) {
	u, err := url.Parse(raw)
	if err != nil {
		return nil, errors.New("service base URL does not parse")
	}
	switch {
	case u.Scheme != "http" && u.Scheme != "https":
		return nil, errors.New("service base URL must be http or https")
	case u.Opaque != "" || u.Host == "" || u.Hostname() == "":
		return nil, errors.New("service base URL has no host")
	case u.User != nil:
		return nil, errors.New("service base URL must not carry userinfo")
	case u.Path != "" && u.Path != "/", u.RawPath != "":
		return nil, errors.New("service base URL must have no path")
	case u.RawQuery != "" || u.ForceQuery || strings.Contains(raw, "?"):
		return nil, errors.New("service base URL must have no query")
	case u.Fragment != "" || strings.Contains(raw, "#"):
		return nil, errors.New("service base URL must have no fragment")
	}
	if p := u.Port(); p != "" {
		if n, err := strconv.Atoi(p); err != nil || n < 1 || n > 65535 {
			return nil, errors.New("service base URL has a bad port")
		}
	}
	return &url.URL{Scheme: u.Scheme, Host: u.Host}, nil
}

// requestURL is the base with its path set to the route literal, built as a url.URL (never by concatenating
// strings, so nothing in the base can turn the route into a query or a fragment).
func (c *DetectionClient) requestURL(path string) (string, error) {
	if c.baseErr != nil {
		return "", c.baseErr
	}
	u := *c.base
	u.Path, u.RawQuery, _ = strings.Cut(path, "?") // a route literal may carry a fixed query, never a caller's
	return u.String(), nil
}

// exchange sends one request and returns its status and (bounded) body without judging the status: for the
// callers that read a non-2xx answer as data (a store refusal, a ledger 409 verdict, a 201-vs-200 append). It is
// the raw half of doJSON, with the same request, credential and limits: Content-Type is set when there is a body,
// the credential comes from authorize, the body is read through readBody.
func (c *DetectionClient) exchange(ctx context.Context, method, path string, body []byte) (int, []byte, error) {
	var reqBody io.Reader
	if body != nil {
		reqBody = bytes.NewReader(body)
	}
	target, err := c.requestURL(path)
	if err != nil {
		return 0, nil, c.upstreamErr(UpstreamBadRequest, method, path, 0, err.Error())
	}
	req, err := http.NewRequestWithContext(ctx, method, target, reqBody)
	if err != nil {
		return 0, nil, c.upstreamErr(UpstreamBadRequest, method, path, 0, err.Error())
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if err := c.authorize(req, body); err != nil {
		return 0, nil, c.upstreamErr(UpstreamBadRequest, method, path, 0, err.Error())
	}
	resp, err := c.httpClient.Do(req)
	if err != nil {
		return 0, nil, c.upstreamErr(UpstreamUnreachable, method, path, 0, err.Error())
	}
	defer resp.Body.Close()
	respBody, err := c.readBody(method, path, resp)
	if err != nil {
		return resp.StatusCode, nil, err
	}
	return resp.StatusCode, respBody, nil
}

// WrapTransport is a test hook: wrap(next) replaces the client's transport (a recording or escape-guarding
// RoundTripper in route_evidence_test.go). Its signature names net/http, so internal/boundary refuses any use of it
// outside this package and the tests.
func (c *DetectionClient) WrapTransport(wrap func(http.RoundTripper) http.RoundTripper) {
	c.httpClient.Transport = wrap(c.httpClient.Transport)
}

// SetTimeout is a test hook: a size test must not hit the whole-call timeout first.
func (c *DetectionClient) SetTimeout(d time.Duration) { c.httpClient.Timeout = d }

// Timeout is a test hook: the configured whole-call timeout.
func (c *DetectionClient) Timeout() time.Duration { return c.httpClient.Timeout }
