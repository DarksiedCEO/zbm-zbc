# Exact money: inventory and design (Dec 11 2026, lane money-1)

Scope: main at 87e98a5. Task (approved Dec 10): money stored and computed exactly, never as a binary float,
in the shared schema and everywhere money crosses a service boundary. All examples below are fake data.

## Summary

Main is already exact by design. ADR 0003 (Sep 24 2026) moved Python, Go, Rust and TS off float. Every
service built since then follows it: Decimal quantized to cents, half-up; money on the wire is a canonical
two-decimal JSON string. This sweep found **no money field stored or transmitted as a binary float** in
`src/` of any service. What it did find:

| Class | Count | Converted in this lane | Left (why) |
|---|---|---|---|
| A. Exact representation layers (already correct) | 12 | 0 (nothing to convert) | n/a |
| B. Float *rates* (not money) that feed money math, read via `str(float)` | 4 | 0 | wire-contract change; risk Low (see B) |
| C. Money arithmetic under the ambient (caller-changeable) Decimal context | 5 sites | 4 | 1: ooh-py `svc_campaigns` sums (next slice, see C) |
| D. Loose money parsing at a service boundary | 2 sites | 2 | none |
| E. Intentional sub-cent money (6 places, Decimal, exact) | 1 | 0 | correct as is; it is not a cent amount |
| F. Persisted float money (legacy) | 1 | 0 | already read hash-exactly by ledger-rust (ADR 0003 §2) |
| Typed `float` money fields / DB float columns | 0 | n/a | there are no SQL migrations or DB money columns in the repo |

Totals: 25 entries; 6 sites converted, 19 left: 12 already exact, 4 rates, 1 ambient-context sum group (ooh-py),
1 sub-cent meter, 1 legacy read path.

## A. Exact representation layers (already correct, unchanged)

| file:line | type today | risk |
|---|---|---|
| services/detection-py/src/zbm_schema/money.py:124,153,198,208 (`quantize_money`, `to_money`, `format_money`, `percent_of`) | Decimal, cents, ROUND_HALF_UP, MONEY_CONTEXT prec 50; float only via `str()` | none |
| services/detection-py/src/zbm_schema/__init__.py:100,132,142,149,237,339 (`LabeledValue`, `OrderLineItem`, `DiscountApplication`, `Subscription`, `ValueBasis`) | `Money`/`PositiveMoney` (Decimal) | none |
| services/fulfillment-py/src/fulfillment_schema/money.py:95,114 | Decimal, half-up, prec 50 | none |
| services/onboarding-py/src/onboarding_schema/money.py:55,63,87 | Decimal, half-up | none |
| services/finance-py/src/money.py:44,57,97,105,113 | Decimal, half-up, prec 60 | none |
| services/bizdev-py/src/money.py:49,62,116,131 | Decimal, half-up, prec 60, no float path at all | none |
| services/sales-py/src/money.py:45,58 | same | none |
| services/influencer-py/src/money.py:46,59 | same | none |
| services/detection-py/src/agents/dollar_range.py:256,457,461 | `fractions.Fraction`, floor/ceil to whole cents, JSON floats refused (:326) | none |
| services/detection-py/src/agents/recovery_reconciler.py:174,456-511 | integer cents + Decimal under explicit `_STATS` context | none |
| services/orchestrator-go/internal/client/money.go:24,50,94 | opaque validated string; JSON numbers refused; `UseNumber` on pass-through | none |
| services/ledger-rust/src/money.rs:40,86,119 ; apps/dashboard-ts/src/lib/money.ts:18-34 | validated string; no arithmetic | none |

## B. Float rates that feed money math (left)

| file:line | type today | risk |
|---|---|---|
| services/detection-py/src/zbm_schema/__init__.py:141 `DiscountApplication.percent_off` | `float` (JSON number) | Low |
| services/detection-py/src/zbm_schema/__init__.py:167 `AffiliateAttribution.commission_rate_percent` | `float` | Low |
| services/detection-py/src/store_connector/shopify_models.py:106 `PricingPercentageValue.percentage` | `float` from Shopify JSON | Low |
| services/detection-py/src/zbm_schema/__init__.py:344 `rate_percent_text` | float -> `str()` -> Decimal | Low |

These are percentages, not money. Every money figure computed from them goes through `Decimal(str(rate))`, so
the rate used is the float's shortest repr. That equals the sent decimal text for any rate with at most 15
significant digits (every real discount or commission rate). A rate sent with 16 or more significant digits used
to be cut by the JSON decoder before we saw it (MQ-1). Since round 2 such a rate is refused, never cut: see
"Round 2" below. Making rates strings would change the cross-service wire contract (orchestrator-go, fixtures,
dashboard). That still needs a decision; it is not done here.

