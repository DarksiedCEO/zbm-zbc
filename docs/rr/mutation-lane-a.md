# Mutation check: Lane A (broken store flows (RR leak check BSF)), lane head 4c9d75a

Run by Lane M (eng-mutation-2) on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-2-a-20261209` at the lane head (claude/rr-leak-16-20261209 @ 4c9d75a). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. Lane M marks some as "likely equivalent" below but lists no equivalents file. The lane decides.

## How it was run

- GitHub Actions run 48277251651 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48277251651). The mutation-merge job checked that the shards together ran exactly the seeded selection (no problems).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_broken_store_flows.py`, `tests/test_bsf_gremlin_round1.py`, `tests/test_bsf_gremlin_round2.py`, `tests/test_store_catalog.py`.
- Deselected (failing on the lane head without any mutant; old expectations kept):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Where generated > 40, the result is a seeded SAMPLE: an estimate, not a census.

## Raw counts

```
== services/detection-py/src/agents/broken_store_flows.py (sha256 eb66f7904841)
generated 47, in scope 47, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 1.53..2.61 s; per-mutant timeout [60.0] s
killed 36  survived 4  timeout 0  error 0  equivalent 0  score 0.9
```

```
== services/detection-py/src/store_connector/catalog.py (sha256 a5a87c9c6e44)
generated 83, in scope 83, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 1.72..3.65 s; per-mutant timeout [60.0] s
killed 37  survived 3  timeout 0  error 0  equivalent 0  score 0.925
```

## Survivors (and timeouts)

"L" = the line is in the lane's diff against 87e98a58. Notes are Lane M's reading of the code.

### src/agents/broken_store_flows.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 65 L | survived | bool-flip | `item.menu_handle or "(unnamed menu)"` -> `(item.menu_handle and '(unnamed menu)')` <br>`bool-flip:_where:f49650253b` | Swaps the fallback: a menu WITH a handle prints "(unnamed menu)", one without prints its empty handle. No test pins the menu name in the finding's where-text. |
| 70 L | survived | return-falsy | `return f"product {p.handle or p.product_id}"` -> `return ''` <br>`return-falsy:_product_label:f515893137` | _product_label returns ''. No test asserts the product label (handle, else id) in a finding's description. |
| 77 L | survived | bool-flip | `catalog.products_complete and catalog.collections_complete` -> `(catalog.products_complete or catalog.collections_complete)` <br>`bool-flip:_link_findings:c7fb00a10a` | lists_complete becomes true when only ONE of the product / collection lists is complete (it gates BSF findings at lines 89, 93, 101). No test reads a catalog where exactly one of the two lists is incomplete. |
| 85 L | survived | loop-flip | `continue` -> `break` <br>`loop-flip:_link_findings:1b435640b4` | A target_kind_mismatch item stops the scan of every later menu item. No test puts such an item before other broken links. The connector never produces one and the detect route refuses it (R3), so this is likely unreachable from a real entrypoint; the lane decides. |

### src/store_connector/catalog.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 60 L | survived | return-none | `return raw if len(raw) <= HANDLE_MAX_CHARS and _HANDLE.fullmatch(raw) else None` -> `return None` <br>`return-none:_handle:ead5b53214` | _handle always returns None, so every product / collection / menu handle is dropped on read. No test asserts that a valid handle survives the read (labels fall back to ids). |
| 60 L | survived | cmp-flip | `len(raw) <= HANDLE_MAX_CHARS` -> `(len(raw) < HANDLE_MAX_CHARS)` <br>`cmp-flip:_handle:332e125a3a` | A handle of exactly HANDLE_MAX_CHARS (128) is dropped. The edge is untested. |
| 68 L | survived | raise-remove | `raise StoreError("STORE_RESPONSE_INVALID") from None` -> `pass` <br>`raise-remove:_price:9cbae8bd86` | A price that is not a decimal is no longer refused with STORE_RESPONSE_INVALID; line 69 then fails with UnboundLocalError. No test sends a non-numeric price string (e.g. "abc"). |

## Reproduce

```bash
cat > /tmp/mut-a.json <<'EOF'
{
 "modules": [
  "src/agents/broken_store_flows.py",
  "src/store_connector/catalog.py"
 ],
 "tests": [
  "tests/test_broken_store_flows.py",
  "tests/test_bsf_gremlin_round1.py",
  "tests/test_bsf_gremlin_round2.py",
  "tests/test_store_catalog.py"
 ],
 "deselect": [
  "tests/test_dollar_range.py::test_class_names_are_the_detectors_own"
 ],
 "copy": [
  "docs"
 ],
 "cap": 40,
 "seed": 1,
 "shards": 10,
 "timeout_factor": 5,
 "min_timeout": 60
}
EOF
MUTATION=/tmp/mut-a.json /home/claude/tools/remote_test.sh eng-mutation-2-a detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
