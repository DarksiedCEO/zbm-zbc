"""RR-P3 dollar-range estimator pool: synthetic pricing requests with a planted true monthly loss (test set for RR-P3).

Each record is one client's request: the client (vertical, whether its numbers are consented, its business-level
numbers) and 1-3 findings, each a detector's finding class with the client's finding-level numbers. RR-P3 must price
each finding as a sourced low/high dollar range per month, or say that a person prices it and why.

How a case is made (from the SHA-256 counter stream in ``common.py``, integer arithmetic and exact fractions only):
- a loss model per finding class (the same factor lists the RR-P3 ADR amendment states), and per factor either a
  client number (a point or a range) or nothing, so the benchmark row stands in where it applies;
- the planted truth: a true value for EVERY factor of the model, drawn inside the range the agent will use for it
  (the client's range, or the benchmark row's), except in two planted classes: ``bench_outlier`` (the business sits
  outside the benchmark's range on the benchmark factor) and ``client_misestimate`` (the true value of one client
  number lies outside the range the client gave). The true monthly loss is the product of the true values, rounded
  half up to the cent;
- the expected line is written from the plan: status, reason, the factors without a source, method, low (rounded
  down) and high (rounded up) in USD, the source ids, the assumption ids and the wide-range flag.

The benchmark values are this module's own copy of the committed table (``BENCH``); a pool test checks the copy
against ``services/detection-py/src/agents/rr_p3_benchmarks.json``. The truths are synthetic: they measure the
agent's arithmetic and rules against a planted answer, not how well the benchmarks fit real businesses.

Visible fields carry no class: case ids are letters-only hashes, business and finding ids are ``svc-``/``fnd-`` plus
16 hex (the shapes the fixture-safety scan exempts; finding ids use only the letters a-f, because the key's source
ids embed them), and case order is shuffled per seed. Amounts stay under 10,000
USD a month, so no money string has more than six digits.
"""

from __future__ import annotations

import hashlib
from fractions import Fraction

from . import common
from .common import Stream

POOL_ID = "rr-p3"
_LETTERS = "abcdefghijklmnop"
UNIT = "USD per month"

# The committed benchmark table's values (row id -> (low, high, kind, verticals)).
BENCH = {
    "callrail_missed_call_outcomes": ("0.21", "0.21", "share", ("home_services", "other_service")),
    "servicetitan_call_booking_rate": ("0.28", "0.38", "share", ("home_services",)),
    "klaviyo_abandoned_cart_email_rpr": ("6.77", "13.70", "usd", ("ecommerce",)),
}
KIND = {
    "missed_after_hours_calls_per_month": "count", "voicemail_full_calls_per_month": "count",
    "lost_mobile_calls_per_month": "count", "lost_form_leads_per_month": "count",
    "unrecovered_abandoned_carts_per_month": "count", "missed_renewals_per_month": "count", "plan_price_usd": "usd",
    "stacked_orders_per_month": "count", "average_stack_excess_usd": "usd",
    "extended_window_orders_per_month": "count", "average_commission_usd": "usd",
    "minimum_shortfall_usd_per_month": "usd", "missed_call_lost_share": "share", "voicemail_full_lost_share": "share",
    "call_booking_rate": "share", "lead_close_rate": "share", "average_job_value_usd": "usd",
    "recovery_revenue_per_abandoned_cart_usd": "usd", "renewal_charge_success_share": "share",
}
BUSINESS = frozenset({"missed_call_lost_share", "voicemail_full_lost_share", "call_booking_rate", "lead_close_rate",
                      "average_job_value_usd", "recovery_revenue_per_abandoned_cart_usd",
                      "renewal_charge_success_share"})
