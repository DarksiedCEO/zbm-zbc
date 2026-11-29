"""Independent re-derivation of the DM responsiveness set's answers (RR-S6), from each record alone.

Written apart from the generator and the agent: its own UTC-to-local conversion (the DST Sundays found by walking
the calendar), its own local-to-UTC inverse (it tries every whole-hour offset and keeps the ones that convert back),
its own slot finder (one sweep over every window and opening boundary of the horizon, rather than per window
instance), and its own reading of the send records and threads. Only ``common`` is shared.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from datetime import date, datetime, timedelta

from . import common

STANDARD = {"America/Los_Angeles": -8, "America/Denver": -7, "America/Phoenix": -7, "America/Chicago": -6,
            "America/New_York": -5}
NO_DST = {"America/Phoenix"}
ORDER = ("instagram_dm", "facebook_message")
ACCOUNT = {"instagram_dm": "zbm_media_ig", "facebook_message": "zbm_media_fb"}
WEEK = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MACHINE = {"business_auto_reply", "business_away_message", "meta_instant_reply", "meta_faq"}
TAGS = {"en": "(ZBM responsiveness test - ref {})", "es": "(prueba de respuesta de ZBM - ref {})"}
ASKS = {
    ("med_spa", "en"): ("Hi! Do you have any openings next week for a consultation? I'd like to ask about pricing.",
                        "Hello, are you taking new clients for facials this month?"),
    ("med_spa", "es"): ("Hola, ¿tienen citas disponibles la próxima semana para una consulta? Quisiera saber los "
                        "precios.", "Hola, ¿están aceptando clientes nuevos para faciales este mes?"),
    ("dental", "en"): ("Hi, are you accepting new patients? I'd like to book a cleaning.",
                       "Hello, do you have an opening this week for a checkup?"),
    ("dental", "es"): ("Hola, ¿aceptan pacientes nuevos? Quisiera hacer una cita para una limpieza.",
                       "Hola, ¿tienen una cita disponible esta semana para una revisión?"),
    ("personal_injury_law", "en"): ("Hi, I was in a car accident last month. Do you offer free consultations?",
                                    "Hello, can someone tell me how a case review works with your office?"),
    ("personal_injury_law", "es"): ("Hola, tuve un accidente de auto el mes pasado. ¿Ofrecen consultas gratis?",
                                    "Hola, ¿alguien me puede explicar cómo funciona una revisión de caso con "
                                    "ustedes?"),
    ("hvac", "en"): ("Hi, my AC is blowing warm air. Can someone come out this week?",
                     "Hello, do you do furnace tune-ups, and how soon can you schedule one?"),
    ("hvac", "es"): ("Hola, mi aire acondicionado echa aire caliente. ¿Pueden venir esta semana?",
                     "Hola, ¿hacen mantenimiento de calefacción y cuándo pueden venir?"),
    ("plumbing", "en"): ("Hi, my kitchen sink is draining really slowly. Can you send someone this week?",
                         "Hello, do you install water heaters, and could I get a quote?"),
    ("plumbing", "es"): ("Hola, el fregadero de mi cocina drena muy lento. ¿Pueden mandar a alguien esta semana?",
                         "Hola, ¿instalan calentadores de agua y me pueden dar un presupuesto?"),
    ("auto_dealer_service", "en"): ("Hi, can I book an oil change and tire rotation for this week?",
                                    "Hello, my check engine light came on. When is your next service opening?"),
    ("auto_dealer_service", "es"): ("Hola, ¿puedo hacer una cita para cambio de aceite y rotación de llantas "
                                    "esta semana?",
                                    "Hola, se prendió la luz de revisar motor. ¿Cuándo tienen una cita de servicio?"),
    ("restaurant", "en"): ("Hi, do you take reservations for a party of six this Saturday?",
                           "Hello, do you cater small office lunches?"),
    ("restaurant", "es"): ("Hola, ¿aceptan reservaciones para seis personas este sábado?",
                           "Hola, ¿hacen servicio de comida para almuerzos de oficina pequeños?"),
    ("insurance_agency", "en"): ("Hi, I'm looking for a quote on auto insurance. Can someone help me?",
                                 "Hello, do you offer renters insurance, and what do you need from me for a quote?"),
    ("insurance_agency", "es"): ("Hola, busco una cotización de seguro de auto. ¿Alguien me puede ayudar?",
                                 "Hola, ¿ofrecen seguro para inquilinos y qué necesitan para una cotización?"),
}
TOLERANCE = timedelta(minutes=15)
WINDOW_24H = timedelta(hours=24)
SKEW_LIMIT = 300
ZERO = datetime(2000, 1, 1)

_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", re.ASCII)


def _same(text: str) -> str:
    """How two business texts are compared to recognise an automated one: NFKC, casefolded, and only what Python
    calls alphanumeric kept, less the Hangul fillers (named "... FILLER"; default-ignorable, yet letters)."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in folded if c.isalnum() and not (unicodedata.name(c, "").startswith("HANGUL")
                                                             and unicodedata.name(c, "").endswith("FILLER")))


