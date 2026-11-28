# Test removals

Every CI test job compares the tests its suite collects with the same suite on the base commit (ADR 0054, rule R6
identity in `devtools/hygiene_check.py`). Adding tests needs no file edit anywhere. Removing or renaming a test
fails the job unless the change itself adds (or edits) a file in this directory that lists it, with a reason.

One file per branch, named after it, so two branches never edit the same file:
`docs/test-removals/<branch-slug>.md` (for example `claude-seo-l7-review-replies-20261127.md`).

Each entry is one line:

    - `<suite>` `<test id>` — <why it is gone, or where it went>

- `<suite>` is the CI suite id: `python:seo-py`, `rust:ledger-rust`, `go:orchestrator-go`,
  `python:cold-ledger-shutdown`.
- `<test id>` is spelled as the failing job prints it: a pytest node id (`tests/test_x.py::TestY::test_z[case-1]`),
  a cargo test name (`tests::parses_money`, doc tests as `src/lib.rs - money::parse (line 12)`), a top-level go test
  name (`TestServerTimeouts`). A pytest id without its `[…]` (the function) covers every parametrized case of it.
- The separator is ` — ` (an em dash; ` -- ` or ` - ` also work) and the reason is required.

Rules the check applies:

- Only files that differ between the base commit and the change count. An entry merged earlier is history, not a
  standing permission: removing the same test again later needs a new entry.
- A rename is a removal plus an addition: list the old id.
- A pytest function that keeps at least as many parametrized cases may change their ids without an entry (some
  ids are not reproducible, for example bytes holding a timestamp); losing a case needs an entry.
- An entry for a test the run still collects fails (it would silently allow nothing, or hide a typo).
- A line that starts with ``- ` `` but does not have the shape above fails.
- Tests that exist on some operating systems only (`devtools/hygiene_allowlist.json` "platform_only_tests") are
  compared on the same OS on both sides, so they never need an entry for being absent there.

This README is never read as a removal file.
