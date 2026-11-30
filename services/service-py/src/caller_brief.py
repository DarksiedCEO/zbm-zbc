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
- Every output line carries the id of a record it states a fact from; a line with no source is not produced.
  Known gap (AEGIS round 6): the identity line cites the earlier calls' summaries only, not the calls or contact.
  The ids are in the line's sources (and ``Brief.references``) only, for linking; the screen never prints one
  (``render`` prints a reference: "ref-" and 16 hex characters of sha256(client id + ":" + record id), always,
  then the record type and the record's date when it has one; AEGIS round 4, ruling 1, and round 5, ruling 3; two
  cited ids with one reference raise ValueError). No line's text holds a record id (a conflict line says "a record", a missing-record line "a
  call"). Lines are fixed templates filled only with times, enumerated codes, need labels
  from RR-F3's lists (or "appointment request"), counts, the caller's number, a summary's callback number (an exact
  +1 number) and a name that passed the name rule and the checks below, shown only in quotes after "name on
  record". No record's free text is ever copied. Before the brief is returned, every cited
  id is checked to be a record of this client; any other id raises ValueError.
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
- No health detail: ``has_health_term`` reads RR-F3's own pattern (``call_summarizer._HEALTH``), a short list of
  Spanish forms it lacks (``_HEALTH_ES``, AEGIS round 1) and French, German, Portuguese, Italian and Tagalog stems
  (``_HEALTH_MORE``, AEGIS round 2), each also with its spaces removed ("bloodthinner"). It searches every reading of
  the text (``_Health.readings``, AEGIS round 3): as written, folded (accents removed, look-alike letters folded:
  ``_fold``), and each fold with every separator (every character that is not a letter) replaced by a space,
  removed (spaces kept, and spaces too), and with the digits between letters removed. Deep, it also matches from
  the start of every letter run one, two or three runs joined and every later run joined. Every string the screen
  prints is checked deep: every line's text when the line is made, every name, every need label, every reference
  (alone, and with its type and date) and the heading; ``render`` reuses the brief's cache, so it checks only what
  the brief did not. No record id is checked: none is printed. A name over ``NAME_CHECKED_MAX`` (32) characters, as given or
  folded, is never displayed and not checked; nor is a name the check matches, one holding a health stem of 4 or more
  letters anywhere inside its letters-only form (every separator, space and case change removed, no word boundary
  needed; AEGIS round 4, ruling 2), one with a token (split at separators, spaces, digits and lower-to-upper case
  changes) that is a stem of at most 3 letters ("Hiv", "STI"; ``_Health.name_stem``, the lead's short-stem
  ruling), one with a letter that does not fold to a-z, or one equal to a record id of
  this client (case and every character other than a letter or digit ignored). A need label it matches, or one
  outside RR-F3's label lists, is shown as "appointment request"; a line it still matches is dropped (counted in
  ``withheld_lines``); ``render`` prints a line it matches as "line withheld".
- Two copies of one record of this client (same type and id) that differ in a field this module reads are a
  conflict: neither copy is used, and one line cites the id for a person to check. Copies that differ only in fields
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
  promise); no step compares every record with every other. The health check is cached per distinct text (digit
  runs read as one) for one brief and its screen; an ASCII fold in which no string of the patterns can stand (its
  letters starting where a run of letters starts and, for one that needs a boundary after it, ending where a run
  ends: ``_Health.may_match``, AEGIS round 6) is answered without its readings (``_Health._quick``); a lower-case
  ASCII reading is searched through a letter tree of every string the patterns can match (``_trie``), compiled to
  one regular expression (``_tree_regex``) that matches exactly where a walk of the tree from a word start does, at
  most the patterns' greatest width (22) per start, so a text of n characters costs O(n) steps of at most 22 per
  reading; any other reading goes through the patterns' regular expression. ``name_stem`` searches the stem tree,
  compiled the same way, from every letter of a name (at most 32 characters). Only a text holding one of the
  characters the two look-alike tables fold differently (``_E_DIFFERS``: æ, œ and their capital and modifier forms)
  is folded twice; combining marks are removed in one ``str.translate`` pass, and the ASCII head of a text is
  lower-cased without the tables (``_fold_bare``). Every one of these changes the cost, never an answer: tests
  compare each with the step it replaced.
