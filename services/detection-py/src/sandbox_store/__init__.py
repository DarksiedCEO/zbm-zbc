"""Lane D: a deterministic fake Shopify store with planted broken-store-flow leaks, and a loader PLAN for the one
approved sandbox store.

FAKE DATA ONLY. Nothing in this package opens a network connection, reads a credential or executes a Shopify
operation. ``generator`` writes a store snapshot, its history and a ground-truth manifest; ``plan`` turns them into
a JSON plan of Shopify Admin GraphQL operations that a separate, human-approved step may apply later to
``ra4p-patbtc-gs.myshopify.com`` and to no other shop. See docs/rr/wiring-lane-d.md.
"""
