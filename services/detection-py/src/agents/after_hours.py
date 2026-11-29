"""
Agent: RR-S2 after-hours response tester, consented (MVP spec v0.1, service-business detection; AEGIS rounds 1-4
rulings, the planner-margin ruling and rounds 5-6 applied Nov 29 2026).
Single job: decide which consented test calls and texts may be placed after hours (or refuse each, with every
reason), then check the harness's evidence of what it did and say what a caller experienced.

At MVP the agent is the deterministic planner plus evaluator. It has no telephony: it places nothing, performs no
network I/O, reads no clock (the planning time is an input), uses no randomness and imports only the standard
library. The harness that would place calls does not exist yet; live wiring is OFF and fails closed by not existing.

Planner (``plan_tests(engagement, *, now)``; ``now`` is the planning time). A proposed contact is placed only if ALL
of these hold; otherwise it is refused and every reason that applies is listed, in this order:
- business-level gates (when any applies, only these are listed):
  ``consent_missing`` (the channel's consent flag is not true, or ``recorded_at`` is null);
  ``consent_other_business`` (the consent record's ``business_id`` is not this business);
  ``consent_not_yet_recorded`` (``recorded_at`` is after the planning time; equal is allowed);
  ``time_zone_unsupported`` (the zone is not in SUPPORTED_ZONES);
  ``zone_state_mismatch`` (the state is not in STATE_ZONES, or the zone is not one of that state's zones);
  ``consent_window_empty`` (start == end);
- ``consent_after_test``: consent must be recorded strictly before the contact (equal is refused);
- ``consent_expired``: ``expires_at`` (optional) is at or before the contact;
- ``consent_revoked``: ``revoked_at`` (optional) is at or before the contact;
- ``time_passed``: the contact is before the planning time (exactly the planning time is allowed);
- ``outside_window``: the business's local time must be inside the consented window (start inclusive, end
  exclusive; a window whose start is after its end crosses midnight, so 22:00-00:00 is 22:00 to 23:59);
- ``inside_business_hours``: an after-hours test is never placed while the business is open (open inclusive, close
  exclusive, so a contact exactly at closing time is after hours);
- ``no_room_for_full_call`` (calls only; listed only when the dial itself is inside the window and after hours): the
  whole CLOSED interval [dial, dial + MAX_CALL_SECONDS] must be inside the window (end exclusive) and outside business
  hours, and must end strictly before ``expires_at`` and ``revoked_at`` (round 5: consent covers the whole call).
  "Inside consent" for the dial itself also means not expired or revoked at the dial. So a dial exactly 10 minutes before the window ends or before opening time is refused (its last possible
  second would sit on the boundary), and 11 minutes before is placed. A window shorter than 10 minutes refuses every
  call. Texts are instants and are unchanged;
- ``recording_without_disclosure``: a recorded call needs ``disclosure == "all_party_notice"`` when the business's
  state OR the caller's state is in ALL_PARTY_CONSENT_STATES;
- ``script_not_approved``: the message must equal CALL_SCRIPT (calls) or TEXT_SCRIPT (texts) exactly, character for
  character, so every test identifies itself as a test and none poses as a customer (no fake lead);
- ``over_limit``: in time order (ties by call_id), contacts with no other reason use up ``max - used`` for their
  channel; a refused contact never uses the limit.
Local time: the instant is UTC; the agent converts it with a FIXED RULE, not the caller's offset and not the
system's time-zone data: the US rule in force since 2007 (daylight time from 02:00 local standard time on the second
Sunday of March to 02:00 local daylight time on the first Sunday of November). America/Phoenix never observes DST.
Instants must be in the years 2007-2037; the rule is assumed unchanged over that span.

Evaluator (``evaluate(engagement, *, planned_at, recordings, sent_texts, inbound)``). ``planned_at`` is the planning
time the plan was made with; the evaluator re-plans with it (it never trusts a plan it is handed) and reads no
evaluation time: whether a contact happened is read only from the harness's evidence. Then:
- ``harness_violations``: one reason per evidence id, the first that applies, in this order:
  ``unplanned_contact`` (an id that was never proposed, more than one recording or send record for one id, or more
  than one dial inside one recording: a retry is a contact the plan did not make);
  ``not_approved`` (evidence for a contact the plan refused, or of the other channel);
  ``dialed_at_mismatch`` (dialled or sent at another instant than planned);
  for calls: ``recording_unreadable`` (the events do not fit the one grammar: the first event is a dial at t=0 and
  there is no other dial; times never go backwards, so list order is time order; the first connect sign (connect
  event, greeting, menu, record tone or callee_speech) is an explicit connect and there is no second connect; our
  caller speaks or presses keys only after the connect; no ring or forward after it; exactly one hangup and it is the
  last event, at most MAX_CALL_SECONDS (600) after the dial). Every conduct check below runs only on a recording
  that fits;
  ``conduct_outside_window`` (round 4: the WHOLE call must be inside consent: some event's instant, the dial instant
  plus its t in seconds, is at or after ``expires_at`` or ``revoked_at`` (round 5), or its local time is outside the
  consented window or inside business hours, at second resolution);
  ``script_mismatch`` (our caller said a line other than CALL_SCRIPT or RECORDING_NOTICE);
  ``notice_on_unrecorded`` (RECORDING_NOTICE said on a call planned with ``record_audio`` false: a false statement);
  ``recorded_without_approval`` (a call planned with ``record_audio`` false whose recording holds any of the
  business's side: a greeting, menu or callee_speech event; a transcript counts as a recording);
  ``recording_notice_missing`` (a recorded call in an all-party state with any connect sign, without our caller
  saying RECORDING_NOTICE before the first greeting, menu or callee_speech: stricter than "before any
  callee_speech");
  ``test_not_identified`` (recorded or not: the call connected and our caller did not say CALL_SCRIPT after the
  connect and before the hangup; or a callee_speech came with no CALL_SCRIPT before the first one; or a record tone with no
  CALL_SCRIPT after the first one. A call that only rang is exempt); for texts: ``test_not_identified`` (the sent
  body is not TEXT_SCRIPT exactly). A violating contact gets no outcome and no callback credit.
- per placed call, the outcome a caller experienced, decided in this order (the first rule that applies wins):
  1. ``needs_review`` (a person listens) when the recording is missing (``recording_missing``); it never connected
     and never rang (``call_failed``); or a greeting is not printable ASCII, or is changed by NFKC
     (``unreadable_text``: such text is refused, never folded into a fixed form). A recording that does not fit
     the grammar is never classified: it is the violation ``recording_unreadable``;
  2. ``no_answer`` when it rang and never connected;
  3. an unrecorded call that connected: ``voicemail`` when a record tone is heard, otherwise ``needs_review``
     (``not_recorded``: nobody can say what the caller heard);
  4. ``answered`` when the callee speaks (identification already required CALL_SCRIPT before it): a person, an
     answering service after a forward, or a person reached through a menu;
  5. ``needs_review`` (``mailbox_full_with_record_tone``) when a full-mailbox greeting is followed by a record tone;
  6. ``voicemail`` when a record tone is heard;
  7. ``mailbox_full`` when a greeting, case-folded and with every run of characters other than a-z and 0-9 read as
     one space, is exactly one of FULL_MAILBOX_FORMS;
  8. ``no_answer`` when a menu played and nobody answered (an IVR that answers then drops, or loops);
  9. otherwise ``needs_review`` (``unrecognised_after_connect``).
  ``ring_count`` (rings before the line connected), ``forwarded`` and ``ivr_menu`` are reported for classified
  calls and are None for ``needs_review``.
- per placed text: ``review_reason`` is ``send_record_missing`` when the harness has no send record for it.
- callbacks. Targets are every evidence record at its own evidenced instant (dial or send time: violating,
  unplanned and retried contacts included, every record of a retry), every placed contact with no evidence at its
  planned instant, and, for evidence of a proposed contact at another instant than planned, its planned instant too
  (so it absorbs from the earlier of the two and a harness cannot move credit onto an earlier clean contact). Only
  inbound from one of the business's own numbers (``business_numbers``, so a second number of the business counts)
  is read; any other number is ignored. Inbound is taken in the total order (time, from, channel) with a call before
  a text. Each one goes to the latest target at or before it, and to no other:
  - if that target is a violating contact, or a placed contact with no recording or send record (no evidence, no
    credit), the inbound is absorbed: it is credited to no one and listed in ``absorbed_callbacks`` with the reason
    (the violation's reason, or ``no_evidence``); if two different contacts share that latest instant it is absorbed
    as ``simultaneous_contacts``;
  - if the inbound is at or after ``expires_at`` or ``revoked_at``, it is absorbed as ``consent_ended``: expiry or
    revocation ends all measurement (round 6);
  - if that target is one of our calls and the inbound is at or before our hangup (the dial instant plus the
    hangup's t), it is absorbed as ``during_our_call``: a callback counts only after our call ended (round 4);
  - otherwise the first such inbound is that contact's callback; later ones are counted in ``ignored_inbound``.
  ``minutes`` is measured from the target's instant; ``happened`` is true only when minutes <=
  ``callback_window_minutes``; a later one is reported with ``after_window`` true and ``happened`` false.

Validation (inverted default): every object holds exactly its listed keys (the consent record's ``expires_at`` and
``revoked_at`` may be absent or null); strings, ints and bools are checked with exact types (bool is not int, str
subclasses are refused); times are ``YYYY-MM-DDTHH:MMZ``; phones are E.164 NANP (``+1`` and 10 digits, area code and
exchange 2-9); sizes are bounded. Malformed input raises ValueError and nothing else; the caller's input is only
read, never changed. Messages, scripts and sent bodies are compared exactly, with no normalisation, so any
look-alike, invisible or NFKC-equivalent character makes them "not approved" or "not identified".

Disclosed limits: ALL_PARTY_CONSENT_STATES and STATE_ZONES are UNVERIFIED. The state list is deliberately inclusive
(it lists states where the rule for phone calls is disputed or applies only to some recordings), so it can
over-require a disclosure, never under-require one for a listed state; it is not legal advice and needs counsel's
review. STATE_ZONES covers 18 states (the all-party list and the pool's states); any other state is refused, and the
Navajo Nation (Arizona on Mountain time with DST) is not modelled, so Arizona allows only America/Phoenix. The
full-mailbox forms and the event vocabulary are English and fixed; the agent cannot hear audio, so a harness that
mislabels an event misleads it. Holidays are not modelled (a holiday closure is read as normal hours). Business
hours may not cross midnight.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

AGENT = "RR-S2"
AGENT_ID = "after-hours-v2"

CALL_SCRIPT = ("This is a scheduled test call from Z Best Media, placed with the business's written consent to check "
               "after-hours response. This is not a customer and no service is needed.")
TEXT_SCRIPT = ("Test message from Z Best Media, sent with the business's written consent to check after-hours "
               "response. This is not a customer request.")
RECORDING_NOTICE = "This call is recorded by Z Best Media for a consented after-hours test."

# UNVERIFIED, deliberately inclusive: states commonly listed as requiring every party's consent to record a call.
ALL_PARTY_CONSENT_STATES = frozenset({"CA", "CT", "DE", "FL", "IL", "MD", "MA", "MI", "MT", "NV", "NH", "OR", "PA",
                                      "WA"})
US_STATES = frozenset("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ "
                      "NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
# zone -> (standard UTC offset in minutes, observes US daylight time)
SUPPORTED_ZONES = {"America/New_York": (-300, True), "America/Chicago": (-360, True),
                   "America/Denver": (-420, True), "America/Phoenix": (-420, False),
                   "America/Los_Angeles": (-480, True)}
_LA, _DEN, _PHX, _CHI, _NYC = ("America/Los_Angeles", "America/Denver", "America/Phoenix", "America/Chicago",
                               "America/New_York")
# UNVERIFIED where a state spans zones (OR: Malheur County; TX: El Paso area; FL: the western panhandle;
# MI: four Upper Peninsula counties). A state not listed is refused. Arizona: Phoenix only (Navajo Nation not modelled).
STATE_ZONES = {
    "CA": frozenset({_LA}), "NV": frozenset({_LA}), "WA": frozenset({_LA}), "OR": frozenset({_LA, _DEN}),
    "AZ": frozenset({_PHX}), "CO": frozenset({_DEN}), "MT": frozenset({_DEN}), "TX": frozenset({_CHI, _DEN}),
    "IL": frozenset({_CHI}), "FL": frozenset({_NYC, _CHI}), "MI": frozenset({_NYC, _CHI}), "NY": frozenset({_NYC}),
    "PA": frozenset({_NYC}), "CT": frozenset({_NYC}), "DE": frozenset({_NYC}), "MD": frozenset({_NYC}),
    "MA": frozenset({_NYC}), "NH": frozenset({_NYC}),
}
FULL_MAILBOX_FORMS = frozenset({"the mailbox is full and cannot accept any messages at this time",
                                "the mailbox you are trying to reach is full", "sorry this mailbox is full goodbye",
                                "the voice mailbox is full please try again later"})

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CHANNELS = ("call", "text")
CHANNEL_ORDER = {"call": 0, "text": 1}              # same-minute inbound: a call before a text
DISCLOSURES = ("all_party_notice", "none")
OUTCOMES = ("answered", "voicemail", "mailbox_full", "no_answer", "needs_review")
GATE_REASONS = ("consent_missing", "consent_other_business", "consent_not_yet_recorded", "time_zone_unsupported",
                "zone_state_mismatch", "consent_window_empty")
CONTACT_REASONS = ("consent_after_test", "consent_expired", "consent_revoked", "time_passed", "outside_window",
                   "inside_business_hours", "no_room_for_full_call", "recording_without_disclosure",
                   "script_not_approved")
VIOLATIONS = ("unplanned_contact", "not_approved", "dialed_at_mismatch", "recording_unreadable",
              "conduct_outside_window", "script_mismatch", "notice_on_unrecorded",
              "recorded_without_approval", "recording_notice_missing", "test_not_identified")
ABSORB_REASONS = VIOLATIONS + ("no_evidence", "simultaneous_contacts", "consent_ended", "during_our_call")
EVENT_FIELDS = {"dial": frozenset(), "ring": frozenset(), "forwarded": frozenset({"to"}), "connected": frozenset(),
                "greeting": frozenset({"text"}), "menu": frozenset({"text"}), "dtmf": frozenset({"digits"}),
                "beep": frozenset(), "caller_speech": frozenset({"text"}), "callee_speech": frozenset({"text"}),
                "hangup": frozenset({"by"})}
BUSINESS_SIDE = frozenset({"greeting", "menu", "callee_speech"})      # what only a recording or transcript can hold
CONNECT_SIGNS = BUSINESS_SIDE | {"connected", "beep"}                 # the line connected (anything past ringing)
OURS_AFTER_CONNECT = frozenset({"caller_speech", "dtmf"})              # what our caller can only do once connected
OUR_LINES = (CALL_SCRIPT, RECORDING_NOTICE)
HANGUP_BY = ("caller", "callee", "network")

MIN_YEAR, MAX_YEAR = 2007, 2037
MAX_PROPOSED, MAX_RECORDINGS, MAX_EVENTS, MAX_INBOUND, MAX_NUMBERS = 100, 200, 500, 1000, 10
MAX_TEXT = 2000
MAX_LIMIT, MAX_USED, MAX_CALLBACK_WINDOW = 50, 1000, 20160
MAX_EVENT_T = 86400                 # schema bound for an event's t; the grammar's bound is MAX_CALL_SECONDS
MAX_CALL_SECONDS = 600              # a recording whose hangup is later than this is recording_unreadable (round 4)

ENGAGEMENT_FIELDS = frozenset({"business_id", "state", "time_zone", "caller_state", "business_numbers",
                               "business_hours", "consent", "proposed"})
CONSENT_FIELDS = frozenset({"business_id", "call_test", "text_test", "recorded_at", "window_local", "max_calls",
                            "max_texts", "used_calls", "used_texts", "callback_window_minutes"})
CONSENT_OPTIONAL = frozenset({"expires_at", "revoked_at"})
PROPOSAL_FIELDS = frozenset({"call_id", "channel", "at", "record_audio", "disclosure", "message"})
RECORDING_FIELDS = frozenset({"call_id", "dialed_at", "events"})
SENT_TEXT_FIELDS = frozenset({"call_id", "sent_at", "body"})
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
    planned_at: str                     # the planning time the plan was made with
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
    review_reason: Optional[str]        # "send_record_missing" when the harness has no send record, else None
    callback: Callback


@dataclass(frozen=True)
class HarnessViolation:
    call_id: str
    reason: str                         # one of VIOLATIONS


@dataclass(frozen=True)
class AbsorbedCallback:
    at: str                             # the inbound instant as given
    from_number: str                    # one of the business's numbers
    channel: str
    call_id: str                        # the contact it followed (the first id when several share that instant)
    reason: str                         # one of ABSORB_REASONS: why it is credited to no one


@dataclass(frozen=True)
class AfterHoursReport:
    business_id: str
    agent_id: str
    plan: AfterHoursPlan
    calls: tuple                        # CallResult, placed calls not in harness_violations, in plan order
    texts: tuple                        # TextResult, placed texts not in harness_violations, in plan order
    harness_violations: tuple           # HarnessViolation, sorted by call_id
    absorbed_callbacks: tuple           # AbsorbedCallback, in inbound order
    ignored_inbound: int                # inbound from another number, before any contact, or after a first callback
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
    consent_business: str
    consent_call: bool
    consent_text: bool
    recorded_at: Optional[datetime]
    expires_at: Optional[datetime]
    revoked_at: Optional[datetime]
    window: tuple
    left: dict
    callback_window: int
    proposals: tuple
    by_id: dict


def _optional_instant(c: dict, name: str) -> Optional[datetime]:
    value = c.get(name)
    return None if value is None else _instant(value, f"consent.{name}")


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
    c = e["consent"]
    if type(c) is not dict:
        raise ValueError("consent must be an object")
    present = frozenset(k for k in c if type(k) is str and k in CONSENT_OPTIONAL)
    _exact_keys(c, CONSENT_FIELDS | present, "consent")
    consent_business = _id(c["business_id"], "consent.business_id")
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
    proposals, seen = [], {}
    for p in _list(e["proposed"], MAX_PROPOSED, "proposed"):
        p = _exact_keys(p, PROPOSAL_FIELDS, "a proposed contact")
        cid = _id(p["call_id"], "call_id")
        if cid in seen:
            raise ValueError(f"call_id {cid} is proposed twice")
        channel = _choice(p["channel"], CHANNELS, "channel")
        record = _flag(p["record_audio"], "record_audio")
        if channel == "text" and record:
            raise ValueError("a text cannot be recorded (record_audio must be false)")
        prop = _Proposal(cid, channel, _instant(p["at"], "at"), p["at"], record,
                         _choice(p["disclosure"], DISCLOSURES, "disclosure"), _text(p["message"], "message"))
        seen[cid] = prop
        proposals.append(prop)
    proposals.sort(key=lambda x: (x.at, x.call_id))
    return _Engagement(bid, state, caller_state, zone, frozenset(numbers), hours, consent_business, call_ok, text_ok,
                       recorded_at, _optional_instant(c, "expires_at"), _optional_instant(c, "revoked_at"), window,
                       left, cb_window, tuple(proposals), seen)


def _in_window(minute: int, window: tuple) -> bool:
    start, end = window
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end          # crosses midnight (start > end; equal is gated before)


def _room_for_full_call(e: _Engagement, dial: datetime) -> bool:
    """True when the whole closed interval [dial, dial + MAX_CALL_SECONDS] is inside the consented window, outside
    business hours, and ends strictly before ``expires_at`` and ``revoked_at`` (round 5). Window and hours boundaries fall on whole minutes and a dial is a whole minute, so checking each
    whole minute in the interval and its end point decides every second of it."""
    last = dial + timedelta(seconds=MAX_CALL_SECONDS)
    for ends in (e.expires_at, e.revoked_at):     # round 5: consent must outlast the whole span, strictly
        if ends is not None and last >= ends:
            return False
    offsets = sorted(set(range(0, MAX_CALL_SECONDS, 60)) | {MAX_CALL_SECONDS})
    for off in offsets:
        loc = _local(dial + timedelta(seconds=off), e.zone)
        sec = loc.hour * 3600 + loc.minute * 60 + loc.second
        start, end = e.window[0] * 60, e.window[1] * 60
        inside = start <= sec < end if start < end else (sec >= start or sec < end)
        hours = e.hours[WEEKDAYS[loc.weekday()]]
        if not inside or (hours is not None and hours[0] * 60 <= sec < hours[1] * 60):
            return False
    return True


def _two_party(e: _Engagement) -> bool:
    return e.state in ALL_PARTY_CONSENT_STATES or e.caller_state in ALL_PARTY_CONSENT_STATES


def _plan(e: _Engagement, now: datetime, now_text: str) -> AfterHoursPlan:
    zone_ok = e.zone in SUPPORTED_ZONES
    zone_of_state = e.zone in STATE_ZONES.get(e.state, frozenset())
    left = dict(e.left)
    out = []
    for p in e.proposals:
        loc = _local(p.at, e.zone) if zone_ok else None
        consent = e.recorded_at is not None and (e.consent_call if p.channel == "call" else e.consent_text)
        reasons = [r for r, on in (
            ("consent_missing", not consent),
            ("consent_other_business", e.consent_business != e.business_id),
            ("consent_not_yet_recorded", e.recorded_at is not None and e.recorded_at > now),
            ("time_zone_unsupported", not zone_ok),
            ("zone_state_mismatch", not zone_of_state),
            ("consent_window_empty", e.window[0] == e.window[1])) if on]
        if not reasons:
            minute = loc.hour * 60 + loc.minute
            hours = e.hours[WEEKDAYS[loc.weekday()]]
            reasons = [r for r, on in (
                ("consent_after_test", not e.recorded_at < p.at),
                ("consent_expired", e.expires_at is not None and e.expires_at <= p.at),
                ("consent_revoked", e.revoked_at is not None and e.revoked_at <= p.at),
                ("time_passed", p.at < now),
                ("outside_window", not _in_window(minute, e.window)),
                ("inside_business_hours", hours is not None and hours[0] <= minute < hours[1]),
                ("no_room_for_full_call", p.channel == "call" and _in_window(minute, e.window)
                 and not (hours is not None and hours[0] <= minute < hours[1])
                 and not (e.expires_at is not None and e.expires_at <= p.at)
                 and not (e.revoked_at is not None and e.revoked_at <= p.at)
                 and not _room_for_full_call(e, p.at)),
                ("recording_without_disclosure",
                 p.record_audio and p.disclosure != "all_party_notice" and _two_party(e)),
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
    return AfterHoursPlan(e.business_id, AGENT_ID, now_text, tuple(out))


def plan_tests(engagement: dict, *, now: str) -> AfterHoursPlan:
    """Decide which proposed test contacts may be placed; ``now`` is the planning time. Malformed input raises
    ValueError and nothing else."""
    try:
        return _plan(_read_engagement(engagement), _instant(now, "now"), now)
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
    """The greeting as a fixed form, or None when it is not printable ASCII or NFKC would change it (refused, never
    folded: inverted default)."""
    if unicodedata.normalize("NFKC", text) != text or any(not " " <= ch <= "~" for ch in text):
        return None
    return " ".join(_NOT_WORD.sub(" ", text.casefold()).split())


def _canonical(events: list) -> bool:
    """The one event grammar a recording must fit (AEGIS round 3); anything else is recording_unreadable."""
    kinds = [ev["type"] for ev in events]
    if not kinds or kinds[0] != "dial" or events[0]["t"] != 0 or kinds.count("dial") != 1:
        return False
    if any(events[i]["t"] > events[i + 1]["t"] for i in range(len(events) - 1)):
        return False
    if kinds.count("hangup") != 1 or kinds[-1] != "hangup" or events[-1]["t"] > MAX_CALL_SECONDS:
        return False
    signs = [k for k in kinds if k in CONNECT_SIGNS]
    if signs and (signs[0] != "connected" or signs.count("connected") > 1):
        return False
    pos = kinds.index("connected") if "connected" in kinds else len(kinds)
    if any(k in OURS_AFTER_CONNECT for k in kinds[:pos]) or any(k in ("ring", "forwarded") for k in kinds[pos + 1:]):
        return False
    return True


def _outside_consent(e: _Engagement, dialed: datetime, events: list) -> bool:
    """True when any event's instant (dial + t seconds) is at or after ``expires_at`` or ``revoked_at`` (round 5), or
    its local time is outside the consented window or inside business hours (round 4: the whole call, not only the
    dial, must be inside consent). Second resolution."""
    start, end = e.window[0] * 60, e.window[1] * 60
    for ev in events:
        instant = dialed + timedelta(seconds=ev["t"])
        if any(ends is not None and instant >= ends for ends in (e.expires_at, e.revoked_at)):
            return True
        loc = _local(instant, e.zone)
        sec = loc.hour * 3600 + loc.minute * 60 + loc.second
        inside = start <= sec < end if start < end else (sec >= start or sec < end)
        hours = e.hours[WEEKDAYS[loc.weekday()]]
        if not inside or (hours is not None and hours[0] * 60 <= sec < hours[1] * 60):
            return True
    return False


def _call_violation(e: _Engagement, prop: _Proposal, events: list) -> Optional[str]:
    """The harness conduct rules for a placed call's recording, run on the canonical form only (one dial first, times
    in order, at most one connect and it is the first connect sign, one hangup last)."""
    kinds = [ev["type"] for ev in events]
    ours = [(i, ev["text"]) for i, ev in enumerate(events) if ev["type"] == "caller_speech"]
    if any(text not in OUR_LINES for _i, text in ours):
        return "script_mismatch"
    if not prop.record_audio and any(text == RECORDING_NOTICE for _i, text in ours):
        return "notice_on_unrecorded"
    theirs = [i for i, k in enumerate(kinds) if k in BUSINESS_SIDE]
    if not prop.record_audio and theirs:
        return "recorded_without_approval"
    if prop.record_audio and _two_party(e) and any(k in CONNECT_SIGNS for k in kinds):
        notice = next((i for i, text in ours if text == RECORDING_NOTICE), None)
        if notice is None or (theirs and notice > theirs[0]):
            return "recording_notice_missing"
    scripts = [i for i, text in ours if text == CALL_SCRIPT]
    if "connected" in kinds:            # canonical: the connect is the first connect sign; the hangup is last
        joined, end = kinds.index("connected"), len(kinds) - 1
        if not any(joined < i < end for i in scripts):
            return "test_not_identified"
    if "callee_speech" in kinds and not any(i < kinds.index("callee_speech") for i in scripts):
        return "test_not_identified"
    if "beep" in kinds and not any(i > kinds.index("beep") for i in scripts):
        return "test_not_identified"
    return None


def _classify(events: list, recorded: bool) -> tuple:
    """(outcome, ring_count, forwarded, ivr_menu, review_reason) for a recording with no violation."""
    def review(reason: str) -> tuple:
        return "needs_review", None, None, None, reason

    kinds = [ev["type"] for ev in events]          # canonical (checked as a violation before this)
    pos = kinds.index("connected") if "connected" in kinds else len(kinds)
    before, after = kinds[:pos], kinds[pos + 1:]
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
    tone = "beep" in after
    if not recorded:
        return ("voicemail", rings, forwarded, menu, None) if tone else review("not_recorded")
    full = any(g in FULL_MAILBOX_FORMS for g in greetings)
    if "callee_speech" in after:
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


def _evaluate(engagement: object, planned_at: object, recordings: object, sent_texts: object,
              inbound: object) -> AfterHoursReport:
    e = _read_engagement(engagement)
    plan = _plan(e, _instant(planned_at, "planned_at"), planned_at)
    evidence: dict = {}                 # call_id -> [(channel, instant, instant text, events or body)]
    for r in _list(recordings, MAX_RECORDINGS, "recordings"):
        r = _exact_keys(r, RECORDING_FIELDS, "a recording")
        cid = _id(r["call_id"], "recording call_id")
        evidence.setdefault(cid, []).append(("call", _instant(r["dialed_at"], f"recording {cid}: dialed_at"),
                                             r["dialed_at"], _read_events(r["events"], cid)))
    for m in _list(sent_texts, MAX_RECORDINGS, "sent_texts"):
        m = _exact_keys(m, SENT_TEXT_FIELDS, "a send record")
        cid = _id(m["call_id"], "send record call_id")
        evidence.setdefault(cid, []).append(("text", _instant(m["sent_at"], f"send record {cid}: sent_at"),
                                             m["sent_at"], _text(m["body"], f"send record {cid}: body")))
    msgs = []
    for m in _list(inbound, MAX_INBOUND, "inbound"):
        m = _exact_keys(m, INBOUND_FIELDS, "an inbound message")
        msgs.append((_instant(m["at"], "inbound at"), m["at"], _phone(m["from"], "inbound from"),
                     _choice(m["channel"], CHANNELS, "inbound channel")))

    placed = {c.call_id: c for c in plan.contacts if c.decision == "place"}
    violations = []
    for cid, items in evidence.items():
        channel, _when, when_text, content = items[0]
        if (cid not in e.by_id or len(items) > 1
                or (channel == "call" and [ev["type"] for ev in content].count("dial") > 1)):
            reason = "unplanned_contact"
        elif cid not in placed or placed[cid].channel != channel:
            reason = "not_approved"
        elif when_text != placed[cid].at:
            reason = "dialed_at_mismatch"
        elif channel == "call" and not _canonical(content):
            reason = "recording_unreadable"
        elif channel == "call" and _outside_consent(e, e.by_id[cid].at, content):
            reason = "conduct_outside_window"
        elif channel == "text":
            reason = None if content == TEXT_SCRIPT else "test_not_identified"
        else:
            reason = _call_violation(e, e.by_id[cid], content)
        if reason:
            violations.append(HarnessViolation(cid, reason))
    bad = {v.call_id: v.reason for v in violations}

    # Callback targets: every evidence record at its own evidenced instant (violating, unplanned and retried ones
    # included), and every placed contact with no evidence at its planned instant. A target that is violating or
    # unevidenced absorbs the callbacks that follow it; credit never moves to a neighbouring contact.
    targets: dict = {}
    for cid, items in evidence.items():
        for item in items:
            targets[(item[1], cid)] = bad.get(cid)
            if cid in e.by_id and item[1] != e.by_id[cid].at:
                # evidenced at another instant than planned: it absorbs from the earlier of the two (round 3)
                targets[(e.by_id[cid].at, cid)] = bad.get(cid)
    for cid in placed:
        if cid not in evidence:
            targets[(e.by_id[cid].at, cid)] = "no_evidence"
    order = sorted(targets)
    # the instant our own call ended (dial + the hangup's t), for every placed call with a clean recording
    hung_up = {cid: e.by_id[cid].at + timedelta(seconds=evidence[cid][0][3][-1]["t"])
               for cid in placed if cid not in bad and cid in evidence and placed[cid].channel == "call"}
    first, absorbed, ignored = {}, [], 0
    for when, when_text, frm, channel in sorted(msgs, key=lambda m: (m[0], m[2], CHANNEL_ORDER[m[3]])):
        latest = None
        for t, _cid in order:
            if t <= when:
                latest = t
            else:
                break
        if frm not in e.numbers or latest is None:
            ignored += 1
            continue
        ids = sorted(cid for t, cid in order if t == latest)
        reason = "simultaneous_contacts" if len(ids) > 1 else targets[(latest, ids[0])]
        if reason is None and any(ends is not None and when >= ends for ends in (e.expires_at, e.revoked_at)):
            reason = "consent_ended"        # expiry or revocation ends all measurement (round 6)
        if reason is None and ids[0] in hung_up and when <= hung_up[ids[0]]:
            reason = "during_our_call"      # our call was still live: never a callback for it (round 4)
        if reason is not None:
            absorbed.append(AbsorbedCallback(when_text, frm, channel, ids[0], reason))
        elif ids[0] in first:
            ignored += 1
        else:
            first[ids[0]] = (when, latest, frm, channel)

    def callback(cid: str) -> Callback:
        if cid not in first:
            return Callback(False, None, None, None, False)
        when, start, frm, channel = first[cid]
        minutes = int((when - start).total_seconds()) // 60
        late = minutes > e.callback_window
        return Callback(not late, minutes, frm, channel, late)

    calls, texts = [], []
    for c in plan.contacts:
        if c.decision != "place" or c.call_id in bad:
            continue
        if c.channel == "text":
            texts.append(TextResult(c.call_id, None if c.call_id in evidence else "send_record_missing",
                                    callback(c.call_id)))
            continue
        got = (_classify(evidence[c.call_id][0][3], e.by_id[c.call_id].record_audio) if c.call_id in evidence
               else ("needs_review", None, None, None, "recording_missing"))
        calls.append(CallResult(c.call_id, *got, callback(c.call_id)))
    return AfterHoursReport(e.business_id, AGENT_ID, plan, tuple(calls), tuple(texts),
                            tuple(sorted(violations, key=lambda v: v.call_id)), tuple(absorbed), ignored)


def evaluate(engagement: dict, *, planned_at: str, recordings: list, sent_texts: list,
             inbound: list) -> AfterHoursReport:
    """Re-plan at ``planned_at`` (the planning time the plan was made with), check the harness's evidence, classify
    the recordings and credit callbacks. Reads no evaluation time. ValueError and nothing else escapes."""
    try:
        return _evaluate(engagement, planned_at, recordings, sent_texts, inbound)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the evidence cannot be read") from exc