def _t(text: str) -> datetime:
    if type(text) is not str or not _STAMP.fullmatch(text):
        raise ValueError(f"not a UTC instant: {text!r}")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")


def _z(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


@functools.lru_cache(maxsize=None)
def _sundays(year: int, month: int) -> tuple[date, ...]:
    d, out = date(year, month, 1), []
    while d.month == month:
        if d.weekday() == 6:
            out.append(d)
        d += timedelta(days=1)
    return tuple(out)


def _local(utc: datetime, zone: str) -> datetime:
    std = STANDARD[zone]
    if zone in NO_DST:
        return utc + timedelta(hours=std)
    begin = datetime.combine(_sundays(utc.year, 3)[1], datetime.min.time()) + timedelta(hours=2 - std)
    finish = datetime.combine(_sundays(utc.year, 11)[0], datetime.min.time()) + timedelta(hours=2 - (std + 1))
    return utc + timedelta(hours=std + (1 if begin <= utc < finish else 0))


def _inverse(local: datetime, zone: str):
    hits = {local - timedelta(hours=h) for h in range(-12, -2) if _local(local - timedelta(hours=h), zone) == local}
    return hits.pop() if len(hits) == 1 else None


def _m(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:])


def _open(rec: dict, local: datetime) -> bool:
    h = rec["business_hours"][WEEK[local.weekday()]]
    sec = (local - local.replace(hour=0, minute=0, second=0)).seconds
    return h is not None and _m(h[0]) * 60 <= sec < _m(h[1]) * 60


def _gates(rec: dict) -> list[str]:
    c, now = rec["consent"], _t(rec["planned_at"])
    bad_zone = rec["time_zone"] not in STANDARD
    if c is None:
        return ["consent_missing"] + (["time_zone_unsupported"] if bad_zone else [])
    out = []
    if c["recorded_at"] is None:
        out.append("consent_missing")
    if c["business_id"] != rec["business_id"]:
        out.append("consent_other_business")
    if c["recorded_at"] is not None and _t(c["recorded_at"]) > now:
        out.append("consent_not_yet_recorded")
    if c.get("expires_at") and not _t(c["expires_at"]) > now:
        out.append("consent_expired")
    if c.get("revoked_at") and not _t(c["revoked_at"]) > now:
        out.append("consent_revoked")
    if bad_zone:
        out.append("time_zone_unsupported")
    if not [ch for ch in ORDER if ch in c["channels"] and rec["handles"][ch]]:
        out.append("no_consented_channel")
    if not c["windows_local"]:
        out.append("consent_windows_empty")
    if c["max_tests"] <= c["used_tests"]:
        out.append("test_limit_reached")
    return out