MODEL = {
    "ah_no_answer": ("missed_calls", ("missed_after_hours_calls_per_month", "missed_call_lost_share",
                                      "call_booking_rate", "average_job_value_usd")),
    "ah_voicemail_full": ("voicemail_full", ("voicemail_full_calls_per_month", "voicemail_full_lost_share",
                                             "call_booking_rate", "average_job_value_usd")),
    "tel_missing": ("lost_mobile_calls", ("lost_mobile_calls_per_month", "call_booking_rate",
                                          "average_job_value_usd")),
    "form_dead_endpoint": ("lost_form_leads", ("lost_form_leads_per_month", "lead_close_rate",
                                               "average_job_value_usd")),
    "abandoned_cart_coverage": ("unrecovered_carts", ("unrecovered_abandoned_carts_per_month",
                                                      "recovery_revenue_per_abandoned_cart_usd")),
    "renewal_never_triggered": ("missed_renewals", ("missed_renewals_per_month", "plan_price_usd",
                                                    "renewal_charge_success_share")),
    "discount_misuse": ("stacked_discounts", ("stacked_orders_per_month", "average_stack_excess_usd")),
    "affiliate_coupon_extension": ("extended_commissions", ("extended_window_orders_per_month",
                                                            "average_commission_usd")),
    "contract_pricing_term_drift": ("minimum_shortfall", ("minimum_shortfall_usd_per_month",)),
}
for _c in ("tel_broken", "image_only_phone"):
    MODEL[_c] = MODEL["tel_missing"]
for _c in ("form_js_error", "form_captcha_loop", "form_mail_to_spam", "form_wrong_inbox", "form_never_replied"):
    MODEL[_c] = MODEL["form_dead_endpoint"]
BENCH_FOR = {
    ("ah_no_answer", "missed_call_lost_share"): "callrail_missed_call_outcomes",
    ("abandoned_cart_coverage", "recovery_revenue_per_abandoned_cart_usd"): "klaviyo_abandoned_cart_email_rpr",
}
for _c in ("ah_no_answer", "ah_voicemail_full", "tel_missing", "tel_broken", "image_only_phone"):
    BENCH_FOR[(_c, "call_booking_rate")] = "servicetitan_call_booking_rate"
DETECTOR = {"ah_no_answer": "RR-S2", "ah_voicemail_full": "RR-S2", "ah_ivr_loop": "RR-S2",
            "ah_slow_callback": "RR-S2", "tel_missing": "RR-S3", "tel_broken": "RR-S3", "image_only_phone": "RR-S3",
            "tap_target_small": "RR-S3", "form_dead_endpoint": "RR-S1", "form_js_error": "RR-S1",
            "form_captcha_loop": "RR-S1", "form_mail_to_spam": "RR-S1", "form_wrong_inbox": "RR-S1",
            "form_never_replied": "RR-S1", "form_slow_reply": "RR-S1", "gbp_wrong_hours": "RR-S4",
            "review_low_reply_rate": "RR-S5", "dm_never": "RR-S6",
            "abandoned_cart_coverage": "abandoned-cart-coverage-v1",
            "renewal_never_triggered": "renewal-never-triggered-v1", "discount_misuse": "discount-misuse-v1",
            "affiliate_coupon_extension": "affiliate-coupon-extension-v1",
            "contract_pricing_term_drift": "contract-pricing-term-drift-v1",
            "server_side_attribution_gap": "server-side-attribution-v1",
            "cross_channel_misattribution_risk": "cross-channel-attribution-v1",
            "platform_integration_gap": "platform-integration-v1"}
NO_MODEL = ("ah_ivr_loop", "ah_slow_callback", "tap_target_small", "form_slow_reply", "gbp_wrong_hours",
            "review_low_reply_rate", "dm_never", "server_side_attribution_gap", "cross_channel_misattribution_risk",
            "platform_integration_gap")
TAP = ("tel_missing", "tel_broken", "image_only_phone")
FORMS = ("form_dead_endpoint", "form_js_error", "form_captcha_loop", "form_mail_to_spam", "form_wrong_inbox",
         "form_never_replied")
ECOM = ("renewal_never_triggered", "discount_misuse", "affiliate_coupon_extension", "contract_pricing_term_drift")

CLASSES = (
    ("calls_bench", 24), ("calls_client_rates", 10), ("calls_other_missing", 8), ("calls_other_client", 10),
    ("voicemail_full_client", 8), ("voicemail_full_missing", 5), ("tap_bench", 14), ("form_client", 18),
    ("form_missing_close", 8), ("cart_bench", 20), ("cart_client", 8), ("cart_not_ecommerce", 4),
    ("ecom_client", 20), ("ecom_missing_volume", 6), ("no_model", 14), ("not_consented", 8),
    ("unconsented_no_numbers", 4), ("wide", 10), ("bench_outlier", 16), ("client_misestimate", 8), ("multi", 12),
)
CASES = sum(n for _c, n in CLASSES)


