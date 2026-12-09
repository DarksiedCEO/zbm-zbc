# Mutation check: Lane D (sandbox store: planted-leak store generator and plan loader), lane head a98b9ab

Run by eng-mutation-3 on Dec 9 2026 with eng-mutation-1's `devtools/mutation_harness.py` (commit 304f569, sha256 f19a1390...), sharded on GitHub's free runners by the Lane CI mutation mode (`/home/claude/tools/lane-ci/lanes.yml`). Lane code and tests are untouched: the run used a throwaway branch `claude/rr-mutation-3-d-20261209` at the lane head (claude/rr-sandbox-1-20261208 @ a98b9ab). A survivor is a planted defect that every selected test still passes: either a test gap or an equivalent mutant. eng-mutation-3 marks some as "likely EQUIVALENT" below but lists no equivalents file. The lane decides.

## How it was run

- GitHub Actions run 48282452463 (https://github.com/DarksiedCEO/zbm-zbc/actions/runs/48282452463). The mutation-merge job checked that the shards together ran exactly the seeded selection (no problems). Results were read from the mutation-merge job log (`gh run view --job <id> --log`; `gh run download` is blocked by the proxy).
- Service `services/detection-py`, Python 3.13, pinned requirements. Test command per mutant: `python -m pytest -q -x -p no:cacheprovider --tb=line` + the lane's own test files:
  `tests/test_sandbox_store.py`.
- Deselected (known Q-A1, failing on main without any mutant; it is not in the selected files, so this is a no-op kept for parity with eng-mutation-2):
  - `tests/test_dollar_range.py::test_class_names_are_the_detectors_own`
- `--seed 1`, cap 40 per module, 10 shards per module (shard k runs positions i with i % 10 == k of the same selection), per-mutant timeout = max(60 s, 5 x that shard's baseline). Killed = pytest exit 1 or 2. Copied into the harness tree: `services/detection-py`, `docs`.
- Where generated > 40, the result is a seeded SAMPLE: an estimate, not a census.
- Not mutated: `src/sandbox_store/__init__.py` and `devtools/sandbox_store.py` (CLI wrapper). canonical.py has 31 mutants, so it is a full census.
- Only the lane head's own test file ran. The Lane D tester's tests (`tests/test_lane_d_sandbox_store.py`, `_lane_d_plan_sim.py`, `_lane_d_privacy.py` on claude/rr-sandbox-2-20261208 @ 3d3acf1) are not in a98b9ab, so they did not take part; some survivors below may be killed by them.

## Raw counts

```
== services/detection-py/src/sandbox_store/generator.py (sha256 5787a0fe6d53)
generated 417, in scope 417, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 5.55..7.56 s; per-mutant timeout [60.0] s
killed 25  survived 15  timeout 0  error 0  equivalent 0  score 0.625
```

```
== services/detection-py/src/sandbox_store/plan.py (sha256 4e1a34ed3d30)
generated 177, in scope 177, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 4.88..7.5 s; per-mutant timeout [60.0] s
killed 30  survived 10  timeout 0  error 0  equivalent 0  score 0.75
```

```
== services/detection-py/src/sandbox_store/models.py (sha256 030d269632d9)
generated 252, in scope 252, selected 40 (cap 40, seed 1), ran 40 over 10/10 complete shards
baseline 4.78..8.35 s; per-mutant timeout [60.0] s
killed 10  survived 30  timeout 0  error 0  equivalent 0  score 0.25
```

```
== services/detection-py/src/sandbox_store/canonical.py (sha256 58f3e7bb9e00)
generated 31, in scope 31, selected 31 (cap 40, seed 1), ran 31 over 10/10 complete shards
baseline 5.64..7.51 s; per-mutant timeout [60.0] s
killed 14  survived 17  timeout 0  error 0  equivalent 0  score 0.4516
```

## Survivors (and timeouts)

"L" = the line is in the lane's diff against 87e98a58 (every module here is a new file in the lane, so every line is L). Notes are eng-mutation-3's reading of the code.

### src/sandbox_store/generator.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 72 L | survived | const-tweak | `3` -> `4` <br>`const-tweak:<module>:f0c3e9fcb1` | BASE_MENU_ITEMS (3) only feeds planted_menu_items(), which GeneratorConfig.validate() compares with MAX_MENU_ITEMS (line 128). +1 moves the refusal edge by one item. No test builds a config whose planted menu items land exactly on the 50-item limit. |
| 74 L | survived | const-tweak | `2026` -> `2027` <br>`const-tweak:<module>:185d85c204` | BASE_INSTANT moves a year (2027-09-01). Every order/created date shifts, but no test pins an absolute date or the date window of the generated store; determinism tests compare two runs of the same code. |
| 74 L | survived | const-tweak | `9` -> `10` <br>`const-tweak:<module>:b6c9227758` | BASE_INSTANT moves to 2026-10-01. Same gap as above: no test pins the generated store's dates. |
| 74 L | survived | const-tweak | `9` -> `8` <br>`const-tweak:<module>:ef71a514ab` | BASE_INSTANT moves to 2026-08-01. Same gap as above. |
| 79 L | survived | const-tweak | `9300000000` -> `9299999999` <br>`const-tweak:<module>:645267a2f1` | Collection fake-id base 9300000000 -> 9299999999. Ids stay unique and fake, so no test notices; nothing pins a generated collection gid (e.g. the first collection is gid://shopify/Collection/9300000001). |
| 99 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:planted_menu_items:e054ee8dc9` | Likely EQUIVALENT: `max(-1, min(count, MAX))` only differs for a negative count, and `range(-1)` is empty exactly like `range(0)`. |
| 300 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:_leak_zero_price:19bff2e65d` | Likely EQUIVALENT: this branch builds a product with exactly one variant, so `variants[-1]` is `variants[0]`. |
| 363 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:_control_product:c2a9b6658c` | The DRAFT/ARCHIVED unlinked control gets 2 variants instead of 1. No test pins a control's variant count; the control stays a non-leak, so detection tests still pass. |
| 363 L | survived | const-tweak | `False` -> `True` <br>`const-tweak:_control_product:4074d57c03` | The DRAFT/ARCHIVED unlinked control is marked published. No test asserts these controls are unpublished (the manifest's why-text says they are 'not offered to shoppers'). A published DRAFT is an odd fixture that a future detector could flag. |
| 392 L | survived | const-tweak | `False` -> `True` <br>`const-tweak:_control_other:479eb2f467` | The 'Fake Capsule' control collection becomes published. No test asserts that this control collection is unpublished, so the control no longer exercises what it claims to. |
| 421 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:_Ids.__init__:73e5c25880` | Fake ids start at ...0002 instead of ...0001. Unique and fake either way; no test pins the first generated id. |
| 538 L | survived | const-tweak | `3` -> `2` <br>`const-tweak:_orders:1d5371c211` | Order line quantity drawn from 1..2 instead of 1..3. Totals change but no test pins a generated order quantity range or a seeded total (the manifest's historic revenue is checked only for self-consistency). |
| 648 L | survived | return-falsy | `return sum(1 + items(n["items"]) for n in nodes)` -> `return 0` <br>`return-falsy:store_counts.items:a593910deb` | store_counts' menu-item count is always 0. The same function both writes the manifest counts and cross-checks them in plan._cross_check, so the two stay equal; no test pins the expected menu_items count for a seed. |
| 648 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:store_counts.items:738f2ae61f` | Menu items are no longer counted (each node adds 0), so the count is 0. Same reason as above: generator and plan share store_counts, and no test pins the number. |
| 720 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:write_store:babe8a0289` | `mkdir(parents=False)`: an out dir whose parent is missing would fail. Tests always pass an out dir whose parent exists (tmp_path children). |

### src/sandbox_store/plan.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 88 L | survived | stmt-delete | `shop_handle(shop)` -> `pass` <br>`stmt-delete:check_target:c37ae33a9c` | Likely EQUIVALENT: the next line still refuses any shop that is not exactly ALLOWED_SHOP, so dropping the shop_handle() format check only changes the refusal message for malformed input. No test pins that message. |
| 218 L | survived | raise-remove | `raise PlanRefused(f"menu item {item.id} names {item.resourceId!r}, which no {item.type} in` -> `pass` <br>`raise-remove:_menu_item_input:492c839c92` | A menu item that names a missing or wrong-type target is no longer refused (PlanRefused); the next line then fails with TypeError on None, or links the item to an object of another type. _cross_check/regeneration normally stops edited inputs first, so the test suite never reaches this guard with a bad item. Defence in depth, untested. |
| 295 L | survived | raise-remove | `raise PlanInvalid("steps must be a list")` -> `pass` <br>`raise-remove:validate_plan:760f371d3b` | A plan whose `steps` is not a list is no longer refused with PlanInvalid; with None it then fails with TypeError, with a dict/str it iterates keys/chars. No test hands validate_plan a re-hashed plan with non-list steps. |
| 309 L | survived | raise-remove | `raise PlanInvalid(f"step {number} captures {name!r} a second time")` -> `pass` <br>`raise-remove:validate_plan:a30464e1fd` | A plan step that captures a name an earlier step already captured is accepted. No test builds a re-hashed plan with a duplicate capture. |
| 313 L | survived | const-tweak | `64` -> `63` <br>`const-tweak:<module>:2cc374fcdc` | MAX_INPUT_BYTES 64 MiB -> 63 MiB. The size edge is untested (no test feeds an input near 64 MiB). |
| 313 L | survived | const-tweak | `64` -> `65` <br>`const-tweak:<module>:f4d0990504` | MAX_INPUT_BYTES 64 MiB -> 65 MiB. Same untested edge. |
| 363 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:_cross_check:8ea936c6ef` | Likely EQUIVALENT: by_alias only renames `_fixture_note` -> `fixture_note` in the dumped dict, and store_counts (the only reader) never looks at that key. |
| 364 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:_cross_check:c152246b0c` | Likely EQUIVALENT: same as above for history. |
| 407 L | survived | bool-flip | `manifest is None or manifest_bytes is None` -> `(manifest is None and manifest_bytes is None)` <br>`bool-flip:load_inputs:992323febe` | Likely EQUIVALENT: manifest and manifest_bytes are set together by `_parse` (both None or both set), so `or` and `and` agree. |
| 438 L | survived | stmt-delete | `out_path.parent.mkdir(parents=True, exist_ok=True)` -> `pass` <br>`stmt-delete:write_plan:42cbc4c14a` | write_plan no longer creates a missing parent directory for --out. Every test writes the plan into an existing directory. |

### src/sandbox_store/models.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 48 L | survived | const-tweak | `50` -> `49` <br>`const-tweak:<module>:fc4144a3ce` | MAX_MENU_ITEMS 50 -> 49. The generator's default config plants far fewer menu items, and no test checks a menu (or a config) of exactly 50 items. |
| 59 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:_Strict:982af54cb1` | `strict=False`: pydantic now coerces (e.g. the string "5" into int 5, "true" into True) in every sandbox model. No test sends a wrongly typed but coercible value and expects a refusal. |
| 65 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:Count:ea4399eab3` | Count.count may be -1. No test sends a negative count. |
| 79 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:SelectedOption:8156b8d69e` | An empty selected-option value is accepted. Untested edge. |
| 88 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:Variant:d6866550b0` | An empty variant title is accepted. Untested edge. |
| 88 L | survived | const-tweak | `255` -> `254` <br>`const-tweak:Variant:36b40d42f7` | Variant title max 255 -> 254. Untested edge. |
| 93 L | survived | const-tweak | `10` -> `11` <br>`const-tweak:Variant:34d50c33f3` | inventoryQuantity upper bound 10**6 -> 11**6. Untested edge. |
| 95 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:Variant:1011b90a14` | A variant with no selectedOptions is accepted. Untested edge. |
| 117 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:Product:a83f5c454d` | A one-character product title is refused. Generated titles are long; no test has a 1-char title. |
| 119 L | survived | const-tweak | `255` -> `254` <br>`const-tweak:Product:cfa1ddf67f` | Product vendor max 255 -> 254. Untested edge. |
| 131 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:Product:b850066602` | A product with zero variants is accepted by the model. No test feeds a variant-less product to the loader. |
| 188 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:MenuItem:18405ea2bc` | An empty menu item title is accepted. Untested edge. |
| 188 L | survived | const-tweak | `255` -> `254` <br>`const-tweak:MenuItem:64b2384a74` | Menu item title max 255 -> 254. Untested edge. |
| 199 L | survived | bool-flip | `self.resourceId is None or self.url is not None` -> `(self.resourceId is None and self.url is not None)` <br>`bool-flip:MenuItem._target_matches_type:c8095bb2f3` | A COLLECTION/PRODUCT menu item is now refused only when it lacks a resourceId AND carries a url, so one with neither a resourceId nor a url, or with both, is accepted. No test sends either shape. |
| 209 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:Menu:9616a09352` | An empty menu title is accepted. Untested edge. |
| 217 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:Location:58999965d2` | An empty location name is accepted. Untested edge. |
| 217 L | survived | const-tweak | `255` -> `254` <br>`const-tweak:Location:22beba8b54` | Location name max 255 -> 254. Untested edge. |
| 249 L | survived | const-tweak | `1000` -> `999` <br>`const-tweak:StoreSnapshot:1e989a16b7` | StoreSnapshot.collections max 1000 -> 999. Untested edge. |
| 251 L | survived | const-tweak | `50` -> `51` <br>`const-tweak:StoreSnapshot:5f918a8580` | StoreSnapshot.menus max 50 -> 51. Untested edge. |
| 291 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:StoreHistory:7c6b52f046` | StoreHistory.seed may be -1. No test sends a negative seed in history.json. |
| 291 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:StoreHistory:6c6e45d12f` | StoreHistory.seed may be 2**32. Untested edge (the CLI/config refuses it earlier, the loaded file is not tested). |
| 312 L | survived | const-tweak | `1` -> `0` <br>`const-tweak:LeakRecord:92ea56f29d` | A leak record with an empty `why` is accepted. Untested edge. |
| 312 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:LeakRecord:ec71a17cc6` | A one-character `why` is refused. Untested edge (real why-texts are long). |
| 313 L | survived | const-tweak | `100` -> `101` <br>`const-tweak:LeakRecord:2649c00cfd` | LeakRecord.affected_skus max 100 -> 101. Untested edge. |
| 324 L | survived | const-tweak | `1` -> `2` <br>`const-tweak:ControlRecord:f9e5bd3de3` | A one-character why_not_a_leak is refused. Untested edge. |
| 331 L | survived | const-tweak | `4` -> `3` <br>`const-tweak:ManifestLeakCounts:d6d4e28a4b` | zero_or_missing_price count bound 10**4 -> 10**3. Untested edge. |
| 333 L | survived | const-tweak | `4` -> `3` <br>`const-tweak:ManifestLeakCounts:1a5add9a52` | unaddable_to_cart count bound 10**4 -> 10**3. Untested edge. |
| 340 L | survived | const-tweak | `10` -> `9` <br>`const-tweak:ManifestConfig:9364efb49a` | ManifestConfig.clean_products bound 10**6 -> 9**6. Untested edge. |
| 341 L | survived | const-tweak | `10` -> `9` <br>`const-tweak:ManifestConfig:ea46319419` | ManifestConfig.orders bound 10**6 -> 9**6. Untested edge. |
| 352 L | survived | const-tweak | `2` -> `3` <br>`const-tweak:Manifest:01061bd3c4` | Manifest.seed upper bound 2**32-1 -> 3**32-1. Untested edge. |

### src/sandbox_store/canonical.py

| line | status | operator | mutant | why the tests miss it |
|---|---|---|---|---|
| 26 L | survived | raise-remove | `raise CanonicalError(f"float at {path}: write money and quantities as strings or ints")` -> `pass` <br>`raise-remove:_refuse_floats:3d232da2b0` | canonical.dumps no longer refuses a float (it is written as JSON number). No test calls dumps (or the writers) with a float; money is always str/int in the generator. |
| 30 L | survived | raise-remove | `raise CanonicalError(f"non-string key at {path}")` -> `pass` <br>`raise-remove:_refuse_floats:e0f40d94a1` | A dict with a non-string key is no longer refused by _refuse_floats (json.dumps then converts int keys to strings silently). No test passes a non-string key. |
| 35 L | survived | stmt-delete | `_refuse_floats(item, f"{path}[{index}]")` -> `pass` <br>`stmt-delete:_refuse_floats:dc00ae4664` | List items are no longer checked, so a float inside a list is written. No test puts a float in a list. |
| 37 L | survived | raise-remove | `raise CanonicalError(f"unsupported type {type(value).__name__} at {path}")` -> `pass` <br>`raise-remove:_refuse_floats:a3ed17e70c` | Unsupported types (e.g. Decimal, set) are no longer refused here; json.dumps then raises TypeError instead of CanonicalError (a ValueError). No test passes such a type to dumps. |
| 43 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:dumps:f8ce11006a` | sort_keys=False. The generator builds its dicts in a fixed order, so two runs are still byte-identical; no test pins the canonical bytes or sha256 of a known input (a golden hash would kill this). |
| 43 L | survived | const-tweak | `2` -> `1` <br>`const-tweak:dumps:705fa6f437` | indent 2 -> 1. Same gap: no golden bytes/hash for a known seed or a known small value. |
| 43 L | survived | const-tweak | `2` -> `3` <br>`const-tweak:dumps:b0d3d4b0ee` | indent 2 -> 3. Same gap as above. |
| 43 L | survived | const-tweak | `False` -> `True` <br>`const-tweak:dumps:73c63e3314` | Likely EQUIVALENT: allow_nan=True cannot matter because _refuse_floats already refuses every float (NaN and Infinity are floats). |
| 59 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:write_atomic:2674137940` | Likely EQUIVALENT: on Linux os.O_NOFOLLOW exists, so the getattr default is never used. |
| 59 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:write_atomic:95b8b38e1f` | Likely EQUIVALENT: same: the getattr default is unused on Linux. |
| 59 L | survived | const-tweak | `0` -> `(-1)` <br>`const-tweak:write_atomic:2c8c6df344` | Likely EQUIVALENT: on Linux os.O_CLOEXEC exists, so the getattr default is never used. |
| 59 L | survived | const-tweak | `0` -> `1` <br>`const-tweak:write_atomic:ea07359f0c` | Likely EQUIVALENT: same: the getattr default is unused on Linux. |
| 61 L | survived | const-tweak | `0o644` -> `421` <br>`const-tweak:write_atomic:18f3ee55f9` | File mode 0o644 -> 0o645 (421). No test checks the written files' permission bits. |
| 61 L | survived | const-tweak | `0o644` -> `419` <br>`const-tweak:write_atomic:24a4ca8e41` | File mode 0o644 -> 0o643 (419). No test checks the written files' permission bits. |
| 65 L | survived | stmt-delete | `fh.flush()` -> `pass` <br>`stmt-delete:write_atomic:324ebf3860` | Likely EQUIVALENT: closing the file object flushes it anyway before os.replace. |
| 66 L | survived | stmt-delete | `os.fsync(fh.fileno())` -> `pass` <br>`stmt-delete:write_atomic:51e7298739` | Likely EQUIVALENT: (for tests): fsync only matters for durability across a crash or power loss, which no test can observe. |
| 69 L | survived | const-tweak | `True` -> `False` <br>`const-tweak:write_atomic:a8c3c871c2` | Likely EQUIVALENT: (nearly): on every failure after os.open the temporary file exists, so missing_ok never matters; only a concurrent delete of the .partial file would differ. |

## Reproduce

```bash
cat > /tmp/mut-d.json <<'EOF'
{
 "modules": [
  "src/sandbox_store/generator.py",
  "src/sandbox_store/plan.py",
  "src/sandbox_store/models.py",
  "src/sandbox_store/canonical.py"
 ],
 "tests": [
  "tests/test_sandbox_store.py"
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
MUTATION=/tmp/mut-d.json /home/claude/tools/remote_test.sh eng-mutation-3-d detection-py
```

Same seed, source and cap give the same mutants in the same order with the same ids.