"""

from __future__ import annotations

import bisect
import calendar
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

import call_summarizer
import lookalikes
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
    # every cited id with its screen reference, for linking (AEGIS round 4, ruling 1): ((record id, reference,
    # record type, date "YYYY-MM-DD" or None), ...), sorted by id. ``render`` prints the reference, never the id.
    references: tuple = ()
    # the health check's cache this brief was built with; ``render`` reuses it, so no printed string is checked twice
    # (AEGIS round 3, ruling 2). It holds answers only, keyed by the text: any text it lacks is checked in full.
    check_cache: object = field(default=None, compare=False, repr=False)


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


def _shown_name(raw: object, check: Optional["_Health"] = None, ids: frozenset = frozenset()) -> Optional[str]:
    """A name that may be printed: at most NAME_CHECKED_MAX (32) characters as given, as read and folded (a longer
    name is withheld without a check); readable by the name rule; every letter, after ``_fold``, a plain Latin letter a-z
    (any other letter, such as "ŋ", or a letter of another script, means the check is unsure: withheld); not equal to
    a record id of this client (``_id_key``: case and every character other than a letter or digit ignored); free of
    health terms (``has_health_term``, deep); and with no health stem under the name rule (``_Health.name_stem``:
    a stem of 4 or more letters anywhere inside its letters-only form; a stem of at most 3 letters only as a whole
    token; AEGIS round 4, ruling 2 and the lead's short-stem ruling)."""
    if type(raw) is not str or len(raw) > NAME_CHECKED_MAX:
        return None
    shown = display_form(raw)
    if shown is None or len(shown) > NAME_CHECKED_MAX:
        return None
    folded = _Health.folds(shown)
    if any(len(f) > NAME_CHECKED_MAX or not _PLAIN_NAME.fullmatch(f) for f in folded) or _id_key(shown) in ids:
        return None
    check = check or _Health()
    return None if check(shown) or check.name_stem(shown) else shown


def _id_key(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


# Spanish forms RR-F3's pattern lacks, read on folded text (AEGIS F7 round 1, R1)
_HEALTH_ES = re.compile(r"\b(?:depresi|presion (?:alta|arterial)|tension alta|azucar alta|infarto|cardiopat|"
                        r"insuficiencia (?:renal|cardiaca)|quimioterap|dialisis|epilepsia|esquizofren|hipertens|"
                        r"diabet|embaraz|cancer|vih\b|sida\b)", re.IGNORECASE)
# French, German, Portuguese, Italian and Tagalog stems of the core terms, plus "seropositiv", "cardiac" and
# "cirrhosis", read on folded text (AEGIS F7 round 2, ruling 2). Not a full lexicon of any language.
_HEALTH_MORE = re.compile(
    r"\b(?:enceinte|grossesse|chimio|hepatit|asthm|cardiaq|chirurg|maladi|cirrhos|"           # French
    r"schwanger|krebs|herzinfarkt|herzkrank|nierenkrank|niereninsuff|schlaganfall|medikament|krankheit|erkrank|"
    r"zuckerkrank|"                                                                           # German
    r"gravid|doenca|cirurg|soropositiv|cirros|dialise|"                                       # Portuguese
    r"incinta|cancro|chemio|dialisi|epiless|epatit|malatti|sieropositiv|"                     # Italian
    r"buntis|nagdadalang|diyabet|kanser|altapresyon|presyon|depresyon|sakit|hika\b|gamot\b|"  # Tagalog
    r"seropositiv|cardiac|depress|hiv ?positiv)", re.IGNORECASE)
_DIGIT_IN_PATTERN = re.compile(r"[0-9]|\\d")
# look-alike letters: service-py's shared fold (lookalikes.py: Cyrillic, Greek, IPA, every "LATIN ... LETTER <X>
# WITH ..." letter, the UTS #39 skeleton) plus the Latin letters it leaves alone on purpose; "æ"/"œ" are read both
# as "ae"/"oe" and as "e" ("Chæmo")
_LOOK = lookalikes.Table({"æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "þ": "th", "Þ": "th", "ð": "d", "Ð": "d"})
_LOOK_E = lookalikes.Table({"æ": "e", "Æ": "e", "œ": "e", "Œ": "e", "þ": "th", "Þ": "th", "ð": "d", "Ð": "d"})
_LETTERS = re.compile(r"[^\W\d_]+")                     # a run of letters; every other character is a separator
_NOT_LETTER = re.compile(r"[\W\d_]+")                    # separators, spaces included
_NOT_LETTER_OR_SPACE = re.compile(r"[^\w\s]+|[\d_]+")    # separators, spaces kept
_NOT_LETTER_OR_APOSTROPHE = re.compile(r"[^\w']+|[\d_]+")  # separators other than "'" (RR-F3's "i'm", "i've")
_APOSTROPHES = str.maketrans("’‘ʼ`´", "'''''")
_DIGITS_BETWEEN = re.compile(r"(?<=[^\W\d_])\d+(?=[^\W\d_])")
_WORD_START = re.compile(r"\b(?=\w)")
_DIGITS = re.compile(r"[0-9]+")
_PLAIN_NAME = re.compile(r"[a-z '.\-]+")
NAME_CHECKED_MAX = 32        # a longer name, as given or folded, is withheld without a check (AEGIS round 5, ruling 2)


class _Marks(dict):
    """{code point: None for a combining character (``unicodedata.combining`` non-zero), else the code point}, filled
    as characters are met: ``str.translate`` with it removes exactly the characters the per-character test removed,
    in one C-level pass (AEGIS round 6, budget)."""

    def __missing__(self, code: int) -> Optional[int]:
        got = self[code] = None if unicodedata.combining(chr(code)) else code
        return got


_MARKS = _Marks()


def _strip_marks(text: str) -> str:
    if text.isascii():
        return text
    d = unicodedata.normalize("NFKD", text)
    return d if d.isascii() else d.translate(_MARKS)


def _fold(text: str, e_reading: bool = False) -> str:
    """Combining marks removed (NFKD), then look-alike letters folded and the text casefolded: "Depresión" reads
    "depresion", "Điabetes" "diabetes", "Ɩnsulin" "insulin"."""
    if text.isascii() and _ASCII_FOLD_IS_LOWER:
        return text.lower()
    return _fold_bare(_strip_marks(text), e_reading)


_SPLIT_AT = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ")


def _fold_bare(bare: str, e_reading: bool = False) -> str:
    """The fold of a text whose combining marks are already removed. An ASCII head is lower-cased on its own and
    only the rest goes through the table (AEGIS round 6, budget: ``str.translate`` reads a text holding any
    non-ASCII character one character at a time through the table): the text is cut before the last character of
    ``_SPLIT_AT`` (an ASCII letter, digit or space) that precedes its first non-ASCII character. Every step of the
    fold is per character except NFKC and ``lower()``: no character composes with a character before such a cut
    (none of them is the second part of a canonical composition, and each is a starter that blocks what follows
    it), and none of them is case-ignorable, so the final-sigma rule of ``lower()`` never looks across it. Tests
    check both facts over every code point and compare the cut and uncut folds on generated texts."""
    table = _LOOK_E if e_reading else _LOOK
    if _ASCII_FOLD_IS_LOWER and not bare.isascii():
        first = next(i for i, c in enumerate(bare) if c > "\x7f")
        cut = next((i for i in range(first - 1, 0, -1) if bare[i] in _SPLIT_AT), 0)
        if cut:
            return bare[:cut].lower() + table.fold_cased(bare[cut:])
    return table.fold_cased(bare)


# the characters the two look-alike tables fold differently (as a single character): only these make the "e"
# reading differ from the first fold. A test recomputes the set over U+0080-U+2FFFF and requires it to be exactly
# this one (AEGIS round 5, ruling 2).
_E_DIFFERS = frozenset("\u00c6\u00e6\u0152\u0153\u1d2d\ua7f9\U00010783")
_FOLDS: dict[str, frozenset] = {}
_FOLDS_CAP = 200000


def _ascii_fold_is_lower() -> bool:
    """True when both folds map every ASCII character to its lower case on its own (checked once, at import, on the
    tables as loaded); then an ASCII text's fold is its ``lower()``, character by character."""
    def slow(t: str, e: bool) -> str:
        return (_LOOK_E if e else _LOOK).fold_cased(t)
    every = "".join(map(chr, range(128)))
    return all(slow(chr(c), e) == chr(c).lower() for c in range(128) for e in (False, True)) and \
        all(slow(every, e) == every.lower() for e in (False, True))


_ASCII_FOLD_IS_LOWER = _ascii_fold_is_lower()
_SHORTEST: dict[tuple, tuple] = {}     # (pattern, flags) -> (fewest, most) characters it can match (a memo)
_UNBOUNDED = 1 << 20


def _width(p: re.Pattern) -> tuple:
    """(fewest, most) characters ``p`` can match, from the standard parser; (1, None) when the parser cannot say
    (then every window is tested and whole texts are searched whole)."""
    key = (p.pattern, p.flags)
    if key not in _SHORTEST:
        try:
            lo, hi = re._parser.parse(p.pattern, p.flags).getwidth()
            _SHORTEST[key] = (max(1, lo), hi if hi < _UNBOUNDED else None)
        except Exception:                   # the parser's internals changed
            _SHORTEST[key] = (1, None)
    return _SHORTEST[key]


def _shortest(p: re.Pattern) -> int:
    return _width(p)[0]


_W = re.compile(r"\w")


def _first_is_word(items) -> bool:
    """True only when every match of the parsed sequence ``items`` starts with a word character. Conservative: a
    construct this does not read (an assertion, a repeat that can be empty, a negated or category class other than
    \\w, ...) answers False."""
    for op, av in items:
        name = str(op)
        if name == "LITERAL":
            return _W.match(chr(av)) is not None
        if name == "IN":
            for o, a in av:
                o = str(o)
                if o == "LITERAL" and _W.match(chr(a)):
                    continue
                if o == "RANGE" and a[1] - a[0] < 4096 and all(_W.match(chr(c)) for c in range(a[0], a[1] + 1)):
                    continue
                if o == "CATEGORY" and str(a) in ("CATEGORY_WORD", "CATEGORY_UNI_WORD"):
                    continue
                return False
            return True
        if name == "SUBPATTERN":
            return _first_is_word(av[-1])
        if name == "BRANCH":
            return all(_first_is_word(b) for b in av[1])
        if name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            return av[0] >= 1 and _first_is_word(av[2])
        return False
    return False


def _anchored(p: re.Pattern) -> bool:
    """True when every match of ``p`` starts at a word boundary with a word character and its outcome depends on at
    most ``most`` characters from its start: the pattern is a leading \\b and then a sequence whose every match
    starts with a word character, it has a bounded width, it is not ASCII-only and it holds no look-around or
    back-reference. Then ``p.search(v)`` finds a match exactly when ``p.match`` finds one on the slice of ``v`` that
    starts at some word start and is ``most + 1`` characters long (a slice that starts with a word character keeps
    the leading \\b, and a trailing \\b reads at most the character after the match)."""
    if p.flags & re.ASCII or _width(p)[1] is None or re.search(r"\(\?[=!<]|\(\?P=|\\[1-9]", p.pattern):
        return False
    try:
        items = list(re._parser.parse(p.pattern, p.flags))
        return bool(items) and str(items[0][0]) == "AT" and str(items[0][1]) == "AT_BOUNDARY" and \
            _first_is_word(items[1:])
    except Exception:
        return False


def _joined_pattern(p: re.Pattern) -> Optional[re.Pattern]:
    """``p`` with every space of its source removed (" ?" and " "): the multi-word phrases read with nothing
    between the words ("bloodthinner"), for text whose separators are all removed. None when that does not
    compile."""
    src = p.pattern.replace(" ?", "").replace(" ", "")
    if src == p.pattern:
        return None
    try:
        return re.compile(src, p.flags)
    except re.error:
        return None


_B = "\x00"                    # in an enumerated match: a word boundary (\\b) stands here
_LOWER_ASCII = "".join(c for c in map(chr, range(128)) if c == c.lower())
_LANG_CAP = 50000
_TRIES: dict[tuple, Optional[dict]] = {}


_CHARS: dict[tuple, frozenset] = {}


def _text_chars(codes: set, flags: int) -> frozenset:
    """The lower-case ASCII characters a literal or class of ``codes`` matches under ``flags`` (asked of ``re``)."""
    key = (frozenset(codes), flags & re.IGNORECASE)
    if key not in _CHARS:
        _CHARS[key] = frozenset(x for x in _LOWER_ASCII
                                if any(re.fullmatch(re.escape(chr(c)), x, key[1]) for c in key[0]))
    return _CHARS[key]


def _lang(items, flags: int) -> Optional[set]:
    """Every string the parsed sequence ``items`` can match in lower-case ASCII text (``_B`` marking each \\b), or
    None when it holds a construct this does not read (anything but literals, classes of literals and ranges,
    groups, alternatives, repeats of at most 8 and \\b) or more than _LANG_CAP strings."""
    out = {""}
    for op, av in items:
        name = str(op)
        if name == "LITERAL":
            opts = _text_chars({av}, flags)
        elif name == "IN":
            codes: set = set()
            for o, a in av:
                if str(o) == "LITERAL":
                    codes.add(a)
                elif str(o) == "RANGE" and a[1] - a[0] < 4096:
                    codes |= set(range(a[0], a[1] + 1))
                else:
                    return None
            opts = _text_chars(codes, flags)
        elif name == "SUBPATTERN":
            _group, add, rem, sub = av
            opts = _lang(sub, (flags | add) & ~rem)
        elif name == "BRANCH":
            opts = set()
            for b in av[1]:
                got = _lang(b, flags)
                if got is None:
                    return None
                opts |= got
        elif name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            lo, hi, sub = av
            one = _lang(sub, flags)
            if one is None or hi > 8:
                return None
            opts, layer = ({""} if lo == 0 else set()), {""}
            for k in range(1, hi + 1):
                layer = {x + y for x in layer for y in one}
                if len(layer) > _LANG_CAP:
                    return None
                if k >= lo:
                    opts |= layer
        elif name == "AT" and str(av) == "AT_BOUNDARY":
            opts = {_B}
        else:
            return None
        if opts is None:
            return None
        out = {x + y for x in out for y in opts}
        if len(out) > _LANG_CAP:
            return None
    return out


def _is_word(c: str) -> bool:
    return c.isalnum() or c == "_"                      # \\w, for an ASCII character


def _trie(pats: tuple, matcher: re.Pattern) -> Optional[dict]:
    """A letter tree of every string the patterns can match in lower-case ASCII text, or None when it cannot be
    built exactly. Each pattern must enumerate (``_lang``) to strings that start with \\b and a word character and
    hold no other \\b except, after a word character, at the very end; each string is then checked to fully match
    ``matcher`` (the alternation the regular path uses). A node's "$" is 1 for a match that needs nothing after it, 2
    for one that needs a non-word character or the end after it (a trailing \\b). Memoised per pattern set: the
    module passes the alternation ``_Health`` builds from that same set (a test clears the memo to pass another)."""
    key = tuple((p.pattern, p.flags) for p in pats)
    if key in _TRIES:
        return _TRIES[key]
    root: Optional[dict] = {}
    try:
        for p in pats:
            words = _lang(list(re._parser.parse(p.pattern, p.flags)), p.flags)
            if words is None:
                root = None
                break
            for w in words:
                if not w.startswith(_B) or len(w) < 2 or not _is_word(w[1]):
                    root = None
                    break
                body, end = (w[1:-1], 2) if w.endswith(_B) and len(w) > 2 else (w[1:], 1)
                if _B in body or (end == 2 and not _is_word(body[-1])) or not matcher.fullmatch(body):
                    root = None
                    break
                node = root
                for c in body:
                    node = node.setdefault(c, {})
                node["$"] = min(node.get("$", 2), end)
            if root is None:
                break
    except Exception:                                   # the parser's internals changed
        root = None
    _TRIES[key] = root
    return root


SHORT_STEM_MAX = 3           # a stem this short matches a name only as a whole token (lead ruling, round 4)
_NOT_AZ = re.compile(r"[^a-z]+")
_TREE_RX: dict[tuple, tuple] = {}
_STEMS: dict[tuple, tuple] = {}
_MEMO_CAP = 64               # trees met (one per pattern set; tests swap patterns): the memos are cleared past this


def _tree_regex(tree: dict, word_start: bool) -> re.Pattern:
    r"""A regular expression that matches at a position exactly when a walk of ``tree`` from there (``_walk`` with no
    ``ends``) finds a string of it (AEGIS round 6, budget: one C-level search in place of a Python walk from every
    position). Each node becomes an alternation of its characters, each followed by its child; a node whose "$" is
    1 matches there (the walk stops with True: nothing after it is needed, so its children are not written); a node
    whose "$" is 2 also matches there when no word character follows (``(?!\w)``: the end, or a non-word character,
    on the ASCII text the tree is walked on). ``word_start`` puts ``\b`` first: every string of a ``_trie`` starts
    with a word character, so a match starts only at a word start (``_WORD_START``), as ``_search`` walks.
    Memoised per tree object; tests compare it with the walk."""
    key = (id(tree), word_start)
    got = _TREE_RX.get(key)
    if got is not None and got[0] is tree:
        return got[1]

    def source(node: dict) -> str:
        end = node.get("$")
        if end == 1:
            return ""
        alts = [re.escape(c) + source(v) for c, v in sorted(node.items()) if c != "$"]
        if end == 2:
            alts.append(r"(?!\w)")
        if not alts:
            return "(?!)"
        return alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"
    rx = re.compile((r"\b" if word_start else "") + source(tree))
    if len(_TREE_RX) > _MEMO_CAP:
        _TREE_RX.clear()
    _TREE_RX[key] = (tree, rx)
    return rx


_RUN_RX: dict[int, tuple] = {}


def _run_regex(tree: dict) -> Optional[re.Pattern]:
    r"""The run filter of ``tree`` (``_Health.may_match``, AEGIS round 6, budget), or None when it cannot be made (a
    string of the tree with no letter a-z). Each string of the tree is read as its letters a-z only, with ``" ?"``
    between two letters, after ``\b``; a string whose "$" is 2 and whose last character is a letter is followed by
    ``(?![a-z])``. Searched on the runs of letters of a lower-case ASCII fold joined by single spaces, it matches
    exactly when the letters of some string of the tree stand together in the fold's letters-only form, starting
    where a run of letters starts and, for such a "$" 2 string, ending where a run ends. Memoised per tree object."""
    got = _RUN_RX.get(id(tree))
    if got is not None and got[0] is tree:
        return got[1]
    letters: dict = {}                      # a letter tree: "$" 1 = any end, 2 = only at the end of a run
    ok, stack = True, [(tree, "")]
    while stack and ok:
        node, pre = stack.pop()
        for k, v in node.items():
            if k != "$":
                stack.append((v, pre + k))
                continue
            word = "".join(c for c in pre if "a" <= c <= "z")
            if not word:
                ok = False
                break
            at = letters
            for c in word:
                at = at.setdefault(c, {})
            at["$"] = min(at.get("$", 2), 2 if v == 2 and "a" <= pre[-1] <= "z" else 1)

    def source(node: dict) -> str:
        alts = []
        for c, child in sorted(node.items()):
            if c == "$":
                continue
            end = child.get("$")
            if end == 1:
                alts.append(c)                  # this string stands here: nothing after it is needed
                continue
            tail = ([r"(?![a-z])"] if end == 2 else []) + \
                ([" ?" + source(child)] if any(k != "$" for k in child) else [])
            alts.append(c + (tail[0] if len(tail) == 1 else "(?:" + "|".join(tail) + ")"))
        if not alts:
            return "(?!)"
        return alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"
    rx = re.compile(r"\b" + source(letters)) if ok else None
    if len(_RUN_RX) > _MEMO_CAP:
        _RUN_RX.clear()
    _RUN_RX[id(tree)] = (tree, rx)
    return rx


def _letter_stems(tree: Optional[dict], min_len: int = 1) -> Optional[dict]:
    """A letter tree of every string of ``tree`` (``_trie``) with every character other than a-z removed ("blood
    thinner" -> "bloodthinner", "i'm diagnos" -> "imdiagnos") and at least ``min_len`` letters left; a node's "$"
    marks the end of one. None when ``tree`` is None or a string has no letter left. Memoised per tree object (one
    stem tree for every ``_Health``, so its compiled form, ``_tree_regex``, is made once)."""
    if tree is None:
        return None
    got = _STEMS.get((id(tree), min_len))
    if got is not None and got[0] is tree:
        return got[1]
    if len(_STEMS) > _MEMO_CAP:
        _STEMS.clear()
    _STEMS[(id(tree), min_len)] = (tree, _letter_stems_of(tree, min_len))
    return _STEMS[(id(tree), min_len)][1]


def _letter_stems_of(tree: dict, min_len: int) -> Optional[dict]:
    root: dict = {}
    stack = [(tree, "")]
    while stack:
        node, pre = stack.pop()
        for k, v in node.items():
            if k != "$":
                stack.append((v, pre + k))
                continue
            word = "".join(c for c in pre if "a" <= c <= "z")
            if not word:
                return None
            if len(word) < min_len:
                continue
            at = root
            for c in word:
                at = at.setdefault(c, {})
            at["$"] = 1
    return root


def _short_stems(tree: Optional[dict]) -> Optional[frozenset]:
    """Every stem of ``_letter_stems(tree)`` of at most SHORT_STEM_MAX letters ("hiv", "sti", "ocd", ...)."""
    stems = _letter_stems(tree)
    if stems is None:
        return None
    out, stack = set(), [(stems, "")]
    while stack:
        node, pre = stack.pop()
        for k, v in node.items():
            if k == "$":
                if len(pre) <= SHORT_STEM_MAX:
                    out.add(pre)
            elif len(pre) < SHORT_STEM_MAX:
                stack.append((v, pre + k))
    return frozenset(out)


def name_tokens(text: str) -> list:
    """The tokens of a name: runs of letters, split at every character that is not a letter (separators, spaces,
    digits); where a lower-case letter is followed by an upper-case one ("OcdRef" -> "Ocd", "Ref"); before an
    upper-case letter that follows another upper-case letter and precedes a lower-case one, the acronym boundary
    ("HIVTest" -> "HIV", "Test"; AEGIS round 5, ruling 1); and where a run of 2-4 upper-case letters is followed by a
    lower-case one ("OCDclinic" -> "OCD", "clinic"; "HIVpos" -> "HIV", "pos"). The last two can disagree ("HIVpos"
    reads "HI", "Vpos" at the acronym boundary), so both readings are made and every distinct token of either is
    returned, in order of first appearance."""
    runs, cur = [], ""
    for c in text:
        if c.isalpha():
            cur += c
        elif cur:
            runs.append(cur)
            cur = ""
    if cur:
        runs.append(cur)
    out: list = []
    for acronym in (True, False):           # the two readings of "HIVpos"-like runs; every token of both is kept
        for run in runs:
            start, n = 0, len(run)
            if all(map(str.islower, run[1:])):
                # every letter after the first is lower case ("Kristian"): no split rule below can apply (each
                # needs an upper-case letter after the first, or a head of 2-4 letters with no lower-case one), so
                # the run is one token in both readings (AEGIS round 6, budget; a test compares both answers)
                n = 0
            for k in range(1, n):
                a, b = run[k - 1], run[k]
                nxt = run[k + 1] if k + 1 < n else ""
                head = run[start:k]
                if (a.islower() and b.isupper()) or \
                        (acronym and a.isupper() and b.isupper() and nxt.islower()) or \
                        (not acronym and b.islower() and 2 <= len(head) <= 4 and head.isupper()):
                    if head not in out:
                        out.append(head)
                    start = k
            if run[start:] not in out:
                out.append(run[start:])
    return out


class _Health:
    """``has_health_term`` with a cache per text (every run of digits read as one "0" when no health pattern holds a
    digit, so the answer is the same), for one brief and its screen. The patterns checked are the three health
    patterns and each of them with its spaces removed (``_joined_pattern``), read when the check is made.
    Lower-case ASCII readings (every reading of an ASCII text: its fold is ``lower()``) are walked through a letter
    tree of every string those patterns can match (``_trie``), from each word start; any other reading, or every
    reading when the tree cannot be built, goes through the regular expression: at each word start on a slice of
    the patterns' greatest width plus one (cached) when every pattern is ``_anchored``, otherwise searched whole."""

    def __init__(self) -> None:
        self._texts: dict[tuple, bool] = {}
        self._slices: dict[str, bool] = {}
        base = (_HEALTH, _HEALTH_ES, _HEALTH_MORE)
        pats = base + tuple(j for j in (_joined_pattern(p) for p in base) if j is not None)
        self._any = re.compile("|".join(("(?i:%s)" if p.flags & re.IGNORECASE else "(?:%s)") % p.pattern
                                        for p in pats))
        widths = [_width(p) for p in pats]
        self._min = min(w[0] for w in widths)
        self._span = None if not all(_anchored(p) for p in pats) else max(w[1] for w in widths) + 1
        self._collapse = not any(_DIGIT_IN_PATTERN.search(p.pattern) for p in pats)
        self._case_blind = all(p.flags & re.IGNORECASE for p in base)
        self._tree = _trie(pats, self._any)
        self._stems = _letter_stems(self._tree)
        self._long_stems = _letter_stems(self._tree, SHORT_STEM_MAX + 1)
        self._short = _short_stems(self._tree)
        self._inside: dict[str, bool] = {}
        self._in_name: dict[str, bool] = {}
        # A shortcut for ASCII text (AEGIS round 4, budget): with the tree built and every pattern case-blind, every
        # reading of an ASCII text is lower-case ASCII and walks the tree, every match is a string of the tree, and
        # its letters stand together in the text's letters-only form (readings and deep windows only replace or
        # remove characters that are not letters), starting where a run of letters starts and, for a string that
        # needs a boundary after it, ending where a run ends (``may_match``, AEGIS round 6: narrower than the round 4
        # ``stem_inside``). So an ASCII text whose fold the run filter rules out matches nothing, and is answered
        # without the readings. Tests compare both answers.
        self._quick = self._tree is not None and self._stems is not None and self._case_blind

    def __call__(self, text: str, deep: bool = True) -> bool:
        key = (_DIGITS.sub("0", text) if self._collapse else text, deep)
        hit = self._texts.get(key)
        if hit is None:
            if self._quick and key[0].isascii() and not any(map(self.may_match, (key[0].lower(),) if
                                                                _ASCII_FOLD_IS_LOWER else self.folds(key[0]))):
                hit = False                       # no reading can match (see ``_quick`` and ``may_match``)
            else:
                hit = self._check(key[0], deep)
            self._texts[key] = hit
        return hit

    def may_match(self, fold: str) -> bool:
        r"""False only when no reading of the ASCII fold ``fold`` and no deep window of it can match: the run filter
        (AEGIS round 6, budget), a narrower form of ``stem_inside``. Every reading and deep window keeps each two
        letters that stand together in ``fold`` together (they only replace or remove characters that are not
        letters), so it makes no word start inside a run of letters and no word end before a letter. Every match
        starts with a word character after ``\b`` (``_trie``), so the first letter of a match is the first letter of
        a run of ``fold`` (a digit or "_" before it is not a letter), and a match whose "$" is 2 and whose last
        character is a letter ends where a run ends (a letter after it is a word character, in every reading and in
        a deep window). ``_run_regex`` is true exactly when some string of the tree stands so. True (check in full)
        when the fold is not lower-case ASCII, the tree is off, or the filter cannot be made. Tests compare the
        answers with the shortcut on and off."""
        tree = self._tree
        if tree is None or not fold.isascii() or fold != fold.lower():
            return True
        rx = _run_regex(tree)
        return rx is None or rx.search(" ".join(_LETTERS.findall(fold))) is not None

    def stem_inside(self, text: str) -> bool:
        """True when a health stem (``_letter_stems``) occurs anywhere inside the letters-only form of a fold of
        ``text``: every character other than a-z removed after ``_fold``, so separators, spaces, case changes and
        word starts mean nothing ("apptDiabetesReview", "Ana Di A Be Tes", "Prediabetes"). Any position, no word
        boundary on either side. True (withhold) when the stem tree could not be built. Cached per text."""
        hit = self._inside.get(text)
        if hit is None:
            hit = self._inside[text] = self._stem_inside(text)
        return hit

    def name_stem(self, text: str) -> bool:
        """The name rule (lead ruling, AEGIS round 4): True when a stem of SHORT_STEM_MAX + 1 or more letters occurs
        anywhere inside the letters-only form of a fold of ``text`` (as ``stem_inside``), or when a token of the
        name (``name_tokens``), folded to its letters, is a stem of at most SHORT_STEM_MAX letters ("Hiv Martinez",
        "STI clinic", "OcdRef"; not "Castillo", "Mostdale"). True (withhold) when either stem set could not be
        built. Cached per text."""
        hit = self._in_name.get(text)
        if hit is None:
            hit = self._in_name[text] = self._name_stem(text)
        return hit

    def _name_stem(self, text: str) -> bool:
        if self._long_stems is None or self._short is None:
            return True
        if self._stem_inside(text, self._long_stems):
            return True
        for tok in name_tokens(text):
            for f in self.folds(tok):
                if "".join(c for c in f if "a" <= c <= "z") in self._short:
                    return True
        return False

    def _stem_inside(self, text: str, stems: Optional[dict] = None) -> bool:
        stems = self._stems if stems is None else stems
        if stems is None:
            return True
        rx = _tree_regex(stems, False)               # a stem anywhere: the tree walked from every position
        return any(rx.search(_NOT_AZ.sub("", f)) is not None for f in self.folds(text))

    def _walk(self, v: str, i: int, ends: Optional[set] = None) -> bool:
        """A match from ``v[i]`` in the tree. A trailing \\b holds at the end of ``v``, before a non-word character,
        or at any position in ``ends``."""
        node, n = self._tree, len(v)
        while i < n:
            node = node.get(v[i])
            if node is None:
                return False
            i += 1
            end = node.get("$")
            if end == 1 or (end == 2 and (i == n or not _is_word(v[i]) or (ends is not None and i in ends))):
                return True
        return False

    def _search(self, v: str) -> bool:
        if self._tree is not None and v.isascii() and v == v.lower():
            return _tree_regex(self._tree, True).search(v) is not None    # the tree walked from every word start
        span = self._span
        if span is None:
            return self._any.search(v) is not None
        seen, match = self._slices, self._any.match
        for m in _WORD_START.finditer(v):
            sl = v[m.start():m.start() + span]
            hit = seen.get(sl)
            if hit is None:
                hit = seen[sl] = match(sl) is not None
            if hit:
                return True
        return False

    @staticmethod
    def folds(text: str) -> set:
        """The folds of ``text``: one for ASCII text; both readings of "æ"/"œ" only when the text, as written or
        with its combining marks removed, holds a character the two tables fold differently (``_E_DIFFERS``, AEGIS
        round 5, ruling 2: the second fold doubled every reading of every other non-ASCII text). Cached per text."""
        got = _FOLDS.get(text)
        if got is None:
            if text.isascii():
                got = frozenset((_fold(text),))
            else:
                bare = _strip_marks(text)                # made once for both tables (AEGIS round 6, budget)
                got = frozenset((_fold_bare(bare),)) if _E_DIFFERS.isdisjoint(text) and \
                    _E_DIFFERS.isdisjoint(bare) else frozenset((_fold_bare(bare), _fold_bare(bare, True)))
            if len(_FOLDS) > _FOLDS_CAP:
                _FOLDS.clear()
            _FOLDS[text] = got
        return set(got)

    def readings(self, text: str, folded: Optional[set] = None) -> set:
        """Every reading searched whole: the text as written (unless it is ASCII and every pattern ignores case: the
        fold of ASCII text only lower-cases it), and for each fold of it: the fold; every separator (each character
        that is not a letter) replaced by a space; every one but "'" replaced by a space (with ’ ‘ ʼ ` ´
        read as "'": two of RR-F3's phrases hold "'", "i'm" and "i've"); every separator removed, spaces kept; every
        separator removed, spaces too; and, when digits stand between letters, those digits removed (as is, and with
        the other separators replaced by a space)."""
        folded = self.folds(text) if folded is None else folded
        out = set(folded)
        if not (text.isascii() and self._case_blind):
            out.add(text)
        for f in folded:
            out.add(" ".join(_LETTERS.findall(f)))
            out.add(_NOT_LETTER_OR_APOSTROPHE.sub(" ", f.translate(_APOSTROPHES)).strip())
            out.add(_NOT_LETTER_OR_SPACE.sub("", f))
            out.add(_NOT_LETTER.sub("", f))
            if _DIGITS_BETWEEN.search(f):
                d = _DIGITS_BETWEEN.sub("", f)
                out.add(d)
                out.add(" ".join(_LETTERS.findall(d)))
        return out

    def _check(self, text: str, deep: bool) -> bool:
        folded = self.folds(text)
        if self._quick and not text.isascii():
            # the ASCII shortcut's argument, per fold (AEGIS round 5, budget): a fold that is ASCII is lower case, so
            # every reading and deep window made from it walks the tree; when the run filter (``may_match``) rules it
            # out none of them can match, and only the other folds and the text as written are searched
            folded = {f for f in folded if not (f.isascii() and not self.may_match(f))}
        if any(self._search(v) for v in self.readings(text, folded)):
            return True
        if not deep:
            return False
        for f in folded:
            if self._deep(_LETTERS.findall(f)):
                return True
        return False

    def _deep(self, parts: list) -> bool:
        """From the start of every part: one, two or three parts joined (a trailing \\b holds at the window's end),
        and every later part joined (up to the patterns' greatest width plus one)."""
        joined = "".join(parts)
        starts, k = [], 0
        for part in parts:
            starts.append(k)
            k += len(part)
        starts.append(k)
        if self._tree is not None and joined.isascii() and joined == joined.lower():
            for i in range(len(parts)):
                if self._walk(joined, starts[i], set(starts[i + 1:i + 4])):
                    return True
            return False
        seen, match, shortest, span = self._slices, self._any.match, self._min, self._span
        for i in range(len(parts)):
            for j in range(i + 1, min(i + 3, len(parts)) + 1):
                w = joined[starts[i]:starts[j]]
                if len(w) < shortest:
                    continue
                hit = seen.get(w)
                if hit is None:
                    hit = seen[w] = match(w) is not None
                if hit:
                    return True
            rest = joined[starts[i]:] if span is None else joined[starts[i]:starts[i] + span]
            hit = seen.get(rest)
            if hit is None:
                hit = seen[rest] = match(rest) is not None
            if hit:
                return True
        return False


def has_health_term(text: str, deep: bool = False) -> bool:
    """RR-F3's health pattern (``call_summarizer._HEALTH``, the same object), the Spanish forms (``_HEALTH_ES``) and
    the other-language stems (``_HEALTH_MORE``), each also with its spaces removed, searched on every reading of the
    text (``_Health.readings``): as written, folded (``_fold``, in both readings of "æ"/"œ": accents removed,
    look-alike letters folded), and each fold with its separators (every character that is not a letter: ' ’ ` ´ .
    - _ : / digits, spaces, ...) replaced by a space ("rx-blood-thinner-7"; and all but the apostrophe:
    "I'm-Diagnosed"), removed ("di:a:be:tes", "Pre-gnant"), removed with spaces too, and with the digits between
    letters removed ("can2cer"). ``deep`` also splits each fold into its letter runs (parts) and, from the start of
    every part, matches one, two or three parts joined (a word boundary holds where they end) and every later part
    joined ("dx_diabetes", "a Pre gnant", "hi.v.x", "x-di-a-be-tes", "blo-od-thin-ner"). Every rendered string is
    checked deep."""
    return _Health()(text, deep)


def need_label(need: str, check: Optional[_Health] = None) -> str:
    """RR-F3's own rule: a label outside its lists, or one with a health term (deep), is "appointment request"."""
    label = need.replace("_", " ")
    if need not in call_summarizer.FIXED_NEEDS and need not in call_summarizer.KNOWN_PACK_LABELS or \
            (check or _Health())(label):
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
    return client, number, name_key(name), name, now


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


def make_line(section: str, text: str, sources, check: Optional[_Health] = None) -> Optional[Line]:
    """The one way a line is made: None when no record id stands behind it (a fact with no source is never stated)
    or when ``has_health_term`` (deep) matches its text."""
    src = tuple(sorted({x for x in sources if type(x) is str and x}))
    if not src or (check or _Health())(text, deep=True):
        return None
    return Line(section, text, src)


def _newest(rows: list) -> list:
    return [r[1:] for r in sorted(rows, key=lambda r: (-r[0], r[1]))]


# ------------------------------------------------------------------------------------------------------ the brief
def build_brief(request: dict, records: list) -> Brief:
    client, number, want, raw_name, now = _request(request)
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
    check = _Health()                                     # one cache for this brief and its screen
    id_keys = frozenset(_id_key(x) for x in own_ids)      # a name equal to a record id is never shown (round 3)
    shown_name = _shown_name(raw_name, check, id_keys)

    def emit(section: str, text: str, sources) -> None:
        nonlocal withheld
        ln = make_line(section, text, sources, check)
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
            text += f"; need: {need_label(s[2], check)}"
            if s[3] == "emergency":
                text += "; urgency: emergency"
            if not confirmed:
                nm = _shown_name(s[0], check, id_keys)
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
        emit("notice", f"Record missing: a call of {_when(calls[rid][3])} names a summary that is not on record; "
                       "a person checks.", (rid,))
    for ref, rids in sorted(shared.items()):
        emit("notice", f"One summary record is named by {len(rids)} calls; it is used for none of them. A person "
                       "checks.", rids + (ref,))
    if future:
        emit("notice", f"{len(future)} record(s) dated after now were ignored.", future)
    for rid in sorted(conflicts):
        emit("conflict", CONFLICT_TEXT, (rid,))

    cited_ids = {x for ln in lines for x in ln.sources}
    stray = cited_ids - own_ids
    if stray:                                          # fail closed: a line may cite only this client's records
        raise ValueError(f"internal check: {len(stray)} cited id(s) are not this client's records")
    at_field = {"call": 3, "message": 4, "ticket": 3, "consent_event": 1}

    def dated(rid: str) -> Optional[str]:
        kind = kind_of[rid]
        p = one.get((kind, rid))                       # a record in conflict has no one date
        if p is None or kind not in at_field or not 0 <= p[at_field[kind]] < _YEAR_2200:
            return None
        return (_EPOCH + timedelta(seconds=p[at_field[kind]])).strftime("%Y-%m-%d")
    tokens = references(client, cited_ids)
    refs = tuple((rid, tokens[rid], kind_of[rid], dated(rid)) for rid in sorted(cited_ids))
    return Brief(client, number, "brief" if (hc_ or hp_ or ic_ or ip_) else "no_history",
                 "confirmed" if hc_ else "unconfirmed", tuple(tuple(r) for r in hc_), tuple(tuple(r) for r in hp_),
                 tuple(ic_), tuple(ip_), tuple(plist), "upset" if mood_src else None, tuple(sorted(mood_src)),
                 say, tuple(say_src), tuple(sorted(conflicts)), tuple(sorted(reassigned)), tuple(lines), withheld,
                 tuple(missing), tuple(sorted(shared.items())), tuple(sorted(future)), refs, check)


# the id is in the line's sources only, never in its text (AEGIS round 2, ruling 1a)
CONFLICT_TEXT = "Records disagree: a record exists in two or more different versions; none is used. A person checks."


REF_HEX = 16                 # hex characters of a screen reference, always (AEGIS round 5, ruling 3)


def reference(client_id: str, record_id: str) -> str:
    """The screen reference of a record: "ref-" and the first 16 hex characters (64 bits) of
    sha256(client_id + ":" + record_id), the same on every screen. Unkeyed: anyone who knows the client id can test a
    guessed record id against it, so a keyed digest with a per-deployment secret is required before live use (live
    wiring is off). Only "ref-", digits and a-f: no health stem is made of those letters
    (``test_r4_no_health_stem_can_be_spelled_by_a_reference``)."""
    return "ref-" + hashlib.sha256(f"{client_id}:{record_id}".encode("utf-8")).hexdigest()[:REF_HEX]


def references(client_id: str, record_ids) -> dict:
    """{record id: reference} for one brief. Two different ids with one reference (a chance of about 2.7e-10 at
    100,000 records of one client) raise ValueError: one reference never stands for two records on one screen."""
    out = {rid: reference(client_id, rid) for rid in set(record_ids)}
    if len(set(out.values())) != len(out):
        raise ValueError("internal check: two records of this brief share a screen reference")
    return out


def render(brief: Brief) -> str:
    """The one screen: every line followed by a reference for each record it came from ("ref-" and 16 hex
    characters of a digest of the client and the id, then the record type and its date when it has one:
    "ref-1a2b3c4d5e6f7a8b call 2026-10-01"). No record id is ever printed (AEGIS round 4, ruling 1): the ids stay in ``Line.sources`` and
    ``Brief.references`` for linking. Each printed string is checked with ``has_health_term``, deep, through the
    brief's own cache (``check_cache``: a text ``build_brief`` already checked is not checked again): the heading;
    each line's text (a match prints "line withheld"); each reference (a match prints "ref withheld") and each
    reference with its type and date (a match prints the reference alone). A brief without that cache gets a new one; an id missing from ``Brief.references`` (a brief
    not made by ``build_brief``) gets its reference computed here, without a type or date."""
    check = brief.check_cache if type(brief.check_cache) is _Health else _Health()
    head = f"Caller brief for {brief.number}" + ("" if brief.outcome == "brief" else " (no records for this number)")
    if check(head):
        head = "Caller brief (number withheld)"
    known = {r[0]: r[1:] for r in brief.references}
    loose = references(brief.client_id, {x for ln in brief.lines for x in ln.sources if x not in known})
    for rid, ref in loose.items():
        known[rid] = (ref, None, None)

    def shown(rid: str) -> str:
        ref, kind, day = known[rid]
        if check(ref):
            return "ref withheld"                    # cannot happen with hex references; fail closed if it does
        item = " ".join(x for x in (ref, kind, day) if x)
        return ref if check(item) else item
    return "\n".join([head] + [f"- {'line withheld' if check(ln.text) else ln.text} "
                               f"[{', '.join(shown(x) for x in ln.sources)}]" for ln in brief.lines])


__all__ = ["Brief", "CONFLICT_TEXT", "Line", "MAX_RECORDS", "Promise", "REF_HEX", "build_brief", "display_form",
           "has_health_term", "make_line", "name_key", "need_label", "parse_time", "reference", "references", "render"]
