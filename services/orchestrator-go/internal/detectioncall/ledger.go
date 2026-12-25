package detectioncall

import (
	"context"
	"net/http"
	"time"
)

// LedgerClient sends to the Rust evidence ledger service (ledger-rust), never to detection-py. It reuses the same
// transport plumbing (doJSON, exchange: the same request discipline, limits and error type) through its own client
// pointed at the ledger, with no signer: ledger-rust takes its bearer (LEDGER_SERVICE_TOKEN). Its five methods are
// the only ledger requests orchestrator-go can send (internal/boundary pins them). The append retry policy, the
// 201/200/409 reading and the decoding of entries live in internal/client.
type LedgerClient struct {
	base *DetectionClient // reuses the same doJSON/http plumbing — same REST discipline, different service
}

// NewLedgerClient wraps the same REST plumbing as DetectionClient (token: ledger-rust's LEDGER_SERVICE_TOKEN).
func NewLedgerClient(baseURL, token string) *LedgerClient {
	return &LedgerClient{base: newServiceClient("ledger-rust", baseURL, token, maxLedgerResponseBytes)}
}

// PostLedgerEvents sends one POST /ledger/events attempt with body and returns the status and body unjudged.
func (l *LedgerClient) PostLedgerEvents(ctx context.Context, body []byte) (int, []byte, error) {
	return l.base.exchange(ctx, http.MethodPost, "/ledger/events", body)
}

// GetLedgerVerify sends GET /ledger/verify and returns the status and body unjudged (409 is a verdict).
func (l *LedgerClient) GetLedgerVerify(ctx context.Context) (int, []byte, error) {
	return l.base.exchange(ctx, http.MethodGet, "/ledger/verify", nil)
}

// GetLedgerEntries sends GET /ledger/entries; the JSON answer is decoded into out.
func (l *LedgerClient) GetLedgerEntries(ctx context.Context, out any) error {
	return l.base.doJSON(ctx, http.MethodGet, "/ledger/entries", nil, out)
}

// GetLedgerEntriesOne sends GET /ledger/entries for one entry of the revenue-recovery department at most (the dry
// run: may this token read there?); the JSON answer is decoded into out.
func (l *LedgerClient) GetLedgerEntriesOne(ctx context.Context, out any) error {
	return l.base.doJSON(ctx, http.MethodGet, "/ledger/entries?limit=1&department=revenue_recovery", nil, out)
}

// GetLedgerHead sends GET /ledger/head; the JSON answer is decoded into out.
func (l *LedgerClient) GetLedgerHead(ctx context.Context, out any) error {
	return l.base.doJSON(ctx, http.MethodGet, "/ledger/head", nil, out)
}

// WrapTransport is a test hook (see DetectionClient.WrapTransport).
func (l *LedgerClient) WrapTransport(wrap func(http.RoundTripper) http.RoundTripper) {
	l.base.WrapTransport(wrap)
}

// SetTimeout is a test hook (see DetectionClient.SetTimeout).
func (l *LedgerClient) SetTimeout(d time.Duration) { l.base.SetTimeout(d) }