## C. Money arithmetic under the ambient Decimal context (converted)

ADR 0003 says every money operation runs under an explicit context, never `decimal.getcontext()`. These four
sites did not. Today nothing in `src/` changes the ambient context, so these are latent bugs, not live ones:

| file:line (before) | what happened if a caller lowered precision (reproduced, prec=5) | risk | now |
|---|---|---|---|
| services/finance-py/src/stripe_incoming.py:60 `to_cents` (`int(d * 100)`) | `to_cents("123456.78")` = 12346000 (a $123,460.00 Stripe checkout for $123,456.78) | Medium | exact integer from the canonical string; no Decimal context involved |
| services/detection-py/src/store_connector/translate.py:61-70 `_usd` (`quantize`) | `decimal.InvalidOperation` raised out of the sync (crash, not an exclusion) | Low | `zbm_schema.money.parse_decimal_amount`, under MONEY_CONTEXT |
| services/detection-py/src/rr_report.py:56,146,195-197 (`_fmt`, projection, per-agent sums) | rounding/precision taken from the caller's thread | Low | under `money_context()`; sums in integer cents |
| services/ooh-py/src/policy.py:235,240 (`fmt`, `apply_markup`) | same | Low | explicit local money context |
| services/ooh-py/src/svc_campaigns.py:550,642-660,691,734,825,843 (quote cost, funds/exposure, authorization sums) | sums of validated two-decimal USD amounts; exact under Python's default 28 digits, but the sum itself reads the ambient context | Low | **left** (next slice): it is OOH lifecycle code and out of this smallest slice; route through a cents-sum helper or `localcontext(P.MONEY_CONTEXT)` |

OOH is USD-only: `policy.CURRENCIES = ("USD",)`, with `CURRENCY_UNSUPPORTED`, `CURRENCY_MISMATCH` and
`FUNDS_CURRENCY_MISMATCH` refusals. finance-py's Stripe port sends and accepts `usd` only (stripe_incoming.py:211,227,289,319,337).

## D. Loose money parsing at a boundary (converted)

| file:line (before) | accepted | risk | now |
|---|---|---|---|
| services/detection-py/src/rr_report.py:48 `_money` (scan file from orchestrator-go -> client report) | `-5.00`, `1E+3`, `1_000.00`, `" 12.30"`, `12.3`; `NaN`/`Infinity` raised `TypeError` instead of `ReportInputError` | Low | canonical wire form only (`WIRE_PATTERN`), anything else `ReportInputError` |
| services/detection-py/src/rr_report.py:227 `_figure` (`Decimal(r["amount_usd"])`) | same, unchecked | Low | goes through `_money` |
| services/detection-py/src/store_connector/translate.py:66 (`"-0.00"` from Shopify) | kept a signed zero `Decimal("-0.00")` | Low | normalized to `0.00` (it is still a zero-value line or code, as before) |

## E. Intentional sub-cent money (left)

services/seo-py/src/svc_engines.py:38 (`MICRO = 0.000001`) meters per-call search/LLM engine spend in Decimal at
6 places. It is exact, and it is a cost meter, not a cent amount on the money wire, so it stays as is.

## F. Persisted legacy float money (left; already handled)

services/ledger-rust/src/money.rs:137,181 read pre-Sep-24 ledger lines whose `amount_usd` is a JSON number with
the exact old `format!("{:.2}", f64)`. That keeps every old hash valid, and the lines are never rewritten
(ADR 0003 §2, proven by the fixtures written by the real old binary). No other service persists money as a
JSON number. The Python stores write money with `default=str` or as canonical strings.

## Design (canonical representation, helpers, rounding)

- **Canonical representation: unchanged from ADR 0003.** On the wire and at rest, money is a canonical string
  `^(0|[1-9][0-9]{0,14})\.[0-9]{2}$` in USD. In Python it is a `Decimal` quantized to cents. The task suggested
  integer minor units plus an ISO currency. Changing the wire would break every existing contract and the
  ledger hash chain. So integer cents are the **internal summing form** (`to_cents` / `from_cents` /
  `sum_money` in `zbm_schema.money`), and two cent strings are exactly two integers.
- **Currency.** The money contract is USD-only (`*_usd` fields). `zbm_schema.money.CURRENCY = "USD"`, and
  `parse_decimal_amount(text, currency)` raises `CurrencyError` for any other ISO code. The Shopify connector
  already refuses a non-USD shop (`STORE_CURRENCY_UNSUPPORTED`) and excludes any order with a non-USD amount
  (`money_format_or_currency`). Mixed currencies are never summed, because a non-USD amount never becomes a
  Decimal.
