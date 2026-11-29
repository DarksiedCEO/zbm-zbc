"""
RR-F7 — the caller brief (MVP spec v0.1, front-desk team). One job: when a person takes a call or a callback, build a
one-screen brief from the client's existing records: who the caller is, every past call and text, what was promised
and by whom, open issues, the caller's mood, and the one thing to say first. Deterministic; no LLM; no network; no
clock (the time is an input); nothing is written anywhere. Built on the records the service already keeps (ADR 0014
decisions 3-5, the RR-F3 summary, the RR-F5 consent events); no external CRM.

What it reads (``build_brief(request, records)``), every record a plain ``dict`` with ``record_type`` and
``client_id`` added to the shape its writer already uses:
- ``contact`` (service-py ``contact_new``): ``contact_id``, ``phone``;
- ``call`` (service-py ``call_new``): ``call_id``, ``contact_id``, ``ticket_id``, ``direction``, ``started_at``,
  ``duration_seconds``, ``outcome``, ``transcript_ref``;
- ``call_summary`` (RR-F3 ``Summary``): ``transcript_id``, ``name``, ``callback_number``, ``need``, ``urgency``,
  ``next_action``;
- ``message`` (service-py ``message_in`` / ``message_out``): ``message_id``, ``contact_id``, ``ticket_id``,
  ``channel``, ``dir``, ``at``;
- ``ticket`` (service-py ticket): ``ticket_id``, ``contact_id``, ``status``, ``categories``, ``created_at``,
  ``first_due``;
- ``consent_event`` (RR-F5 event): ``event_id``, ``kind``, ``t`` (Unix seconds, UTC), ``number``.
No other field is read (a summary's free ``text`` and a contact's ``display_name`` never are), and no other record
type is accepted.

Rules:
- Every output line carries the id of every record it states a fact from; a line with no source is not produced.
  Lines are fixed templates filled only with ids, times, enumerated codes, need labels from RR-F3's lists (or
  "appointment request"), counts, the caller's number, a summary's callback number (an exact +1 number) and a name
  that passed the name rule below, shown only in quotes after "name on record" and cut to 60 characters. No
  record's free text is ever copied. Before the brief is returned, every cited id is checked to be a record of this
  client; any other id raises ValueError.
- Only records of the request's client are used (``consent_keeper.normalise_client``); another client's record is
  validated like any other, then never shown, cited or used. Numbers are read with ``consent_keeper.normalise_number`` (RR-F5's).
- A record is about this number when its contact's phone is the request's number. A ``number_reassigned`` consent
  event for this client and number cuts history: every call, text and ticket at or before the latest such event is
  never shown, cited or used. A call, text or ticket at this number (after the cut) dated after ``now`` is never shown
  or used either; one line counts and cites them. A reassignment event applies whatever its time.
- Identity: a call is the confirmed caller's only when it names exactly one RR-F3 summary whose ``name`` equals the
  request's ``confirmed_name``, both read by the name rule. Every other call (no summary, no name, another name, a
  name the rule cannot read, no confirmed name on the request), every text (no text record carries a name) and every
  open ticket that is not only the confirmed caller's is listed as "Possible match, confirm" and is never merged into
  the caller's history, promises, mood or say-first. A ticket is the confirmed caller's only when at least one shown
  call names it, every shown call that names it is the confirmed caller's, no shown text names it and no conflicting
  call or text record at this number names it.
- The name rule: NFKC, then every character must be a Latin letter (A-Z, a-z, U+00C0-U+024F except U+00D7 and
  U+00F7), a space, an apostrophe "'", a hyphen or a period, with at least one letter; read case-blind (casefold)
  with runs of spaces as one. Anything else (digits, other scripts, look-alikes, invisible or format characters,
  curly apostrophes) is a name the rule cannot read: never a match, and never displayed.
- Promises come only from the RR-F3 next action, matched whole and exactly against its three forms that promise a
  callback to the summary's ``callback_number`` ("Call back at <n>.", "... call back now at <n>.", "... review the
  recording and call back at <n>."), on a confirmed call. Never from free text. "By whom": the front desk, on that
  call. Kept: a later shown outbound call with outcome ``answered`` (the earliest is cited). Overdue: not kept, and
  the request's time is after the ``first_due`` of the call's own ticket (a shown, unconflicted ticket). Open:
  otherwise. A promise to a number other than this one is listed as ``other_number`` (not checked here).
- Mood is "upset" when, and only when, the confirmed caller's records hold at least one of: an overdue promise; an
  open ticket (open, pending_customer, escalated) with the ``complaint`` category; a ``complaint`` need on the latest
  confirmed summary (every summary at the latest call time counts). It cites those records. With no such signal no
  mood is stated (never "calm", never a guess).
- Say first, the first that applies: ``confirm_identity`` (there is history or an open issue at this number but no
  confirmed call); ``broken_promise`` (an overdue promise); ``open_complaint``; ``open_promise``. Otherwise none.
  Its date is the earliest overdue promise, the earliest open complaint (by time, then id) or the earliest open
  promise: the records' file order never changes a line.
- No health detail: ``has_health_term`` reads RR-F3's own pattern (``call_summarizer._HEALTH``) and a short list of
  Spanish forms it lacks (``_HEALTH_ES``, the lead's AEGIS round-1 ruling), on the text, the text with accents folded
  and the text with "." or "-" between letters removed; for names and ids also two or three neighbouring words or
  parts joined. A name it matches is never displayed; a need label it matches, or one outside RR-F3's label lists,
  is shown as "appointment request"; a line it still matches is dropped (counted in ``withheld_lines``); ``render``
  prints a cited id it matches as "id withheld".
- Two copies of one record of this client (same type and id) that differ in a field this module reads are a
  conflict: neither copy is used, and one line names the id for a person to check. Copies that differ only in fields
  it never reads are one record. Conflicting copies of a reassignment event all count (the cut only removes more
  history). A call naming a summary this client does not hold gets a "Record missing" line citing the call (never
  the missing id); one summary named by two or more shown calls is used for none of them (a line cites the calls and
  the summary; it is not a conflict).
- Malformed input raises ValueError and nothing else: a request or record that is not an exact ``dict`` with
  plain-text keys, a field of the wrong exact type (``bool`` is not an int, a ``str`` subclass is not text), an
  unknown record type or enumerated value, an id outside ``[A-Za-z0-9._:-]{1,128}``, a time that is not exactly
  ``YYYY-MM-DDTHH:MM:SSZ`` (a real date, years 1970-2199), text over its bound, more than ``MAX_RECORDS`` records,
  an id used by two record types within the client, a reassignment event whose number cannot be read, or a request
  number that cannot be read. The input is never changed.
- Cost: O(R log R) time and O(R) memory for R records (one validation pass with bounded field sizes, each record's
  copies held in a dictionary keyed by their projection, dictionary indexes, one sort per list, a binary search per
  promise); no step compares every record with every other.
"""

