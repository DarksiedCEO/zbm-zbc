# Mutation run: Lane J after AEGIS red team @105e253 (eng-leak-42, Dec 11 2026)

The three modules touch money (R1 figures; money credited per refund line; the read that feeds them), so the bar is
**0.80 raw** (day brief Dec 11). Same harness as `mutation-lane-j-leak40.md`: a seeded SAMPLE (cap 40 per module,
seed 1, 12 shards, timeout max(60 s, 5 x baseline), copy `docs`, deselect
`tests/test_dollar_range.py::test_class_names_are_the_detectors_own`). Not a census. Read from the mutation-merge job
log (the artifact host is blocked by the proxy).

Tests: `test_lane_j_leak42.py`, `test_lane_j_leak42_client.py`, `test_refund_anomalies.py`, `test_lane_j_e2e.py`,
`test_lane_j_adversarial.py`, `test_lane_j_support.py`, `test_lane_j_mutation_kills.py`, `test_lane_j_refund_lines.py`,
`test_lane_j_rq4_customer.py`, `test_store_connector.py`.

| module (sha256 prefix) | run 48852201140 @ f1a450d | run 48854595963 @ 8f83c90 | run 48855966587 @ 9dbed24 | equivalence-adjusted |
|---|---|---|---|---|
| src/agents/refund_anomalies.py (4e1cb7acb7ed) | 35/40, 0.875 | 35/40, 0.875 | **35/40, 0.875** | 35/35, 1.000 |
| src/store_connector/refunds.py (7b111e741c3f) | 35/40, 0.875 | 39/40, 0.975 | **39/40, 0.975** | 39/39, 1.000 |
| src/store_connector/shopify_client.py (9cc49ada91b5) | 27/40, 0.675 | 36/40, 0.900 | **37/40, 0.925** | 37/37, 1.000 |

Module sources are byte-identical across the three runs (same sha256); only tests were added after f1a450d.

## Survivors judged equivalent (no test can tell them apart)

- `refund_anomalies.py:362` `r.lines[0]` -> `r.lines[-1]`: guarded by `len(r.lines) == 1`.
- `refund_anomalies.py:364` `li.sku and (...)` -> `li.sku or (...)`: the "not recorded" set is only read for SKUs
  in the loop's set, which already holds only named lines with units or money off (``_attribute``'s ``skus``) or a
  recorded amount; the extra members are never looked up.
- `refund_anomalies.py:480` `return ""` -> `return ''`: the same value.
- `refund_anomalies.py:522` `0 < t.value` -> `-1 < t.value`: with `t.value == 0` the guarded expression is
  `min(quantize(0), cents_down(0)) == 0`, the default.
- `refund_anomalies.py:527` `amount > 0` -> `amount > -1`: with `amount == 0`, `min(0, without >= 0) == 0`.
- `refunds.py:61` `super().__init__(reason)` deleted: the reason travels in `self.reason` (as leak-40's run).
- `shopify_client.py:92` `refund_form: bool = False` -> `True`: `OrdersRead` is built in one place, which always
  passes `refund_form`.
- `shopify_client.py:104` `else 0.0` -> `else -1`: the result is floored by `max(MIN_THROTTLE_WAIT_S, wait)`.
- `shopify_client.py:404` `refunds and customer` -> `refunds or customer`: `customer_refused` is set only while
  `use_customer` (= refunds and customer), so it is None whenever the two conditions differ.

## Reproduce

```bash
MUTATION=/home/claude/scratch-leak42/mut-j42.json /home/claude/tools/remote_test.sh eng-leak-42 detection-py
```
