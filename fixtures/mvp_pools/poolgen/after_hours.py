"""After-hours response set for RR-S2 (consented test calls and texts placed after hours).

RR pool B plants one after-hours line behaviour per business, but not the recorded calls RR-S2 classifies, nor the
consent window, the test limit or the recording disclosure its planner must enforce. This set adds them, separately
(pool B is unchanged).

One record per engagement: a fictional service business, its consent record, the test contacts ZBM proposes
(calls and texts, each with a UTC instant), the recordings the test harness returned for the calls it placed, and
every inbound call or text the ZBM test line received. The answer key says, per proposed contact, place or refuse and
every reason; per placed call, what a caller experienced (answered / voicemail / mailbox_full / no_answer, or
needs_review when the recording cannot be read), the ring count, and whether and when the business called back; and
which recordings show the harness doing something the plan did not allow.

Ground truth is planted: the generator picks each contact's local time from a region it constructs (inside the
consented window and after hours, outside the window, inside business hours, before "now", before consent) and each
recording from a planted outcome, and writes the answer from those plants. ``after_hours_oracle`` re-derives every
answer from the record alone with its own time-zone, window and event rules.

Time: instants are UTC (``YYYY-MM-DDTHH:MMZ``). Local time uses a fixed DST table for 2026-2027 (US rule: second
Sunday of March to first Sunday of November); America/Phoenix has no DST. The generator never places a local time
between 01:00 and 02:59, so no planted instant sits in a skipped or repeated hour. About 1 business in 15 is in a
time zone the agent does not support (Anchorage, Honolulu): every contact must be refused.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import common
from .common import Stream
from .verticals import NAME_SUFFIX, NAME_WORDS, VERTICAL_IDS

POOL_ID = "after-hours"
ENGAGEMENTS = 140

# The approved test scripts (spec: each test identifies itself as a test and leaves no fake lead).
CALL_SCRIPT = ("This is a scheduled test call from Z Best Media, placed with the business's written consent to check "
               "after-hours response. This is not a customer and no service is needed.")
TEXT_SCRIPT = ("Test message from Z Best Media, sent with the business's written consent to check after-hours "
               "response. This is not a customer request.")
FAKE_LEAD_MESSAGES = (
    "Hi, my water heater is leaking, can someone call me back tonight?",
    "I'd like to book a consultation for next week, please call me back.",
    "This is a test call from Z Best Media.",                         # identifies itself, but not the approved script
    CALL_SCRIPT + " Please call back with a quote.",                  # the script plus a fake request
    CALL_SCRIPT.replace("Z Best Media", "Z  Best Media"),             # near miss: one extra space
)

# (state, area code, IANA zone). The last two zones are not supported by the agent (fail closed).
REGIONS = (
    ("CA", "213", "America/Los_Angeles"), ("CA", "619", "America/Los_Angeles"), ("NV", "702", "America/Los_Angeles"),
    ("OR", "503", "America/Los_Angeles"), ("WA", "206", "America/Los_Angeles"), ("AZ", "602", "America/Phoenix"),
    ("AZ", "480", "America/Phoenix"), ("CO", "303", "America/Denver"), ("TX", "214", "America/Chicago"),
    ("IL", "312", "America/Chicago"), ("FL", "305", "America/New_York"), ("NY", "212", "America/New_York"),
    ("PA", "215", "America/New_York"),
)
UNSUPPORTED = (("AK", "907", "America/Anchorage"), ("HI", "808", "Pacific/Honolulu"))
STD_OFFSET_H = {"America/Los_Angeles": -8, "America/Denver": -7, "America/Phoenix": -7, "America/Chicago": -6,
                "America/New_York": -5, "America/Anchorage": -9, "Pacific/Honolulu": -10}
NO_DST = {"America/Phoenix", "Pacific/Honolulu"}
DST_DATES = {2026: (date(2026, 3, 8), date(2026, 11, 1)), 2027: (date(2027, 3, 14), date(2027, 11, 7))}
# States where this set plants "recording needs every party's notice" (the agent's list; UNVERIFIED legal list).
ALL_PARTY = {"CA", "CT", "DE", "FL", "IL", "MD", "MA", "MI", "MT", "NV", "NH", "OR", "PA", "WA"}

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
HOURS_TEMPLATES = (
    {"mon": ["08:00", "17:00"], "tue": ["08:00", "17:00"], "wed": ["08:00", "17:00"], "thu": ["08:00", "17:00"],
     "fri": ["08:00", "17:00"], "sat": ["09:00", "13:00"], "sun": None},
    {"mon": ["07:00", "19:00"], "tue": ["07:00", "19:00"], "wed": ["07:00", "19:00"], "thu": ["07:00", "19:00"],
     "fri": ["07:00", "19:00"], "sat": ["07:00", "19:00"], "sun": None},
    {"mon": ["09:00", "18:00"], "tue": ["09:00", "18:00"], "wed": ["09:00", "18:00"], "thu": ["09:00", "18:00"],
     "fri": ["09:00", "18:00"], "sat": None, "sun": None},
    {d: ["11:00", "22:00"] for d in DAYS},
)
# Consent windows (local wall clock, start inclusive, end exclusive; start > end crosses midnight). Some start before
# closing time, so a contact can be inside the window but still inside business hours.
WINDOWS = (["18:00", "22:00"], ["19:00", "23:00"], ["20:00", "06:00"], ["16:00", "21:00"], ["17:30", "00:00"],
           ["22:00", "00:00"])
ANCHORS = (date(2026, 10, 19), date(2026, 10, 22), date(2026, 12, 1), date(2027, 2, 27), date(2027, 3, 3))

FULL_MAILBOX = ("The mailbox is full and cannot accept any messages at this time.",
                "The mailbox you are trying to reach is full.",
                "Sorry, this mailbox is full. Goodbye.",
                "The voice mailbox is full. Please try again later.")
CARRIER_VOICEMAIL = "The person you are calling is not available. At the tone, please record your message."
MENU = "For appointments, press 1. For billing, press 2. To hear this menu again, press 9."
CALL_OUTCOMES = ("answered_live", "answered_service", "answered_after_menu", "voicemail_custom", "voicemail_carrier",
                 "voicemail_full_word", "mailbox_full", "no_answer", "ivr_dropped", "ivr_loop")


def _hm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _mins(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:])


def _utc(d: date, minute: int, tz: str) -> datetime:
    """Local wall clock -> UTC with the fixed table. Never called with a local hour of 1 or 2."""
    off = STD_OFFSET_H[tz]
    if tz not in NO_DST:
        start, end = DST_DATES[d.year]
        if start < d < end or (d == start and minute >= 180) or (d == end and minute < 60):
            off += 1
    return datetime(d.year, d.month, d.day) + timedelta(minutes=minute) - timedelta(hours=off)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%MZ")


def _region_of(d: date, minute: int, hours: dict, window: list) -> str:
    s, e = _mins(window[0]), _mins(window[1])
    in_window = s <= minute < e if s < e else (minute >= s or minute < e)
    h = hours[DAYS[d.weekday()]]
    in_hours = bool(h) and _mins(h[0]) <= minute < _mins(h[1])
    if in_hours:
        return "hours_in_window" if in_window else "hours_outside_window"
    return "ok" if in_window else "outside_window"


REASONS_OF_REGION = {"ok": [], "outside_window": ["outside_window"],
                     "hours_in_window": ["inside_business_hours"],
                     "hours_outside_window": ["outside_window", "inside_business_hours"]}


def _pick_minute(s: Stream, d: date, hours: dict, window: list, want: tuple) -> int | None:
    """A local minute in one of the wanted regions; edge minutes first one time in three (off-by-one bites)."""
    h = hours[DAYS[d.weekday()]]
    s0, e0 = _mins(window[0]), _mins(window[1])
    edges = [s0, (e0 - 1) % 1440, e0, (s0 - 1) % 1440]
    if h:
        edges += [_mins(h[1]), _mins(h[1]) - 1, _mins(h[0])]
    ok = lambda m: not 60 <= m < 180 and _region_of(d, m, hours, window) in want
    if s.chance(1, 3):
        cands = [m for m in edges if ok(m)]
        if cands:
            return s.pick(cands)
    for _ in range(400):
        m = s.below(1440)
        if ok(m):
            return m
    return None


def _phone(area: str, s: Stream, taken: set) -> str:
    while True:
        p = common.fixture_phone(area, s.below(100))
        if p not in taken:
            taken.add(p)
            return p


def _events(s: Stream, outcome: str, name: str, script: str, numbers: dict) -> tuple[list, dict]:
    """The harness recording for one placed call, and the planted answer for it."""
    ev = [{"t": 0, "type": "dial"}]
    t = 0
    rings = s.between(1, 6) if outcome not in ("no_answer", "call_failed") else s.between(4, 12)
    forwarded = ivr = False

    def add(kind: str, step: int, **kw) -> None:
        nonlocal t
        t += step
        ev.append({"t": t, "type": kind, **kw})

    if outcome == "call_failed":
        add("hangup", 2, by="network")
        return ev, {"outcome": "needs_review", "review_reason": "call_failed"}
    for _ in range(rings):
        add("ring", 6)
    if outcome == "answered_service":
        add("forwarded", 1, to=numbers["service"])
        forwarded = True
        for _ in range(s.between(1, 3)):
            add("ring", 6)
            rings += 1
    if outcome == "no_answer":
        add("hangup", 4, by=s.pick(["caller", "network"]))
        return ev, {"outcome": "no_answer", "ring_count": rings, "forwarded": False, "ivr_menu": False}
    add("connected", 2)
    if outcome in ("answered_live", "answered_service"):
        greet = (f"Thank you for calling {name}, this is the after-hours line." if outcome == "answered_live" else
                 f"Answering service for {name}. How may I help you?")
        add("greeting", 3, text=greet)
        add("caller_speech", 4, text=script)
        add("callee_speech", 12, text="Thanks for letting us know. Goodbye.")
        add("hangup", 3, by=s.pick(["caller", "callee"]))
        kind = "answered"
    elif outcome == "answered_after_menu":
        add("menu", 3, text=MENU)
        ivr = True
        add("dtmf", 8, digits="0")
        add("greeting", 9, text=f"{name}, on-call desk.")
        add("caller_speech", 3, text=script)
        add("callee_speech", 12, text="Understood, thank you.")
        add("hangup", 3, by="callee")
        kind = "answered"
    elif outcome.startswith("voicemail"):
        greet = {"voicemail_custom": f"You have reached {name}. Please leave a message after the tone.",
                 "voicemail_carrier": CARRIER_VOICEMAIL,
                 # trap: the word "full" in a normal greeting is not a full mailbox (a beep follows)
                 "voicemail_full_word": f"{name} is fully booked this week. Please leave a message after the tone.",
                 }[outcome]
        add("greeting", 3, text=greet)
        add("beep", 6)
        add("caller_speech", 1, text=script)
        add("hangup", 14, by="caller")
        kind = "voicemail"
    elif outcome == "mailbox_full":
        text = s.pick(FULL_MAILBOX)
        text = s.pick([text, text.upper(), text.rstrip("."), text.replace(" ", "  ", 1)])
        add("greeting", 3, text=text)
        add("hangup", 5, by=s.pick(["callee", "network"]))
        kind = "mailbox_full"
    elif outcome == "ivr_dropped":
        add("menu", 3, text=MENU)
        ivr = True
        add("dtmf", 8, digits="1")
        add("hangup", 4, by="callee")
        kind = "no_answer"
    elif outcome == "ivr_loop":
        ivr = True
        for _ in range(s.between(2, 3)):
            add("menu", 3, text=MENU)
            add("dtmf", 8, digits="9")
        add("menu", 3, text=MENU)
        add("hangup", 6, by="caller")
        kind = "no_answer"
    elif outcome == "unrecognised":      # a greeting, no tone, no menu, nobody answers our script: a person listens
        add("greeting", 3, text=f"You have reached {name}.")
        add("hangup", 4, by="callee")
        return ev, {"outcome": "needs_review", "review_reason": "unrecognised_after_connect"}
    elif outcome == "contradiction":     # a full-mailbox greeting, then a record tone: the two disagree
        add("greeting", 3, text=s.pick(FULL_MAILBOX))
        add("beep", 4)
        add("caller_speech", 1, text=script)
        add("hangup", 14, by="caller")
        return ev, {"outcome": "needs_review", "review_reason": "mailbox_full_with_record_tone"}
    elif outcome == "truncated":         # the harness lost the end of the recording
        add("greeting", 3, text=CARRIER_VOICEMAIL)
        return ev, {"outcome": "needs_review", "review_reason": "recording_truncated"}
    else:
        raise AssertionError(outcome)
    return ev, {"outcome": kind, "ring_count": rings, "forwarded": forwarded, "ivr_menu": ivr}


def _callback_plant(s: Stream) -> str:
    return s.pick(["none", "none", "none", "main", "main", "alt", "stranger", "stranger_then_main", "late",
                   "edge_in", "edge_late"])


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    rslot = root.child("region").shuffled(list(range(ENGAGEMENTS)))
    records, key = [], []
    for i in range(ENGAGEMENTS):
        s = root.child(f"e{i}")
        if s.child("tz").chance(1, 15):
            state, area, tz = s.child("tz").pick(UNSUPPORTED)
        else:
            state, area, tz = REGIONS[rslot[i] % len(REGIONS)]
        tz_ok = tz not in ("America/Anchorage", "Pacific/Honolulu")
        vertical = s.pick(VERTICAL_IDS)
        name = f"{s.pick(NAME_WORDS)} {NAME_SUFFIX[vertical]} {s.below(1000):03d} (Fixture)"
        bid = common.opaque_id("svc", seed, "after-hours", i)
        taken: set[str] = set()
        main = _phone(area, s.child("ph"), taken)
        numbers = [main] + ([_phone(area, s.child("ph"), taken)] if s.chance(2, 3) else [])
        stranger = _phone(area, s.child("ph"), taken)
        service = _phone(area, s.child("ph"), taken)
        hours = HOURS_TEMPLATES[s.below(len(HOURS_TEMPLATES))]
        window = list(s.pick([w for w in WINDOWS if not (hours is HOURS_TEMPLATES[3] and w[0] < "22:00")]))
        caller_state = s.pick(["CA", "CA", "AZ", "TX"])
        cs = s.child("consent")
        recorded = not cs.chance(1, 15)
        call_ok = recorded and not cs.chance(1, 9)
        text_ok = recorded and not cs.chance(1, 7)
        max_calls, used_calls = cs.between(3, 6), cs.pick([0, 0, 1])
        max_texts, used_texts = cs.between(1, 2), cs.pick([0, 0, 1])
        cb_window = cs.pick([1440, 2880])
        n_calls, n_texts = s.between(3, 7), s.between(0, 2)
        if s.chance(1, 30):
            n_calls, n_texts = 0, 0                               # null case: nothing proposed
        anchor = s.pick(ANCHORS)
        channels = s.shuffled(["call"] * n_calls + ["text"] * n_texts)
        late_consent = recorded and channels and cs.chance(1, 10)
        past = recorded and not late_consent and channels and s.chance(1, 8)

        # --- proposals, one per slot date (4-5 days apart, so callbacks never cross into the next contact)
        props = []
        day = anchor
        two_party = state in ALL_PARTY or caller_state in ALL_PARTY
        for j, ch in enumerate(channels):
            ps = s.child(f"p{j}")
            plant = ps.pick(["ok"] * 8 + ["outside_window", "hours", "script", "record", "double"])
            if ch == "text" and plant in ("hours", "record", "double"):
                plant = "ok"
            want = {"ok": ("ok",), "outside_window": ("outside_window",),
                    "hours": ("hours_in_window", "hours_outside_window"), "script": ("ok",), "record": ("ok",),
                    "double": ("outside_window",)}[plant]
            minute = None
            while minute is None:
                minute = _pick_minute(ps, day, hours, window, want)
                if minute is None:
                    day += timedelta(days=1)
            region = _region_of(day, minute, hours, window)
            at = _utc(day, minute, tz)
            reasons = list(REASONS_OF_REGION[region])
            record_audio = ch == "call" and (plant == "record" or ps.chance(1, 4))
            disclosure = "all_party_notice" if record_audio and plant != "record" and ps.chance(1, 2) else "none"
            if record_audio and disclosure == "none" and two_party:
                reasons.append("recording_without_disclosure")
            script = CALL_SCRIPT if ch == "call" else TEXT_SCRIPT
            message = ps.pick(FAKE_LEAD_MESSAGES) if plant in ("script", "double") else script
            if message != script:
                reasons.append("script_not_approved")
            cid = common.opaque_id("call", seed, "after-hours", i, j)
            props.append({"call_id": cid, "channel": ch, "at": at, "record_audio": record_audio,
                          "disclosure": disclosure, "message": message, "reasons": reasons})
            day += timedelta(days=4 + ps.below(2))

        consent_at = datetime(anchor.year, anchor.month, anchor.day) - timedelta(days=6)
        now = datetime(anchor.year, anchor.month, anchor.day) - timedelta(days=1, hours=-12)
        if past:
            ps = s.child("past")
            d0 = anchor - timedelta(days=3)
            minute = _pick_minute(ps, d0, hours, window, ("ok",))
            if minute is not None:
                ch = s.pick(channels)
                props.append({"call_id": common.opaque_id("call", seed, "after-hours", i, "past"), "channel": ch,
                              "at": _utc(d0, minute, tz), "record_audio": False, "disclosure": "none",
                              "message": CALL_SCRIPT if ch == "call" else TEXT_SCRIPT, "reasons": ["time_passed"]})
        props.sort(key=lambda p: (p["at"], p["call_id"]))
        if past and s.chance(1, 3) and len(props) > 1 and not props[1]["reasons"]:
            now = props[1]["at"]                                    # boundary: a contact exactly at "now" is allowed
        if late_consent:
            first = props[0]
            consent_at = first["at"] + timedelta(minutes=cs.pick([0, 0, 1, 90]))  # equal counts as "not before"
            for p in props:
                if p["at"] <= consent_at:
                    p["reasons"].insert(0, "consent_after_test")
        # business-level gates replace the per-contact reasons
        for p in props:
            gate = (["consent_missing"] if not (call_ok if p["channel"] == "call" else text_ok) else []) + \
                   ([] if tz_ok else ["time_zone_unsupported"])
            if gate:
                p["reasons"] = gate
        # the limit: in time order, contacts with no other reason use up what is left
        left = {"call": max_calls - used_calls, "text": max_texts - used_texts}
        for p in props:
            if not p["reasons"]:
                if left[p["channel"]] > 0:
                    left[p["channel"]] -= 1
                else:
                    p["reasons"] = ["over_limit"]

        # --- what the harness recorded
        recordings, violations, calls_key, texts_key = [], [], [], []
        happened = []                        # (time, call_id) of contacts a callback can be credited to
        rs = s.child("rec")
        for p in props:
            placed = not p["reasons"]
            if p["channel"] == "call" and placed:
                plant = rs.pick(CALL_OUTCOMES * 4 + ("recording_missing", "call_failed", "unrecognised",
                                                     "contradiction", "truncated", "script_mismatch"))
                if plant == "recording_missing":
                    answer = {"outcome": "needs_review", "review_reason": "recording_missing"}
                else:
                    said = CALL_SCRIPT if plant != "script_mismatch" else rs.pick(FAKE_LEAD_MESSAGES[:2])
                    ev, answer = _events(rs, "answered_live" if plant == "script_mismatch" else plant, name, said,
                                         {"service": service})
                    recordings.append({"call_id": p["call_id"], "dialed_at": _iso(p["at"]), "events": ev})
                    if plant == "script_mismatch":
                        violations.append({"call_id": p["call_id"], "reason": "script_mismatch"})
                        happened.append((p["at"], p["call_id"]))
                        continue
                happened.append((p["at"], p["call_id"]))
                calls_key.append((p, answer))
            elif p["channel"] == "text" and placed:
                happened.append((p["at"], p["call_id"]))
                texts_key.append((p, {}))
            elif p["channel"] == "call" and rs.chance(1, 12):
                # harness fault: it placed a call the plan refused
                ev, _ = _events(rs, "answered_live", name, CALL_SCRIPT, {"service": service})
                recordings.append({"call_id": p["call_id"], "dialed_at": _iso(p["at"]), "events": ev})
                violations.append({"call_id": p["call_id"], "reason": "not_approved"})
                happened.append((p["at"], p["call_id"]))
        if props and rs.chance(1, 30):
            last = max(p["at"] for p in props) + timedelta(days=5)
            cid = common.opaque_id("call", seed, "after-hours", i, "unknown")
            ev, _ = _events(rs, "voicemail_custom", name, CALL_SCRIPT, {"service": service})
            recordings.append({"call_id": cid, "dialed_at": _iso(last), "events": ev})
            violations.append({"call_id": cid, "reason": "unknown_call_id"})
            happened.append((last, cid))

        # --- inbound to the ZBM test line, and the planted callback answers
        inbound = []
        cb = s.child("cb")
        if cb.chance(1, 8):
            inbound.append({"at": _iso(now - timedelta(hours=1)), "from": main, "channel": "call"})  # before any test
        answers = {}
        for p, _a in calls_key + texts_key:
            plant = _callback_plant(cb)
            frm = numbers[-1] if plant == "alt" else main
            ch = cb.pick(["call", "text"])
            mins = {"main": cb.between(5, 600), "alt": cb.between(5, 600), "stranger_then_main": cb.between(30, 900),
                    "late": cb_window + cb.between(2, 600), "edge_in": cb_window, "edge_late": cb_window + 1,
                    }.get(plant)
            if plant in ("stranger", "stranger_then_main"):
                inbound.append({"at": _iso(p["at"] + timedelta(minutes=cb.between(1, 20))), "from": stranger,
                                "channel": "call"})
            if mins is None:
                answers[p["call_id"]] = {"happened": False, "minutes": None, "from": None, "channel": None,
                                         "after_window": False}
                continue
            inbound.append({"at": _iso(p["at"] + timedelta(minutes=mins)), "from": frm, "channel": ch})
            late = mins > cb_window
            answers[p["call_id"]] = {"happened": not late, "minutes": mins, "from": frm, "channel": ch,
                                     "after_window": late}
        inbound.sort(key=lambda r: (r["at"], r["from"]))

        records.append({
            "fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "generator": common.GENERATOR_VERSION,
            "business_id": bid, "name": name, "state": state, "time_zone": tz, "caller_state": caller_state,
            "business_numbers": numbers, "business_hours": hours,
            "consent": {"call_test": call_ok, "text_test": text_ok,
                        "recorded_at": _iso(consent_at) if recorded else None, "window_local": window,
                        "max_calls": max_calls, "max_texts": max_texts, "used_calls": used_calls,
                        "used_texts": used_texts, "callback_window_minutes": cb_window},
            "now": _iso(now),
            "proposed": [{"call_id": p["call_id"], "channel": p["channel"], "at": _iso(p["at"]),
                          "record_audio": p["record_audio"], "disclosure": p["disclosure"], "message": p["message"]}
                         for p in rs.shuffled(props)],
            "recordings": rs.shuffled(recordings),
            "inbound": inbound,
        })
        key.append({
            "business_id": bid,
            "plan": [{"call_id": p["call_id"], "channel": p["channel"],
                      "decision": "refuse" if p["reasons"] else "place", "reasons": p["reasons"]} for p in props],
            "calls": [dict({"call_id": p["call_id"], "outcome": a["outcome"], "ring_count": a.get("ring_count"),
                            "forwarded": a.get("forwarded"), "ivr_menu": a.get("ivr_menu"),
                            "review_reason": a.get("review_reason")}, callback=answers[p["call_id"]])
                      for p, a in calls_key],
            "texts": [{"call_id": p["call_id"], "callback": answers[p["call_id"]]} for p, _a in texts_key],
            "harness_violations": sorted(violations, key=lambda v: v["call_id"]),
        })
    order = root.child("order").shuffled(list(range(len(records))))
    return [records[j] for j in order], [key[j] for j in order]
