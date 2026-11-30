"""Independent oracle for the SEO-L2 Business Profile posts set.

Re-derives every field of every answer row (each item's outcome and reason, the whole draft with its summary parts,
facts, schedule window and digest, and each schedule request's status, reason and publish window) from the client
record alone. It imports nothing from the generator or the agent, only ``common``. It is written differently from the
agent on purpose: the rules are a table of named checks applied in order; times are compared as "YYYY-MM-DDTHH:MM"
strings (which sort as times do); contact details are found by scanning whitespace tokens and digit runs, not by the
agent's regular expressions; links are split by hand, not matched by one pattern. It holds its own copy of the
published contracts the agent and the generator also hold: the rule order, the discount template, the 1500-character
summary cap, the seven-day update window and the digest's field list, so a wrong contract would be wrong in all three.

Rule order (first that holds): regulated vertical, regulated goods, hotel offer, a hotel post naming a deal word
(title, details, terms or button link), text not plain, phone, email, link, handle, the contact class (a dot between
two letters or digits of any script, any "@", a hyphen touching a dot, the words dot / punto / arroba), a digit or a
number word, a month or weekday name, a missing title (offer, event) or text (update), missing offer dates then times, missing event dates,
one event time only, an inverted window, an end at or before ``now``, an offer with a button, a CALL button with a
link, another button without one, a link off the client's https host, a summary over 1500 characters, a duplicate of
an earlier item. Schedule: tampered draft (never, here: the oracle builds the draft), no approval, a spent approval
id, an approval naming another client, item or digest, not approved, an approver with no letter or digit or not
plain, ``now`` at or after the window end; otherwise planned from the later of ``now`` and the window start.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import date, timedelta

from . import common

CASES = frozenset({
    "offer_percent", "offer_amount", "offer_plain", "offer_extras", "offer_ongoing", "offer_last_minute",
    "offer_discount_only", "offer_redeem_subdomain", "event_timed", "event_all_day", "event_today", "event_button",
    "event_multi_day", "update_plain", "update_button", "update_call", "summary_at_limit", "update_subdomain_link",
    "regulated_goods", "text_not_plain", "phone_in_text", "link_in_text", "handle_in_text", "number_in_text",
    "contact_spelled", "contact_class", "number_word_in_text", "date_in_text", "hotel_deal",
    "offer_needs_title", "event_needs_title", "update_needs_text", "offer_needs_dates", "offer_needs_times",
    "event_needs_dates", "event_times_partial", "window_inverted", "offer_expired", "offer_expired_edge", "event_over",
    "event_over_edge", "offer_takes_no_button", "call_takes_no_link", "button_needs_link", "link_offsite",
    "link_lookalike", "link_not_https", "summary_too_long", "duplicate_item", "regulated_vertical", "hotel_offer"})
SCHEDULE_CASES = frozenset({"sched_approved", "sched_missing", "sched_reused", "sched_wrong_digest",
                            "sched_other_item", "sched_rejected", "sched_unnamed", "sched_window_passed",
                            "sched_window_after"})
FIELDS = ("title", "details", "start", "start_time", "end", "end_time", "discount", "coupon_code", "terms",
          "redeem_url", "cta")
SPANISH_LETTERS = "áéíóúñüÁÉÍÓÚÑÜ¿¡"
CAP = 1500
UPDATE_DAYS = 7
SIGNED = ["client_id", "item_id", "kind", "language", "title", "summary", "start", "start_time", "end", "end_time",
          "cta", "coupon_code", "terms", "redeem_url", "window_start", "window_end"]


# ---------------------------------------------------------------- text checks
def plain(t: str) -> bool:
    if unicodedata.normalize("NFKC", t) != t:
        return False
    for ch in t:
        if not (32 <= ord(ch) <= 126) and ch not in SPANISH_LETTERS:
            return False
    return not (t.startswith(" ") or t.endswith(" ") or "  " in t)


def has_phone(t: str) -> bool:
    """Seven or more digits in a run where at most three phone separators sit between two digits."""
    digits, gap = 0, 0
    for ch in t:
        if ch.isdigit():
            digits, gap = digits + 1, 0
            if digits >= 7:
                return True
        elif ch in " ().+-\t" and digits:
            gap += 1
            if gap > 3:
                digits, gap = 0, 0
        else:
            digits, gap = 0, 0
    return False


def _tokens(t: str) -> list:
    return [w.strip(",;:!?()\"'") for w in t.split()]


def has_email(t: str) -> bool:
    for w in _tokens(t):
        user, at, dom = w.partition("@")
        if at and user and "." in dom.strip(".") and dom.split(".")[0]:
            return True
    return False


def has_link(t: str) -> bool:
    for w in _tokens(t):
        low = w.lower()
        if low.startswith(("http://", "https://", "www.")) or "://" in low:
            return True
        core = low.rstrip(".")
        if "." in core:
            last = core.rsplit(".", 1)[1]
            head = core.rsplit(".", 1)[0]
            if len(last) >= 2 and last.isalpha() and last.isascii() and head and \
                    all(ch.isascii() and (ch.isalnum() or ch in "-.") for ch in head):
                return True
    return False


def has_handle(t: str) -> bool:
    return any(w.startswith("@") and len(w) > 1 and (w[1].isascii() and (w[1].isalnum() or w[1] == "_"))
               for w in t.split())


# ---------------------------------------------------------------- word lists (built here, not copied from the agent)
_ACCENTS = str.maketrans("áéíóúüÁÉÍÓÚÜ", "aeiouuaeiouu")


def words_of(t: str) -> set:
    """Lower-cased runs of letters with the Spanish accents taken off."""
    spaced = "".join(ch if ch.isalpha() else " " for ch in t)
    return set(spaced.lower().translate(_ACCENTS).split())


def _ladder() -> set:
    small = "zero one two three four five six seven eight nine ten eleven twelve".split()
    teens = [p + "teen" for p in ("thir", "four", "fif", "six", "seven", "eigh", "nine")]
    tens = [p + "ty" for p in ("twen", "thir", "for", "fif", "six", "seven", "eigh", "nine")]
    nth = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
           "twelve": "twelfth", "zero": None}
    out = set(small + teens + tens + ["hundred", "thousand", "million", "hundredth"])
    for w in small + teens:
        if nth.get(w, w + "th"):
            out.add(nth.get(w, w + "th"))
    out |= {w[:-1] + "ieth" for w in tens}
    out |= {"half", "halves", "quarter", "quarters", "dozen", "dozens", "percent", "percentage", "dollar",
            "dollars", "cent", "cents"}
    es = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince "
          "treinta cuarenta cincuenta sesenta setenta ochenta noventa cien ciento cientos mil millon millones").split()
    es += ["dieci" + u for u in ("seis", "siete", "ocho", "nueve")]
    es += ["veinte", "veintiun"] + ["veinti" + u for u in ("uno", "dos", "tres", "cuatro", "cinco", "seis", "siete",
                                                           "ocho", "nueve")]
    out |= set(es) | {"primer", "tercer", "mitad", "medio", "media", "docena", "docenas", "porciento", "dolar",
                      "dolares", "centavo", "centavos"}
    for stem in ("primer segund tercer cuart quint sext septim setim octav noven decim undecim duodecim vigesim "
                 "trigesim cuadragesim quincuagesim sexagesim septuagesim octogesim nonagesim centesim").split():
        out |= {stem + "o", stem + "a", stem + "os", stem + "as"}
    return out


FIGURES = _ladder()
_DAYS_EN = ("mon", "tues", "wednes", "thurs", "fri", "satur", "sun")
CALENDAR = ({d + "day" for d in _DAYS_EN} | {d + "days" for d in _DAYS_EN} |
            set("january february march april may june july august september october november december".split()) |
            set("enero febrero marzo abril mayo junio julio agosto septiembre setiembre octubre noviembre "
                "diciembre lunes martes miercoles jueves viernes sabado sabados domingo domingos".split()))
DEALS = set("deal deals promotion promotions promotional promo promos discount discounts discounted sale sales "
            "special specials coupon coupons percent percentage off".split())
DEALS |= {"oferta", "ofertas", "promocion", "promociones", "promocional", "descuento", "descuentos", "rebaja",
          "rebajas", "rebajado", "rebajada", "especial", "especiales", "cupon", "cupones", "ciento", "porciento"}


def has_contact_class(t: str) -> bool:
    for left, mid, right in zip(t, t[1:], t[2:]):
        if mid == "." and left.isalnum() and right.isalnum():
            return True
    for a, b in zip(t, t[1:]):
        if {a, b} == {"-", "."}:
            return True
    return "@" in t or bool(words_of(t) & {"dot", "punto", "arroba"})


def hotel_deal(it: dict, b: dict) -> bool:
    if b["vertical"] != "hotel":
        return False
    shown = _texts(it)
    if it.get("cta") and it["cta"].get("url"):
        shown = shown + [it["cta"]["url"]]
    return any(words_of(t) & DEALS for t in shown)


def on_site(url, host: str) -> bool:
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    rest = url[len("https://"):]
    h = rest.split("/", 1)[0]
    if not h or any(not (ch.islower() or ch.isdigit() or ch in ".-") or not ch.isascii() for ch in h):
        return False
    if " " in rest:
        return False
    return h == host or h.endswith("." + host)


# ---------------------------------------------------------------- times as strings
def _plus_day(d: str) -> str:
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


def bounds(it: dict) -> tuple[str, str]:
    if it.get("start_time") is None and it["kind"] == "event":
        return it["start"] + "T00:00", _plus_day(it["end"]) + "T00:00"
    return f"{it['start']}T{it['start_time']}", f"{it['end']}T{it['end_time']}"


def _add_days(stamp: str, n: int) -> str:
    return (date.fromisoformat(stamp[:10]) + timedelta(days=n)).isoformat() + stamp[10:]


# ---------------------------------------------------------------- drafting
def money(disc: dict, lang: str) -> str:
    tail = " off" if lang == "en" else " de descuento"
    if "percent" in disc:
        return str(disc["percent"]) + "%" + tail
    dollars, cents = divmod(disc["amount_cents"], 100)
    return "$" + f"{dollars:,}" + ("" if cents == 0 else "." + str(cents).zfill(2)) + tail


def parts_of(it: dict, iid: str, lang: str) -> list:
    out = []
    if it.get("discount"):
        out.append([money(it["discount"], lang), iid + "#discount"])
    if it.get("details"):
        out += ([[". ", None]] if out else []) + [[it["details"], iid + "#details"]]
    return out


def _texts(it: dict) -> list:
    return [it[f] for f in ("title", "details", "terms") if it.get(f) is not None]


def _links(it: dict) -> list:
    out = []
    cta = it.get("cta")
    if cta and cta["type"] != "CALL":
        out.append(cta["url"])
    if it.get("redeem_url") is not None:
        out.append(it["redeem_url"])
    return out


def _same(it: dict) -> str:
    return json.dumps([it["kind"]] + [it.get(f) for f in ("title", "details", "discount", "start", "start_time",
                                                           "end", "end_time")], sort_keys=True)


RULES = (
    ("regulated_vertical", lambda it, b: b["vertical"] == "insurance_agency"),
    ("regulated_goods", lambda it, b: it["regulated"] != "none"),
    ("hotel_offer", lambda it, b: b["vertical"] == "hotel" and it["kind"] == "offer"),
    ("hotel_deal", hotel_deal),
    ("text_not_plain", lambda it, b: not all(plain(t) for t in _texts(it))),
    ("phone_in_text", lambda it, b: any(has_phone(t) for t in _texts(it))),
    ("email_in_text", lambda it, b: any(has_email(t) for t in _texts(it))),
    ("link_in_text", lambda it, b: any(has_link(t) for t in _texts(it))),
    ("handle_in_text", lambda it, b: any(has_handle(t) for t in _texts(it))),
    ("contact_in_text", lambda it, b: any(has_contact_class(t) for t in _texts(it))),
    ("number_in_text", lambda it, b: any(ch in "0123456789" for t in _texts(it) for ch in t) or
     any(words_of(t) & FIGURES for t in _texts(it))),
    ("date_in_text", lambda it, b: any(words_of(t) & CALENDAR for t in _texts(it))),
    ("offer_needs_title", lambda it, b: it["kind"] == "offer" and not it.get("title")),
    ("event_needs_title", lambda it, b: it["kind"] == "event" and not it.get("title")),
    ("update_needs_text", lambda it, b: it["kind"] == "update" and not it.get("details")),
    ("offer_needs_dates", lambda it, b: it["kind"] == "offer" and (it.get("start") is None or it.get("end") is None)),
    ("offer_needs_times", lambda it, b: it["kind"] == "offer" and
     (it.get("start_time") is None or it.get("end_time") is None)),
    ("event_needs_dates", lambda it, b: it["kind"] == "event" and (it.get("start") is None or it.get("end") is None)),
    ("event_times_partial", lambda it, b: it["kind"] == "event" and
     ((it.get("start_time") is None) ^ (it.get("end_time") is None))),
    ("window_inverted", lambda it, b: it["kind"] != "update" and bounds(it)[0] >= bounds(it)[1]),
    ("offer_expired", lambda it, b: it["kind"] == "offer" and bounds(it)[1] <= b["now"]),
    ("event_over", lambda it, b: it["kind"] == "event" and bounds(it)[1] <= b["now"]),
    ("offer_takes_no_button", lambda it, b: it["kind"] == "offer" and it.get("cta") is not None),
    ("call_takes_no_link", lambda it, b: bool(it.get("cta")) and it["cta"]["type"] == "CALL" and
     it["cta"]["url"] is not None),
    ("button_needs_link", lambda it, b: bool(it.get("cta")) and it["cta"]["type"] != "CALL" and
     it["cta"]["url"] is None),
    ("link_offsite", lambda it, b: any(not on_site(u, b["website"][len("https://"):-1]) for u in _links(it))),
    ("summary_too_long", lambda it, b: len("".join(p[0] for p in parts_of(it, it["id"], b["language"]))) > CAP),
)


def sign(b: dict, iid: str, d: dict) -> str:
    body = {k: d.get(k) for k in SIGNED}
    body.update(client_id=b["client_id"], item_id=iid, language=b["language"])
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def draft_of(b: dict, it: dict) -> dict:
    iid = it["id"]
    parts = parts_of(it, iid, b["language"])
    end = _add_days(b["now"], UPDATE_DAYS) if it["kind"] == "update" else bounds(it)[1]
    d = {"kind": it["kind"], "title": it.get("title"), "summary": "".join(p[0] for p in parts),
         "summary_parts": parts}
    for f in ("start", "start_time", "end", "end_time", "cta", "coupon_code", "terms", "redeem_url"):
        d[f] = it.get(f)
    d["window_start"], d["window_end"] = b["now"], end
    facts = {p[1] for p in parts if p[1]}
    facts |= {iid + "#" + f for f in ("title", "start", "start_time", "end", "end_time", "cta", "coupon_code", "terms",
                                      "redeem_url") if it.get(f) is not None}
    d["facts"] = sorted(facts)
    d["draft_sha256"] = sign(b, iid, d)
    return d


def derive(b: dict) -> tuple[list, list]:
    if b["pack"]["status"] != "ok":
        return [], []
    rows, seen, drafts = [], [], {}
    for it in b["pack"]["items"]:
        reason = next((name for name, test in RULES if test(it, b)), None)
        if reason is None and _same(it) in seen:
            reason = "duplicate_item"
        seen.append(_same(it))
        d = None if reason else draft_of(b, it)
        if d:
            drafts[it["id"]] = d
        rows.append({"item_id": it["id"], "outcome": "refused" if reason else "draft", "reason": reason, "draft": d})
    plans = []
    for req in b["schedule_requests"]:
        d, a, at = drafts.get(req["item_id"]), req["approval"], req["now"]
        if d is None:
            plans.append({"item_id": req["item_id"], "status": "refused", "reason": "no_draft",
                          "publish_from": None, "publish_until": None})
            continue
        if a is None:
            why = "approval_missing"
        elif a["approval_id"] in req["spent"]:
            why = "approval_reused"
        elif [a["client_id"], a["item_id"], a["draft_sha256"]] != [b["client_id"], req["item_id"], d["draft_sha256"]]:
            why = "approval_mismatch"
        elif a["decision"] != "approved":
            why = "not_approved"
        elif not plain(a["approver"]) or not any(ch.isalnum() for ch in a["approver"]):
            why = "approver_unnamed"
        elif at >= d["window_end"]:
            why = "window_passed"
        else:
            why = None
        plans.append({"item_id": req["item_id"], "status": "refused" if why else "planned", "reason": why,
                      "publish_from": None if why else max(at, d["window_start"]),
                      "publish_until": None if why else d["window_end"]})
    return rows, plans


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    errors: list[str] = []
    if sorted(s["client_id"] for s in subjects) != sorted(k["client_id"] for k in key) or \
            len({k["client_id"] for k in key}) != len(key):
        errors.append("L2: answer rows do not match the clients one to one")
    by_id = {k["client_id"]: k for k in key}
    for s in subjects:
        k = by_id.get(s["client_id"])
        if k is None:
            continue
        if set(k) != {"client_id", "run_refusal", "items", "schedules"} or not isinstance(k["items"], list) or \
                not isinstance(k["schedules"], list):
            errors.append(f"L2 {s['client_id']}: key row has the wrong shape")
            continue
        down = s["pack"]["status"] != "ok"
        if common.differs(k["run_refusal"], "pack_unavailable" if down else None):
            errors.append(f"L2 {s['client_id']}: run refusal {k['run_refusal']!r}")
        rows, plans = derive(s)
        for name, got, want, labels in (("item", k["items"], rows, CASES), ("schedule", k["schedules"], plans,
                                                                            SCHEDULE_CASES)):
            if len(got) != len(want) or any(not isinstance(r, dict) for r in got):
                errors.append(f"L2 {s['client_id']}: key lists other {name}s")
                continue
            for g, w in zip(got, want):
                if g.get("case") not in labels:
                    errors.append(f"L2 {s['client_id']} {g.get('item_id')}: unknown {name} case label")
                stripped = {f: v for f, v in g.items() if f != "case"}
                if common.differs(stripped, w):
                    errors.append(f"L2 {s['client_id']} {w['item_id']}: {name} key {stripped} differs from {w}")
    return errors
