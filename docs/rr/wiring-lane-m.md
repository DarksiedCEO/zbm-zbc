# Lane M wiring map: mutation harness

Lane M (eng-mutation-1, branch `claude/rr-mutation-1-20261208`). Purpose: RR tab milestone 2, "end-to-end test
passes from a real entrypoint, and it can fail (mutation-checked)". The harness plants one defect at a time in a
lane's module and shows which defects that lane's tests do not notice.

## Entrypoint -> modules -> storage -> consumers

```
CLI  python3 devtools/mutation_harness.py run|list ...          (the only entrypoint; stdlib only)
 |
 +-> build_config()        argument checks: paths stay under --root, KEY=VALUE env, operators, killed codes
 +-> load_equivalents()    --equivalents JSON {"equivalents": [{"id", "reason"}]}; reason required
 +-> generate()            ast walk of the target -> Mutant list (byte splices), deterministic order and ids
 +-> in_scope() / select() --lines / --operators filter; equivalents forced in; seeded sample up to --max-mutants
 +-> execute()
 |     snapshot   tempfile.TemporaryDirectory: the --copy paths copied once (no .git, no __pycache__)
 |     per run    fresh copy of the snapshot (+ the mutant written into it); source tree never written
 |     run_tests  nice -n 10 <test-cmd> in --workdir, own session; SuiteLock = flock(/tmp/zbm-suite.lock)
 |                held only while the command runs; timeout kills the whole process group
 |     classify   killed (exit in --killed-codes, default 1,2) / survived (0) / timeout / error
 +-> _report() + summarize()
       storage    --report <file>.json (schema zbm-mutation-report/1) and --summary <file>.txt; summary also
                  on stdout; progress lines on stderr. Nothing else is written; the temp tree is removed.
 exit 0 ran and the equivalents list held | 1 equivalent killed / stale entry / --fail-under missed | 2 cannot run
```

## Who consumes it

- Lane engineers and testers: run it against their module with their test selection; each survivor is a
  defect the tests cannot see (write a test, or list it as equivalent with a written reason).
- Coordinator / RR tab milestone 2: the per-module JSON reports and docs/rr/mutation-lane-*.md are the evidence
  that a lane's tests can fail. A lane's equivalents file goes in its own branch next to its tests.
- Lane CI mutation mode (the coordinator's `/home/claude/tools/lane-ci/lanes.yml`, built by eng-mutation-2):
  `MUTATION=<json> remote_test.sh <agent> <service>` fetches this harness pinned by commit and sha256, splits
  the seeded selection into shards on GitHub's free runners (a private lock on each runner) and merges the shard
  reports. Lane F consent_keeper was run this way (run 48295333287).
- CI: `hygiene-static` runs the self-test `devtools/test_mutation_harness.py` (toy module: one known survivor,
  one known timeout, everything else killed). The harness itself is not run per push (too heavy for CI time);
  it is run on demand.

## Tests

- `python3 -B -m unittest devtools/test_mutation_harness.py -v` (stdlib only, private lock file, ~20 s).
