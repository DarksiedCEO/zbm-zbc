"""Independent re-derivation of the RR-P3 answer key from the request records alone (plus the key's planted true
factors for the truth), using the rules stated in the RR-P3 ADR amendment. Imports nothing from the generator and
nothing from the agent.

What is re-derived for every finding, field by field, and compared type-strictly with the key:
- status and reason, first match wins: the class has no loss model (``no_loss_model``); any client number in the
  request while the client's numbers are not consented (``client_numbers_not_consented``); a model factor with no
  client number and no benchmark row for (class, factor) that applies to the client's vertical
  (``factor_without_source``, every such factor in model order); else ``priced``;
- for a priced line: low = product of the factors' low ends rounded down to the cent, high = product of the high
  ends rounded up; method (client-data only when every factor is a client number); the source ids; the assumption
  ids; the wide flag (high cents > 10 x low cents, or low 0 and high above 0); the unit;
- the truth: the product of the key's ``true_factors`` (one per model factor), rounded half up to the cent;
- the planted label: ``inside`` when every true factor with a source lies inside that source's range,
  ``bench_outlier`` when exactly one benchmark factor lies outside it and every other sourced factor inside,
  ``client_misestimate`` the same for one client number; ``None`` with no loss model.
``class`` is the set's label (only checked to be a known class name).
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

from . import common

KNOWN_CLASSES = frozenset({
    "calls_bench", "calls_client_rates", "calls_other_missing", "calls_other_client", "voicemail_full_client",
    "voicemail_full_missing", "tap_bench", "form_client", "form_missing_close", "cart_bench", "cart_client",
    "cart_not_ecommerce", "ecom_client", "ecom_missing_volume", "no_model", "not_consented",
    "unconsented_no_numbers", "wide", "bench_outlier", "client_misestimate", "multi"})

# Benchmark rows: id -> (low, high, verticals it applies to)
ROWS = {
    "callrail_missed_call_outcomes": (Decimal("0.21"), Decimal("0.21"), {"home_services", "other_service"}),
    "servicetitan_call_booking_rate": (Decimal("0.28"), Decimal("0.38"), {"home_services"}),
    "klaviyo_abandoned_cart_email_rpr": (Decimal("6.77"), Decimal("13.70"), {"ecommerce"}),
}
CALL_CLASSES = ("ah_no_answer", "ah_voicemail_full", "tel_missing", "tel_broken", "image_only_phone")


def _model(cls: str):
    """(model id, [(factor, level, benchmark row or None)]) or None when the class has no loss model."""
    booking = ("call_booking_rate", "business", "servicetitan_call_booking_rate")
    job = ("average_job_value_usd", "business", None)
    if cls == "ah_no_answer":
        return "missed_calls", [("missed_after_hours_calls_per_month", "finding", None),
                                ("missed_call_lost_share", "business", "callrail_missed_call_outcomes"), booking, job]
    if cls == "ah_voicemail_full":
        return "voicemail_full", [("voicemail_full_calls_per_month", "finding", None),
                                  ("voicemail_full_lost_share", "business", None), booking, job]
    if cls in ("tel_missing", "tel_broken", "image_only_phone"):
        return "lost_mobile_calls", [("lost_mobile_calls_per_month", "finding", None), booking, job]
    if cls in ("form_js_error", "form_captcha_loop", "form_dead_endpoint", "form_mail_to_spam", "form_wrong_inbox",
               "form_never_replied"):
        return "lost_form_leads", [("lost_form_leads_per_month", "finding", None),
                                   ("lead_close_rate", "business", None), job]
    if cls == "abandoned_cart_coverage":
        return "unrecovered_carts", [("unrecovered_abandoned_carts_per_month", "finding", None),
                                     ("recovery_revenue_per_abandoned_cart_usd", "business",
                                      "klaviyo_abandoned_cart_email_rpr")]
    if cls == "renewal_never_triggered":
        return "missed_renewals", [("missed_renewals_per_month", "finding", None), ("plan_price_usd", "finding", None),
                                   ("renewal_charge_success_share", "business", None)]
    if cls == "discount_misuse":
        return "stacked_discounts", [("stacked_orders_per_month", "finding", None),
                                     ("average_stack_excess_usd", "finding", None)]
    if cls == "affiliate_coupon_extension":
        return "extended_commissions", [("extended_window_orders_per_month", "finding", None),
                                        ("average_commission_usd", "finding", None)]
    if cls == "contract_pricing_term_drift":
        return "minimum_shortfall", [("minimum_shortfall_usd_per_month", "finding", None)]
    return None


def _cents_str(c: int) -> str:
    return f"{c // 100}.{c % 100:02d}"


def _round_down(x: Fraction) -> int:
    n = x * 100
    return n.numerator // n.denominator


def _round_up(x: Fraction) -> int:
    n = x * 100
    q, r = divmod(n.numerator, n.denominator)
    return q + (1 if r else 0)


def derive(request: dict) -> list[dict]:
    client = request["client"]
    vertical, consented = client["vertical"], client["numbers_consented"]
    sent_any = bool(client["numbers"]) or any(bool(f["numbers"]) for f in request["findings"])
    out = []
    for f in request["findings"]:
        fid, cls = f["finding_id"], f["leak_class"]
        row = {"finding_id": fid, "status": "person_prices", "reason": None, "missing_factors": [], "method": None,
               "low_usd": None, "high_usd": None, "unit": None, "sources": [], "wide_range": False,
               "assumption_ids": [], "_ranges": {}}
        m = _model(cls)
        if m is None:
            row.update(reason="no_loss_model", assumption_ids=["person:no_loss_model"])
            out.append(row)
            continue
        if sent_any and consented is not True:
            row.update(reason="client_numbers_not_consented",
                       assumption_ids=["person:client_numbers_not_consented"])
            out.append(row)
            continue
        model_id, factors = m
        lows, highs, srcs, kinds, missing = [], [], [], set(), []
        for name, level, bench in factors:
            pool = f["numbers"] if level == "finding" else client["numbers"]
            if name in pool:
                a, b = Decimal(pool[name]["low"]), Decimal(pool[name]["high"])
                src = (f"client:finding:{fid}:{name}" if level == "finding" else f"client:business:{name}")
                kinds.add("client")
            elif bench is not None and vertical in ROWS[bench][2]:
                a, b = ROWS[bench][0], ROWS[bench][1]
                src = "benchmark:" + bench
                kinds.add("benchmark")
            else:
                missing.append(name)
                continue
            lows.append(a)
            highs.append(b)
            srcs.append(src)
            row["_ranges"][name] = (src, a, b)
        if missing:
            row.update(reason="factor_without_source", missing_factors=missing,
                       assumption_ids=["person:factor_without_source"])
            out.append(row)
            continue
        lo_x, hi_x = Fraction(1), Fraction(1)
        for a, b in zip(lows, highs):
            lo_x *= Fraction(a)
            hi_x *= Fraction(b)
        lc, hc = _round_down(lo_x), _round_up(hi_x)
        wide = hc > 0 if lc == 0 else hc > 10 * lc
        benches = sorted({s for s in srcs if s.startswith("benchmark:")})
        ids = ["model:" + model_id, *benches]
        if "client" in kinds:
            ids.append("client:as_given")
        ids.append("range:outward")
        if wide:
            ids.append("range:wide")
        ids.append("estimate:before_fix")
        row.update(status="priced", method="benchmark" if "benchmark" in kinds else "client-data",
                   low_usd=_cents_str(lc), high_usd=_cents_str(hc), unit="USD per month", sources=sorted(set(srcs)),
                   wide_range=wide, assumption_ids=ids)
        out.append(row)
    return out


def _truth(line: dict, model) -> list[str]:
    problems = []
    tf = line["true_factors"]
    if model is None:
        if tf != {} or line["true_loss_usd"] is not None or line["planted"] is not None:
            problems.append("a class with no loss model carries a truth")
        return problems
    names = [n for n, _l, _b in model[1]]
    if type(tf) is not dict or sorted(tf) != sorted(names):
        return ["true_factors are not exactly the model's factors"]
    prod = Fraction(1)
    for n in names:
        prod *= Fraction(Decimal(tf[n]))
    c = prod * 100 + Fraction(1, 2)
    if common.differs(line["true_loss_usd"], _cents_str(c.numerator // c.denominator)):
        problems.append("true_loss_usd is not the product of the true factors")
    return problems


def _planted(line: dict, ranges: dict) -> str | None:
    out = []
    for name, (src, a, b) in ranges.items():
        v = Decimal(line["true_factors"][name])
        if not a <= v <= b:
            out.append("client_misestimate" if src.startswith("client:") else "bench_outlier")
    if not out:
        return "inside"
    return out[0] if len(out) == 1 else "several_outside"


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    problems = []
    if [s["pricing_id"] for s in subjects] != [k["pricing_id"] for k in key]:
        return ["subjects and key are not the same cases in the same order"]
    for s, k in zip(subjects, key):
        cid = s["pricing_id"]
        if s.get("fixture") != common.FIXTURE_LABEL:
            problems.append(f"{cid}: not labelled fixture data")
        want = derive(s["request"])
        if len(want) != len(k["lines"]):
            problems.append(f"{cid}: {len(k['lines'])} lines for {len(want)} findings")
            continue
        for f, w, line in zip(s["request"]["findings"], want, k["lines"]):
            ranges = w.pop("_ranges")
            for field, value in w.items():
                if common.differs(line.get(field), value):
                    problems.append(f"{cid} {f['finding_id']}: {field} {line.get(field)!r} != {value!r}")
            if line.get("class") not in KNOWN_CLASSES:
                problems.append(f"{cid}: unknown class {line.get('class')!r}")
            extra = set(line) - set(w) - {"class", "true_loss_usd", "true_factors", "planted"}
            if extra:
                problems.append(f"{cid}: unexpected key fields {sorted(extra)}")
            model = _model(f["leak_class"])
            try:
                problems += [f"{cid} {f['finding_id']}: {p}" for p in _truth(line, model)]
            except (KeyError, TypeError, ArithmeticError, ValueError):
                problems.append(f"{cid} {f['finding_id']}: unreadable truth")
                continue
            if model is not None:
                lab = _planted(line, ranges)
                if common.differs(line["planted"], lab):
                    problems.append(f"{cid} {f['finding_id']}: planted {line['planted']!r} != {lab!r}")
    return problems