from __future__ import annotations

import bisect
import calendar
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

import call_summarizer
from consent_keeper import KINDS as CONSENT_KINDS
from consent_keeper import T_LIMIT, normalise_client, normalise_number

_HEALTH = call_summarizer._HEALTH            # RR-F3's health pattern, the same object (Spanish additions: _HEALTH_ES)
MAX_RECORDS = 10000
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_TS = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z")
_NAME_CHARS = re.compile(r"[A-Za-zÀ-ÖØ-öø-ɏ '.\-]+")
_LETTER = re.compile(r"[A-Za-zÀ-ÖØ-öø-ɏ]")
_E164 = re.compile(r"\+1[2-9][0-9]{2}[2-9][0-9]{6}")
DIRECTIONS = ("inbound", "outbound")
OUTCOMES = ("answered", "missed", "voicemail")
CHANNELS = ("sms", "email", "chat")
MESSAGE_DIRS = ("in", "out")
TICKET_STATUSES = ("open", "pending_customer", "escalated", "resolved", "closed")
OPEN_STATUSES = ("open", "pending_customer", "escalated")
CATEGORIES = ("privacy", "security", "contract", "money", "complaint")      # triage.PRECEDENCE
URGENCIES = ("emergency", "routine")
SAY_FIRST = ("confirm_identity", "broken_promise", "open_complaint", "open_promise")
PROMISE_STATUSES = ("kept", "overdue", "open", "other_number")
_ID_FIELD = {"contact": "contact_id", "call": "call_id", "call_summary": "transcript_id", "message": "message_id",
             "ticket": "ticket_id", "consent_event": "event_id"}
