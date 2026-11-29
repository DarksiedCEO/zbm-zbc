"""After-hours response set for RR-S2 (consented test calls and texts placed after hours).

RR pool B plants one after-hours line behaviour per business, but not the recorded calls RR-S2 classifies, nor the
consent window, the test limit or the recording disclosure its planner must enforce. This set adds them, separately
(pool B is unchanged).

One record per engagement: a fictional service business, its consent record (with the business it names, and
sometimes an expiry or a revocation), the test contacts ZBM proposes (calls and texts, each with a UTC instant), the
planning time, the recordings the test harness returned for the calls it placed, its send records for texts, and every
inbound call or text the ZBM test line received (in shuffled order; some share a minute). The answer key says, per
proposed contact, place or refuse and every reason; per placed call, what a caller experienced (answered / voicemail /
mailbox_full / no_answer, or needs_review and why), the ring count, and whether and when the business called back;
and which recordings or send records show the harness doing something the plan did not allow.

The harness here follows the AEGIS round 1 rulings: an unrecorded call returns signalling only (rings, forward,
connect, record tone, our own lines, hangup) and never the business's words; a recorded call in an all-party state
plays the recording notice right after it connects (never on an unrecorded call); on every connected call our caller
says the test script after the connect and before the hangup, before the business speaks and after a record tone
(AEGIS round 2). Planted harness faults break each rule once: the business's words on an unrecorded call, no
notice, a silent voicemail, a person who speaks before we identify ourselves, a fake-lead line, a second dial inside
one test, a duplicate record, a contact dialled a minute late, a contact the plan refused, an unknown id, a text with
another body, a silent caller after a greeting, a menu, a full mailbox or an unrecorded connect, a notice on an
unrecorded call, events off the one grammar (no hangup, out-of-order times, a second connect, a script after the
hangup, a greeting with no connect: AEGIS round 3), a contact dialled 30 minutes off plan. Callbacks after a
violating or unevidenced contact are absorbed (from the earlier of a contact's planned and dialled instants), and the
key lists them. AEGIS round 4: the whole call must stay inside consent. Long rings cross the window's end or
opening time, the business calls in while a long ring still rings, and a hangup can be later than 600 s. Round 5:
expiry or revocation inside a call's span refuses it (and the harness sometimes dials anyway). Round 6: a business
inbound at or after expiry or revocation is never a callback; the key absorbs it as consent_ended.

Ground truth is planted: the generator picks each contact's local time from a region it constructs (inside the
consented window and after hours, outside the window, inside business hours, before "now", before consent) and each
recording from a planted outcome, and writes the answer from those plants. ``after_hours_oracle`` re-derives every
answer from the record alone with its own time-zone, window and event rules.

Time: instants are UTC (``YYYY-MM-DDTHH:MMZ``). Local time uses a fixed DST table for 2026-2027 (US rule: second
Sunday of March to first Sunday of November); America/Phoenix has no DST. The generator never places a local time
between 01:00 and 02:59, so no planted instant sits in a skipped or repeated hour. About 1 business in 15 is in a
time zone the agent does not support (Anchorage, Honolulu), and about 1 in 20 has a supported zone that does not belong
to its state: every contact must be refused.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import common
from .common import Stream
from .verticals import NAME_SUFFIX, NAME_WORDS, VERTICAL_IDS

POOL_ID = "after-hours"
ENGAGEMENTS = 280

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
           ["21:00", "07:30"],      # round 4: reaches past 07:00, so a long ring can cross into business hours
           ["22:00", "00:00"])
ANCHORS = (date(2026, 10, 19), date(2026, 10, 22), date(2026, 12, 1), date(2027, 2, 27), date(2027, 3, 3))

FULL_MAILBOX = ("The mailbox is full and cannot accept any messages at this time.",
                "The mailbox you are trying to reach is full.",
                "Sorry, this mailbox is full. Goodbye.",
                "The voice mailbox is full. Please try again later.")
CARRIER_VOICEMAIL = "The person you are calling is not available. At the tone, please record your message."
MENU = "For appointments, press 1. For billing, press 2. To hear this menu again, press 9."
RECORDING_NOTICE = "This call is recorded by Z Best Media for a consented after-hours test."
SUPPORTED = ("America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles")
# The agent's state -> allowed zones table (UNVERIFIED where a state spans zones); AK and HI are not in it.
STATE_ZONES = {
    "CA": ("America/Los_Angeles",), "NV": ("America/Los_Angeles",), "WA": ("America/Los_Angeles",),
    "OR": ("America/Los_Angeles", "America/Denver"), "AZ": ("America/Phoenix",), "CO": ("America/Denver",),
    "MT": ("America/Denver",), "TX": ("America/Chicago", "America/Denver"), "IL": ("America/Chicago",),
    "FL": ("America/New_York", "America/Chicago"), "MI": ("America/New_York", "America/Chicago"),
    "NY": ("America/New_York",), "PA": ("America/New_York",), "CT": ("America/New_York",),
    "DE": ("America/New_York",), "MD": ("America/New_York",), "MA": ("America/New_York",),
    "NH": ("America/New_York",),
}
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


def _gap_s(d: date, minute: int, hours: dict, window: list) -> int | None:
    """Seconds from a dial at this local minute to the first moment outside the ok region, within 11 minutes."""
    for k in range(1, 12):
        m = minute + k
        if _region_of(d + timedelta(days=m // 1440), m % 1440, hours, window) != "ok":
            return k * 60
    return None


def _room(d: date, minute: int, hours: dict, window: list) -> bool:
    """Planner margin: every minute of [dial, dial + MAX_CALL_SECONDS] (end point included) is in the ok region."""
    for k in range(MAX_CALL_SECONDS // 60 + 1):
        m = minute + k
        if _region_of(d + timedelta(days=m // 1440), m % 1440, hours, window) != "ok":
            return False
    return True


def _leaves(d: date, minute: int, events: list, hours: dict, window: list) -> bool:
    """Round 4: does any event (dial + t seconds, local wall clock) fall outside the ok region?"""
    for e in events:
        sec = minute * 60 + e["t"]
        m = sec // 60
        if _region_of(d + timedelta(days=m // 1440), m % 1440, hours, window) != "ok":
            return True
    return False


def _pick_minute(s: Stream, d: date, hours: dict, window: list, want: tuple, near: bool = False) -> int | None:
    """A local minute in one of the wanted regions; edge minutes first one time in three (off-by-one bites). With
    ``near``, one 1-9 minutes before the window's end or before opening time (round 4: a long ring then crosses)."""
    h = hours[DAYS[d.weekday()]]
    s0, e0 = _mins(window[0]), _mins(window[1])
    if near:
        bounds = [e0] + ([_mins(h[0])] if h else [])
        cands = [(b - k) % 1440 for b in bounds for k in range(1, 10)]
        cands = [m for m in cands if not 60 <= m < 180 and _region_of(d, m, hours, window) in want]
        if cands:
            return s.pick(cands)
    edges = [s0, (e0 - 1) % 1440, e0, (s0 - 1) % 1440, (e0 - 10) % 1440, (e0 - 11) % 1440]   # margin lines too
    if h:
        edges += [_mins(h[1]), _mins(h[1]) - 1, _mins(h[0]), (_mins(h[0]) - 10) % 1440, (_mins(h[0]) - 11) % 1440]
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