def lid(prefix: str, seed: str, *parts: object) -> str:
    """An opaque id with no digits at all: 16 letters a-p from SHA-256 of the seed and the record's coordinates."""
    digest = hashlib.sha256("|".join([POOL_ID, seed, *map(str, parts)]).encode("utf-8")).digest()
    return prefix + "-" + "".join(_LETTERS[b >> 4] + _LETTERS[b & 15] for b in digest[:8])


# ------------------------------------------------------------------------------------------------ number helpers
# Internal units: count = 1, share = 1/10000, usd = 1 cent.
SCALE = {"count": 1, "share": 10_000, "usd": 100}


def to_str(kind: str, units: int) -> str:
    if kind == "count":
        return str(units)
    if kind == "share":
        return f"{units // 10_000}.{units % 10_000:04d}"
    return f"{units // 100}.{units % 100:02d}"


def frac(kind: str, units: int) -> Fraction:
    return Fraction(units, SCALE[kind])


def bench_units(rid: str) -> tuple[int, int]:
    lo, hi, kind, _v = BENCH[rid]
    return int(Fraction(lo) * SCALE[kind]), int(Fraction(hi) * SCALE[kind])


def money(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def floor_cents(x: Fraction) -> int:
    return (x * 100).numerator // (x * 100).denominator


def ceil_cents(x: Fraction) -> int:
    return -((-x * 100).numerator // (-x * 100).denominator)


def half_up_cents(x: Fraction) -> int:
    y = x * 100 + Fraction(1, 2)
    return y.numerator // y.denominator


# Plausible client ranges per factor (internal units): (point lo, point hi, max spread for a range)
DRAW = {
    "missed_after_hours_calls_per_month": (6, 40), "voicemail_full_calls_per_month": (4, 30),
    "lost_mobile_calls_per_month": (5, 35), "lost_form_leads_per_month": (3, 30),
    "unrecovered_abandoned_carts_per_month": (40, 320), "missed_renewals_per_month": (2, 30),
    "plan_price_usd": (1500, 9900), "stacked_orders_per_month": (5, 80), "average_stack_excess_usd": (300, 2500),
    "extended_window_orders_per_month": (5, 60), "average_commission_usd": (200, 1800),
    "minimum_shortfall_usd_per_month": (20_000, 400_000), "missed_call_lost_share": (1500, 6000),
    "voicemail_full_lost_share": (2000, 7000), "call_booking_rate": (2000, 5000), "lead_close_rate": (1500, 4500),
    "average_job_value_usd": (15_000, 45_000), "recovery_revenue_per_abandoned_cart_usd": (300, 1800),
    "renewal_charge_success_share": (6000, 9500),
}


def client_number(s: Stream, factor: str, mode: str) -> tuple[int, int]:
    """A client's number in internal units: a point (counts and money mostly), a narrow range, or a wide one."""
    lo, hi = DRAW[factor]
    kind = KIND[factor]
    v = s.between(lo, hi)
    if mode == "point":
        return v, v
    if mode == "wide":                       # high more than ten times low, or low zero
        return (v // s.between(11, 20) if s.chance(3, 4) else 0), v
    spread = s.between(5, 25)      # a range of +/- 5-25 percent around the draw
    a, b = v * (100 - spread) // 100, v * (100 + spread) // 100
    if kind == "share":
        b = min(b, 10_000)
    return a, b


def inside(s: Stream, lo: int, hi: int) -> int:
    return s.between(lo, hi)


def outside(s: Stream, kind: str, lo: int, hi: int) -> int:
    """A value 15-40 percent beyond one end of [lo, hi]: below lo, or above hi (a share stays at or under 1)."""
    pct = s.between(15, 40)
    below = lo * (100 - pct) // 100
    above = hi * (100 + pct) // 100 + 1
    can_below, can_above = below < lo, kind != "share" or above <= 10_000
    if can_below and (not can_above or s.chance(1, 2)):
        return below
    if can_above:
        return above
    raise ValueError("no value outside the range")


# ------------------------------------------------------------------------------------------------ cases
def _finding(seed: str, idx: int, j: int, cls: str) -> dict:
    # letters a-f only: a valid 16-hex finding id that puts no digit into the key's source ids, which embed it
    digest = hashlib.sha256("|".join([POOL_ID, "finding", seed, str(idx), str(j)]).encode("utf-8")).digest()
    fid = "fnd-" + "".join("abcdef"[b % 6] for b in digest[:16])
    return {"finding_id": fid, "detector_id": DETECTOR[cls],
            "leak_class": cls, "numbers": {}}


def _plan(cls: str, s: Stream) -> dict:
    """What the case is: vertical, consent, and per finding the class and which factors the client gives."""
    p = {"vertical": "home_services", "consented": True, "findings": [], "outlier": None}
    # each finding: (leak class, {factor: mode}) where mode is point / narrow / wide; absent = not given
    pt_or_narrow = "point" if s.chance(2, 3) else "narrow"
    if cls == "calls_bench":
        p["findings"].append(("ah_no_answer", {"missed_after_hours_calls_per_month": "point",
                                               "average_job_value_usd": pt_or_narrow if s.chance(1, 3) else "point"}))
    elif cls == "calls_client_rates":
        p["findings"].append(("ah_no_answer", {"missed_after_hours_calls_per_month": "point",
                                               "missed_call_lost_share": "narrow", "call_booking_rate": "narrow",
                                               "average_job_value_usd": "point"}))
    elif cls == "calls_other_missing":
        p["vertical"] = "other_service"
        p["findings"].append(("ah_no_answer", {"missed_after_hours_calls_per_month": "point",
                                               "average_job_value_usd": "point"}))
    elif cls == "calls_other_client":
        p["vertical"] = "other_service"
        p["findings"].append(("ah_no_answer", {"missed_after_hours_calls_per_month": "point",
                                               "call_booking_rate": "narrow", "average_job_value_usd": "point"}))
    elif cls == "voicemail_full_client":
        p["findings"].append(("ah_voicemail_full", {"voicemail_full_calls_per_month": "point",
                                                    "voicemail_full_lost_share": "narrow",
                                                    "average_job_value_usd": "point"}))
    elif cls == "voicemail_full_missing":
        p["findings"].append(("ah_voicemail_full", {"voicemail_full_calls_per_month": "point",
                                                    "average_job_value_usd": "point"}))
    elif cls == "tap_bench":
        p["findings"].append((s.pick(TAP), {"lost_mobile_calls_per_month": pt_or_narrow,
                                            "average_job_value_usd": "point"}))
    elif cls == "form_client":
        p["vertical"] = s.pick(("home_services", "other_service"))
        p["findings"].append((s.pick(FORMS), {"lost_form_leads_per_month": pt_or_narrow, "lead_close_rate": "narrow",
                                              "average_job_value_usd": "point"}))
    elif cls == "form_missing_close":
        p["findings"].append((s.pick(FORMS), {"lost_form_leads_per_month": "point",
                                              "average_job_value_usd": "point"}))
    elif cls == "cart_bench":
        p["vertical"] = "ecommerce"
        p["findings"].append(("abandoned_cart_coverage", {"unrecovered_abandoned_carts_per_month": pt_or_narrow}))
    elif cls == "cart_client":
        p["vertical"] = "ecommerce"
        p["findings"].append(("abandoned_cart_coverage", {"unrecovered_abandoned_carts_per_month": "point",
                                                          "recovery_revenue_per_abandoned_cart_usd": "narrow"}))
    elif cls == "cart_not_ecommerce":
        p["vertical"] = s.pick(("home_services", "other_service"))
        p["findings"].append(("abandoned_cart_coverage", {"unrecovered_abandoned_carts_per_month": "point"}))
    elif cls == "ecom_client":
        p["vertical"] = "ecommerce"
        c = s.pick(ECOM)
        p["findings"].append((c, {f: ("narrow" if KIND[f] == "share" else pt_or_narrow) for f in MODEL[c][1]}))
    elif cls == "ecom_missing_volume":
        p["vertical"] = "ecommerce"
        c = s.pick(ECOM[:3])
        p["findings"].append((c, {f: "point" for f in MODEL[c][1][1:]}))
    elif cls == "no_model":
        p["vertical"] = s.pick(("home_services", "other_service", "ecommerce"))
        p["findings"].append((s.pick(NO_MODEL), {}))
    elif cls == "not_consented":
        p["consented"] = False
        c = s.pick(("ah_no_answer", "abandoned_cart_coverage", "form_never_replied"))
        p["vertical"] = "ecommerce" if c == "abandoned_cart_coverage" else "home_services"
        p["findings"].append((c, {MODEL[c][1][0]: "point"}))
    elif cls == "unconsented_no_numbers":
        p["consented"] = False
        c = s.pick(("ah_no_answer", "abandoned_cart_coverage", "tel_missing"))
        p["vertical"] = "ecommerce" if c == "abandoned_cart_coverage" else "home_services"
        p["findings"].append((c, {}))
    elif cls == "wide":
        c = s.pick(("form_never_replied", "ah_no_answer", "abandoned_cart_coverage", "discount_misuse"))
        p["vertical"] = "ecommerce" if c in ("abandoned_cart_coverage", "discount_misuse") else "home_services"
        modes = {f: "point" for f in MODEL[c][1] if (c, f) not in BENCH_FOR}
        modes[MODEL[c][1][0]] = "wide"
        p["findings"].append((c, modes))
    elif cls == "bench_outlier":
        c = s.pick(("ah_no_answer", "abandoned_cart_coverage", "tel_missing"))
        p["vertical"] = "ecommerce" if c == "abandoned_cart_coverage" else "home_services"
        modes = {f: "point" for f in MODEL[c][1] if (c, f) not in BENCH_FOR}
        p["findings"].append((c, modes))
        p["outlier"] = (0, s.pick([f for f in MODEL[c][1] if (c, f) in BENCH_FOR]))
    elif cls == "client_misestimate":
        c = s.pick(("ah_no_answer", "form_dead_endpoint", "abandoned_cart_coverage", "discount_misuse"))
        p["vertical"] = "ecommerce" if c in ("abandoned_cart_coverage", "discount_misuse") else "home_services"
        modes = {f: "point" for f in MODEL[c][1] if (c, f) not in BENCH_FOR}
        if c == "form_dead_endpoint":
            modes["lead_close_rate"] = "narrow"
        p["findings"].append((c, modes))
        p["outlier"] = (0, MODEL[c][1][0])
    elif cls == "multi":
        p["findings"].append(("ah_no_answer", {"missed_after_hours_calls_per_month": "point"}))
        p["findings"].append((s.pick(FORMS), {"lost_form_leads_per_month": "point"}))
        if s.chance(1, 2):
            p["findings"].append((s.pick(NO_MODEL[:7]), {}))
        p["business_modes"] = {"average_job_value_usd": "point", "lead_close_rate": "narrow"}
    else:
        raise ValueError(cls)
    return p


def _expect(vertical: str, consented: bool, any_numbers: bool, cls: str, fid: str, given: dict) -> dict:
    """The expected line, written from the plan. ``given``: factor -> (lo units, hi units) the client sent."""
    base = {"finding_id": fid, "status": "person_prices", "missing_factors": [], "method": None, "low_usd": None,
            "high_usd": None, "unit": None, "sources": [], "wide_range": False}
    if cls not in MODEL:
        return dict(base, reason="no_loss_model", assumption_ids=["person:no_loss_model"])
    if any_numbers and not consented:
        return dict(base, reason="client_numbers_not_consented", assumption_ids=["person:client_numbers_not_consented"])
    model, factors = MODEL[cls]
    lo = hi = Fraction(1)
    sources, missing, bench_used, client_used = [], [], [], False
    for f in factors:
        kind = KIND[f]
        rid = BENCH_FOR.get((cls, f))
        if f in given:
            lo *= frac(kind, given[f][0])
            hi *= frac(kind, given[f][1])
            sources.append(f"client:business:{f}" if f in BUSINESS else f"client:finding:{fid}:{f}")
            client_used = True
        elif rid and vertical in BENCH[rid][3]:
            blo, bhi = bench_units(rid)
            lo *= frac(kind, blo)
            hi *= frac(kind, bhi)
            sources.append("benchmark:" + rid)
            bench_used.append("benchmark:" + rid)
        else:
            missing.append(f)
    if missing:
        return dict(base, reason="factor_without_source", missing_factors=missing,
                    assumption_ids=["person:factor_without_source"])
    lc, hc = floor_cents(lo), ceil_cents(hi)
    wide = (lc == 0 and hc > 0) or (lc > 0 and hc > 10 * lc)
    ids = ["model:" + model] + sorted(set(bench_used)) + (["client:as_given"] if client_used else []) + \
        ["range:outward"] + (["range:wide"] if wide else []) + ["estimate:before_fix"]
    return dict(base, status="priced", reason=None, method="benchmark" if bench_used else "client-data",
                low_usd=money(lc), high_usd=money(hc), unit=UNIT, sources=sorted(set(sources)), wide_range=wide,
                assumption_ids=ids)


def _case(seed: str, idx: int, cls: str, s: Stream) -> tuple[dict, dict]:
    p = _plan(cls, s.child("plan"))
    draw = s.child("numbers")
    truth_s = s.child("truth")
    business: dict[str, tuple[int, int]] = {}
    findings, lines = [], []
    for j, (fcls, modes) in enumerate(p["findings"]):
        f = _finding(seed, idx, j, fcls)
        modes = dict(modes)
        for bf, m in p.get("business_modes", {}).items():
            if fcls in MODEL and bf in MODEL[fcls][1]:
                modes.setdefault(bf, m)
        for factor, mode in modes.items():
            if factor in BUSINESS:
                if factor not in business:
                    business[factor] = client_number(draw, factor, mode)
            else:
                f["numbers"][factor] = client_number(draw, factor, mode)
        findings.append((f, fcls))
    any_numbers = bool(business) or any(f["numbers"] for f, _c in findings)
    for j, (f, fcls) in enumerate(findings):
        given = {**{k: v for k, v in business.items() if fcls in MODEL and k in MODEL[fcls][1]}, **f["numbers"]}
        line = _expect(p["vertical"], p["consented"], any_numbers, fcls, f["finding_id"], given)
        line["class"] = cls
        # planted truth: a true value for every factor of the model
        true_factors, planted = {}, None
        if fcls in MODEL:
            planted = "inside"
            for factor in MODEL[fcls][1]:
                kind = KIND[factor]
                rid = BENCH_FOR.get((fcls, factor))
                if factor in given:
                    lo, hi = given[factor]
                elif rid and p["vertical"] in BENCH[rid][3]:
                    lo, hi = bench_units(rid)
                else:
                    lo, hi = DRAW[factor]       # no source: the truth is drawn from the plausible range
                if p["outlier"] == (j, factor):
                    v = outside(truth_s, kind, lo, hi)
                    planted = "client_misestimate" if factor in given else "bench_outlier"
                else:
                    v = inside(truth_s, lo, hi)
                true_factors[factor] = to_str(kind, v)
            truth = Fraction(1)
            for factor, v in true_factors.items():
                truth *= Fraction(v)
            line["true_loss_usd"] = money(half_up_cents(truth))
        else:
            line["true_loss_usd"] = None
        line["true_factors"] = true_factors
        line["planted"] = planted
        lines.append(line)
    request = {
        "client": {"business_id": common.opaque_id("svc", POOL_ID, seed, idx), "vertical": p["vertical"],
                   "numbers_consented": p["consented"],
                   "numbers": {k: {"low": to_str(KIND[k], a), "high": to_str(KIND[k], b)}
                               for k, (a, b) in sorted(business.items())}},
        "findings": [dict(f, numbers={k: {"low": to_str(KIND[k], a), "high": to_str(KIND[k], b)}
                                      for k, (a, b) in sorted(f["numbers"].items())}) for f, _c in findings],
    }
    pricing_id = lid("case", seed, idx)
    return ({"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "pricing_id": pricing_id, "request": request},
            {"pricing_id": pricing_id, "lines": lines})


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    plan_order = [c for c, n in CLASSES for _ in range(n)]
    subjects, key = [], []
    for idx, cls in enumerate(plan_order):
        sub, k = _case(seed, idx, cls, root.child(f"case{idx}"))
        subjects.append(sub)
        key.append(k)
    perm = root.child("shuffle").shuffled(range(len(subjects)))
    return [subjects[i] for i in perm], [key[i] for i in perm]