NAME_MAX, NEED_MAX, ACTION_MAX, NUMBER_MAX = 80, 64, 400, 64
NAME_SHOWN = 60
_EPOCH = datetime(1970, 1, 1)
_YEAR_2200 = calendar.timegm((2200, 1, 1, 0, 0, 0))


@dataclass(frozen=True)
class Line:
    section: str            # identity | say_first | mood | promise | open_issue | history | possible_match | notice | conflict
    text: str
    sources: tuple          # record ids; never empty


@dataclass(frozen=True)
class Promise:
    call_id: str
    summary_id: str
    number: str
    status: str             # kept | overdue | open | other_number
    ticket_id: Optional[str]
    kept_by: Optional[str]


@dataclass(frozen=True)
class Brief:
    client_id: str
    number: str
    outcome: str                    # "brief" | "no_history"
    identity: str                   # "confirmed" | "unconfirmed"
    history_confirmed: tuple        # ((record id, summary id or None), ...), newest first
    history_possible: tuple
    open_issues_confirmed: tuple    # ticket ids, newest first
    open_issues_possible: tuple
    promises: tuple                 # Promise, newest first
    mood: Optional[str]             # "upset" or None
    mood_sources: tuple
    say_first: Optional[str]
    say_first_sources: tuple
    conflicts: tuple
    reassigned_events: tuple
    lines: tuple
    withheld_lines: int
    missing_summary: tuple = ()     # shown call ids whose transcript_ref names no summary this client holds
    shared_summary: tuple = ()      # ((summary id, (call ids, ...)), ...): one summary named by two or more calls
    future_ignored: tuple = ()      # ids of this client's records at this number dated after now


# ------------------------------------------------------------------------------------------------------ reading
def _bad(where: str, what: str) -> ValueError:
    return ValueError(f"{where}: {what}")


def _plain_dict(obj: object, where: str) -> dict:
    if type(obj) is not dict:
        raise _bad(where, "must be a plain object")
    if any(type(k) is not str for k in obj):
        raise _bad(where, "keys must be plain text")
    return obj


def _text(d: dict, field: str, where: str, limit: int, optional: bool = False) -> Optional[str]:
    v = d.get(field)
    if v is None and optional:
        return None
    if type(v) is not str or not v or len(v) > limit:
        raise _bad(where, f"{field} must be plain text of 1-{limit} characters")
    return v


def _ident(d: dict, field: str, where: str, optional: bool = False) -> Optional[str]:
    v = d.get(field)
    if v is None and optional:
        return None
    if type(v) is not str or len(v) > 128 or not _ID.fullmatch(v):
        raise _bad(where, f"{field} must be an id ([A-Za-z0-9._:-], 1-128)")
    return v


def _enum(d: dict, field: str, where: str, allowed: tuple) -> str:
    v = d.get(field)
    if type(v) is not str or v not in allowed:
        raise _bad(where, f"{field} must be one of {', '.join(allowed)}")
    return v


def parse_time(v: object, where: str = "time") -> int:
    """Exactly ``YYYY-MM-DDTHH:MM:SSZ`` (UTC), a real date in 1970-2199, as Unix seconds."""
    if type(v) is not str or len(v) != 20:
        raise _bad(where, "time must be YYYY-MM-DDTHH:MM:SSZ")
    m = _TS.fullmatch(v)
    if m is None:
        raise _bad(where, "time must be YYYY-MM-DDTHH:MM:SSZ")
    parts = tuple(int(x) for x in m.groups())
    if not 1970 <= parts[0] <= 2199:
        raise _bad(where, "time is out of range")
    try:
        datetime(*parts)
    except ValueError:
        raise _bad(where, "time is not a real date") from None
    return calendar.timegm(parts + (0, 0, 0))


def _time(d: dict, field: str, where: str, optional: bool = False) -> Optional[int]:
    v = d.get(field)
    if v is None and optional:
        return None
    return parse_time(v, f"{where}: {field}")


def name_key(raw: object) -> Optional[str]:
    """The name as compared (casefold, single spaces), or None when the name rule cannot read it."""
    shown = display_form(raw)
    return " ".join(shown.casefold().split()) if shown is not None else None