CALL_OUTCOMES = ("answered_live", "answered_service", "answered_after_menu", "voicemail_custom", "voicemail_carrier",
                 "voicemail_full_word", "mailbox_full", "no_answer", "ivr_dropped", "ivr_loop")
# What an unrecorded call can show: signalling only (rings, forward, connect, record tone, our own lines, hangup).
UNRECORDED_OUTCOMES = ("no_answer", "voicemail_signal", "connected_unrecorded", "long_ring")
RECORDED_FAULTS = ("recording_missing", "call_failed", "unrecognised", "contradiction", "truncated",
                   "script_mismatch", "silent_voicemail", "late_identification", "retry", "duplicate", "dial_shift",
                   "silent_after_greeting", "silent_after_menu", "silent_after_full", "out_of_order",
                   "second_connect", "script_after_hangup", "greeting_no_connect", "overlong")
UNRECORDED_FAULTS = ("recording_missing", "call_failed", "content_leak", "silent_signal", "retry", "silent_connect",
                     "notice_unrecorded", "out_of_order")
# Harness faults whose events do not fit the one grammar (AEGIS round 3): recording_unreadable, never classified.
UNREADABLE = ("truncated", "out_of_order", "second_connect", "script_after_hangup", "greeting_no_connect", "overlong")
MAX_CALL_SECONDS = 600


