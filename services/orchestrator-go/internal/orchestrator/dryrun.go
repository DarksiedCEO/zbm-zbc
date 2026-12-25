package orchestrator

import (
	"context"
	"errors"
	"log"
	"time"

	"github.com/DarksiedCEO/zbm-zbc/services/orchestrator-go/internal/client"
)

// dryRunTimeout bounds the whole dry run; each of its two halves gets half of it, so a ledger that hangs does not
// leave detection unasked.
var dryRunTimeout = 20 * time.Second // a variable only for its test

// DryRunResult answers "could a store scan run through now?". Wrong names what stands in the way, in closed words:
// LEDGER_ or DETECTION_ and one of REFUSED (this service's credential), ROUTE_REFUSED (the credential is good, the
// route is not open to it), SILENT (no answer, or a failure of its own), UNREADABLE; or LEDGER_BROKEN.
type DryRunResult struct {
	Ready bool     `json:"ready"`
	Wrong []string `json:"wrong"`
}

// DryRun asks the ledger and detection what a store scan would ask them, with the same addresses and credentials, and
// reads no store and writes nothing. It does not prove that the ledger token may write: a token that may only read the
// department passes.
func (o *Orchestrator) DryRun(ctx context.Context) DryRunResult {
	out := DryRunResult{Wrong: []string{}}
	half := func(service string, ask func(context.Context) error) {
		ctx, cancel := context.WithTimeout(ctx, dryRunTimeout/2)
		defer cancel()
		if err := ask(ctx); err != nil {
			word := dryRunWord(service, err)
			log.Printf("dry run: %s: %v", word, err)
			out.Wrong = append(out.Wrong, word)
		}
	}
	half("LEDGER", func(ctx context.Context) error {
		v, err := o.ledger.Verify(ctx)
		if err == nil && !v.Valid {
			err = &IntegrityError{When: "in a dry run", Verdict: v.Error}
		}
		if err == nil {
			err = o.ledger.DryRun(ctx)
		}
		return err
	})
	half("DETECTION", func(ctx context.Context) error { return o.detection.DryRun(ctx, o.now()) })
	out.Ready = len(out.Wrong) == 0
	return out
}

// dryRunWord: the statuses are numbers because this package may not import net/http (internal/boundary, ADR 0055).
func dryRunWord(service string, err error) string {
	var integrity *IntegrityError
	if errors.As(err, &integrity) {
		return service + "_BROKEN"
	}
	var up *client.UpstreamError
	if !errors.As(err, &up) {
		return service + "_UNREADABLE"
	}
	switch {
	case up.StatusCode == 401:
		return service + "_REFUSED"
	case up.StatusCode == 403:
		return service + "_ROUTE_REFUSED"
	case up.Kind == client.UpstreamUnreachable, up.StatusCode >= 500, up.StatusCode == 429:
		return service + "_SILENT"
	}
	return service + "_UNREADABLE"
}