def display_form(raw: object) -> Optional[str]:
    if type(raw) is not str or not raw or len(raw) > NAME_MAX:
        return None
    text = unicodedata.normalize("NFKC", raw)
    if not _NAME_CHARS.fullmatch(text) or not _LETTER.search(text):
        return None
    return " ".join(text.split())


def _shown_name(raw: object) -> Optional[str]:
    """A name that may be printed: readable by the name rule, free of health terms (``has_health_term``, deep), at
    most NAME_SHOWN characters (longer names are cut and end in "...")."""
    shown = display_form(raw)
    if shown is None or has_health_term(shown, deep=True):
        return None
    return shown if len(shown) <= NAME_SHOWN else shown[:NAME_SHOWN - 3].rstrip() + "..."


# Spanish forms RR-F3's pattern lacks, read on accent-folded text (AEGIS F7 round 1, R1)
_HEALTH_ES = re.compile(r"\b(?:depresi|presion (?:alta|arterial)|tension alta|azucar alta|infarto|cardiopat|"
                        r"insuficiencia (?:renal|cardiaca)|quimioterap|dialisis|epilepsia|esquizofren|hipertens|"
                        r"diabet|embaraz|cancer|vih\b|sida\b)", re.IGNORECASE)
_JOINED = re.compile(r"(?<=[^\W\d_])[.\-](?=[^\W\d_])")


def _fold(text: str) -> str:
    """NFKD with every combining mark removed: "Depresión" reads "Depresion"."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def has_health_term(text: str, deep: bool = False) -> bool:
    """RR-F3's health pattern (``call_summarizer._HEALTH``, the same object) or the Spanish forms above, on the text,
    on the text with accents folded, and on the text with a "." or "-" between two letters removed ("Pre-gnant",
    "H.I.V."). ``deep`` (names and ids, short strings) also reads two or three neighbouring words or id parts joined
    ("Pre gnant", "dx_dia_betes")."""
    variants = {text, _fold(text)}
    variants |= {_JOINED.sub("", v) for v in tuple(variants)}
    if deep:
        for v in tuple(variants):
            parts = [x for x in re.split(r"[\s._:\-]+", v) if x]
            variants |= {"".join(parts[i:i + n]) for n in (2, 3) for i in range(len(parts) - n + 1)}
    return any(_HEALTH.search(v) or _HEALTH_ES.search(v) for v in variants)


def need_label(need: str) -> str:
    """RR-F3's own rule: a label outside its lists, or one with a health term, is "appointment request"."""
    label = need.replace("_", " ")
    if need not in call_summarizer.FIXED_NEEDS and need not in call_summarizer.KNOWN_PACK_LABELS or \
            has_health_term(label):
        return "appointment request"
    return label


def _request(request: object) -> tuple[str, str, Optional[str], Optional[str], int]:
    d = _plain_dict(request, "request")
    if type(d.get("client_id")) is not str:
        raise _bad("request", "client_id must be plain text")
    client = normalise_client(d["client_id"])
    raw_number = d.get("number")
    if type(raw_number) is not str or len(raw_number) > NUMBER_MAX:
        raise _bad("request", "number must be plain text")
    number = normalise_number(raw_number)
    if number is None:
        raise _bad("request", "number cannot be read as a North American number")
    name = d.get("confirmed_name")
    if name is not None and (type(name) is not str or len(name) > NAME_MAX):
        raise _bad("request", f"confirmed_name must be null or plain text of at most {NAME_MAX} characters")
    now = parse_time(d.get("now"), "request: now")
    return client, number, name_key(name), _shown_name(name), now