- **Rounding rule: ROUND_HALF_UP to the cent.** This is not an assumption. It is the existing repo convention:
  every Python money module, ADR 0003 (`Decimal("2.675") -> 2.68`, `1.005 -> 1.01`), finance-py's
  withholding (`pct`), and ooh-py's markup all use it. Stripe amounts are already integer cents, so nothing
  rounds on that boundary. Rounding happens only when a value is *computed*. Parsing never rounds: a Shopify
  amount with more than two decimals is refused, not rounded. Range bounds (dollar_range,
  recovery_reconciler) round outward (floor/ceil) on purpose, and stay that way.
- **One helper per language.** Go (`client.Money`), Rust (`money::Money`) and TS (`lib/money.ts`) each already
  have one. Python services are separate deployables with no shared package: each carries its own money
  module, all half-up, all checked against `fixtures/money_vectors.json` where they take wire input. The
  shared schema's module (`detection-py/src/zbm_schema/money.py`) is the reference.
- **Shopify decimal strings.** `parse_decimal_amount` reads Shopify's `Decimal` scalar text (`"10"`, `"10.0"`,
  `"10.50"`) with `Decimal(str)` only, under MONEY_CONTEXT. It refuses: more than 2 fraction digits, more
  than 15 integer digits, a sign (a `"-0..."` zero is read as `0.00`), whitespace, exponents, non-ASCII
  digits, and non-USD. No float is on the path. A test checks this with Decimal's `FloatOperation` trap
  turned on.

## Data-migration risk

None from this lane. No stored format changes: the wire form, the ledger lines and the snapshots are the same
bytes. No DB columns exist to migrate. The only behavior changes:

- a scan file with a non-canonical amount is now refused by the report tool (`ReportInputError`) instead of
  rendered;
- a Shopify `"-0.00"` is read as `0.00`.

Both are on inputs that the producing services never emit.

## Tests added (this lane)

- services/detection-py/tests/test_exact_money_lane.py:
  - seeded property tests: round trip, sums never drift, independence from the ambient context;
  - no float in the helpers (AST check, float inputs refused, FloatOperation trapped);
  - boundaries: 0.005 half-up, large totals and the bound, negative refunds, signed zero, multi-currency
    refusal, malformed text;
  - report boundary checks;
  - two end-to-end runs: `StoreService.sync` -> snapshot -> agent -> findings under a hostile ambient context,
    and the HTTP routes -> `rr_report`.
- services/finance-py/tests/test_exact_money_lane.py: `to_cents` property, shared `fixtures/money_vectors.json`
  conformance, refusals, and an end-to-end `StripeIncoming.create_checkout` under a hostile context (form
  `unit_amount`).
- services/ooh-py/tests/test_exact_money_lane.py: half-up markup, large values, and a property against exact
  `Fraction` arithmetic under a hostile context.

## Mutation results (GitHub runners, Lane M harness)