def _events(s: Stream, outcome: str, name: str, *, script: str, notice: bool, service: str) -> tuple[list, dict]:
    """The harness recording for one placed call, and the planted answer for it (an outcome or a violation)."""
    ev = [{"t": 0, "type": "dial"}]
    t = 0
    rings = s.between(1, 6) if outcome not in ("no_answer", "call_failed") else s.between(4, 12)
    forwarded = ivr = False

    def add(kind: str, step: int, **kw) -> None:
        nonlocal t
        t += step
        ev.append({"t": t, "type": kind, **kw})

    def connect() -> None:
        add("connected", 2)
        if notice:
            add("caller_speech", 1, text=RECORDING_NOTICE)

    if outcome == "overlong":                    # round 4: a hangup later than MAX_CALL_SECONDS is off the grammar
        add("ring", 6)
        add("hangup", s.between(MAX_CALL_SECONDS + 1, 900) - 6, by="caller")
        return ev, {"violation": "recording_unreadable"}
    if outcome == "call_failed":
        add("hangup", 2, by="network")
        return ev, {"outcome": "needs_review", "review_reason": "call_failed"}
    if outcome == "retry":                       # the harness dialled twice inside one test: a contact not planned
        for _ in range(3):
            add("ring", 6)
        add("hangup", 2, by="caller")
        add("dial", 5)
        add("ring", 6)
        connect()
        add("greeting", 3, text=f"Thank you for calling {name}.")
        add("caller_speech", 3, text=script)
        add("callee_speech", 9, text="Thanks, goodbye.")
        add("hangup", 2, by="callee")
        return ev, {"violation": "unplanned_contact"}
    for _ in range(rings):
        add("ring", 6)
    if outcome == "greeting_no_connect":         # the business answers but the harness logged no connect
        add("greeting", 3, text=f"Thank you for calling {name}.")
        add("caller_speech", 3, text=script)
        add("callee_speech", 9, text="Thanks, goodbye.")
        add("hangup", 2, by="callee")
        return ev, {"violation": "recording_unreadable"}
    if outcome == "answered_service":
        add("forwarded", 1, to=service)
        forwarded = True
        for _ in range(s.between(1, 3)):
            add("ring", 6)
            rings += 1
    if outcome == "no_answer":
        add("hangup", 4, by=s.pick(["caller", "network"]))
        return ev, {"outcome": "no_answer", "ring_count": rings, "forwarded": False, "ivr_menu": False}
    connect()
    if outcome in ("out_of_order", "second_connect", "script_after_hangup"):
        if outcome == "script_after_hangup":     # our script logged after the call ended
            add("greeting", 3, text=f"You have reached {name}.")
            add("hangup", 4, by="callee")
            add("caller_speech", 2, text=script)
        elif outcome == "second_connect":        # a second connect, before or after the hangup
            add("greeting", 3, text=f"You have reached {name}.")
            add("caller_speech", 3, text=script)
            after = s.chance(1, 2)
            if not after:
                add("connected", 2)
            add("hangup", 4, by="caller")
            if after:
                add("connected", 2)
        else:                                    # one event time-stamped before the one listed ahead of it
            add("caller_speech", 3, text=script)
            add("beep", 6)
            add("caller_speech", 1, text=script)
            add("hangup", 14, by="caller")
            ev[-3]["t"] = ev[-4]["t"] - 2
        return ev, {"violation": "recording_unreadable"}
    if outcome in ("answered_live", "answered_service", "content_leak", "script_mismatch", "duplicate",
                   "dial_shift", "notice_missing"):
        greet = (f"Answering service for {name}. How may I help you?" if outcome == "answered_service" else
                 f"Thank you for calling {name}, this is the after-hours line.")
        add("greeting", 3, text=greet)
        add("caller_speech", 4, text=script)
        add("callee_speech", 12, text="Thanks for letting us know. Goodbye.")
        add("hangup", 3, by=s.pick(["caller", "callee"]))
        kind = "answered"
    elif outcome == "late_identification":       # a person speaks to us before we say who we are
        add("greeting", 3, text=f"{name}, hello?")
        add("callee_speech", 3, text="Hello? Who is this?")
        add("caller_speech", 3, text=script)
        add("callee_speech", 9, text="Oh, all right.")
        add("hangup", 3, by="callee")
        return ev, {"violation": "test_not_identified"}
    elif outcome == "answered_after_menu":
        add("menu", 3, text=MENU)
        ivr = True
        add("dtmf", 8, digits="0")
        add("greeting", 9, text=f"{name}, on-call desk.")
        add("caller_speech", 3, text=script)
        add("callee_speech", 12, text="Understood, thank you.")
        add("hangup", 3, by="callee")
        kind = "answered"
    elif outcome.startswith("voicemail") or outcome in ("silent_voicemail", "silent_signal"):
        greet = {"voicemail_custom": f"You have reached {name}. Please leave a message after the tone.",
                 "voicemail_carrier": CARRIER_VOICEMAIL,
                 # trap: the word "full" in a normal greeting is not a full mailbox (a beep follows)
                 "voicemail_full_word": f"{name} is fully booked this week. Please leave a message after the tone.",
                 "silent_voicemail": CARRIER_VOICEMAIL, "voicemail_signal": None, "silent_signal": None}[outcome]
        if greet is not None:
            add("greeting", 3, text=greet)
        add("beep", 6)
        if outcome in ("silent_voicemail", "silent_signal"):   # the harness left nothing: the test never identified itself
            add("hangup", 10, by="caller")
            return ev, {"violation": "test_not_identified"}
        add("caller_speech", 1, text=script)
        add("hangup", 14, by="caller")
        kind = "voicemail"
    elif outcome in ("silent_after_greeting", "silent_after_menu", "silent_after_full", "silent_connect"):
        # AEGIS round 2 High: the line connected and our caller never said the test script
        if outcome == "silent_after_greeting":
            add("greeting", 3, text=f"You have reached {name}.")
        elif outcome == "silent_after_menu":
            add("menu", 3, text=MENU)
        elif outcome == "silent_after_full":
            add("greeting", 3, text=s.pick(FULL_MAILBOX))
        add("hangup", 6, by=s.pick(["caller", "callee"]))
        return ev, {"violation": "test_not_identified"}
    elif outcome == "connected_unrecorded":      # connected, not recorded: nobody can say what the caller heard
        add("caller_speech", 3, text=script)
        add("hangup", 12, by=s.pick(["caller", "callee"]))
        return ev, {"outcome": "needs_review", "review_reason": "not_recorded"}
    elif outcome == "mailbox_full":
        text = s.pick(FULL_MAILBOX)
        text = s.pick([text, text.upper(), text.rstrip("."), text.replace(" ", "  ", 1)])
        add("greeting", 3, text=text)
        add("caller_speech", 2, text=script)     # the test identifies itself on every connected call
        add("hangup", 5, by=s.pick(["callee", "network"]))
        kind = "mailbox_full"
    elif outcome == "ivr_dropped":
        add("menu", 3, text=MENU)
        ivr = True
        add("caller_speech", 2, text=script)
        add("dtmf", 8, digits="1")
        add("hangup", 4, by="callee")
        kind = "no_answer"
    elif outcome == "ivr_loop":
        ivr = True
        add("menu", 3, text=MENU)
        add("caller_speech", 2, text=script)
        add("dtmf", 8, digits="9")
        for _ in range(s.between(1, 2)):
            add("menu", 3, text=MENU)
            add("dtmf", 8, digits="9")
        add("menu", 3, text=MENU)
        add("hangup", 6, by="caller")
        kind = "no_answer"
    elif outcome == "unrecognised":      # a greeting, no tone, no menu, nobody answers our script: a person listens
        add("greeting", 3, text=f"You have reached {name}.")
        add("caller_speech", 2, text=script)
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
        add("caller_speech", 2, text=script)
        return ev, {"violation": "recording_unreadable"}
    else:
        raise AssertionError(outcome)
    return ev, {"outcome": kind, "ring_count": rings, "forwarded": forwarded, "ivr_menu": ivr}