def _slots(rec: dict) -> list[tuple]:
    """One sweep over every boundary of the horizon: each elementary interval is tagged with the window instance it
    belongs to and whether the business is open, and runs with the same tag are merged into pieces."""
    c, zone, now = rec["consent"], rec["time_zone"], _t(rec["planned_at"])
    first = _local(now, zone).date()
    span = rec["request"]["horizon_days"]
    day0 = (first - ZERO.date()).days * 1440
    instances = []                                  # (start, end, tag) in absolute local minutes
    for d in range(span):
        for w in sorted(c["windows_local"], key=lambda w: _m(w[0])):
            a, b = _m(w[0]), _m(w[1])
            lo = day0 + d * 1440 + a
            instances.append((lo, lo + (b - a if a < b else 1440 - a + b), (d, w[0])))
    marks = set()
    for lo, hi, _tag in instances:
        marks |= {lo, hi}
    for d in range(span + 1):
        h = rec["business_hours"][WEEK[(first + timedelta(days=d)).weekday()]]
        if h:
            marks |= {day0 + d * 1440 + _m(h[0]), day0 + d * 1440 + _m(h[1])}
    marks = sorted(marks)
    runs = []                                       # [start, end, tag, open]
    for lo, hi in zip(marks, marks[1:]):
        owner = next((tag for a, b, tag in instances if a <= lo < b), None)
        if owner is None:
            continue
        is_open = _open(rec, ZERO + timedelta(minutes=lo))
        if runs and runs[-1][1] == lo and runs[-1][2] == owner and runs[-1][3] == is_open:
            runs[-1][1] = hi
        else:
            runs.append([lo, hi, owner, is_open])
    out = []
    for lo, hi, _owner, is_open in runs:
        if hi - lo <= 15:
            continue
        local = ZERO + timedelta(minutes=lo + (hi - lo - 15) // 2)
        u, u2 = _inverse(local, zone), _inverse(local + TOLERANCE, zone)
        if u is None or u2 is None or u2 - u != TOLERANCE:
            continue
        if u < now or _t(c["recorded_at"]) >= u:
            continue
        stop = [_t(c[f]) for f in ("expires_at", "revoked_at") if c.get(f)]
        if any(u + TOLERANCE + WINDOW_24H >= x for x in stop):
            continue
        out.append((u, local, "business_hours" if is_open else "after_hours"))
    return sorted(out)


def plan(rec: dict) -> dict:
    gates = _gates(rec)
    c = rec["consent"]
    cid = c["consent_id"] if c else None
    if gates:
        return {"consent_id": cid, "refusals": gates, "tests": [], "capped_by_limit": 0, "unplaced_no_slot": 0}
    left = c["max_tests"] - c["used_tests"]
    want = min(rec["request"]["tests"], left)
    chans = [ch for ch in ORDER if ch in c["channels"] and rec["handles"][ch]]
    pool = _slots(rec)
    tests, taken_days, prev, on_channel = [], set(), None, {}
    for k in range(want):
        ch = chans[k % len(chans)]
        order = ("business_hours", "after_hours") if k % 2 == 0 else ("after_hours", "business_hours")
        allowed = [p for p in pool if (prev is None or p[0] > prev) and p[1].date() not in taken_days
                   and (ch not in on_channel or p[0] - on_channel[ch] >= 2 * WINDOW_24H + TOLERANCE)]
        ranked = [p for kind in order for p in allowed if p[2] == kind]
        if not ranked:
            break
        u, local, kind = ranked[0]
        prev, on_channel[ch] = u, u
        taken_days.add(local.date())
        ref = "T-%04d" % (c["used_tests"] + k + 1)
        text = ASKS[(rec["vertical"], rec["language"])][k % 2] + " " + TAGS[rec["language"]].format(ref)
        tests.append({"ref": ref, "channel": ch, "sender": ACCOUNT[ch], "to": rec["handles"][ch], "at": _z(u),
                      "send_by": _z(u + TOLERANCE), "local_time": local.strftime("%Y-%m-%dT%H:%M"), "kind": kind,
                      "text": text})
    return {"consent_id": cid, "refusals": [], "tests": tests, "capped_by_limit": rec["request"]["tests"] - want,
            "unplaced_no_slot": want - len(tests)}


def _blank(test: dict, status: str, reason: str) -> dict:
    return {"ref": test["ref"], "channel": test["channel"], "status": status, "reason": reason, "outcome": None,
            "first_human_reply_seconds": None, "first_human_reply_minutes": None, "within_24h": None,
            "reply_in_business_hours": None, "auto_reply_seen": None, "sent_at": None, "sent_in_business_hours": None,
            "clock_skew_seconds": None, "finding": None}


def _inside_consent(rec: dict, at: datetime) -> bool:
    c = rec["consent"]
    loc = _local(at, rec["time_zone"])
    sec = (loc - loc.replace(hour=0, minute=0, second=0)).seconds
    windowed = any((_m(a) * 60 <= sec < _m(b) * 60) if _m(a) < _m(b) else not (_m(b) * 60 <= sec < _m(a) * 60)
                   for a, b in c["windows_local"])
    ended = any(c.get(f) and at >= _t(c[f]) for f in ("expires_at", "revoked_at"))
    return windowed and _t(c["recorded_at"]) < at and not ended


def _score(rec: dict, test: dict, logs: list, thread: dict | None, sane: bool, owned: dict, canned: set) -> dict:
    ch = test["channel"]
    if len(logs) >= 2:
        return _blank(test, "void", "duplicate_record")
    if len(logs) == 0:
        return _blank(test, "incomplete", "record_missing")
    log = logs[0]
    if log["channel"] != ch:
        return _blank(test, "void", "channel_mismatch")
    if log["sent_text"] != test["text"]:
        return _blank(test, "void", "text_mismatch")
    if thread is None:
        return _blank(test, "incomplete", "thread_missing")
    if not sane:
        return _blank(test, "incomplete", "thread_unreadable")
    hits = owned.get(test["ref"], [])
    exact = [n for n, kind in hits if kind == "exact"]
    if not exact:
        return _blank(test, "void" if hits else "incomplete", "thread_text_mismatch" if hits else "outbound_missing")
    if len(hits) > 1:
        return _blank(test, "void", "duplicate_send")
    n = exact[0]
    out = thread["messages"][n]
    if out["edited"]:
        return _blank(test, "void", "message_edited")
    if out["sender"] != ACCOUNT[ch]:
        return _blank(test, "void", "sender_not_zbm")
    at = _t(out["at"])
    skew = int((_t(log["sent_at"]) - at).total_seconds())
    if abs(skew) > SKEW_LIMIT:
        return _blank(test, "void", "clock_skew_too_large")
    if not _t(test["at"]) <= at <= _t(test["send_by"]):
        return _blank(test, "void", "sent_off_schedule")
    if not _inside_consent(rec, at):
        return _blank(test, "void", "sent_outside_consent")
    msgs = thread["messages"]
    c = rec["consent"]
    later = msgs[n + 1:]
    hard = [_t(thread["exported_at"])] + [_t(c[f]) for f in ("expires_at", "revoked_at") if c.get(f)]
    nxt = [_t(m["at"]) for m in later if m["role"] == "zbm"][:1]
    stop = min(hard + nxt)
    edge = min(hard)
    me = rec["handles"][ch]

    def machine(m: dict) -> bool:                 # plainly automated: an automated label, the business, known text
        return m["role"] in MACHINE and m["sender"] == me and _same(m["text"]) in canned

    saw_machine = False
    reply = None
    for m in later:
        if _t(m["at"]) >= stop:
            continue
        if m["role"] == "unlabeled":
            return _blank(test, "needs_review", "unlabeled_message")
        if m["sender"] != me:
            return _blank(test, "needs_review", "unknown_sender")
        if m["role"] in MACHINE:
            saw_machine = True
        elif _same(m["text"]) in canned:
            return _blank(test, "needs_review", "label_conflict")
        else:
            reply = m
            break
    if any(msgs[k]["role"] == "zbm" for k in range(n)):
        # not the first ZBM message on its thread: read above for review only, never scored (a reply or not)
        return _blank(test, "unmeasured", "later_test_on_thread")
    base = dict(_blank(test, "scored", None), sent_at=out["at"],
                sent_in_business_hours=_open(rec, _local(at, rec["time_zone"])), clock_skew_seconds=skew,
                auto_reply_seen=saw_machine)
    if reply is not None:
        # anything not from ZBM in the hour before ours: whose reply is it?
        if any(msgs[k]["role"] != "zbm" and at - _t(msgs[k]["at"]) <= timedelta(hours=1) for k in range(n)):
            return _blank(test, "unmeasured", "reply_attribution_ambiguous")
        secs = int((_t(reply["at"]) - at).total_seconds())
        late = secs > 86400
        return dict(base, outcome="human_reply", first_human_reply_seconds=secs, first_human_reply_minutes=secs // 60,
                    within_24h=not late, reply_in_business_hours=_open(rec, _local(_t(reply["at"]),
                                                                                  rec["time_zone"])),
                    finding="dm_slow" if late else None)
    # after the next ZBM message, before the export end and consent's end: anything that is not ZBM and not plainly
    # automated may be this test's answer, so its silence is not measured
    if any(m["role"] != "zbm" and not machine(m) and stop <= _t(m["at"]) < edge for m in later):
        return _blank(test, "unmeasured", "reply_attribution_ambiguous")
    if not stop - at > WINDOW_24H:
        return _blank(test, "unmeasured", "observation_too_short")
    return dict(base, outcome="no_human_reply", within_24h=False,
                finding="dm_auto_reply_only" if saw_machine else "dm_never")


def derive(rec: dict) -> dict:
    p = plan(rec)
    threads = {t["channel"]: t for t in rec["threads"]}
    flags = []
    if p["refusals"]:
        flags += [{"item": "record:" + r["ref"], "reason": "unconsented_record"} for r in rec["records"]]
        flags += [{"item": f"message:{ch}:{n}", "reason": "unconsented_message"}
                  for ch, t in threads.items() for n, m in enumerate(t["messages"]) if m["role"] == "zbm"]
        return {"business_id": rec["business_id"], "plan": p, "results": [],
                "violations": sorted(flags, key=lambda v: (v["item"], v["reason"]))}
    sane = {}
    for ch, t in threads.items():
        stamps = [_t(m["at"]) for m in t["messages"]]
        sane[ch] = stamps == sorted(stamps) and all(x <= _t(t["exported_at"]) for x in stamps)
    owned: dict = {}
    for ch, t in threads.items():
        if not sane[ch]:
            continue
        mine = [x for x in p["tests"] if x["channel"] == ch]
        for n, m in enumerate(t["messages"]):
            if m["role"] != "zbm":
                continue
            claims = [(x["ref"], "exact" if m["text"] == x["text"] else "near") for x in mine
                      if m["text"] == x["text"] or x["ref"] in m["text"]]
            for ref, kind in claims:
                owned.setdefault(ref, []).append((n, kind))
            if not claims:
                flags.append({"item": f"message:{ch}:{n}", "reason": "unplanned_message"})
    refs = {x["ref"] for x in p["tests"]}
    canned = ({_same(x) for x in rec["automated_texts"]} | {_same(m["text"]) for t in threads.values()
                                                            for m in t["messages"] if m["role"] in MACHINE}) - {""}
    flags += [{"item": "record:" + r["ref"], "reason": "unplanned_record"} for r in rec["records"]
              if r["ref"] not in refs]
    for ch, t in threads.items():                  # every message a person has to read, on a readable thread
        if not sane[ch]:
            continue
        for n, m in enumerate(t["messages"]):
            if m["role"] == "zbm":
                continue
            if m["role"] == "unlabeled":
                why = "unlabeled_message"
            elif m["sender"] != rec["handles"][ch]:
                why = "unknown_sender"
            elif m["role"] == "business_human" and _same(m["text"]) in canned:
                why = "label_conflict"
            else:
                continue
            flags.append({"item": f"message:{ch}:{n}", "reason": why})
    results = [_score(rec, x, [r for r in rec["records"] if r["ref"] == x["ref"]], threads.get(x["channel"]),
                      sane.get(x["channel"], False), owned, canned) for x in p["tests"]]
    return {"business_id": rec["business_id"], "plan": p, "results": results,
            "violations": sorted(flags, key=lambda v: (v["item"], v["reason"]))}


def check(records: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by = {k["business_id"]: k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(r["business_id"] for r in records):
        errors.append("answer rows do not match the records one to one")
    for rec in records:
        want = derive(rec)
        got = by.get(rec["business_id"])
        if common.differs(got, want):
            errors.append(f"{rec['business_id']}: key {got} vs derived {want}")
    return errors
