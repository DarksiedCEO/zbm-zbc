package client

import "github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/detectioncall"

// UpstreamError is a failed call to another service (fix wave 3, AEGIS D3). It lives in internal/detectioncall, the
// module's network choke point (creds-4 redesign #2); these names keep internal/client's API unchanged.
type UpstreamError = detectioncall.UpstreamError

// UpstreamFailure classifies an UpstreamError.
type UpstreamFailure = detectioncall.UpstreamFailure

const (
	UpstreamUnreachable = detectioncall.UpstreamUnreachable // no HTTP response (refused, timeout, ...)
	UpstreamStatus      = detectioncall.UpstreamStatus      // HTTP response with an unexpected status
	UpstreamBadResponse = detectioncall.UpstreamBadResponse // response body could not be read/decoded
	UpstreamBadRequest  = detectioncall.UpstreamBadRequest  // the request itself could not be built
)

// wrappedUpstreamError keeps a cause reachable through errors.Is / errors.As next to the UpstreamError (a ledger
// 409 conflict, a ledger without GET /ledger/head).
type wrappedUpstreamError struct {
	*UpstreamError
	cause error
}

func (e *wrappedUpstreamError) Unwrap() []error { return []error{e.UpstreamError, e.cause} }

func upstreamErr(service string, kind UpstreamFailure, method, path string, status int, detail string) *UpstreamError {
	return &UpstreamError{Service: service, Method: method, Path: path, StatusCode: status, Kind: kind, Detail: detail}
}
