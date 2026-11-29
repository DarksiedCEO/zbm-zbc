"""
Agent: RR-S2 after-hours response tester, consented (MVP spec v0.1, service-business detection).
Single job: decide which consented test calls and texts may be placed after hours (or refuse each, with every
reason), then read the recordings the test harness returns and say what a caller experienced.

At MVP the agent is the deterministic planner plus evaluator. It has no telephony: it places nothing, performs no
network I/O, reads no clock (``now`` is an input), uses no randomness and imports only the standard library. The
harness that would place calls does not exist yet; live wiring is OFF and fails closed by not existing.

Planner (``plan_tests``). Every proposed contact is placed only if ALL of these hold; otherwise it is refused and
every reason that applies is listed:
- business-level gates (when any applies, only these are listed):
  ``consent_missing`` (the channel's consent flag is not true, or ``recorded_at`` is null),
  ``time_zone_unsupported`` (the zone is not in SUPPORTED_ZONES), ``consent_window_empty`` (start == end);
- ``consent_after_test``: consent must be recorded strictly before the contact (equal is refused);
- ``time_passed``: the contact is before ``now`` (exactly ``now`` is allowed);
- ``outside_window``: the business's local time must be inside the consented window (start inclusive, end
  exclusive; a window whose start is after its end crosses midnight, so 22:00-00:00 is 22:00 to 23:59);
- ``inside_business_hours``: an after-hours test is never placed while the business is open (open inclusive, close
  exclusive, so a contact exactly at closing time is after hours);
- ``recording_without_disclosure``: a recorded call needs ``disclosure == "all_party_notice"`` when the business's
  state OR the caller's state is in ALL_PARTY_CONSENT_STATES;
- ``script_not_approved``: the message must equal CALL_SCRIPT (calls) or TEXT_SCRIPT (texts) exactly, character for
  character, so every test identifies itself as a test and none poses as a customer (no fake lead);
- ``over_limit``: in time order (ties by call_id), contacts with no other reason use up ``max - used`` for their
  channel; a refused contact never uses the limit.
Local time: the instant is UTC; the agent converts it with a FIXED RULE, not the caller's offset and not the
system's time-zone data: the US rule in force since 2007 (daylight time from 02:00 local standard time on the second
Sunday of March to 02:00 local daylight time on the first Sunday of November). America/Phoenix never observes DST.
Instants must be in the years 2007-2037; the rule is assumed unchanged over that span (a law change would make it
wrong, so a change is a code change).

Evaluator (``evaluate``). It recomputes the plan from the same inputs (it never trusts a plan it is handed), then:
- ``harness_violations``: a recording of a call the plan refused or never proposed (``not_approved``,
  ``unknown_call_id``), dialled at another instant than planned (``dialed_at_mismatch``), or in which the caller
  said anything other than CALL_SCRIPT (``script_mismatch``). A violating recording is never classified.
- per placed call, the outcome a caller experienced, decided in this order (the first rule that applies wins):
  1. ``needs_review`` (a person listens) when the recording is missing (``recording_missing``); it has no hangup
     (``recording_truncated``); the event order is impossible (``recording_unreadable``: not exactly one dial first
     at t=0 and one hangup last, more than one connect, times going backwards, audio before the connect, or a ring
     or forward after it); it never connected and never rang (``call_failed``); or a greeting holds anything but
     printable ASCII after NFKC (``unreadable_text``, so a look-alike or invisible character cannot pass or fail
     the fixed forms);
  2. ``no_answer`` when it rang and never connected;
  3. ``answered`` when the callee speaks after the caller's first test script (a live two-way exchange: a person,
     an answering service after a forward, or a person reached through a menu);
  4. ``needs_review`` (``mailbox_full_with_record_tone``) when a full-mailbox greeting is followed by a record tone;
  5. ``voicemail`` when a record tone is heard;
  6. ``mailbox_full`` when a greeting, NFKC-folded, case-folded and with every run of characters other than a-z
     and 0-9 read as one space, is exactly one of FULL_MAILBOX_FORMS;
  7. ``no_answer`` when a menu played and nobody answered (an IVR that answers then drops, or loops);
  8. otherwise ``needs_review`` (``unrecognised_after_connect``).
  ``ring_count`` (rings before the line connected), ``forwarded`` and ``ivr_menu`` are reported for classified
  calls and are None for ``needs_review``.
- per placed call and text, the callback: an inbound call or text from one of the business's own numbers
  (``business_numbers``, so a callback from a second number of the business counts; any other number is ignored)
  is credited to the latest contact at or before it (placed contacts at their planned instant, violating
  recordings at their dial instant); the first one credited is the callback. ``minutes`` is measured from the
  contact; ``happened`` is true only when minutes <= ``callback_window_minutes``; a later one is reported with
  ``after_window`` true and ``happened`` false.

Validation (inverted default): every object holds exactly its listed keys; strings, ints and bools are checked with
exact types (bool is not int, str subclasses are refused); times are ``YYYY-MM-DDTHH:MMZ``; phones are E.164 NANP
(``+1`` and 10 digits, area code and exchange 2-9); sizes are bounded. Malformed input raises ValueError and nothing
else; the caller's input is only read, never changed. Messages and scripts are compared exactly, with no
normalisation, so any look-alike or invisible character makes a message "not approved".

Disclosed limits: ALL_PARTY_CONSENT_STATES is UNVERIFIED and deliberately inclusive (it lists states where the rule
for phone calls is disputed or applies only to some recordings), so it can over-require a disclosure, never
under-require one for a listed state; it is not legal advice and needs counsel's review. The full-mailbox forms and
the event vocabulary are English and fixed; the agent cannot hear audio, so a harness that mislabels an event
misleads it. Holidays are not modelled (a holiday closure is read as normal hours). Business hours may not cross
midnight. Only the five zones in SUPPORTED_ZONES are supported.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

AGENT = "RR-S2"
AGENT_ID = "after-hours-v1"

CALL_SCRIPT = ("This is a scheduled test call from Z Best Media, placed with the business's written consent to check "
               "after-hours response. This is not a customer and no service is needed.")
TEXT_SCRIPT = ("Test message from Z Best Media, sent with the business's written consent to check after-hours "
               "response. This is not a customer request.")

# UNVERIFIED, deliberately inclusive: states commonly listed as requiring every party's consent to record a call.
ALL_PARTY_CONSENT_STATES = frozenset({"CA", "CT", "DE", "FL", "IL", "MD", "MA", "MI", "MT", "NV", "NH", "OR", "PA",
                                      "WA"})
US_STATES = frozenset("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ "
                      "NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
# zone -> (standard UTC offset in minutes, observes US daylight time)
SUPPORTED_ZONES = {"America/New_York": (-300, True), "America/Chicago": (-360, True),
                   "America/Denver": (-420, True), "America/Phoenix": (-420, False),
                   "America/Los_Angeles": (-480, True)}
FULL_MAILBOX_FORMS = frozenset({"the mailbox is full and cannot accept any messages at this time",
                                "the mailbox you are trying to reach is full", "sorry this mailbox is full goodbye",
                                "the voice mailbox is full please try again later"})

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CHANNELS = ("call", "text")
DISCLOSURES = ("all_party_notice", "none")
OUTCOMES = ("answered", "voicemail", "mailbox_full", "no_answer", "needs_review")
GATE_REASONS = ("consent_missing", "time_zone_unsupported", "consent_window_empty")
CONTACT_REASONS = ("consent_after_test", "time_passed", "outside_window", "inside_business_hours",
                   "recording_without_disclosure", "script_not_approved")
EVENT_FIELDS = {"dial": frozenset(), "ring": frozenset(), "forwarded": frozenset({"to"}), "connected": frozenset(),
                "greeting": frozenset({"text"}), "menu": frozenset({"text"}), "dtmf": frozenset({"digits"}),
                "beep": frozenset(), "caller_speech": frozenset({"text"}), "callee_speech": frozenset({"text"}),
                "hangup": frozenset({"by"})}
AUDIO_AFTER_CONNECT = frozenset({"greeting", "menu", "dtmf", "beep", "caller_speech", "callee_speech"})
HANGUP_BY = ("caller", "callee", "network")

MIN_YEAR, MAX_YEAR = 2007, 2037
MAX_PROPOSED, MAX_RECORDINGS, MAX_EVENTS, MAX_INBOUND, MAX_NUMBERS = 100, 200, 500, 1000, 10
MAX_TEXT = 2000
MAX_LIMIT, MAX_USED, MAX_CALLBACK_WINDOW = 50, 1000, 20160
MAX_EVENT_T = 86400

ENGAGEMENT_FIELDS = frozenset({"business_id", "state", "time_zone", "caller_state", "business_numbers",
                               "business_hours", "consent", "proposed"})
CONSENT_FIELDS = frozenset({"call_test", "text_test", "recorded_at", "window_local", "max_calls", "max_texts",
                            "used_calls", "used_texts", "callback_window_minutes"})
PROPOSAL_FIELDS = frozenset({"call_id", "channel", "at", "record_audio", "disclosure", "message"})
RECORDING_FIELDS = frozenset({"call_id", "dialed_at", "events"})
INBOUND_FIELDS = frozenset({"at", "from", "channel"})

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)
_TIME_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2})Z", re.ASCII)
_HM_RE = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])", re.ASCII)
_PHONE_RE = re.compile(r"\+1[2-9][0-9]{2}[2-9][0-9]{6}", re.ASCII)
_ZONE_RE = re.compile(r"[A-Za-z]{1,20}(?:/[A-Za-z0-9_+-]{1,30}){1,2}", re.ASCII)
_DIGITS_RE = re.compile(r"[0-9*#]{1,16}", re.ASCII)
_NOT_WORD = re.compile(r"[^a-z0-9]+", re.ASCII)


# ---------------------------------------------------------------- results
@dataclass(frozen=True)
class PlannedContact:
    call_id: str
    channel: str
    at: str                             # UTC instant as given
    local_time: Optional[str]           # "YYYY-MM-DDTHH:MM" in the business's zone; None when the zone is unsupported
    decision: str                       # "place" or "refuse"
    reasons: tuple                      # empty exactly when placed


@dataclass(frozen=True)
class AfterHoursPlan:
    business_id: str
    agent_id: str
    contacts: tuple                     # PlannedContact, in time order (ties by call_id)
    external_calls: int = 0             # cost per run: no network, no telephony, no LLM


@dataclass(frozen=True)
class Callback:
    happened: bool                      # a callback from the business within the measurement window
    minutes: Optional[int]              # minutes from the contact to the first credited inbound, late ones included
    from_number: Optional[str]
    channel: Optional[str]
    after_window: bool


@dataclass(frozen=True)
class CallResult:
    call_id: str
    outcome: str                        # one of OUTCOMES
    ring_count: Optional[int]
    forwarded: Optional[bool]
    ivr_menu: Optional[bool]
    review_reason: Optional[str]        # set exactly when outcome is "needs_review"
    callback: Callback


@dataclass(frozen=True)
class TextResult:
    call_id: str
    callback: Callback


@dataclass(frozen=True)
class HarnessViolation:
    call_id: str
    reason: str


@dataclass(frozen=True)
class AfterHoursReport:
    business_id: str
    agent_id: str
    plan: AfterHoursPlan
    calls: tuple                        # CallResult, placed calls not in harness_violations, in plan order
    texts: tuple                        # TextResult, placed texts not in harness_violations, in plan order
    harness_violations: tuple           # HarnessViolation, sorted by call_id
    ignored_inbound: int                # inbound from a number not the business's, or before any contact
    external_calls: int = 0


# ---------------------------------------------------------------- validation helpers
def _exact_keys(obj: object, fields: frozenset, what: str) -> dict:
    if type(obj) is not dict:
        raise ValueError(f"{what} must be an object")
    for k in obj:
        if type(k) is not str:
            raise ValueError(f"{what}: every field name must be text")
    if set(obj) != fields:
        raise ValueError(f"{what} must hold exactly the fields {sorted(fields)}")
    return obj


def _text(value: object, what: str, limit: int = MAX_TEXT) -> str:
    if type(value) is not str or len(value) > limit:
        raise ValueError(f"{what} must be text of at most {limit} characters")
    return value


def _choice(value: object, allowed: tuple, what: str) -> str:
    if type(value) is not str or value not in allowed:
        raise ValueError(f"{what} must be exactly one of {allowed}")
    return value


def _flag(value: object, what: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{what} must be true or false")
    return value


def _int(value: object, lo: int, hi: int, what: str) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{what} must be an int from {lo} to {hi}")
    return value


def _id(value: object, what: str) -> str:
    if type(value) is not str or not _ID_RE.fullmatch(value):
        raise ValueError(f"{what} must be 1-128 ASCII letters, digits or . _ : -")
    return value


def _phone(value: object, what: str) -> str:
    if type(value) is not str or not _PHONE_RE.fullmatch(value):
        raise ValueError(f"{what} must be an E.164 North American number (+1 and 10 digits)")
    return value


def _instant(value: object, what: str) -> datetime:
    m = _TIME_RE.fullmatch(value) if type(value) is str else None
    if not m:
        raise ValueError(f"{what} must be a UTC instant YYYY-MM-DDTHH:MMZ")
    y, mo, d, h, mi = (int(g) for g in m.groups())
    if not MIN_YEAR <= y <= MAX_YEAR:
        raise ValueError(f"{what}: the year must be {MIN_YEAR}-{MAX_YEAR}")
    try:
        return datetime(y, mo, d, h, mi)
    except ValueError:
        raise ValueError(f"{what} is not a real date and time") from None


def _hm(value: object, what: str) -> int:
    m = _HM_RE.fullmatch(value) if type(value) is str else None
    if not m:
        raise ValueError(f"{what} must be HH:MM (00:00-23:59)")
    return int(m.group(1)) * 60 + int(m.group(2))


def _list(value: object, limit: int, what: str) -> list:
    if type(value) is not list or len(value) > limit:
        raise ValueError(f"{what} must be a list of at most {limit} items")
    return value


# ---------------------------------------------------------------- local time (fixed US rule)
def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def _offset_minutes(utc: datetime, zone: str) -> int:
    std, dst = SUPPORTED_ZONES[zone]
    if not dst:
        return std
    start = datetime.combine(_nth_sunday(utc.year, 3, 2), datetime.min.time()) + timedelta(minutes=120 - std)
    end = datetime.combine(_nth_sunday(utc.year, 11, 1), datetime.min.time()) + timedelta(minutes=120 - (std + 60))
    return std + 60 if start <= utc < end else std


def _local(utc: datetime, zone: str) -> datetime:
    return utc + timedelta(minutes=_offset_minutes(utc, zone))


# ---------------------------------------------------------------- engagement
@dataclass(frozen=True)
class _Proposal:
    call_id: str
    channel: str
    at: datetime
    at_text: str
    record_audio: bool
    disclosure: str
    message: str


@dataclass(frozen=True)
class _Engagement:
    business_id: str
    state: str
    caller_state: str
    zone: str
    numbers: frozenset
    hours: dict                         # weekday -> (open, close) minutes or None
    consent_call: bool
    consent_text: bool
    recorded_at: Optional[datetime]
    window: tuple
    left: dict
    callback_window: int
    proposals: tuple


def _read_engagement(engagement: object) -> _Engagement:
    e = _exact_keys(engagement, ENGAGEMENT_FIELDS, "the engagement")
    bid = _id(e["business_id"], "business_id")
    state = _choice(e["state"], tuple(sorted(US_STATES)), "state")
    caller_state = _choice(e["caller_state"], tuple(sorted(US_STATES)), "caller_state")
    zone = e["time_zone"]
    if type(zone) is not str or not _ZONE_RE.fullmatch(zone):
        raise ValueError("time_zone must be an IANA zone name such as America/Los_Angeles")
    nums = _list(e["business_numbers"], MAX_NUMBERS, "business_numbers")
    if not nums:
        raise ValueError("business_numbers must hold at least the main number")
    numbers = [_phone(n, "business_numbers") for n in nums]
    if len(set(numbers)) != len(numbers):
        raise ValueError("business_numbers must not repeat a number")
    hours_in = _exact_keys(e["business_hours"], frozenset(WEEKDAYS), "business_hours")
    hours = {}
    for day in WEEKDAYS:
        h = hours_in[day]
        if h is None:
            hours[day] = None
            continue
        if type(h) is not list or len(h) != 2:
            raise ValueError(f"business_hours.{day} must be null or [open, close]")
        o, c = _hm(h[0], f"business_hours.{day}"), _hm(h[1], f"business_hours.{day}")
        if not o < c:
            raise ValueError(f"business_hours.{day}: open must be before close (hours may not cross midnight)")
        hours[day] = (o, c)
    c = _exact_keys(e["consent"], CONSENT_FIELDS, "consent")
    call_ok = _flag(c["call_test"], "consent.call_test")
    text_ok = _flag(c["text_test"], "consent.text_test")
    recorded_at = None if c["recorded_at"] is None else _instant(c["recorded_at"], "consent.recorded_at")
    w = c["window_local"]
    if type(w) is not list or len(w) != 2:
        raise ValueError("consent.window_local must be [start, end]")
    window = (_hm(w[0], "consent.window_local"), _hm(w[1], "consent.window_local"))
    left = {"call": _int(c["max_calls"], 0, MAX_LIMIT, "consent.max_calls")
            - _int(c["used_calls"], 0, MAX_USED, "consent.used_calls"),
            "text": _int(c["max_texts"], 0, MAX_LIMIT, "consent.max_texts")
            - _int(c["used_texts"], 0, MAX_USED, "consent.used_texts")}
    cb_window = _int(c["callback_window_minutes"], 1, MAX_CALLBACK_WINDOW, "consent.callback_window_minutes")
    proposals, seen = [], set()
    for p in _list(e["proposed"], MAX_PROPOSED, "proposed"):
        p = _exact_keys(p, PROPOSAL_FIELDS, "a proposed contact")
        cid = _id(p["call_id"], "call_id")
        if cid in seen:
            raise ValueError(f"call_id {cid} is proposed twice")
        seen.add(cid)
        channel = _choice(p["channel"], CHANNELS, "channel")
        record = _flag(p["record_audio"], "record_audio")
        if channel == "text" and record:
            raise ValueError("a text cannot be recorded (record_audio must be false)")
        proposals.append(_Proposal(cid, channel, _instant(p["at"], "at"), p["at"], record,
                                   _choice(p["disclosure"], DISCLOSURES, "disclosure"),
                                   _text(p["message"], "message")))
    proposals.sort(key=lambda x: (x.at, x.call_id))
    return _Engagement(bid, state, caller_state, zone, frozenset(numbers), hours, call_ok, text_ok, recorded_at,
                       window, left, cb_window, tuple(proposals))


def _in_window(minute: int, window: tuple) -> bool:
    start, end = window
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end          # crosses midnight (start > end; equal is gated before)


def _plan(e: _Engagement, now: datetime) -> AfterHoursPlan:
    zone_ok = e.zone in SUPPORTED_ZONES
    left = dict(e.left)
    out = []
    for p in e.proposals:
        loc = _local(p.at, e.zone) if zone_ok else None
        consent = e.recorded_at is not None and (e.consent_call if p.channel == "call" else e.consent_text)
        reasons = [r for r, on in (("consent_missing", not consent), ("time_zone_unsupported", not zone_ok),
                                   ("consent_window_empty", e.window[0] == e.window[1])) if on]
        if not reasons:
            minute = loc.hour * 60 + loc.minute
            hours = e.hours[WEEKDAYS[loc.weekday()]]
            two_party = e.state in ALL_PARTY_CONSENT_STATES or e.caller_state in ALL_PARTY_CONSENT_STATES
            reasons = [r for r, on in (
                ("consent_after_test", not e.recorded_at < p.at),
                ("time_passed", p.at < now),
                ("outside_window", not _in_window(minute, e.window)),
                ("inside_business_hours", hours is not None and hours[0] <= minute < hours[1]),
                ("recording_without_disclosure", p.record_audio and p.disclosure != "all_party_notice" and two_party),
                ("script_not_approved", p.message != (CALL_SCRIPT if p.channel == "call" else TEXT_SCRIPT)),
            ) if on]
            if not reasons:
                if left[p.channel] > 0:
                    left[p.channel] -= 1
                else:
                    reasons = ["over_limit"]
        out.append(PlannedContact(p.call_id, p.channel, p.at_text,
                                  loc.strftime("%Y-%m-%dT%H:%M") if loc is not None else None,
                                  "refuse" if reasons else "place", tuple(reasons)))
    return AfterHoursPlan(e.business_id, AGENT_ID, tuple(out))


def plan_tests(engagement: dict, *, now: str) -> AfterHoursPlan:
    """Decide which proposed test contacts may be placed. Malformed input raises ValueError and nothing else."""
    try:
        return _plan(_read_engagement(engagement), _instant(now, "now"))
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the engagement cannot be read") from exc


# ---------------------------------------------------------------- recordings
def _read_events(events: object, cid: str) -> list:
    evs = _list(events, MAX_EVENTS, f"recording {cid}: events")
    out = []
    for ev in evs:
        if type(ev) is not dict or "type" not in ev:
            raise ValueError(f"recording {cid}: every event must be an object with a type")
        kind = _choice(ev["type"], tuple(EVENT_FIELDS), f"recording {cid}: event type")
        _exact_keys(ev, EVENT_FIELDS[kind] | {"t", "type"}, f"recording {cid}: a {kind} event")
        _int(ev["t"], 0, MAX_EVENT_T, f"recording {cid}: event t")
        if "text" in ev:
            _text(ev["text"], f"recording {cid}: {kind} text")
        if kind == "forwarded":
            _phone(ev["to"], f"recording {cid}: forwarded to")
        if kind == "dtmf" and (type(ev["digits"]) is not str or not _DIGITS_RE.fullmatch(ev["digits"])):
            raise ValueError(f"recording {cid}: dtmf digits must be 1-16 of 0-9 * #")
        if kind == "hangup":
            _choice(ev["by"], HANGUP_BY, f"recording {cid}: hangup by")
        out.append(ev)
    return out


def _readable(text: str) -> Optional[str]:
    """The greeting as a fixed form, or None when it holds anything but printable ASCII after NFKC."""
    folded = unicodedata.normalize("NFKC", text)
    if any(not " " <= ch <= "~" for ch in folded):
        return None
    return " ".join(_NOT_WORD.sub(" ", folded.casefold()).split())


def _classify(events: list) -> tuple:
    """(outcome, ring_count, forwarded, ivr_menu, review_reason)."""
    def review(reason: str) -> tuple:
        return "needs_review", None, None, None, reason

    kinds = [ev["type"] for ev in events]
    if kinds.count("hangup") == 0:
        return review("recording_truncated")
    if (kinds[0] != "dial" or events[0]["t"] != 0 or kinds.count("dial") != 1 or kinds.count("hangup") != 1
            or kinds[-1] != "hangup" or kinds.count("connected") > 1
            or any(events[i]["t"] > events[i + 1]["t"] for i in range(len(events) - 1))):
        return review("recording_unreadable")
    pos = kinds.index("connected") if "connected" in kinds else len(kinds)
    before, after = kinds[:pos], kinds[pos + 1:]
    if any(k in AUDIO_AFTER_CONNECT for k in before) or any(k in ("ring", "forwarded") for k in after):
        return review("recording_unreadable")
    rings, forwarded = before.count("ring"), "forwarded" in before
    if pos == len(kinds):
        if rings == 0:
            return review("call_failed")
        return "no_answer", rings, forwarded, False, None
    tail = events[pos + 1:]
    greetings = [_readable(ev["text"]) for ev in tail if ev["type"] == "greeting"]
    if any(g is None for g in greetings):
        return review("unreadable_text")
    menu = "menu" in after
    first_said = after.index("caller_speech") if "caller_speech" in after else None
    live = first_said is not None and "callee_speech" in after[first_said + 1:]
    tone = "beep" in after
    full = any(g in FULL_MAILBOX_FORMS for g in greetings)
    if live:
        return "answered", rings, forwarded, menu, None
    if tone and full:
        return review("mailbox_full_with_record_tone")
    if tone:
        return "voicemail", rings, forwarded, menu, None
    if full:
        return "mailbox_full", rings, forwarded, menu, None
    if menu:
        return "no_answer", rings, forwarded, menu, None
    return review("unrecognised_after_connect")


def _evaluate(engagement: object, now: object, recordings: object, inbound: object) -> AfterHoursReport:
    e = _read_engagement(engagement)
    plan = _plan(e, _instant(now, "now"))
    recs = {}
    for r in _list(recordings, MAX_RECORDINGS, "recordings"):
        r = _exact_keys(r, RECORDING_FIELDS, "a recording")
        cid = _id(r["call_id"], "recording call_id")
        if cid in recs:
            raise ValueError(f"call_id {cid} has two recordings")
        recs[cid] = (_instant(r["dialed_at"], f"recording {cid}: dialed_at"), r["dialed_at"],
                     _read_events(r["events"], cid))
    msgs = []
    for m in _list(inbound, MAX_INBOUND, "inbound"):
        m = _exact_keys(m, INBOUND_FIELDS, "an inbound message")
        msgs.append((_instant(m["at"], "inbound at"), _phone(m["from"], "inbound from"),
                     _choice(m["channel"], CHANNELS, "inbound channel")))

    by_id = {c.call_id: c for c in plan.contacts}
    placed = {c.call_id: c for c in plan.contacts if c.decision == "place"}
    proposal_at = {p.call_id: p.at for p in e.proposals}
    violations = []
    for cid, (dialed, dialed_text, events) in recs.items():
        if cid not in by_id:
            reason = "unknown_call_id"
        elif cid not in placed or placed[cid].channel != "call":
            reason = "not_approved"
        elif dialed_text != placed[cid].at:
            reason = "dialed_at_mismatch"
        elif any(ev["type"] == "caller_speech" and ev["text"] != CALL_SCRIPT for ev in events):
            reason = "script_mismatch"
        else:
            continue
        violations.append(HarnessViolation(cid, reason))
    bad = {v.call_id for v in violations}

    targets = sorted([(proposal_at[cid], cid) for cid in placed] +
                     [(recs[cid][0], cid) for cid in recs if cid not in placed])
    first, ignored = {}, 0
    for when, frm, channel in sorted(msgs):
        credited = None
        for t, cid in targets:
            if t <= when:
                credited = cid
            else:
                break
        if frm not in e.numbers or credited is None:
            ignored += 1
            continue
        if credited not in first:
            first[credited] = (when, frm, channel)

    def callback(cid: str) -> Callback:
        if cid not in first:
            return Callback(False, None, None, None, False)
        when, frm, channel = first[cid]
        minutes = int((when - proposal_at[cid]).total_seconds()) // 60
        late = minutes > e.callback_window
        return Callback(not late, minutes, frm, channel, late)

    calls, texts = [], []
    for c in plan.contacts:
        if c.decision != "place" or c.call_id in bad:
            continue
        if c.channel == "text":
            texts.append(TextResult(c.call_id, callback(c.call_id)))
            continue
        got = _classify(recs[c.call_id][2]) if c.call_id in recs else ("needs_review", None, None, None,
                                                                        "recording_missing")
        calls.append(CallResult(c.call_id, *got, callback(c.call_id)))
    return AfterHoursReport(e.business_id, AGENT_ID, plan, tuple(calls), tuple(texts),
                            tuple(sorted(violations, key=lambda v: v.call_id)), ignored)


def evaluate(engagement: dict, *, now: str, recordings: list, inbound: list) -> AfterHoursReport:
    """Re-plan, then classify the harness's recordings and credit callbacks. ValueError and nothing else escapes."""
    try:
        return _evaluate(engagement, now, recordings, inbound)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the recordings cannot be read") from exc