def _record(r: object, i: int) -> tuple:
    """(type, client, id, projection): the projection holds every field this module reads, validated."""
    where = f"record {i}"
    d = _plain_dict(r, where)
    kind = d.get("record_type")
    if type(kind) is not str or kind not in _ID_FIELD:
        raise _bad(where, "unknown record_type")
    if type(d.get("client_id")) is not str:
        raise _bad(where, "client_id must be plain text")
    client = normalise_client(d["client_id"])
    rid = _ident(d, _ID_FIELD[kind], where)
    if kind == "contact":
        phone = d.get("phone")
        if phone is not None and (type(phone) is not str or len(phone) > NUMBER_MAX):
            raise _bad(where, "phone must be null or plain text")
        proj = (normalise_number(phone) if phone is not None else None,)
    elif kind == "call":
        dur = d.get("duration_seconds")
        if type(dur) is not int or not 0 <= dur <= 86400:
            raise _bad(where, "duration_seconds must be a whole number from 0 to 86400")
        proj = (_ident(d, "contact_id", where), _ident(d, "ticket_id", where, True),
                _enum(d, "direction", where, DIRECTIONS), _time(d, "started_at", where), dur,
                _enum(d, "outcome", where, OUTCOMES), _ident(d, "transcript_ref", where, True))
    elif kind == "call_summary":
        name = d.get("name")
        if name is not None and (type(name) is not str or len(name) > NAME_MAX):
            raise _bad(where, f"name must be null or plain text of at most {NAME_MAX} characters")
        proj = (name, _text(d, "callback_number", where, NUMBER_MAX, True), _text(d, "need", where, NEED_MAX),
                _enum(d, "urgency", where, URGENCIES), _text(d, "next_action", where, ACTION_MAX))
    elif kind == "message":
        proj = (_ident(d, "contact_id", where), _ident(d, "ticket_id", where, True),
                _enum(d, "channel", where, CHANNELS), _enum(d, "dir", where, MESSAGE_DIRS), _time(d, "at", where))
    elif kind == "ticket":
        cats = d.get("categories")
        if type(cats) is not list or len(cats) > len(CATEGORIES) or \
                any(type(c) is not str or c not in CATEGORIES for c in cats) or len(set(cats)) != len(cats):
            raise _bad(where, "categories must be a list of distinct triage categories")
        proj = (_ident(d, "contact_id", where), _enum(d, "status", where, TICKET_STATUSES), tuple(cats),
                _time(d, "created_at", where), _time(d, "first_due", where, True))
    else:
        t = d.get("t")
        if type(t) is not int or not -T_LIMIT <= t <= T_LIMIT:
            raise _bad(where, "t must be a whole number of seconds")
        ev_kind = _enum(d, "kind", where, CONSENT_KINDS)
        raw = d.get("number")
        if type(raw) is not str or len(raw) > NUMBER_MAX:
            raise _bad(where, "number must be plain text")
        number = normalise_number(raw)
        if ev_kind == "number_reassigned" and number is None:
            raise _bad(where, "a reassignment for a number that cannot be read")   # never silently dropped
        proj = (ev_kind, t, number)
    return kind, client, rid, proj


# ------------------------------------------------------------------------------------------------------ helpers
def _when(t: int) -> str:
    if not 0 <= t < _YEAR_2200:
        return "unknown time"
    return (_EPOCH + timedelta(seconds=t)).strftime("%Y-%m-%d at %H:%M UTC")


def _callback_forms(n: str) -> tuple:
    """RR-F3's next actions that promise a callback to ``n`` (call_summarizer.summarize, its ``action`` text)."""
    return (f"Call back at {n}.",
            f"The caller's words may describe an emergency and no 911 instruction was given; call back now at {n}.",
            f"Part of the call could not be heard clearly; review the recording and call back at {n}.")


def make_line(section: str, text: str, sources) -> Optional[Line]:
    """The one way a line is made: None when no record id stands behind it (a fact with no source is never stated)
    or when ``has_health_term`` matches its text."""
    src = tuple(sorted({x for x in sources if type(x) is str and x}))
    if not src or has_health_term(text):
        return None
    return Line(section, text, src)


def _newest(rows: list) -> list:
    return [r[1:] for r in sorted(rows, key=lambda r: (-r[0], r[1]))]