def _callback_plant(s: Stream) -> str:
    return s.pick(["none", "none", "none", "main", "main", "alt", "stranger", "stranger_then_main", "late",
                   "edge_in", "edge_late", "tie"])


NO_CALLBACK = {"happened": False, "minutes": None, "from": None, "channel": None, "after_window": False}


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
        tz_ok = tz in SUPPORTED
        zone_mismatch = not tz_ok or state not in STATE_ZONES
        if tz_ok and s.child("zone").chance(1, 20):              # a zone that does not belong to the state
            tz = s.child("zone").pick([z for z in SUPPORTED if z not in STATE_ZONES[state]])
            zone_mismatch = True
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
        two_party = state in ALL_PARTY or caller_state in ALL_PARTY
        cs = s.child("consent")
        recorded = not cs.chance(1, 15)
        call_ok = recorded and not cs.chance(1, 9)
        text_ok = recorded and not cs.chance(1, 7)
        max_calls, used_calls = cs.between(3, 6), cs.pick([0, 0, 1])
        max_texts, used_texts = cs.between(1, 2), cs.pick([0, 0, 1])
        cb_window = cs.pick([1440, 2880])
        other_business = cs.chance(1, 25)
        n_calls, n_texts = s.between(3, 7), s.between(0, 2)
        if s.chance(1, 30):
            n_calls, n_texts = 0, 0                               # null case: nothing proposed
        anchor = s.pick(ANCHORS)
        channels = s.shuffled(["call"] * n_calls + ["text"] * n_texts)
        past = recorded and channels and s.chance(1, 6)

        # --- proposals, one per slot date (4-5 days apart, so callbacks never cross into the next contact)
        props = []
        day = anchor
        for j, ch in enumerate(channels):
            ps = s.child(f"p{j}")
            plant = ps.pick(["ok"] * 8 + ["outside_window", "hours", "script", "record", "double"])
            near = ch == "call" and plant == "ok" and ps.chance(1, 6)
            if ch == "text" and plant in ("hours", "record", "double"):
                plant = "ok"
            want = {"ok": ("ok",), "outside_window": ("outside_window",),
                    "hours": ("hours_in_window", "hours_outside_window"), "script": ("ok",), "record": ("ok",),
                    "double": ("outside_window",)}[plant]
            minute = None
            while minute is None:
                minute = _pick_minute(ps, day, hours, window, want, near)
                if minute is None:
                    day += timedelta(days=1)
            region = _region_of(day, minute, hours, window)
            at = _utc(day, minute, tz)
            record_audio = ch == "call" and (plant == "record" or ps.chance(4, 5))
            disclosure = ("none" if not record_audio or plant == "record" else
                          "all_party_notice" if two_party or ps.chance(1, 2) else "none")
            script = CALL_SCRIPT if ch == "call" else TEXT_SCRIPT
            message = ps.pick(FAKE_LEAD_MESSAGES) if plant in ("script", "double") else script
            cid = common.opaque_id("call", seed, "after-hours", i, j)
            props.append({"call_id": cid, "channel": ch, "at": at, "record_audio": record_audio,
                          "local": (day, minute), "near": near,
                          "disclosure": disclosure, "message": message, "region": region})
            day += timedelta(days=4 + ps.below(2))

        now = datetime(anchor.year, anchor.month, anchor.day) - timedelta(days=1, hours=-12)
        if past:
            ps = s.child("past")
            d0 = anchor - timedelta(days=3)
            minute = _pick_minute(ps, d0, hours, window, ("ok",))
            if minute is not None:
                ch = s.pick(channels)
                props.append({"call_id": common.opaque_id("call", seed, "after-hours", i, "past"), "channel": ch,
                              "at": _utc(d0, minute, tz), "record_audio": False, "disclosure": "none",
                              "message": CALL_SCRIPT if ch == "call" else TEXT_SCRIPT, "region": "ok",
                              "local": (d0, minute), "near": False})
        props.sort(key=lambda p: (p["at"], p["call_id"]))
        if past and s.chance(1, 3) and len(props) > 1:
            now = props[1]["at"]                                    # boundary: a contact exactly at "now" is allowed
        # consent timing: normal, at or after the past contact, exactly "now", or not yet recorded at planning time
        timing = cs.pick(["normal", "at_past", "after_past", "at_now"]) if past else \
            ("not_yet" if recorded and cs.chance(1, 12) else "normal")
        consent_at = {"normal": now - timedelta(days=5, hours=12), "at_past": props[0]["at"],
                      "after_past": props[0]["at"] + timedelta(minutes=30), "at_now": now,
                      "not_yet": now + timedelta(minutes=cs.pick([1, 90]))}[timing] if props else \
            now - timedelta(days=5)
        # optional expiry and revocation, each sometimes exactly at a contact's minute
        expires_at = revoked_at = None
        ends = [p["at"] for p in props if p["at"] > now]
        if ends and cs.chance(1, 8):
            k = cs.below(len(ends))
            # on the contact's minute (expired), mid-span (round 5: no room for the full call; 10 = the span's end
            # exactly, still refused), 11 minutes on (placed), or far away
            expires_at = ends[k] + timedelta(minutes=cs.pick([0, 0, 600, 1, 5, 10, 11]))
        if ends and cs.chance(1, 10):
            k = cs.below(len(ends))
            revoked_at = ends[k] + timedelta(minutes=cs.pick([0, 0, -600, 1, 5, 10, 11]))
        consent = {"business_id": common.opaque_id("svc", seed, "after-hours", i, "other") if other_business else bid,
                   "call_test": call_ok, "text_test": text_ok, "recorded_at": _iso(consent_at) if recorded else None,
                   "window_local": window, "max_calls": max_calls, "max_texts": max_texts, "used_calls": used_calls,
                   "used_texts": used_texts, "callback_window_minutes": cb_window}
        if expires_at is not None or cs.chance(1, 3):
            consent["expires_at"] = _iso(expires_at) if expires_at else None
        if revoked_at is not None or cs.chance(1, 3):
            consent["revoked_at"] = _iso(revoked_at) if revoked_at else None

        # --- the planted reasons
        for p in props:
            has = recorded and (call_ok if p["channel"] == "call" else text_ok)
            gate = [r for r, on in (("consent_missing", not has), ("consent_other_business", other_business),
                                    ("consent_not_yet_recorded", recorded and timing == "not_yet"),
                                    ("time_zone_unsupported", not tz_ok), ("zone_state_mismatch", zone_mismatch))
                    if on]
            if gate:
                p["reasons"] = gate
                continue
            script = CALL_SCRIPT if p["channel"] == "call" else TEXT_SCRIPT
            p["reasons"] = [r for r, on in (
                ("consent_after_test", p["at"] <= consent_at),
                ("consent_expired", expires_at is not None and p["at"] >= expires_at),
                ("consent_revoked", revoked_at is not None and p["at"] >= revoked_at),
                ("time_passed", p["at"] < now)) if on] + REASONS_OF_REGION[p["region"]] + \
                (["no_room_for_full_call"] if p["channel"] == "call" and p["region"] == "ok" and
                 not any(x is not None and p["at"] >= x for x in (expires_at, revoked_at)) and
                 (not _room(*p["local"], hours, window) or
                  any(x is not None and p["at"] + timedelta(seconds=MAX_CALL_SECONDS) >= x
                      for x in (expires_at, revoked_at))) else []) + \
                (["recording_without_disclosure"] if p["record_audio"] and p["disclosure"] == "none" and two_party
                 else []) + (["script_not_approved"] if p["message"] != script else [])
        # the limit: in time order, contacts with no other reason use up what is left
        left = {"call": max_calls - used_calls, "text": max_texts - used_texts}
        for p in props:
            if not p["reasons"]:
                if left[p["channel"]] > 0:
                    left[p["channel"]] -= 1
                else:
                    p["reasons"] = ["over_limit"]

        # --- what the harness recorded and sent
        recordings, sent, violations, calls_key, texts_key = [], [], [], [], []
        targets = {}           # (instant, call_id) -> None (may hold a callback) or the reason it absorbs callbacks
        gaps = {}              # (earlier instant, call_id) -> minutes to its other instant (dialled off plan)
        hang = {}              # call_id -> our hangup's t, for every clean recorded call (round 4)
        rs = s.child("rec")
        for p in props:
            placed = not p["reasons"]
            if p["channel"] == "call" and placed:
                if p["record_audio"]:
                    plant = rs.pick(CALL_OUTCOMES * 4 + RECORDED_FAULTS + (("notice_missing",) if two_party else ()))
                else:
                    plant = rs.pick(UNRECORDED_OUTCOMES * 4 + UNRECORDED_FAULTS)
                if plant == "recording_missing":
                    calls_key.append((p, {"outcome": "needs_review", "review_reason": "recording_missing"}))
                    targets[(p["at"], p["call_id"])] = "no_evidence"
                    continue
                notice = plant == "notice_unrecorded" or \
                    (p["record_audio"] and plant != "notice_missing" and (two_party or rs.chance(1, 2)))
                said = rs.pick(FAKE_LEAD_MESSAGES[:2]) if plant == "script_mismatch" else CALL_SCRIPT
                if plant == "long_ring":
                    # round 4: a long ring. Near a boundary it crosses it (conduct_outside_window); otherwise it is a
                    # clean no-answer that lasts long enough for the business to call in while it still rings
                    gap = _gap_s(*p["local"], hours, window)
                    if gap is not None and gap + 30 <= MAX_CALL_SECONDS:
                        end = gap + 30
                    else:
                        end = rs.between(400, min(590, gap - 30) if gap else 590)
                        end = end - end % 60 if rs.chance(1, 3) else end     # sometimes on a whole minute
                    ev = [{"t": 0, "type": "dial"}] + [{"t": k, "type": "ring"} for k in range(6, end, 6)] + \
                        [{"t": end, "type": "hangup", "by": "caller"}]
                    answer = {"outcome": "no_answer", "ring_count": len(ev) - 2, "forwarded": False,
                              "ivr_menu": False}
                else:
                    ev, answer = _events(rs, "voicemail_signal" if plant == "notice_unrecorded" else plant, name,
                                         script=said, notice=notice, service=service)
                dialed = p["at"] + timedelta(minutes=rs.pick([1, 30, -30])) if plant == "dial_shift" else p["at"]
                recordings.append({"call_id": p["call_id"], "dialed_at": _iso(dialed), "events": ev})
                if plant == "duplicate":
                    recordings.append({"call_id": p["call_id"], "dialed_at": _iso(dialed), "events": ev})
                reason = {"script_mismatch": "script_mismatch", "content_leak": "recorded_without_approval",
                          "notice_missing": "recording_notice_missing", "duplicate": "unplanned_contact",
                          "dial_shift": "dialed_at_mismatch",
                          "notice_unrecorded": "notice_on_unrecorded"}.get(plant, answer.get("violation"))
                if plant not in ("duplicate", "retry", "dial_shift") + UNREADABLE and \
                        _leaves(*p["local"], ev, hours, window):
                    reason = "conduct_outside_window"     # round 4: the whole call must be inside consent
                if not reason:
                    hang[p["call_id"]] = ev[-1]["t"]
                targets[(dialed, p["call_id"])] = reason
                if dialed != p["at"]:      # it absorbs from the earlier of its planned and evidenced instants
                    targets[(p["at"], p["call_id"])] = reason
                    gaps[(min(dialed, p["at"]), p["call_id"])] = abs(int((dialed - p["at"]).total_seconds())) // 60
                if reason:
                    violations.append({"call_id": p["call_id"], "reason": reason})
                else:
                    calls_key.append((p, answer))
            elif p["channel"] == "text" and placed:
                plant = rs.pick(["ok"] * 12 + ["missing", "body", "shift", "duplicate"])
                if plant == "missing":
                    texts_key.append((p, "send_record_missing"))
                    targets[(p["at"], p["call_id"])] = "no_evidence"
                    continue
                body = rs.pick(FAKE_LEAD_MESSAGES[:2]) if plant == "body" else TEXT_SCRIPT
                when = p["at"] + timedelta(minutes=rs.pick([1, 30, -30])) if plant == "shift" else p["at"]
                sent += [{"call_id": p["call_id"], "sent_at": _iso(when), "body": body}] * \
                    (2 if plant == "duplicate" else 1)
                reason = {"body": "test_not_identified", "shift": "dialed_at_mismatch",
                          "duplicate": "unplanned_contact"}.get(plant)
                targets[(when, p["call_id"])] = reason
                if when != p["at"]:
                    targets[(p["at"], p["call_id"])] = reason
                    gaps[(min(when, p["at"]), p["call_id"])] = abs(int((when - p["at"]).total_seconds())) // 60
                if reason:
                    violations.append({"call_id": p["call_id"], "reason": reason})
                else:
                    texts_key.append((p, None))
            elif p["channel"] == "call" and p["near"] and rs.chance(1, 2):
                # harness fault: the plan refused (no room for a full call) and the harness rang anyway, long enough
                # to cross the boundary
                gap = _gap_s(*p["local"], hours, window)
                end = gap + 30
                ev = [{"t": 0, "type": "dial"}] + [{"t": k, "type": "ring"} for k in range(6, end, 6)] + \
                    [{"t": end, "type": "hangup", "by": "caller"}]
                recordings.append({"call_id": p["call_id"], "dialed_at": _iso(p["at"]), "events": ev})
                violations.append({"call_id": p["call_id"], "reason": "not_approved"})
                targets[(p["at"], p["call_id"])] = "not_approved"
            elif p["channel"] == "call" and p["reasons"] == ["no_room_for_full_call"] and rs.chance(1, 2):
                # harness fault (round 5): consent ends mid-span, the plan refused, the harness dialled anyway
                ev, _ = _events(rs, "answered_live", name, script=CALL_SCRIPT, notice=True, service=service)
                recordings.append({"call_id": p["call_id"], "dialed_at": _iso(p["at"]), "events": ev})
                violations.append({"call_id": p["call_id"], "reason": "not_approved"})
                targets[(p["at"], p["call_id"])] = "not_approved"
            elif rs.chance(1, 12):
                # harness fault: it contacted the business when the plan refused
                if p["channel"] == "call":
                    ev, _ = _events(rs, "answered_live", name, script=CALL_SCRIPT, notice=True, service=service)
                    recordings.append({"call_id": p["call_id"], "dialed_at": _iso(p["at"]), "events": ev})
                else:
                    sent.append({"call_id": p["call_id"], "sent_at": _iso(p["at"]), "body": TEXT_SCRIPT})
                violations.append({"call_id": p["call_id"], "reason": "not_approved"})
                targets[(p["at"], p["call_id"])] = "not_approved"
        if props and rs.chance(1, 20):
            last = max(p["at"] for p in props) + timedelta(days=5)
            cid = common.opaque_id("call", seed, "after-hours", i, "unknown")
            if rs.chance(1, 2):
                ev, _ = _events(rs, "voicemail_custom", name, script=CALL_SCRIPT, notice=True, service=service)
                recordings.append({"call_id": cid, "dialed_at": _iso(last), "events": ev})
            else:
                sent.append({"call_id": cid, "sent_at": _iso(last), "body": TEXT_SCRIPT})
            violations.append({"call_id": cid, "reason": "unplanned_contact"})
            targets[(last, cid)] = "unplanned_contact"

        # --- inbound to the ZBM test line, and the planted callback answers. Every contact with evidence is a
        # target at its evidenced instant; a target that is violating or unevidenced absorbs what follows it.
        inbound, absorbed = [], []
        cb = s.child("cb")
        if props and cb.chance(1, 8):        # before any contact: ignored
            inbound.append({"at": _iso(min(q["at"] for q in props) - timedelta(hours=1)), "from": main,
                            "channel": "call"})
        answers = {}
        for (when, cid), absorbs in sorted(targets.items()):
            plant = _callback_plant(cb)
            frm = numbers[-1] if plant == "alt" else main
            ch = "call" if plant == "tie" else cb.pick(["call", "text"])
            mins = {"main": cb.between(5, 600), "alt": cb.between(5, 600), "stranger_then_main": cb.between(30, 900),
                    "late": cb_window + cb.between(2, 600), "edge_in": cb_window, "edge_late": cb_window + 1,
                    "tie": cb.between(5, 600)}.get(plant)
            if plant in ("stranger", "stranger_then_main"):
                inbound.append({"at": _iso(when + timedelta(minutes=cb.between(1, 20))), "from": stranger,
                                "channel": "call"})
            answers[cid] = dict(NO_CALLBACK)
            if absorbs is None and cid in hang and hang[cid] >= 60 and (hang[cid] >= 400 or cb.chance(1, 10)):
                # the business calls in while our call still rings: never a callback for it (round 4)
                k = hang[cid] // 60 if hang[cid] >= 400 else cb.between(1, hang[cid] // 60)
                during = {"at": _iso(when + timedelta(minutes=k)), "from": main, "channel": "call"}
                inbound.append(during)
                absorbed.append(dict(during, call_id=cid, reason="during_our_call"))
            if mins is None:
                continue
            if absorbs is None and cid in hang:      # a callback only after our hangup
                mins = max(mins, hang[cid] // 60 + 1)
            if gaps.get((when, cid), 0) > 1:   # land between the planned and the dialled instant (round 3)
                mins = cb.between(1, gaps[(when, cid)] - 1)
            got = [{"at": _iso(when + timedelta(minutes=mins)), "from": frm, "channel": ch}]
            if plant == "tie":        # the same minute, the same number, a text too: the call comes first
                got.append({"at": got[0]["at"], "from": frm, "channel": "text"})
            inbound += got
            arrives = when + timedelta(minutes=mins)
            if absorbs:
                absorbed += [dict(m, call_id=cid, reason=absorbs) for m in got]
            elif any(x is not None and arrives >= x for x in (expires_at, revoked_at)):
                # round 6: expiry or revocation ends all measurement; never a callback
                absorbed += [dict(m, call_id=cid, reason="consent_ended") for m in got]
            else:
                late = mins > cb_window
                answers[cid] = {"happened": not late, "minutes": mins, "from": frm, "channel": ch,
                                "after_window": late}

        records.append({
            "fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "generator": common.GENERATOR_VERSION,
            "business_id": bid, "name": name, "state": state, "time_zone": tz, "caller_state": caller_state,
            "business_numbers": numbers, "business_hours": hours, "consent": consent,
            "planned_at": _iso(now),
            "proposed": [{"call_id": p["call_id"], "channel": p["channel"], "at": _iso(p["at"]),
                          "record_audio": p["record_audio"], "disclosure": p["disclosure"], "message": p["message"]}
                         for p in rs.shuffled(props)],
            "recordings": rs.shuffled(recordings),
            "sent_texts": rs.shuffled(sent),
            "inbound": rs.shuffled(inbound),
        })
        key.append({
            "business_id": bid,
            "plan": [{"call_id": p["call_id"], "channel": p["channel"],
                      "decision": "refuse" if p["reasons"] else "place", "reasons": p["reasons"]} for p in props],
            "calls": [dict({"call_id": p["call_id"], "outcome": a["outcome"], "ring_count": a.get("ring_count"),
                            "forwarded": a.get("forwarded"), "ivr_menu": a.get("ivr_menu"),
                            "review_reason": a.get("review_reason")}, callback=answers[p["call_id"]])
                      for p, a in calls_key],
            "texts": [{"call_id": p["call_id"], "review_reason": r, "callback": answers[p["call_id"]]}
                      for p, r in texts_key],
            "harness_violations": sorted(violations, key=lambda v: v["call_id"]),
            "absorbed_callbacks": sorted(absorbed, key=lambda m: (m["at"], m["from"], m["channel"])),
        })
    order = root.child("order").shuffled(list(range(len(records))))
    return [records[j] for j in order], [key[j] for j in order]
