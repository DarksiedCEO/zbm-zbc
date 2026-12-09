"""
Agent: RR-P3 dollar-range estimator (MVP spec, wave 3; sales and audit).
Single job: price each leak found in a scan or audit as a sourced low/high dollar range per month, before any fix.

At MVP the agent is a deterministic pricer over fixture-shaped input. It imports only the standard library
(``__future__``, ``datetime``, ``hashlib``, ``json``, ``re``, ``fractions``, ``pathlib``; a test checks this), reads its committed
benchmark table ``rr_p3_benchmarks.json`` (next to this file) once at import, reads no clock, uses no randomness and
makes no network or LLM call (``external_calls`` is 0 on every report). Live wiring does not exist.

Input (``price(request)``): a dict with exactly ``client`` and ``findings``.
- ``client``: ``{"business_id", "vertical", "numbers_consented", "numbers"}``. ``vertical`` is one of ``VERTICALS``;
  ``numbers_consented`` is a bool; ``numbers`` maps business-level factor names (``FACTORS`` scope ``business``) to
  client numbers.
- ``findings``: 1-64 findings, each ``{"finding_id", "detector_id", "leak_class", "numbers"}``. ``leak_class`` is a
  finding class the existing detectors report, under its own name (``CLASSES``: the RR-S1..S6 pool-B classes and
  the e-commerce detectors' ``LeakCategory`` values), and ``detector_id`` is the detector that reports it (``RR-S1``
  .. ``RR-S6``, or the e-commerce detector's ``AGENT_ID``). ``numbers`` maps finding-level factor names of that
  class's loss model to client numbers. Finding ids are unique.
- A client number is ``{"low": s, "high": s}`` with low <= high (a point value has low == high), each ``s`` a plain
  ASCII decimal string of the factor's kind: ``count`` an integer 0 to 1,000,000; ``share`` 0 to 1 with at most four
  decimals; ``usd`` 0 to 10,000,000 with at most two decimals.

For each finding, in input order, the first rule that applies decides:
1. the class has no loss model (``MODELS``): ``person_prices`` / ``no_loss_model``;
2. any client number is present in the request (client or any finding) while ``numbers_consented`` is not true:
   ``person_prices`` / ``client_numbers_not_consented`` (unconsented numbers are never used, and a benchmark is
   never used in their place);
3. each factor of the class's model takes the client's number when one is given, else the benchmark row ``BENCHMARK``
   names for that (class, factor) when that row's ``verticals`` include the client's vertical, else it has no
   source: any factor without a source gives ``person_prices`` / ``factor_without_source``, every such factor listed
   in model order;
4. otherwise ``priced``: low is the exact product of every factor's low end and high of every high end (rational
   arithmetic, ``fractions.Fraction``), then low is rounded DOWN and high UP to a whole cent. ``method`` is
   ``client-data`` only when every factor is a client number, else ``benchmark``. ``wide_range`` is true when, in
   the rounded cents, high > 10 x low, or low is 0 and high is above 0.
A ``priced`` line lists every factor with its low, high, kind and source (``client`` with the path of the client's
number, or ``benchmark`` with the row id), every source id, the assumptions as fixed sentences (ids and texts from
``ASSUMPTIONS``, none containing a digit), and the unit ``USD per month``. A ``person_prices`` line carries no dollar
figure, no method and no factors; its one assumption names the reason. No total across findings is given: two
findings can lose the same calls or carts, so lines are not additive.

Benchmark table (``load_table``): exact keys, no JSON numbers (every scalar is a string, except ``author``, which
may be null), no duplicate keys. Each row has its metric, low and high, unit, the verticals it applies to, its
population, source title, publisher, author (or null), https URL, publication and retrieval dates (real calendar
dates, ``datetime.date.fromisoformat``, retrieved on or after published), exact quoted excerpts and the data basis.
Each end is tied, with the rule ``as_stated`` (the only rule), to a token in one of the row's excerpts (``21%``,
``$6.77``) whose value it equals. The token must stand alone there, not be part of a longer number: no digit, ``.``
or ``$`` right before it, no digit followed by ``,`` right before it, no digit right after it, and no ``.`` or ``,``
followed by a digit right after it (so ``28%`` is not found in ``128%``, ``$6`` not in ``$6.77``, ``$1`` not in
``$1,370``). This is checked at load. The table is validated when this module is imported; a malformed table raises
ValueError then (a missing file, OSError), so no report is ever made from one. Every report carries the SHA-256 of
the table file it used.

Input validation: malformed input raises ValueError and nothing else (``price`` and ``load_table`` re-raise any
other exception as ValueError). Every mapping key must be ``type(k) is str`` before any key is compared, and keys are
exactly the documented sets at every level; ``type(x) is`` checks throughout (bool is not int, no str subclasses); ids are 1-128 characters
``[A-Za-z0-9][A-Za-z0-9._:-]*`` in ASCII and number strings are ASCII digits, so no Unicode look-alike, full-width
digit or invisible character can pass (no normalisation is applied: such input is refused, not mapped); a number for a
factor the finding's class does not use, or at the wrong level, is refused; sizes are bounded (64 findings, 32
numbers per level). The caller's input is only read.

Disclosed limits: the benchmarks are three published industry figures (see the ADR amendment); each describes its
own population, not this client, and a client can sit outside its range. The CallRail lost share is a floor used at
both ends, so a line priced from it has a high end that is not an upper bound. The pool's truths are synthetic. A client's
numbers are taken as given. The loss models are this module's: they are products of independent-looking factors and
ignore that a lost lead may come back by another channel.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
from fractions import Fraction
from pathlib import Path

AGENT = "RR-P3"
AGENT_ID = "dollar-range-v1"
UNIT = "USD per month"
WIDE_RATIO = 10
VERTICALS = ("home_services", "other_service", "ecommerce")
MAX_FINDINGS = 64
MAX_NUMBERS = 32
STATUSES = ("priced", "person_prices")
REASONS = ("no_loss_model", "client_numbers_not_consented", "factor_without_source")
METHODS = ("client-data", "benchmark")

# Finding classes under the detectors' own names (tests check each list against the detector modules and
# zbm_schema.LeakCategory).
CLASSES: dict[str, tuple[str, ...]] = {
    "RR-S1": ("form_js_error", "form_captcha_loop", "form_dead_endpoint", "form_mail_to_spam", "form_wrong_inbox",
              "form_slow_reply", "form_never_replied"),
    "RR-S2": ("ah_voicemail_full", "ah_no_answer", "ah_ivr_loop", "ah_voicemail_no_callback", "ah_slow_callback"),
    "RR-S3": ("image_only_phone", "popup_covers_call", "tap_target_small", "tel_broken", "tel_missing"),
    "RR-S4": ("gbp_missing_field", "gbp_empty_field", "gbp_wrong_phone", "gbp_wrong_hours"),
    "RR-S5": ("review_recency_gap", "review_low_reply_rate", "review_slow_reply", "review_star_trend_down",
              "review_burst"),
    "RR-S6": ("dm_never", "dm_slow", "dm_auto_reply_only"),
    "affiliate-coupon-extension-v1": ("affiliate_coupon_extension",),
    "discount-misuse-v1": ("discount_misuse",),
    "abandoned-cart-coverage-v1": ("abandoned_cart_coverage",),
    "renewal-never-triggered-v1": ("renewal_never_triggered",),
    "server-side-attribution-v1": ("server_side_attribution_gap",),
    "cross-channel-attribution-v1": ("cross_channel_misattribution_risk",),
    "platform-integration-v1": ("platform_integration_gap",),
    "contract-pricing-term-drift-v1": ("contract_pricing_term_drift",),
    "broken-store-flows-v1": ("broken_store_flow",),
    "refund-anomalies-v1": ("refund_anomaly",),
    "coupon-leaks-v1": ("coupon_leak",),
    "revenue-anomalies-v1": ("revenue_anomaly",),
    "shipping-fee-leaks-v1": ("shipping_fee_leak",),
    "failed-payments-v1": ("failed_payment",),
}
DETECTOR_OF = {c: d for d, cs in CLASSES.items() for c in cs}

# factor -> (kind, scope). Business-level numbers sit on the client; finding-level numbers on the finding.
FACTORS: dict[str, tuple[str, str]] = {
    "missed_after_hours_calls_per_month": ("count", "finding"),
    "voicemail_full_calls_per_month": ("count", "finding"),
    "lost_mobile_calls_per_month": ("count", "finding"),
    "lost_form_leads_per_month": ("count", "finding"),
    "unrecovered_abandoned_carts_per_month": ("count", "finding"),
    "missed_renewals_per_month": ("count", "finding"),
    "plan_price_usd": ("usd", "finding"),
    "stacked_orders_per_month": ("count", "finding"),
    "average_stack_excess_usd": ("usd", "finding"),
    "extended_window_orders_per_month": ("count", "finding"),
    "average_commission_usd": ("usd", "finding"),
    "minimum_shortfall_usd_per_month": ("usd", "finding"),
    "missed_call_lost_share": ("share", "business"),
    "voicemail_full_lost_share": ("share", "business"),
    "call_booking_rate": ("share", "business"),
    "lead_close_rate": ("share", "business"),
    "average_job_value_usd": ("usd", "business"),
    "recovery_revenue_per_abandoned_cart_usd": ("usd", "business"),
    "renewal_charge_success_share": ("share", "business"),
}

# model id -> factors, in the order they are listed and multiplied
MODEL_FACTORS: dict[str, tuple[str, ...]] = {
    "missed_calls": ("missed_after_hours_calls_per_month", "missed_call_lost_share", "call_booking_rate",
                     "average_job_value_usd"),
    "voicemail_full": ("voicemail_full_calls_per_month", "voicemail_full_lost_share", "call_booking_rate",
                       "average_job_value_usd"),
    "lost_mobile_calls": ("lost_mobile_calls_per_month", "call_booking_rate", "average_job_value_usd"),
    "lost_form_leads": ("lost_form_leads_per_month", "lead_close_rate", "average_job_value_usd"),
    "unrecovered_carts": ("unrecovered_abandoned_carts_per_month", "recovery_revenue_per_abandoned_cart_usd"),
    "missed_renewals": ("missed_renewals_per_month", "plan_price_usd", "renewal_charge_success_share"),
    "stacked_discounts": ("stacked_orders_per_month", "average_stack_excess_usd"),
    "extended_commissions": ("extended_window_orders_per_month", "average_commission_usd"),
    "minimum_shortfall": ("minimum_shortfall_usd_per_month",),
}
# leak class -> model id. A class not listed has no loss model (rule 1).
MODELS: dict[str, str] = {
    "ah_no_answer": "missed_calls",
    "ah_voicemail_full": "voicemail_full",
    "tel_missing": "lost_mobile_calls", "tel_broken": "lost_mobile_calls", "image_only_phone": "lost_mobile_calls",
    "form_js_error": "lost_form_leads", "form_captcha_loop": "lost_form_leads", "form_dead_endpoint": "lost_form_leads",
    "form_mail_to_spam": "lost_form_leads", "form_wrong_inbox": "lost_form_leads",
    "form_never_replied": "lost_form_leads",
    "abandoned_cart_coverage": "unrecovered_carts",
    "renewal_never_triggered": "missed_renewals",
    "discount_misuse": "stacked_discounts",
    "affiliate_coupon_extension": "extended_commissions",
    "contract_pricing_term_drift": "minimum_shortfall",
}
# (leak class, factor) -> the benchmark row that may stand in for a missing client number
BENCHMARK: dict[tuple[str, str], str] = {
    ("ah_no_answer", "missed_call_lost_share"): "callrail_missed_call_outcomes",
    ("ah_no_answer", "call_booking_rate"): "servicetitan_call_booking_rate",
    ("ah_voicemail_full", "call_booking_rate"): "servicetitan_call_booking_rate",
    ("tel_missing", "call_booking_rate"): "servicetitan_call_booking_rate",
    ("tel_broken", "call_booking_rate"): "servicetitan_call_booking_rate",
    ("image_only_phone", "call_booking_rate"): "servicetitan_call_booking_rate",
    ("abandoned_cart_coverage", "recovery_revenue_per_abandoned_cart_usd"): "klaviyo_abandoned_cart_email_rpr",
}

ASSUMPTIONS: dict[str, str] = {
    "model:missed_calls": "Monthly loss = unanswered after-hours calls a month x share of those callers lost x call "
                          "booking rate x average job value.",
    "model:voicemail_full": "Monthly loss = after-hours calls a month that met a full voicemail box x share of those "
                            "callers lost x call booking rate x average job value.",
    "model:lost_mobile_calls": "Monthly loss = mobile calls a month lost to the broken tap-to-call x call booking "
                               "rate x average job value.",
    "model:lost_form_leads": "Monthly loss = form leads a month lost to the fault x lead close rate x average job "
                             "value.",
    "model:unrecovered_carts": "Monthly loss = abandoned carts a month with no recovery attempt x recovery revenue "
                               "per abandoned cart.",
    "model:missed_renewals": "Monthly loss = renewals a month the engine never attempted x plan price x share of "
                             "renewal charges that succeed.",
    "model:stacked_discounts": "Monthly loss = orders a month with stacked discount codes x average excess the "
                               "stack gave away beyond the best single code.",
    "model:extended_commissions": "Monthly loss = orders a month credited to an affiliate outside the attribution "
                                  "window x average commission paid on them.",
    "model:minimum_shortfall": "Monthly loss = the shortfall a month below the contracted minimum.",
    "benchmark:callrail_missed_call_outcomes": "Lost share (CallRail survey of U.S. consumers, stated behaviour, not "
                                               "observed calls): the share who say they immediately call another "
                                               "business when a business does not answer, used as both ends. It is a "
                                               "floor: the survey's other replies (leaving a voicemail, turning to "
                                               "online chat) do not say how many of those callers are lost, so the "
                                               "true share can be higher and this line's high end is not an upper "
                                               "bound.",
    "benchmark:servicetitan_call_booking_rate": "Call booking rate (ServiceTitan): the range runs from the lowest to "
                                                "the highest of ServiceTitan's regional median booking rates across "
                                                "its own customer accounts, which it says are not representative of "
                                                "the whole trades industry; one business can sit outside it. The "
                                                "page does not define booking rate or say which calls count; it is "
                                                "applied to every call in the finding.",
    "benchmark:klaviyo_abandoned_cart_email_rpr": "Recovery revenue per cart (Klaviyo): low is the average "
                                                  "abandoned-cart email flow revenue per recipient (average RPR) "
                                                  "Klaviyo reports, high the RPR of its top-performing tenth; a store "
                                                  "whose flow would earn less than that average loses less than the "
                                                  "low end. The page does not define RPR or state the data period. "
                                                  "Every unrecovered cart is assumed to have an email address a flow "
                                                  "could reach.",
    "client:as_given": "Client numbers are the client's own, given with consent, and are used exactly as given: ZBM "
                       "has not checked them.",
    "range:outward": "Low multiplies every factor's low end and high every factor's high end; low is rounded down "
                     "and high up to the cent.",
    "range:wide": "The high end is more than ten times the low end, or the low end is zero: the factors are too "
                  "uncertain for a tight range.",
    "estimate:before_fix": "This prices the leak before any fix, from the factors listed; it is an estimate, not a "
                           "measured loss.",
    "person:no_loss_model": "No loss model exists for this finding class: a person prices this.",
    "person:client_numbers_not_consented": "Client numbers were sent without consent to use them: none were used, "
                                           "and a person prices this.",
    "person:factor_without_source": "A factor of the loss model has neither a client number nor a benchmark that "
                                    "applies to this client: a person prices this.",
}

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)
_NUM = {"count": re.compile(r"0|[1-9][0-9]{0,6}", re.ASCII),
        "share": re.compile(r"(?:0|1)(?:\.[0-9]{1,4})?", re.ASCII),
        "usd": re.compile(r"(?:0|[1-9][0-9]{0,7})(?:\.[0-9]{1,2})?", re.ASCII)}
_MAX = {"count": Fraction(1_000_000), "share": Fraction(1), "usd": Fraction(10_000_000)}
_DATE = re.compile(r"(?:19|20|21)[0-9]{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])", re.ASCII)
_ROW_ID = re.compile(r"[a-z][a-z_]{2,63}", re.ASCII)
_URL = re.compile(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._~%/-]*)?", re.ASCII)
_TOKEN = {"share": re.compile(r"([0-9]{1,3}(?:\.[0-9]{1,2})?)%", re.ASCII),
          "usd": re.compile(r"\$([0-9]{1,7}(?:\.[0-9]{2})?)", re.ASCII)}
ROW_FIELDS = frozenset({"id", "metric", "kind", "low", "high", "low_from", "high_from", "unit", "verticals",
                        "population", "title", "publisher", "author", "url", "published", "retrieved", "excerpts",
                        "data_basis"})
TABLE_FIELDS = frozenset({"table", "version", "note", "rows"})
REQUEST_FIELDS = frozenset({"client", "findings"})
CLIENT_FIELDS = frozenset({"business_id", "vertical", "numbers_consented", "numbers"})
FINDING_FIELDS = frozenset({"finding_id", "detector_id", "leak_class", "numbers"})
NUMBER_FIELDS = frozenset({"low", "high"})


def _fail(msg: str) -> None:
    raise ValueError(msg)


def _text(x: object, what: str, limit: int = 600) -> str:
    if type(x) is not str or not x or len(x) > limit or not x.isprintable():
        _fail(f"{what}: a non-empty printable string of at most {limit} characters")
    return x


def _value(kind: str, s: object, what: str) -> Fraction:
    if type(s) is not str or _NUM[kind].fullmatch(s) is None:
        _fail(f"{what}: not a plain {kind} number string")
    v = Fraction(s)
    if v > _MAX[kind]:
        _fail(f"{what}: above the {kind} maximum")
    return v


def _exact_keys(obj: object, keys: frozenset, what: str) -> dict:
    # every key must be an exact str before any key is hashed into a set or compared
    if type(obj) is not dict or any(type(k) is not str for k in obj) or set(obj) != keys:
        _fail(f"{what}: must be an object with exactly the keys {sorted(keys)}")
    return obj


# ------------------------------------------------------------------------------------------------ benchmark table
def _no_duplicates(pairs: list) -> dict:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        _fail("benchmark table: duplicate key")
    return dict(pairs)


def _refuse_number(text: str) -> None:
    _fail("benchmark table: JSON numbers are not allowed (every value is a string)")


def _end(row: dict, end: str, value: Fraction) -> None:
    src = _exact_keys(row[end + "_from"], frozenset({"token", "rule"}), f"row {row['id']}: {end}_from")
    token, rule = src["token"], src["rule"]
    kind = row["kind"]
    m = _TOKEN[kind].fullmatch(token) if type(token) is str else None
    if m is None:
        _fail(f"row {row['id']}: {end}_from token is not a {kind} token")
    if type(rule) is not str or rule != "as_stated":
        _fail(f"row {row['id']}: {end}_from rule must be as_stated")
    # the token must stand alone in an excerpt: not part of a longer number ($6 in $6.77, $1 in $1,370, 28% in 128%)
    pattern = re.compile(r"(?<![0-9.$])(?<![0-9],)" + re.escape(token) + r"(?![0-9])(?![.,][0-9])", re.ASCII)
    if not any(pattern.search(e) for e in row["excerpts"]):
        _fail(f"row {row['id']}: {end}_from token {token!r} is not in any excerpt")
    want = Fraction(m.group(1)) / (100 if kind == "share" else 1)
    if value != want:
        _fail(f"row {row['id']}: {end} does not equal its token")


def _date(x: object, what: str) -> datetime.date:
    if type(x) is not str or _DATE.fullmatch(x) is None:
        _fail(f"{what} must be YYYY-MM-DD")
    try:
        return datetime.date.fromisoformat(x)
    except ValueError:
        raise ValueError(f"{what} is not a calendar date") from None


def load_table(raw: bytes) -> dict[str, dict]:
    """Parse and validate the benchmark table. Returns {row id: row with ``low_v``/``high_v`` Fractions added}.
    Malformed input raises ValueError only: any other exception is re-raised as ValueError."""
    try:
        return _load_table(raw)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"benchmark table: malformed ({type(exc).__name__})") from None


def _load_table(raw: bytes) -> dict[str, dict]:
    if type(raw) is not bytes or len(raw) > 200_000:
        _fail("benchmark table: bytes of at most 200,000")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_float=_refuse_number,
                         parse_int=_refuse_number, parse_constant=_refuse_number)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"benchmark table: not valid JSON ({type(exc).__name__})") from None
    doc = _exact_keys(doc, TABLE_FIELDS, "benchmark table")
    for f in ("table", "version", "note"):
        _text(doc[f], f"benchmark table {f}")
    rows = doc["rows"]
    if type(rows) is not list or not 1 <= len(rows) <= 64:
        _fail("benchmark table: rows must be a list of 1-64 rows")
    out: dict[str, dict] = {}
    for row in rows:
        row = _exact_keys(row, ROW_FIELDS, "benchmark row")
        rid = row["id"]
        if type(rid) is not str or _ROW_ID.fullmatch(rid) is None or rid in out:
            _fail("benchmark row: id must be a unique lowercase slug")
        if type(row["kind"]) is not str or row["kind"] not in ("share", "usd"):
            _fail(f"row {rid}: kind must be share or usd")
        for f in ("metric", "unit", "population", "title", "publisher"):
            _text(row[f], f"row {rid}: {f}")
        if row["author"] is not None:
            _text(row["author"], f"row {rid}: author")
        if type(row["url"]) is not str or _URL.fullmatch(row["url"]) is None:
            _fail(f"row {rid}: url must be an https URL")
        if _date(row["published"], f"row {rid}: published") > _date(row["retrieved"], f"row {rid}: retrieved"):
            _fail(f"row {rid}: published after it was retrieved")
        for f in ("excerpts", "data_basis"):
            if type(row[f]) is not list or not 1 <= len(row[f]) <= 8:
                _fail(f"row {rid}: {f} must be a list of 1-8 quotes")
            for q in row[f]:
                _text(q, f"row {rid}: {f}")
        v = row["verticals"]
        if type(v) is not list or not v or len(set(v)) != len(v) or any(x not in VERTICALS or type(x) is not str
                                                                      for x in v):
            _fail(f"row {rid}: verticals must be distinct values from {VERTICALS}")
        low = _value(row["kind"], row["low"], f"row {rid}: low")
        high = _value(row["kind"], row["high"], f"row {rid}: high")
        if low > high:
            _fail(f"row {rid}: low above high")
        _end(row, "low", low)
        _end(row, "high", high)
        out[rid] = dict(row, low_v=low, high_v=high, verticals=tuple(v))
    return out


def _check_wiring(table: dict[str, dict]) -> None:
    for model, factors in MODEL_FACTORS.items():
        for f in factors:
            if f not in FACTORS:
                _fail(f"model {model}: unknown factor {f}")
    for cls, model in MODELS.items():
        if cls not in DETECTOR_OF or model not in MODEL_FACTORS:
            _fail(f"model for {cls}: unknown class or model")
    for (cls, factor), rid in BENCHMARK.items():
        if cls not in MODELS or factor not in MODEL_FACTORS[MODELS[cls]]:
            _fail(f"benchmark wiring: {factor} is not a factor of {cls}'s model")
        if rid not in table or table[rid]["kind"] != FACTORS[factor][0] or FACTORS[factor][1] != "business":
            _fail(f"benchmark wiring: {rid} cannot stand in for {factor}")


TABLE_PATH = Path(__file__).with_name("rr_p3_benchmarks.json")
_RAW = TABLE_PATH.read_bytes()
TABLE = load_table(_RAW)
TABLE_SHA256 = hashlib.sha256(_RAW).hexdigest()
_check_wiring(TABLE)


# ------------------------------------------------------------------------------------------------ validation
def _numbers(obj: object, allowed: frozenset, what: str) -> dict[str, tuple[str, str, Fraction, Fraction]]:
    if type(obj) is not dict or len(obj) > MAX_NUMBERS:
        _fail(f"{what}: numbers must be an object of at most {MAX_NUMBERS} entries")
    out = {}
    for name, num in obj.items():
        if type(name) is not str or name not in allowed:
            _fail(f"{what}: {name!r} is not a factor allowed here")
        num = _exact_keys(num, NUMBER_FIELDS, f"{what}: {name}")
        kind = FACTORS[name][0]
        lo = _value(kind, num["low"], f"{what}: {name}.low")
        hi = _value(kind, num["high"], f"{what}: {name}.high")
        if lo > hi:
            _fail(f"{what}: {name} low above high")
        out[name] = (num["low"], num["high"], lo, hi)
    return out


def _ident(x: object, what: str) -> str:
    if type(x) is not str or _ID.fullmatch(x) is None:
        _fail(f"{what}: 1-128 ASCII characters [A-Za-z0-9][A-Za-z0-9._:-]*")
    return x


BUSINESS_FACTORS = frozenset(f for f, (_k, scope) in FACTORS.items() if scope == "business")


def _validate(request: object) -> tuple[dict, list[dict]]:
    req = _exact_keys(request, REQUEST_FIELDS, "request")
    client = _exact_keys(req["client"], CLIENT_FIELDS, "client")
    business_id = _ident(client["business_id"], "client.business_id")
    if type(client["vertical"]) is not str or client["vertical"] not in VERTICALS:
        _fail(f"client.vertical: one of {VERTICALS}")
    if type(client["numbers_consented"]) is not bool:
        _fail("client.numbers_consented: a bool")
    cnum = _numbers(client["numbers"], BUSINESS_FACTORS, "client")
    findings = req["findings"]
    if type(findings) is not list or not 1 <= len(findings) <= MAX_FINDINGS:
        _fail(f"findings: a list of 1-{MAX_FINDINGS}")
    seen, out = set(), []
    for i, f in enumerate(findings):
        f = _exact_keys(f, FINDING_FIELDS, f"findings[{i}]")
        fid = _ident(f["finding_id"], f"findings[{i}].finding_id")
        if fid in seen:
            _fail(f"findings[{i}]: duplicate finding_id")
        seen.add(fid)
        cls = f["leak_class"]
        if type(cls) is not str or cls not in DETECTOR_OF:
            _fail(f"findings[{i}].leak_class: not a finding class of any detector")
        if type(f["detector_id"]) is not str or f["detector_id"] != DETECTOR_OF[cls]:
            _fail(f"findings[{i}].detector_id: {cls} is reported by {DETECTOR_OF[cls]}")
        model = MODELS.get(cls)
        allowed = frozenset(x for x in MODEL_FACTORS[model] if FACTORS[x][1] == "finding") if model else frozenset()
        out.append({"finding_id": fid, "detector_id": f["detector_id"], "leak_class": cls,
                    "numbers": _numbers(f["numbers"], allowed, f"findings[{i}]")})
    return {"business_id": business_id, "vertical": client["vertical"], "consented": client["numbers_consented"],
            "numbers": cnum}, out


# ------------------------------------------------------------------------------------------------ pricing
def _usd(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _floor_cents(x: Fraction) -> int:
    return (x * 100).numerator // (x * 100).denominator


def _ceil_cents(x: Fraction) -> int:
    return -((-x * 100).numerator // (-x * 100).denominator)


def _person(f: dict, reason: str, missing: tuple = ()) -> dict:
    return {"finding_id": f["finding_id"], "detector_id": f["detector_id"], "leak_class": f["leak_class"],
            "status": "person_prices", "reason": reason, "missing_factors": list(missing), "method": None,
            "low_usd": None, "high_usd": None, "unit": None, "factors": [], "sources": [],
            "assumptions": [{"id": "person:" + reason, "text": ASSUMPTIONS["person:" + reason]}],
            "wide_range": False}


def _line(client: dict, f: dict, any_numbers: bool) -> dict:
    cls = f["leak_class"]
    model = MODELS.get(cls)
    if model is None:
        return _person(f, "no_loss_model")
    if any_numbers and client["consented"] is not True:
        return _person(f, "client_numbers_not_consented")
    factors, missing = [], []
    for name in MODEL_FACTORS[model]:
        kind, scope = FACTORS[name]
        given = (f["numbers"] if scope == "finding" else client["numbers"]).get(name)
        rid = BENCHMARK.get((cls, name))
        if given is not None:
            path = f"client:finding:{f['finding_id']}:{name}" if scope == "finding" else f"client:business:{name}"
            factors.append({"name": name, "kind": kind, "low": given[0], "high": given[1], "source_kind": "client",
                            "source_id": path, "_lo": given[2], "_hi": given[3]})
        elif rid is not None and client["vertical"] in TABLE[rid]["verticals"]:
            row = TABLE[rid]
            factors.append({"name": name, "kind": kind, "low": row["low"], "high": row["high"],
                            "source_kind": "benchmark", "source_id": "benchmark:" + rid, "_lo": row["low_v"],
                            "_hi": row["high_v"]})
        else:
            missing.append(name)
    if missing:
        return _person(f, "factor_without_source", tuple(missing))
    low, high = Fraction(1), Fraction(1)
    for x in factors:
        low *= x.pop("_lo")
        high *= x.pop("_hi")
    lo_c, hi_c = _floor_cents(low), _ceil_cents(high)
    wide = (lo_c == 0 and hi_c > 0) or (lo_c > 0 and hi_c > WIDE_RATIO * lo_c)
    kinds = {x["source_kind"] for x in factors}
    ids = ["model:" + model] + sorted({x["source_id"] for x in factors if x["source_kind"] == "benchmark"})
    ids += (["client:as_given"] if "client" in kinds else []) + ["range:outward"] + (["range:wide"] if wide else [])
    ids += ["estimate:before_fix"]
    return {"finding_id": f["finding_id"], "detector_id": f["detector_id"], "leak_class": cls, "status": "priced",
            "reason": None, "missing_factors": [], "method": "benchmark" if "benchmark" in kinds else "client-data",
            "low_usd": _usd(lo_c), "high_usd": _usd(hi_c), "unit": UNIT, "factors": factors,
            "sources": sorted({x["source_id"] for x in factors}),
            "assumptions": [{"id": a, "text": ASSUMPTIONS[a]} for a in ids], "wide_range": wide}


def price(request: dict) -> dict:
    """Price every finding of one client's scan or audit. See the module docstring for the rules. Malformed input
    raises ValueError only: any other exception is re-raised as ValueError."""
    try:
        return _price(request)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"request: malformed ({type(exc).__name__})") from None


def _price(request: object) -> dict:
    client, findings = _validate(request)
    any_numbers = bool(client["numbers"]) or any(f["numbers"] for f in findings)
    return {"agent": AGENT, "agent_id": AGENT_ID, "business_id": client["business_id"],
            "vertical": client["vertical"], "benchmark_table_sha256": TABLE_SHA256, "external_calls": 0,
            "lines": [_line(client, f, any_numbers) for f in findings]}