| module | tests | mutants | score | survivors |
|---|---|---|---|---|
| detection-py src/zbm_schema/money.py | test_exact_money_lane, test_money, test_money_bounds, test_money_vectors | all 136 | **0.9118** (124/136) | 12, all in pre-existing code (prec constant, wire-length constant, `_preview` boundaries, guard raises behind other guards, `Field(ge=0)` behind `to_money`'s own negative refusal); none in the new helpers. Run 48825542828 |
| finance-py src/stripe_incoming.py | the 27 test files that import it, minus 3 that read sibling services | 80 of 277 sampled | **0.7625** (61/80) | 19, all in pre-existing Stripe-port code (timeouts, `__repr__`, session expiry, dispute/payout not-found paths); none in `to_cents`. Below the 0.80 money bar: a pre-existing gap. Run 48829725633 |
| ooh-py src/policy.py | not run | | | |

## Round 2 (red team money-a24ca9d, Dec 11 2026, lane money-2)

Each fix is at the cause. Class tags are from the Falcon doctrine.

| finding | class | cause (one line) | fix |
|---|---|---|---|
| M059/M060: `"quantity": 1` -> 2 or 0 survived the whole finance suite | C7 | the Stripe simulator (tests/stripe_sim.py) set `amount_total` from line 0's `unit_amount` alone | the simulator charges sum(quantity x unit_amount) over every line item, as Stripe does, and answers 400 for a line item without either; rule test: every checkout charges exactly the invoice cents, one line item, quantity 1 |
| translate.py mutation 0.657 (M003-M034) | C7 | no test pinned the zero-value/non-USD code rules, the over-cap counter, or the SKU rule | behaviour tests per rule, plus a conservation property over long random reads: every order read is analysed or excluded under exactly one reason |
| p40: one order whose allocations sum past 10^15 failed the whole store read | C2 | the allocation-total comparison used a bounded helper outside the per-order guard | the comparison is in unbounded integer cents, and each order is translated on its own (`_order`): a refusal excludes that order (`discount_total_mismatch` / `schema_refused`) and the read goes on |
| MQ-1: percent_off 49.9999999999999999 kept as 50.0 | NEW (lossy decode) | every JSON parser here (pydantic's too, even into a Decimal field) decodes a number to a double first | `zbm_schema.money.refuse_inexact_json_numbers`: a JSON number whose exact decimal value differs from its double's shortest repr is refused, at every HTTP body (422) and in `Order` / `DiscountApplication` / `AffiliateAttribution.model_validate_json`; every rate a double holds is unchanged. Round 5: a rate sent as a JSON string is refused by the field itself (`ExactRate`, strict; before, pydantic's lax float turned `"49.9999999999999999"` into 50.0 where MQ-1 never saw it, p80); `tests/test_mq1_r5_rules.py` walks every route model and fails on any float field that accepts a string |
| MQ-2: OOH exposure sums under the ambient context | NEW (ambient context) | `sum()` and `+`/`-` on Decimals in svc_campaigns.py used `decimal.getcontext()` | every money sum/difference goes through `policy.total` / `plus` / `minus` under `MONEY_CONTEXT`; a static rule test forbids `sum()` and money `+`/`-` anywhere else in svc_campaigns.py |
| p51: `to_cents` computed `10 ** |exponent|` | C3-style (unbounded work) | the range check bounded the value, not the exponent | zero answers at once; trailing zeros fold into the exponent before any power of ten, which is then at most 10^16 |
| `to_cents("0.00")` opened a 0-cent checkout | C5 | the docstring said "positive", the regex allowed zero | `create_checkout` refuses 0 cents before calling Stripe; the docstring now says non-negative |
| `amount_total == cents` passed JSON `true` and 12345678.0 | C1 | Python equality across types | `type(amount_total) is int` is required |
| "no float" AST test saw only the name `float` | C7 | too narrow | `float_sources` also flags float literals, true division outside the money context, float dunders, float-returning modules, `json.loads` without `parse_float`; each kind has a planted-source test |

Not changed, still open: Shopify's `PricingPercentageValue.percentage` reaches translate already decoded by the
store connector's envelope parser. Shopify's GraphQL `Float` is a double, so it cannot carry more digits than a
double holds (unverified: needs a docs check on how Shopify serializes Float). `rr_report` projections can exceed the
wire bound for an observed figure near the maximum (p36, pre-existing, client report only).


### Round 2 mutation results (changed lines a24ca9d..HEAD)

Local runner, rt-mutagen's operator set (copied) on every changed line, all candidates (no sampling), plus
hand-written string mutants of the new regex and checks. One fresh tree per mutant; tests: the files that import the
module (detection 639, finance 154, ooh 82 tests pass unmutated); ooh survivors re-run against the whole ooh suite.

| module | mutants | killed | equivalent | survived | score |
|---|---|---|---|---|---|
| detection-py src/store_connector/translate.py | 25 | 25 | 0 | 0 | **1.000** |
| detection-py src/zbm_schema/money.py | 34 | 30 (1 by timeout) | 4 | 0 | **1.000** |
| finance-py src/stripe_incoming.py | 9 | 9 | 0 | 0 | **1.000** |
| ooh-py src/policy.py | 8 | 8 | 0 | 0 | **1.000** |
| ooh-py src/svc_campaigns.py | 9 | 8 | 0 | 1 | **0.889** |

Equivalent: `return value` deleted in `_exact_json_float` (json.loads' result is discarded); the trailing `return`
in `refuse_inexact_json_numbers`' except (falls off the end: same None); `\` and `-` added to the prefilter's
look-behind (a match can still start at the `-`; a backslash never precedes a JSON number); the `isfinite` guard
deleted (`Decimal('inf') != Decimal('1e400')` still refuses; NaN never reaches parse_float).
Survivor: svc_campaigns `_gate_problem` `o["authorization_id"] != a.get(...)` -> `==` (pre-existing logic on a
re-wrapped line; it matters only with a second open authorization on the campaign, which no test flow builds yet).

The whole-module stripe_incoming re-measure ran on GitHub (run 48886087046: all 252-odd candidates, 27 test files,
20 shards, merge job green), but its merged report is stored where this sandbox cannot read it (blob host refused);
the score is in that run's mutation-merge job summary.

## Round 5 (red team money-e6aaff91, Dec 11-12 2026, lane money-2)

Coordinator classification: H2 STRUCTURAL (second C3 in a row on MQ-1: round 3 time, round 4 memory), so the scan was
redesigned, not patched; H1, R1, R2 LOCAL. Rule tests first: `tests/test_mq1_r5_rules.py` (commit 6d9931c0, 27 of 58
failing on e6aaff91; the final file fails 65 of 105 there, the 32 token-level `test_x_*` tests because the helpers
they call are new: their power is shown by the mutation run below).

| finding | class | cause (one line) | fix |
|---|---|---|---|
| H2 p87: 36.7 MB of `"1e5","","","",` peaked at 884 MB (24x the body) | C3 (structural) | three heuristic scans (memchr gaps, quote parity with a budget, split/join), each with its own worst case | one compiled regex run once with finditer: possessive skips of strings, never-cut numbers and structure, each match ending at the next suspect number; 2 offsets kept per suspect number (at most cap + 1); no copy, split, join or decode of the body; each suspect read in place with at most 17 digits copied. Peak traced memory on every rt-siphon shape: 2-3 KB (1 MB on the 65,001-suspect p64 shape) |
| H1 p80: `"percent_off": "49.9999999999999999"` kept as 50.0 | C8 | pydantic's lax float turned the string into a double before MQ-1 could see its text | one shared strict type, `zbm_schema.money.ExactRate`, on `percent_off` and `commission_rate_percent`; a test walks every route model and fails on any float field that accepts a string |
| R1 p84: `0e-99999999999999999999` answered 500 | C2 | `Decimal(token)` raised InvalidOperation outside the check's own error type | an exponent of 10+ digits is refused before any int or Decimal is built, and any failure of the final construction is an InexactNumberError: a coded 422 (HTTP) / ValidationError (model) that never echoes the number |
| R2 p90: a schema-valid batch refused with `suspect_number_limit` | C8 (over-refusal) | the cap counted float fields only, but int and datetime fields accept `1e0` / `1.7648e9` | `request_limits.max_number_values` counts every int, float and datetime leaf at its list limits: 65,000 |
| rt-mutagen 2b42 (`q + 2`) | C7 | a mutant of the removed gap scan | the code is gone; `test_k1_*` pins the red team's input `"a"49.9999999999999999` (refused) |

Open, not changed (scope): Shopify's `PercentValue.percentage` (store_connector/shopify_models.py) is a lax float, so a
percentage Shopify sent as a JSON string would be accepted and cut the same way as H1; Shopify's GraphQL Float is a
JSON number in practice (unverified: needs a docs check).

### Round 5 mutation results (changed lines e6aaff91..b9aaa71c)

GitHub runners, Lane M harness, every mutant of the four modules (cap 2000), 8 test files; the five timing and memory
rule tests are deselected (they run in the suite). Run 48949015286 (head 7a694ad9) scored money.py 64/103 = 0.621 on
changed lines; the branches that could not change a verdict were removed and token-level rule tests added.
Run 48950912213 (head b9aaa71c):

| module | changed-line mutants | killed | survived | score |
|---|---|---|---|---|
| detection-py src/zbm_schema/money.py | 53 | 50 | 3 (equivalent) | **0.943** |
| detection-py src/request_limits.py | 15 | 15 | 0 | **1.000** |
| detection-py src/zbm_schema/__init__.py, src/api.py | 0 (changed lines are an import, annotations and comments) | | | |

Equivalent: `_SIGNIFICANT_DIGITS` 17 -> 18 (an 18-digit token reaches the final Decimal comparison, which refuses it);
`s < i1` -> `s <= i1` (the first significant digit is never at the point); ExactRate `allow_inf_nan=False` -> True
(ge=0 / le=100 already refuse NaN and infinity).

Time (GitHub runners, best of 5 interleaved): the check is within 2x of the model parse on the p64 shape, short ints
and 7-digit ints. Two shapes miss the 2x target: 17-digit strings measured x1.5-x3.3 across runs (48945572090 x3.33,
48947540224 within 2x, 48952831906 x2.99; pydantic skips an ignored string in ~15 ns, the scanner's step costs ~45 ns),
pinned at 3.5x; one huge fraction (pydantic reads a 36 MB number in ~0.02-0.03 s, the check reads its digits twice:
capture, then its parts in place), pinned to at most 4 passes of the scanner's digit class.