# ------------------------------------------------------------------------------------------------------ the brief
def build_brief(request: dict, records: list) -> Brief:
    client, number, want, shown_name, now = _request(request)
    if type(records) not in (list, tuple):
        raise ValueError("records must be a list")
    if len(records) > MAX_RECORDS:
        raise ValueError(f"at most {MAX_RECORDS} records")
    parsed = [_record(r, i) for i, r in enumerate(records)]      # every record is checked, any client's

    # every distinct projection of each (type, id), in a dict keyed by the projection: O(1) per copy (AEGIS round 1,
    # H2: a list membership test made many differing copies of one id quadratic)
    versions: dict[tuple, dict] = {}
    kind_of: dict[str, str] = {}
    for kind, rclient, rid, proj in parsed:
        if rclient != client:
            continue                                              # another client's record is never used
        if kind_of.setdefault(rid, kind) != kind:
            raise ValueError(f"id {rid!r} is used by two record types")
        versions.setdefault((kind, rid), {})[proj] = None
    own_ids = set(kind_of)
    one = {k: next(iter(v)) for k, v in versions.items() if len(v) == 1}
    conflicted = {k: tuple(v) for k, v in versions.items() if len(v) > 1}

    here = {rid for (kind, rid), p in one.items() if kind == "contact" and p[0] == number}
    cut, reassigned = None, set()
    for (kind, rid), vs in versions.items():
        if kind == "consent_event":
            for ev_kind, t, ev_number in vs:
                if ev_kind == "number_reassigned" and ev_number == number:
                    cut = t if cut is None else max(cut, t)
                    reassigned.add(rid)

    def live(t: int) -> bool:
        return cut is None or t > cut

    when_of = {"call": 3, "message": 4, "ticket": 3}             # the time field in each projection
    calls, msgs, tickets, future = {}, {}, {}, set()
    for (kind, rid), p in one.items():
        if kind in when_of and p[0] in here and live(p[when_of[kind]]):
            if p[when_of[kind]] > now:
                future.add(rid)                                   # dated after now: never shown or used (round 1, R3)
            else:
                {"call": calls, "message": msgs, "ticket": tickets}[kind][rid] = p

    conflicts = set(rid for (kind, rid) in conflicted if kind == "consent_event" and rid in reassigned)
    tainted_tickets = set()
    for (kind, rid), vs in conflicted.items():
        if kind == "contact" and any(p[0] == number for p in vs):
            conflicts.add(rid)
        elif kind in when_of and any(p[0] in here and live(p[when_of[kind]]) for p in vs):
            if all(p[when_of[kind]] > now for p in vs if p[0] in here and live(p[when_of[kind]])):
                future.add(rid)
                continue
            conflicts.add(rid)
            if kind != "ticket":
                tainted_tickets |= {p[1] for p in vs if p[1] is not None}

    # summaries: a call names one by transcript_ref. Two shown calls naming one summary: it is used for neither. A
    # summary this client does not hold: "record missing", citing the calls, never the missing id (round 1, H1)
    by_ref: dict[str, list] = {}
    for rid, p in calls.items():
        if p[6] is not None:
            by_ref.setdefault(p[6], []).append(rid)
    missing = sorted(rid for ref, rids in by_ref.items() if ("call_summary", ref) not in versions for rid in rids)
    shared = {ref: tuple(sorted(rids)) for ref, rids in by_ref.items()
              if len(rids) > 1 and ("call_summary", ref) in versions}
    conflicts |= {ref for ref in by_ref if ("call_summary", ref) in conflicted}

    def summary(p: tuple) -> Optional[tuple]:
        ref = p[6]
        if ref is None or ref in shared:
            return None
        return one.get(("call_summary", ref))

    mine = {rid for rid, p in calls.items() if want is not None and (s := summary(p)) is not None
            and name_key(s[0]) == want}

    # -------------------------------------------------------------------------------- history
    hc, hp = [], []
    for rid, p in calls.items():
        s = summary(p)
        (hc if rid in mine else hp).append((p[3], rid, p[6] if s is not None else None))
    for rid, p in msgs.items():
        hp.append((p[4], rid, None))

    # -------------------------------------------------------------------------------- tickets
    calls_by_ticket: dict[str, list] = {}
    for rid, p in calls.items():
        if p[1] is not None:
            calls_by_ticket.setdefault(p[1], []).append(rid)
    texted = {p[1] for p in msgs.values() if p[1] is not None}
    ic, ip, complaint = [], [], []
    for tid, p in tickets.items():
        if p[1] not in OPEN_STATUSES:
            continue
        refs = calls_by_ticket.get(tid, [])
        attributed = bool(refs) and all(r in mine for r in refs) and tid not in texted and tid not in tainted_tickets
        (ic if attributed else ip).append((p[3], tid))
        if attributed and "complaint" in p[2]:
            complaint.append((p[3], tid))
    complaint.sort()                                              # earliest first, by time then id (round 1, R4)

    # -------------------------------------------------------------------------------- promises
    answered_out = sorted((p[3], rid) for rid, p in calls.items() if p[2] == "outbound" and p[5] == "answered")
    out_times = [t for t, _ in answered_out]
    promises = []
    for rid in mine:
        p = calls[rid]
        s = summary(p)
        cb, action = s[1], s[4]
        if cb is None or not _E164.fullmatch(cb) or action not in _callback_forms(cb):
            continue                                          # only RR-F3's fixed forms, never free text
        tk = tickets.get(p[1]) if p[1] is not None else None
        k = bisect.bisect_right(out_times, p[3])
        if cb != number:
            status, kept_by = "other_number", None
        elif k < len(answered_out):
            status, kept_by = "kept", answered_out[k][1]
        elif tk is not None and tk[4] is not None and now > tk[4]:
            status, kept_by = "overdue", None
        else:
            status, kept_by = "open", None
        promises.append((p[3], Promise(rid, p[6], cb, status, p[1] if tk is not None else None, kept_by)))
    promises.sort(key=lambda x: (-x[0], x[1].call_id))
    plist = [pr for _, pr in promises]

    def promise_ids(pr: Promise) -> set:
        return {x for x in (pr.call_id, pr.summary_id, pr.ticket_id) if x}

    def earliest(status: str) -> Promise:
        return min((pr for pr in plist if pr.status == status), key=lambda pr: (calls[pr.call_id][3], pr.call_id))

    # -------------------------------------------------------------------------------- mood
    mood_src: set[str] = set()
    signals = []
    if any(pr.status == "overdue" for pr in plist):
        mood_src |= {x for pr in plist if pr.status == "overdue" for x in promise_ids(pr)}
        signals.append("an overdue callback")
    if complaint:
        mood_src |= {tid for _, tid in complaint}
        signals.append("an open complaint")
    if mine:
        latest = max(calls[r][3] for r in mine)
        hits = [r for r in mine if calls[r][3] == latest and summary(calls[r])[2] == "complaint"]
        if hits:
            mood_src |= {x for r in hits for x in (r, calls[r][6])}
            signals.append("a complaint on the latest call")

    # -------------------------------------------------------------------------------- say first
    hc_, hp_ = _newest(hc), _newest(hp)
    ic_ = [r[0] for r in _newest(ic)]
    ip_ = [r[0] for r in _newest(ip)]
    if not hc_ and (hp_ or ip_):
        say, say_src = "confirm_identity", sorted({x for r in hp_ for x in r if x} | set(ip_))
        say_text = "Say first: ask who is calling. Records on this number are not confirmed as this caller's."
    elif any(pr.status == "overdue" for pr in plist):
        say, say_src = "broken_promise", sorted({x for pr in plist if pr.status == "overdue" for x in promise_ids(pr)})
        say_text = (f"Say first: apologise. A callback owed since {_when(calls[earliest('overdue').call_id][3])} "
                    "is not on record.")
    elif complaint:
        say, say_src = "open_complaint", sorted(tid for _, tid in complaint)
        say_text = f"Say first: acknowledge the open complaint (ticket opened {_when(complaint[0][0])})."
    elif any(pr.status == "open" for pr in plist):
        say, say_src = "open_promise", sorted({x for pr in plist if pr.status == "open" for x in promise_ids(pr)})
        say_text = f"Say first: you are returning their call of {_when(calls[earliest('open').call_id][3])}."
    else:
        say, say_src, say_text = None, [], None

    # -------------------------------------------------------------------------------- lines
    lines: list[Line] = []
    withheld = 0

    def emit(section: str, text: str, sources) -> None:
        nonlocal withheld
        ln = make_line(section, text, sources)
        if ln is not None:
            lines.append(ln)
        elif any(sources):
            withheld += 1                                     # a health term matched: the line is not shown

    if hc_:
        sids = [s for _, s in hc_ if s]
        who = f'name on record "{shown_name}"' if shown_name else "name withheld"
        emit("identity", f"Caller: {who} at {number}; name and number match {len(hc_)} earlier call(s).", sids)
    if say_text:
        emit("say_first", say_text, say_src)
    if mood_src:
        emit("mood", f"Mood: likely upset (recorded: {', '.join(signals)}).", mood_src)
    for pr in plist:
        made = _when(calls[pr.call_id][3])
        if pr.status == "kept":
            state = f"kept: answered call back on {_when(calls[pr.kept_by][3])}"
        elif pr.status == "overdue":
            state = f"overdue: first response was due {_when(tickets[pr.ticket_id][4])}; no answered call back on record"
        elif pr.status == "open":
            state = "open: no answered call back on record yet"
        else:
            state = "made to another number; not checked in this brief"
        emit("promise", f"Promise: a callback to {pr.number}, by the front desk on the call of {made}; {state}.",
             (pr.call_id, pr.summary_id, pr.ticket_id, pr.kept_by))

    def ticket_text(tid: str) -> str:
        p = tickets[tid]
        cats = f"; {', '.join(p[2])}" if p[2] else ""
        return f"open ticket since {_when(p[3])}: {p[1]}{cats}."

    for tid in ic_:
        emit("open_issue", "Open issue: " + ticket_text(tid), (tid,))

    def history_text(rid: str, sid: Optional[str], confirmed: bool) -> str:
        if rid in msgs:
            p = msgs[rid]
            return f"{_when(p[4])}: {p[2]} {'received' if p[3] == 'in' else 'sent'}."
        p = calls[rid]
        text = f"{_when(p[3])}: call {'in' if p[2] == 'inbound' else 'out'}, {p[5]}, {p[4]} s"
        s = summary(p) if sid else None
        if s is not None:
            text += f"; need: {need_label(s[2])}"
            if s[3] == "emergency":
                text += "; urgency: emergency"
            if not confirmed:
                nm = _shown_name(s[0])
                text += f'; name on record: "{nm}"' if nm else ("; name on record withheld" if s[0] else
                                                                "; no confirmed name")
        elif not confirmed:
            text += "; no confirmed name"
        return text + "."

    for rid, sid in hc_:
        emit("history", history_text(rid, sid, True), (rid, sid))
    for tid in ip_:
        emit("possible_match", "Possible match, confirm: " + ticket_text(tid), (tid,))
    for rid, sid in hp_:
        emit("possible_match", "Possible match, confirm: " + history_text(rid, sid, False), (rid, sid))
    if reassigned:
        emit("notice", f"This number was reassigned on {_when(cut)}; history before then is not shown.", reassigned)
    for rid in missing:
        emit("notice", f"Record missing: the call of {_when(calls[rid][3])} names a summary that is not on record; "
                       "a person checks.", (rid,))
    for ref, rids in sorted(shared.items()):
        emit("notice", f"One summary record is named by {len(rids)} calls; it is used for none of them. A person "
                       "checks.", rids + (ref,))
    if future:
        emit("notice", f"{len(future)} record(s) dated after now were ignored.", future)
    for rid in sorted(conflicts):
        emit("conflict", conflict_text(rid), (rid,))

    stray = {x for ln in lines for x in ln.sources} - own_ids
    if stray:                                          # fail closed: a line may cite only this client's records
        raise ValueError(f"internal check: {len(stray)} cited id(s) are not this client's records")
    return Brief(client, number, "brief" if (hc_ or hp_ or ic_ or ip_) else "no_history",
                 "confirmed" if hc_ else "unconfirmed", tuple(tuple(r) for r in hc_), tuple(tuple(r) for r in hp_),
                 tuple(ic_), tuple(ip_), tuple(plist), "upset" if mood_src else None, tuple(sorted(mood_src)),
                 say, tuple(say_src), tuple(sorted(conflicts)), tuple(sorted(reassigned)), tuple(lines), withheld,
                 tuple(missing), tuple(sorted(shared.items())), tuple(sorted(future)))


def conflict_text(rid: str) -> str:
    return f"Records disagree: record {rid} exists in two or more different versions; none is used. A person checks."


def render(brief: Brief) -> str:
    """The one screen: every line followed by the record ids it came from. An id that carries a health term
    (``has_health_term``, deep) is printed as "id withheld"."""
    head = f"Caller brief for {brief.number}" + ("" if brief.outcome == "brief" else " (no records for this number)")
    def shown(rid: str) -> str:
        return "id withheld" if has_health_term(rid, deep=True) else rid
    return "\n".join([head] + [f"- {ln.text} [{', '.join(shown(x) for x in ln.sources)}]" for ln in brief.lines])


__all__ = ["Brief", "Line", "MAX_RECORDS", "Promise", "build_brief", "conflict_text", "display_form", "has_health_term", "make_line", "name_key", "need_label",
           "parse_time", "render"]
