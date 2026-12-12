// Package detectioncall is orchestrator-go's network choke point (ADR 0055, creds-4 redesign #2): the only
// package of the module that may send HTTP (internal/boundary enforces it on imports and types). Its exported
// surface is closed: one typed method per route of the orchestrator's entry in
// docs/security/service-identity-routes.json (routes.go), the four ledger-rust methods (ledger.go), constructors,
// the signer and the error type. There is no method that takes a path. Its transport code moved here unchanged from
// internal/client (client.go, svcid.go, upstream_error.go); internal/client keeps the typed Detect*/Fixture*/
// ledger API on top of it.
package detectioncall
