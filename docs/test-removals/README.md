# Test removals

Every CI test job lists its suite in full on the base commit and on the change, compares the two, and requires every
test of the change's listing to have run (ADR 0054, rule R6 identity and coverage in `devtools/hygiene_check.py`). Adding tests needs no file edit anywhere. Removing or renaming a test
fails the job unless the change itself adds (or edits) a file in this directory that lists it, with a reason.

One file per branch, named after it, so two branches never edit the same file:
`docs/test-removals/<branch-slug>.md` (for example `claude-seo-l7-review-replies-20261127.md`).

Each entry is one line:

    - `<suite>` `<test id>` -- <why it is gone, or where it went>

- `<suite>` is the CI suite id: `python:seo-py`, `rust:ledger-rust`, `go:orchestrator-go`,
  `python:cold-ledger-shutdown`.
- `<test id>` is spelled as the failing job prints it: a pytest node id (`tests/test_x.py::TestY::test_z[case-1]`),
  a cargo test name (`tests::parses_money`, doc tests as `src/lib.rs - money::parse (line 12)`), a top-level go test
  name (`TestServerTimeouts`). A pytest id without its `[…]` (the function) covers every parametrized case of it.
- The separator is ` -- ` (or ` - `) and the reason is required. The whole entry must be ASCII: no em dash, curly
  quote, zero-width space, soft hyphen or look-alike letter (a near-copy of an old entry made with one would look
  new).
- A suite whose directory moved: ``- `<suite>` `moved: <old dir>` -- <reason>`` (for example
  `moved: services/creative-py`); the base is then listed from the old directory. It must be a plain relative path
  (no `..`, no absolute path, no symlink), exist on the base, be exactly the suite's whole old home (its
  conventional directory or a `--cwd` of the base's ci.yml; not a subdirectory of it), and hold the suite's tests
  there.

Rules the check applies:

- Only lines the change ADDS count (`git diff -U0 --no-renames <base> HEAD -- docs/test-removals/`), and an added
  line that already exists in a removal file on the base allows nothing: touching or renaming an old file brings
  none of its entries back. An entry merged earlier is history, not a standing permission: removing the same test
  again later needs a new line (a new reason). Lines are compared after normalising (case, white space, every kind
  of dash and quote, and punctuation in the reason), so a near-copy of an old line allows nothing either.
- A rename is a removal plus an addition: list the old id.
- A pytest function that keeps at least as many parametrized cases may change their ids without an entry (some
  ids are not reproducible, for example bytes holding a timestamp); losing a case needs an entry.
- An entry for a test the run still collects fails (it would silently allow nothing, or hide a typo).
- A line that starts with ``- ` `` but does not have the shape above fails.
- Tests that exist on some operating systems only (`devtools/hygiene_allowlist.json` "platform_only_tests") are
  compared on the same OS on both sides, so they never need an entry for being absent there.

Not checked (the same as the old count check): a test turned into a skip with a reason on the suite's allowlist,
a parametrized function swapping its cases for others, a `conftest.py` hook present unchanged on both sides, and a
change that edits the validator itself. See ADR 0054 "What is still not checked".

This README is never read as a removal file.
