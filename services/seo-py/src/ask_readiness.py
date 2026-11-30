"""
SEO-L3 — Ask-Maps readiness (MVP spec v0.1, redefined Nov 29 2026, option B). One job: for each question customers in
a business's vertical ask (hours, holiday hours, a service's price, whether a service is offered, the service area,
online booking, parking, wheelchair access, credit cards, Spanish spoken, wait time, emergency service), say whether
the business's own public sources answer it, cite the exact source fields, and propose a prioritised fix.

Why this exists: Google retired the Business Profile Q&A API and replaced Maps Q&A with the AI "Ask" button. "Ask" has
no public API and no published scoring, so this agent measures our side only (``NOTICE``, carried by every report): it
never claims to know or predict what Google's AI will answer.

Inputs are what the fetch-and-extract layer delivers (see ``assess``): Business Profile fields, website snippets and
FAQ-pack entries tagged with the topic they state, and review / owner-reply sentences tagged the same way. Time is an
input (``as_of``); nothing is fetched, nothing is written, there is no network or clock use and no randomness. Live
wiring does not exist: every fix is a proposal handed to SEO-L1 / SEO-X1, which apply it only with tier-0 approval.

Verdicts, in the order the rules are applied:
1. Two answers disagree: ``stale`` (reason ``contradicted_by_newer``) when no source is unavailable, no claim is
   unreadable and every disagreeing pair is an old profile claim against a fresh profile claim; otherwise
   ``conflicting`` (``sources_disagree``). A proven disagreement stands even when a source is down.
2. A source is unavailable: ``needs_review`` (``source_unavailable``): an unread source could hold a conflict.
3. A claim on the topic cannot be read: ``needs_review`` (``unreadable``). The inverted default: a form this module
   does not read exactly is never taken as an answer.
4. No answer: ``missing`` (``only_non_answers`` when a claim declines to state the fact, else ``no_source``).
5. Answers only in reviews or owner replies: ``unsafe`` (``review_only``): Google's AI may quote a review.
6. Hours whose profile claims do not cover all seven days: ``needs_review`` (``hours_incomplete``).
7. Some part of the answer is stated only by profile claims older than ``stale_after_days`` (strictly older; exactly
   that age is fresh): ``stale`` (``only_old_content``). Freshness is judged per fact (round 5): for hours, each day
   of the week needs a fresh profile claim stating it; every other topic's answer is one fact (``_parts``).
8. A service area stated by text (a web page, FAQ entry, review or owner reply) with a city that neither a fresh
   Business Profile service-area field nor a second independent text source names: ``needs_review``
   (``area_uncorroborated``), so a title-cased non-city item ("Mesa Discontinued") is never answered from one page.
9. Otherwise ``answered`` (``consistent``).
"Profile" claims are Business Profile fields, website snippets and FAQ-pack entries; reviews and owner replies are not.

Fixes: ``answered`` has none. ``needs_review`` is ``person_checks`` (targets: the unreadable claims and the unavailable
sources). Otherwise the fact may come only from the FAQ pack: when the pack is available and every FAQ claim on the
question is a readable, fresh answer and they agree, the fix is ``update_sources`` with that entry's answer copied
verbatim (``fact``, ``fact_from``: the entry with the lowest id) and the claims that disagree with it as targets. In
every other case the fix is ``ask_owner`` (targets: the profile claims that answer, or where the fact belongs when
none does). A fact is never composed, completed or reformatted. Fixes are ranked conflicting, unsafe, stale, missing,
needs_review, then by topic order (``TOPICS``), then question id.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Optional

import nap

NOTICE = ("Google's Ask feature in Maps has no public API and no published scoring. This report measures our side "
          "only: whether the business's own public sources answer each question, and whether they agree. It does "
          "not know, and does not predict, what Google's AI will answer.")
HANDOFF = ("Every fix is a proposal. SEO-L1 (listing sync) or SEO-X1 (fix executor) applies it only after tier-0 owner "
           "approval; this agent writes nothing to any profile, page or listing.")

TOPICS = ("hours", "holiday_hours", "price", "service_offered", "service_area", "online_booking", "parking",
          "wheelchair_accessible", "credit_cards", "spanish_spoken", "wait_time", "emergency_service")
VERDICTS = ("answered", "missing", "conflicting", "stale", "unsafe", "needs_review")
ACTIONS = ("update_sources", "ask_owner", "person_checks")
SEVERITY = ("conflicting", "unsafe", "stale", "missing", "needs_review")
PARAM_TOPICS = frozenset({"price", "service_offered"})
ATTRIBUTE_TOPIC = {"online_appointments": "online_booking", "onsite_parking": "parking",
                   "wheelchair_accessible_entrance": "wheelchair_accessible", "accepts_credit_cards": "credit_cards",
                   "language_spanish": "spanish_spoken", "emergency_service": "emergency_service"}
LOCATION = {"hours": "gbp:regular_hours", "holiday_hours": "gbp:special_hours", "price": "gbp:services",
            "service_offered": "gbp:services", "service_area": "gbp:service_area", "wait_time": "website"}
SOURCES = ("gbp", "website", "faq_pack", "reviews")
STATUSES = frozenset({"ok", "unavailable", "timeout", "error"})
# IANA zone -> (standard UTC offset in minutes, observes US daylight saving time)
ZONES = {"America/Los_Angeles": (-480, True), "America/Phoenix": (-420, False), "America/Denver": (-420, True),
         "America/Chicago": (-360, True), "America/New_York": (-300, True)}

MAX_QUESTIONS = 64
MAX_LIST = 2000          # items in any one list of the input
MAX_CLAIMS = 5000        # claim-bearing items per business
MAX_TEXT = 2000          # characters in any string read from the input
MAX_DAYS = 36500
_ID = re.compile(r"[!-~]{1,128}")                  # printable ASCII, no spaces
_PARAM = re.compile(r"[a-z0-9_]{1,64}")
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_HHMM = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_WEEK = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")

_UNREAD = "unreadable"      # claim status markers (values are never these strings)
_DECLINE = "declines"


# ---------------------------------------------------------------- results
@dataclass(frozen=True)
class Fix:
    action: str                      # update_sources | ask_owner | person_checks
    targets: tuple[str, ...]         # claim ids, "source:<name>", or where the fact belongs
    fact: Optional[str]              # update_sources only: a FAQ-pack answer, verbatim
    fact_from: Optional[str]         # the FAQ entry it was copied from
    priority: int                    # 1 = first to fix


@dataclass(frozen=True)
class QuestionVerdict:
    question_id: str
    topic: str
    verdict: str
    reason: str
    cited: tuple[str, ...]           # every claim id bearing on the question, sorted
    fix: Optional[Fix]


@dataclass(frozen=True)
class ReadinessReport:
    business_id: str
    language: Optional[str]
    verdicts: tuple[QuestionVerdict, ...]       # sorted by question id
    fixes: tuple[tuple[str, Fix], ...]          # (question id, fix) in priority order
    notice: str = NOTICE
    handoff: str = HANDOFF
    writes: tuple = ()                          # always empty: this agent writes nothing
    network_calls: int = 0                      # cost per run
    model_calls: int = 0


@dataclass(frozen=True)
class _Claim:
    id: str
    kind: str          # gbp | web | faq | review | reply
    days: int
    topic: str
    param: Optional[str]
    text: Optional[str]
    structured: Any    # the Business Profile value, or None for text claims


# ---------------------------------------------------------------- text normalisation
_SPANISH = frozenset("áéíóúñüÁÉÍÓÚÑÜ¿¡")
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_QUOTES = dict.fromkeys(map(ord, "‘’ʼ"), "'")


def _norm_case(text: str) -> Optional[str]:
    """NFKC, dashes to "-", curly apostrophes to "'", line breaks to ";", spaces collapsed, letter case kept. None
    when any other character outside printable ASCII and the Spanish letters remains: an invisible, a control
    character, a lone surrogate or a look-alike letter could change the reading, so the claim is unreadable."""
    t = unicodedata.normalize("NFKC", text).translate(_DASHES).translate(_QUOTES)
    t = t.replace("\r\n", ";").replace("\r", ";").replace("\n", ";").replace("\t", " ")
    if any(not (" " <= c <= "~" or c in _SPANISH) for c in t):
        return None
    return " ".join(t.split())


def _norm(text: str) -> Optional[str]:
    """``_norm_case``, then case-folded."""
    t = _norm_case(text)
    return None if t is None else t.casefold()


def _strip_end(t: str) -> str:
    while t.endswith((".", "!")) and not re.search(r"(?:^|\s|\d)[ap]\.\s?m\.$", t):
        t = t[:-1].rstrip()
    return t


# ---------------------------------------------------------------- tokens (hours and holidays)
_TOKEN = re.compile(r"\s*(?:(?P<time>\d{1,2}(?::\d{2})?(?!\d)(?:\s?(?:a\.\s?m\.?|p\.\s?m\.?|am|pm)(?![a-zñ]))?)"
                    r"|(?P<num>\d+)|(?P<word>[a-záéíóúñü]+(?:'[a-z]+)?)|(?P<punct>[;,:\-&()/.]))")


def _tokens(t: str) -> Optional[list[tuple[str, str]]]:
    out, pos = [], 0
    while pos < len(t):
        m = _TOKEN.match(t, pos)
        if not m or m.end() == pos:
            if t[pos:].strip() == "":
                break
            return None
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


def _time(tok: tuple[str, str], role: str) -> Optional[tuple[int, bool, bool]]:
    """(minutes, explicit, colon). ``explicit``: am/pm or noon/midnight. Midnight ends a day at 1440."""
    kind, v = tok
    if kind == "word":
        if v in ("noon", "midday", "mediodía", "mediodia"):
            return 720, True, True
        if v in ("midnight", "medianoche"):
            return (1440 if role == "end" else 0), True, True
        return None
    if kind != "time":
        return None
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s?(a\.\s?m\.?|p\.\s?m\.?|am|pm)?", v)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if mi > 59:
        return None
    if m.group(3):
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if m.group(3)[0] == "p" else 0)
        return h * 60 + mi, True, m.group(2) is not None
    if h > 24 or (h == 24 and mi):
        return None
    return h * 60 + mi, False, m.group(2) is not None


def _span(start: tuple[int, bool, bool], end: tuple[int, bool, bool]) -> Optional[tuple[int, int]]:
    """One opening, in minutes from the start of its day; past 1440 runs into the next day. Unreadable (None): a bare
    hour with no am/pm ("9-5"), am/pm on one end only, a 24-hour range whose end is before its start unless it
    starts at 13:00 or later ("9:00-5:00" may be 9 to 5 written without am/pm), the same start and end ("9am-9am")."""
    (s, se, sc), (e, ee, ec) = start, end
    if se != ee:
        return None
    if not se and not (sc and ec):
        return None
    if s >= 1440 or e == s:
        return None
    if e < s:
        if not se and s < 13 * 60:
            return None
        e += 1440
    if e > 2880:
        return None
    return s, e


class _P:
    """A cursor over tokens."""

    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else (None, None)

    def word(self, *words) -> bool:
        k, v = self.peek()
        if k == "word" and v in words:
            self.i += 1
            return True
        return False

    def punct(self, *chars) -> bool:
        k, v = self.peek()
        if k == "punct" and v in chars:
            self.i += 1
            return True
        return False

    def phrase(self, words: tuple) -> bool:
        if all(self.peek(n) == ("word", w) for n, w in enumerate(words)):
            self.i += len(words)
            return True
        return False

    def done(self) -> bool:
        return self.i >= len(self.t)


_DAY_WORDS = {}
for _n, _names in enumerate((("mon", "monday", "mondays", "lun", "lunes"), ("tue", "tues", "tuesday", "tuesdays",
                                                                              "mar", "martes"),
                             ("wed", "wednesday", "wednesdays", "mié", "mie", "miércoles", "miercoles"),
                             ("thu", "thur", "thurs", "thursday", "thursdays", "jue", "jueves"),
                             ("fri", "friday", "fridays", "vie", "viernes"),
                             ("sat", "saturday", "saturdays", "sáb", "sab", "sábado", "sabado", "sábados", "sabados"),
                             ("sun", "sunday", "sundays", "dom", "domingo", "domingos"))):
    for _w in _names:
        _DAY_WORDS[_w] = _n
_DAY_GROUPS = ((("weekdays",), range(5)), (("weekday",), range(5)), (("weekends",), range(5, 7)),
               (("weekend",), range(5, 7)), (("daily",), range(7)), (("every", "day"), range(7)),
               (("everyday",), range(7)), (("entre", "semana"), range(5)), (("fines", "de", "semana"), range(5, 7)),
               (("fin", "de", "semana"), range(5, 7)), (("todos", "los", "días"), range(7)),
               (("todos", "los", "dias"), range(7)), (("diario",), range(7)))
_CLOSED = ("closed", "cerrado", "cerrada", "cerrados", "cerradas")
_OPEN = ("open", "abierto", "abierta", "abiertos", "abiertas")
_FILLERS = (("they", "are"), ("they're",), ("we", "are"), ("we're",), ("están",), ("estamos",))


def _day(p: _P) -> Optional[int]:
    k, v = p.peek()
    if k == "word" and v in _DAY_WORDS:
        p.i += 1
        p.punct(".")
        return _DAY_WORDS[v]
    return None


def _dayspan(p: _P) -> Optional[list[int]]:
    for words, days in _DAY_GROUPS:
        if p.phrase(words):
            return list(days)
    a = _day(p)
    if a is None:
        return None
    save = p.i
    if p.punct("-") or p.word("to", "through", "thru", "a", "al"):
        b = _day(p)
        if b is None:
            p.i = save
            return [a]
        if a == b:
            return None
        return [(a + n) % 7 for n in range((b - a) % 7 + 1)]          # "Fri-Mon" wraps over the weekend
    return [a]


def _days(p: _P) -> Optional[list[int]]:
    p.word("de")
    first = _dayspan(p)
    if first is None:
        return None
    out = list(first)
    while True:
        save = p.i
        if p.punct(",", "&") or p.word("and", "y"):
            p.word("los", "las", "el")
            nxt = _dayspan(p)
            if nxt is None:
                p.i = save
                return out
            out += nxt
        else:
            return out


def _ranges(p: _P) -> Optional[list[tuple[int, int]]]:
    out = []
    while True:
        p.word("from", "de", "desde")
        a = _time(p.peek(), "start")
        if a is None:
            return None
        p.i += 1
        if not (p.punct("-") or p.word("to", "a", "until", "till", "hasta")):
            return None
        b = _time(p.peek(), "end")
        if b is None:
            return None
        p.i += 1
        r = _span(a, b)
        if r is None:
            return None
        out.append(r)
        save = p.i
        if p.punct(",", "&") or p.word("and", "y"):
            if _time(p.peek(), "start") is None and p.peek() not in (("word", "from"), ("word", "de")):
                p.i = save
                return out
            continue
        return out


_ALL24_TAIL = (("open", "24", "hours"), ("24", "hours"), ("abierto", "24", "horas"), ("24", "horas"))


def _all24(p: _P) -> bool:
    for words in _ALL24_TAIL:
        save = p.i
        ok = True
        for w in words:
            k, v = p.peek()
            if (k in ("word", "time", "num")) and v == w:
                p.i += 1
            else:
                ok = False
                break
        if ok:
            return True
        p.i = save
    return False


def _segment(p: _P) -> Optional[tuple[list[int], Any]]:
    """(days, value) for one segment read from the cursor; value is a list of (open, close) ranges, or [] for
    closed. The caller requires a separator (";", ",", ".") or the end after it."""
    for f in _FILLERS:
        if p.phrase(f):
            break
    if p.word(*_CLOSED):
        p.word("on", "los", "las", "el", "the")
        days = _days(p)
        return (days, []) if days is not None else None
    p.word(*_OPEN)
    p.word("on", "los", "las", "el")
    days = _days(p)
    if days is None:
        return None
    p.punct(":")
    if p.word(*_CLOSED):
        return days, []
    if _all24(p):
        return days, [(0, 1440)]
    ranges = _ranges(p)
    return None if ranges is None else (days, ranges)


_ZONE_LABELS = (("hora del pacífico", "pacific"), ("hora del pacifico", "pacific"), ("hora del este", "eastern"),
                ("hora central", "central"), ("hora de la montaña", "mountain"), ("hora de la montana", "mountain"),
                ("hora de arizona", "arizona"), ("pacific time", "pacific"), ("eastern time", "eastern"),
                ("central time", "central"), ("mountain time", "mountain"), ("arizona time", "arizona"),
                ("pacific", "pacific"), ("eastern", "eastern"), ("central", "central"), ("mountain", "mountain"),
                ("pt", "pacific"), ("et", "eastern"), ("ct", "central"), ("mt", "mountain"), ("mst", "arizona"))
_FAMILIES = {"pacific": (-480, True), "mountain": (-420, True), "arizona": (-420, False), "central": (-360, True),
             "eastern": (-300, True)}
_AMBIGUOUS_ZONES = re.compile(r"\b(?:pst|pdt|mdt|cst|cdt|est|edt|utc|gmt|akst|hst)\b")


def _zone(t: str, home: str) -> Optional[tuple[str, int]]:
    """(text without its time-zone label, minutes to add to reach the business's local time). None: a label this
    module does not read with certainty: PST-style labels (often used year-round, so the offset is unsure), two
    different zones, or a zone whose offset from the business's zone changes during the year (Arizona has no daylight
    saving time)."""
    if _AMBIGUOUS_ZONES.search(t):
        return None
    found = set()
    for label, fam in _ZONE_LABELS:
        pat = re.compile(r"\(\s*" + re.escape(label) + r"\s*\)|(?<![a-záéíóúñü])" + re.escape(label) +
                         r"(?![a-záéíóúñü])")
        if pat.search(t):
            found.add(fam)
            t = pat.sub(" ", t)
    t = " ".join(t.replace("()", " ").split())
    if not found:
        return t, 0
    if len(found) > 1:
        return None
    (lz, ldst), (hz, hdst) = _FAMILIES[found.pop()], ZONES[home]
    if ldst != hdst:
        return None
    return t, hz - lz


def _shift(days: dict, delta: int) -> dict:
    if not delta:
        return days
    out: dict = {d: [] for d in days}
    for d, ranges in days.items():
        for s, e in ranges:
            s2, e2, d2 = s + delta, e + delta, d
            while s2 < 0:
                s2, e2, d2 = s2 + 1440, e2 + 1440, (d2 - 1) % 7
            while s2 >= 1440:
                s2, e2, d2 = s2 - 1440, e2 - 1440, (d2 + 1) % 7
            out.setdefault(d2, []).append((s2, e2))
    return out


def _merge(ranges: list) -> tuple:
    out: list = []
    for s, e in sorted(ranges):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return tuple(out)


def _week(days: dict) -> dict:
    """Merge each day's ranges, then fold "Fri 6pm-midnight; Sat midnight-2am" into Friday's range when the same
    claim states both days (an opening is filed under the day it starts)."""
    w = {d: list(_merge(r)) for d, r in days.items()}
    for d in sorted(w):
        nxt = (d + 1) % 7
        if w[d] and w[d][-1][1] == 1440 and nxt in w and w[nxt] and w[nxt][0][0] == 0 and w[nxt][0][1] < 1440:
            w[d][-1] = (w[d][-1][0], 1440 + w[nxt][0][1])
            w[nxt] = w[nxt][1:]
    return {d: tuple(r) for d, r in w.items()}


_APPT = frozenset({"by appointment only", "by appointment", "appointment only", "appointments only",
                   "solo con cita", "solo con cita previa", "con cita previa", "únicamente con cita", "solo citas"})
_ALL24 = frozenset({"open 24 hours", "open 24/7", "24 hours", "24/7", "open 24 hours a day", "abierto 24 horas",
                    "24 horas", "abierto las 24 horas"})
APPT = "by_appointment"


def read_hours(text: str, home: str):
    """A weekly schedule {day (0 = Monday): ((open, close), ...)} for the days the text states, APPT, or the
    unreadable / declines markers."""
    t = _norm(text)
    if t is None:
        return _UNREAD
    t = _strip_end(t)
    if t in _NON_ANSWERS:
        return _DECLINE
    z = _zone(t, home)
    if z is None:
        return _UNREAD
    t, delta = z
    t = _strip_end(re.sub(r"^(?:our hours|hours|horario|nuestro horario|open hours)\s*:\s*", "", t))
    if t in _APPT:
        return APPT
    if t in _ALL24:
        return {d: ((0, 1440),) for d in range(7)}
    toks = _tokens(t)
    if not toks:
        return _UNREAD
    p = _P(toks)
    days: dict = {}
    while not p.done():
        if p.punct(";", ",", "."):
            continue
        got = _segment(p)
        if got is None or not (p.done() or p.peek() in (("punct", ";"), ("punct", ","), ("punct", "."))):
            return _UNREAD
        for d in got[0]:
            if d in days:
                return _UNREAD                  # one day stated twice in one claim
            days[d] = list(got[1])
    if not days:
        return _UNREAD
    return _week(_shift(days, delta))


# ---------------------------------------------------------------- holidays
_MONTHS = {"jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
           "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
           "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12}
_MESES = {"enero": 1, "ene": 1, "febrero": 2, "feb": 2, "marzo": 3, "mar": 3, "abril": 4, "abr": 4, "mayo": 5,
          "may": 5, "junio": 6, "jun": 6, "julio": 7, "jul": 7, "agosto": 8, "ago": 8, "septiembre": 9,
          "setiembre": 9, "sep": 9, "sept": 9, "octubre": 10, "oct": 10, "noviembre": 11, "nov": 11,
          "diciembre": 12, "dic": 12}


def _thanksgiving(y: int) -> date:
    d = date(y, 11, 1)
    return d + timedelta(days=(3 - d.weekday()) % 7 + 21)


_NAMED = ((("christmas", "eve"), (12, 24)), (("christmas", "day"), (12, 25)), (("christmas",), (12, 25)),
          (("new", "year's", "eve"), (12, 31)), (("new", "years", "eve"), (12, 31)),
          (("new", "year's", "day"), (1, 1)), (("new", "years", "day"), (1, 1)), (("new", "year's"), (1, 1)),
          (("independence", "day"), (7, 4)), (("thanksgiving", "day"), "thanksgiving"),
          (("thanksgiving",), "thanksgiving"), (("nochebuena",), (12, 24)), (("día", "de", "navidad"), (12, 25)),
          (("dia", "de", "navidad"), (12, 25)), (("navidad",), (12, 25)), (("nochevieja",), (12, 31)),
          (("día", "de", "año", "nuevo"), (1, 1)), (("dia", "de", "año", "nuevo"), (1, 1)), (("año", "nuevo"), (1, 1)),
          (("día", "de", "acción", "de", "gracias"), "thanksgiving"),
          (("dia", "de", "accion", "de", "gracias"), "thanksgiving"))


def _year(p: _P) -> Optional[int]:
    k, v = p.peek()
    if k in ("num", "time") and re.fullmatch(r"\d{4}", v or ""):
        p.i += 1
        return int(v)
    return None


HOLIDAY_WINDOW_DAYS = 45      # a year-less notice answers a date only when written at most this many days before it


def _md_ok(md) -> bool:
    """A month and day that some year has (Feb 29 included); "thanksgiving" always."""
    if md == "thanksgiving":
        return True
    try:
        date(2000, *md)
    except ValueError:
        return False
    return True


def _date(p: _P) -> Optional[tuple]:
    """(month and day or "thanksgiving", the year written on this date or None). Never resolved here: the year a
    claim's dates and years are judged together (``read_holiday``)."""
    for words, md in _NAMED:
        if p.phrase(words):
            return md, _year(p)
    k, v = p.peek()
    if k == "word" and v in _MONTHS:                                   # "Dec 24", "December 24, 2025"
        p.i += 1
        p.punct(".")
        k2, v2 = p.peek()
        if k2 not in ("num", "time") or not re.fullmatch(r"\d{1,2}", v2 or ""):
            return None
        p.i += 1
        year = None
        save = p.i
        if p.punct(","):
            year = _year(p)
            if year is None:
                p.i = save
        else:
            year = _year(p)
        md = (_MONTHS[v], int(v2))
        return (md, year) if _md_ok(md) else None
    if k in ("num", "time") and re.fullmatch(r"\d{1,2}", v or ""):     # "24 de diciembre (de 2025)", "24 dic"
        save = p.i
        p.i += 1
        p.word("de")
        k2, v2 = p.peek()
        if k2 != "word" or v2 not in _MESES:
            p.i = save
            return None
        p.i += 1
        p.punct(".")
        year = None
        save2 = p.i
        if p.word("de", "del"):
            year = _year(p)
            if year is None:
                p.i = save2
        md = (_MESES[v2], int(v))
        return (md, year) if _md_ok(md) else None
    return None


def _dates(p: _P) -> Optional[list[tuple]]:
    first = _date(p)
    if first is None:
        return None
    out = [first]
    while True:
        save = p.i
        if p.punct(",", "&") or p.word("and", "y"):
            p.word("on", "el", "the")
            nxt = _date(p)
            if nxt is None:
                p.i = save
                return out
            out.append(nxt)
        else:
            return out


def _hvalue(p: _P):
    if p.word(*_CLOSED):
        return "closed" if p.done() else None
    if _all24(p):
        return ((0, 1440),) if p.done() else None
    p.word(*_OPEN)
    r = _ranges(p)
    return _merge(r) if r is not None and p.done() else None


def _holiday_entries(text: str, home: str):
    """[(month and day, year written on it or None, value)] for the dates the text states, value "closed" or
    ((open, close), ...); or the unreadable / declines markers."""
    t = _norm(text)
    if t is None:
        return _UNREAD
    t = _strip_end(t)
    if t in _NON_ANSWERS:
        return _DECLINE
    z = _zone(t, home)
    if z is None:
        return _UNREAD
    t, delta = z
    out: list = []
    for seg in (s.strip() for s in t.split(";")):
        if not seg:
            continue
        toks = _tokens(_strip_end(seg))
        if not toks:
            return _UNREAD
        p = _P(toks)
        for f in _FILLERS:
            if p.phrase(f):
                break
        value, dates = None, None
        if p.word(*_CLOSED):
            p.word("on", "el", "los", "en", "the")
            dates = _dates(p)
            value = "closed" if dates and p.done() else None
        elif p.word(*_OPEN):
            p.word("on", "el", "en")
            dates = _dates(p)
            if dates:
                p.punct(":")
                r = _ranges(p)
                value = _merge(r) if r is not None and p.done() else None
        else:
            dates = _dates(p)
            if dates:
                p.punct(":")
                value = _hvalue(p)
        if not dates or value is None:
            return _UNREAD
        if delta and value != "closed":
            moved = tuple((s + delta, e + delta) for s, e in value)
            if any(s < 0 or s >= 1440 for s, _e in moved):
                return _UNREAD                  # a shift across midnight would move the opening to another date
            value = _merge(list(moved))
        out += [(md, year, value) for md, year in dates]
    return out or _UNREAD


def _is_day(md, asked: date) -> bool:
    return asked == _thanksgiving(asked.year) if md == "thanksgiving" else md == (asked.month, asked.day)


def read_holiday(text: str, home: str, posted: Optional[date], asked: date):
    """The value the text states for the date ``asked`` ("closed" or ((open, close), ...)); None when it says nothing
    about that date; or the unreadable / declines markers. ``posted`` is the date of the source that states the text
    (its page, FAQ entry, review or owner reply).

    - Two different years in one claim: unreadable.
    - A claim naming more than one date (or holiday) with the year written fewer times than it names dates ("Closed
      Dec 24 and Dec 25, 2025", "Thanksgiving and New Year's Day 2026", "Dec 24 and Dec 25"): unreadable for every
      date it names, whatever the months, since nothing says which date a year belongs to; it says nothing about any
      other date (round 4).
    - Otherwise every date carries the claim's one year, or the claim names one date. With a year, a claim whose year
      is not ``asked``'s year says nothing about ``asked``; a date stated twice is unreadable.
    - A one-date claim with no year answers ``asked`` only if it names that month and day and ``posted`` is on or
      before ``asked`` and at most ``HOLIDAY_WINDOW_DAYS`` days before it. Otherwise, when it names that month and
      day, it is unreadable (a person checks whether the notice is current); with ``posted`` None it is unreadable."""
    entries = _holiday_entries(text, home)
    if entries in (_UNREAD, _DECLINE):
        return entries
    years = {y for _md, y, _v in entries if y is not None}
    if len(years) > 1:
        return _UNREAD
    written = sum(y is not None for _md, y, _v in entries)
    if len(entries) > 1 and written < len(entries):
        # a list with the year written once (or not at all): never guess which date a year belongs to
        return _UNREAD if any(_is_day(md, asked) for md, _y, _v in entries) else None
    if years:
        (year,) = years
        try:
            days = [_thanksgiving(year) if md == "thanksgiving" else date(year, *md) for md, _y, _v in entries]
        except ValueError:
            return _UNREAD                      # Feb 29 in a year without one
        if len(set(days)) != len(days):
            return _UNREAD
        # every date is built in the claim's year, so a claim in another year never matches ``asked``
        hit = [v for d, (_md, _y, v) in zip(days, entries) if d == asked]
        return hit[0] if hit else None
    hit = [v for md, _y, v in entries if _is_day(md, asked)]      # one date, no year
    if not hit:
        return None
    if posted is None or not 0 <= (asked - posted).days <= HOLIDAY_WINDOW_DAYS:
        return _UNREAD
    return hit[0]


# ---------------------------------------------------------------- prices and wait times
_N = r"(\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d{2})?)"
_AMOUNT = rf"(?:\$\s?{_N}(?:\s?usd)?|us\$\s?{_N}|{_N}\s?usd|usd\s?\$?{_N}|{_N}\s(?:dólares|dolares))"
_AMOUNT2 = rf"(?:{_AMOUNT}|{_N})"
_FREE = frozenset({"free", "no charge", "free of charge", "gratis", "sin costo", "sin cargo", "gratuito", "gratuita"})
_PRICE_FORMS = (
    ("from", re.compile(rf"(?:from|starting at|starts at|starting from|desde|a partir de)\s+{_AMOUNT}")),
    ("from", re.compile(rf"{_AMOUNT}\s?\+")),
    ("from", re.compile(rf"{_AMOUNT} and up")),
    ("range", re.compile(rf"(?:between\s+{_AMOUNT}\s+and\s+{_AMOUNT2}|entre\s+{_AMOUNT}\s+y\s+{_AMOUNT2}|"
                         rf"de\s+{_AMOUNT}\s+a\s+{_AMOUNT2}|desde\s+{_AMOUNT}\s+hasta\s+{_AMOUNT2}|"
                         rf"{_AMOUNT}\s*(?:-|to)\s*{_AMOUNT2})")),
    ("exact", re.compile(_AMOUNT)),
)


# The names a price label may carry, per service id (English, Spanish). A label that is not one of its own service's
# names is unreadable. The same table is held, separately, by the pool's generator and oracle.
SERVICE_NAMES = {
    "botox_consult": ("Botox consult", "Consulta de bótox"), "hydrafacial": ("HydraFacial",),
    "laser_hair_removal_session": ("Laser hair removal", "Depilación láser"),
    "cleaning": ("Cleaning", "Limpieza dental"), "new_patient_exam": ("New patient exam", "Examen inicial"),
    "whitening": ("Whitening", "Blanqueamiento"), "free_case_review": ("Case review", "Revisión del caso"),
    "diagnostic_visit": ("Diagnostic visit", "Visita de diagnóstico"), "tune_up": ("Tune-up", "Afinación"),
    "after_hours_call_fee": ("After-hours call", "Llamada fuera de horario"),
    "service_call": ("Service call", "Visita de servicio"),
    "drain_cleaning": ("Drain cleaning", "Limpieza de drenajes"),
    "water_heater_flush": ("Water heater flush", "Purga del calentador"),
    "oil_change": ("Oil change", "Cambio de aceite"), "tire_rotation": ("Tire rotation", "Rotación de llantas"),
    "multipoint_inspection": ("Inspection", "Inspección"),
    "private_event_deposit": ("Private event deposit", "Depósito para eventos"),
    "quote_review": ("Quote review", "Revisión de cotización"),
}
_LABELS = {k: frozenset(_norm(n) for n in v) for k, v in SERVICE_NAMES.items()}


def _cents(n: str) -> int:
    whole, _, frac = n.replace(",", "").partition(".")
    return int(whole) * 100 + (int(frac) if frac else 0)


def read_price(text: str, service: Optional[str] = None):
    """("exact", cents), ("from", cents) or ("range", low, high); or the unreadable / declines markers. Amounts are
    US dollars written "$179", "$1,250.00", "US$179", "179 USD", "USD 179" or "179 dólares"; a decimal comma, three decimals
    ("$1.790"), another currency, a unit ("/hr", "por hora") or a bare number is unreadable.

    A "label: price" claim is read only when the text before the first colon, after normalisation, is exactly one of
    the names ``SERVICE_NAMES`` holds for ``service`` (the question's service); any other label makes the claim
    unreadable, so no text is ever dropped to reach an answer. What follows the label must then be one of the forms
    above as a whole string. Those forms hold no words but their own leads and joins ("from", "starting at",
    "starts at", "starting from", "desde", "a partir de", "and up", "between ... and", "entre ... y", "de ... a",
    "desde ... hasta", "to"), the currency words ("usd", "us$", "dólares") and the free forms (``_FREE``), and no
    service name holds a qualifier, so a qualifier word anywhere else ("up to", "minimum", "per hour", "plus", "más",
    "old", "approx." ...) leaves the claim unreadable. The fixed non-answers
    ("Call for pricing", "Depende") are read as declines first."""
    t = _norm(text)
    if t is None:
        return _UNREAD
    t = _strip_end(t)
    if t in _NON_ANSWERS:
        return _DECLINE
    label, sep, rest = t.partition(":")
    if sep:
        if label.strip() not in _LABELS.get(service, frozenset()):
            return _UNREAD
        t = rest.strip()
    if t in _FREE:
        return ("exact", 0)
    for kind, pat in _PRICE_FORMS:
        m = pat.fullmatch(t)
        if not m:
            continue
        amounts = [_cents(g) for g in m.groups() if g is not None]
        if kind == "range":
            if len(amounts) != 2 or amounts[0] >= amounts[1]:
                return _UNREAD
            return ("range", amounts[0], amounts[1])
        return (kind, amounts[0])
    return _UNREAD


_APPROX = re.compile(r"^(?:usually about|typically about|usually around|usually|typically|about|approximately|"
                     r"around|roughly|normalmente unos|normalmente|aproximadamente|alrededor de|unos|unas|"
                     r"por lo general)\s+")
_UNIT = {"minutes": 1, "minute": 1, "mins": 1, "min": 1, "minutos": 1, "minuto": 1, "hours": 60, "hour": 60,
         "hrs": 60, "hr": 60, "horas": 60, "hora": 60}
_UNITS = "|".join(sorted(_UNIT, key=len, reverse=True))


def read_wait(text: str):
    """("exact", minutes) or ("range", low, high); or the unreadable / declines markers. Whole numbers only."""
    t = _norm(text)
    if t is None:
        return _UNREAD
    t = _strip_end(t)
    if t in _NON_ANSWERS:
        return _DECLINE
    t = re.sub(r"^(?:wait time|the wait is|tiempo de espera|la espera es de)\s*:?\s*", "", t)
    t = _APPROX.sub("", t)
    if t in ("no wait", "sin espera"):
        return ("exact", 0)
    if t in ("half an hour", "media hora"):
        return ("exact", 30)
    m = re.fullmatch(rf"(\d{{1,4}})\s?({_UNITS})\.?", t)
    if m:
        return ("exact", int(m.group(1)) * _UNIT[m.group(2)])
    for pat in (rf"(\d{{1,4}})\s*(?:-|to|a)\s*(\d{{1,4}})\s?({_UNITS})\.?",
                rf"between (\d{{1,4}}) and (\d{{1,4}})\s?({_UNITS})\.?",
                rf"(?:de|entre) (\d{{1,4}}) (?:a|y) (\d{{1,4}})\s?({_UNITS})\.?"):
        m = re.fullmatch(pat, t)
        if m:
            lo, hi = int(m.group(1)) * _UNIT[m.group(3)], int(m.group(2)) * _UNIT[m.group(3)]
            return ("range", lo, hi) if lo < hi else _UNREAD
    return _UNREAD


# ---------------------------------------------------------------- service area and yes / no
_AREA_LEAD = re.compile(r"^(?:service areas?\s*:|áreas? de servicio\s*:|areas? de servicio\s*:|we proudly serve|"
                        r"proudly serving|we serve|serving|they serve|servimos|atendemos|atienden|"
                        r"damos servicio a|dan servicio a)\s*", re.IGNORECASE)
_AREA_SPLIT = re.compile(r"\s*,\s*(?:and\s+|y\s+|&\s+)?|\s+(?:and|y|&)\s+", re.IGNORECASE)
_AREA_STOP = frozenset({"area", "areas", "área", "áreas", "valley", "county", "region", "greater", "metro",
                        "metropolitan", "metropolitana", "nearby", "surrounding", "all", "entire", "whole", "more",
                        "etc", "zona", "zonas", "alrededores", "condado", "valle", "región", "region", "toda", "todo",
                        "todas", "todos", "cercanas", "más", "mas", "including", "incluyendo"})
_CITY = re.compile(r"[a-záéíóúñü][a-záéíóúñü.' \-]*", re.IGNORECASE)
# An area item with one of these words limits or negates the list ("Phoenix only", "but not Tempe"): unreadable. The
# capitalisation rule (``_area_item_ok``) is the main guard; this list also catches the capitalised forms.
_AREA_NEGATION = frozenset({"not", "except", "but", "only", "excluding", "no", "excepto", "pero", "solo", "sólo",
                            "menos", "never", "nunca", "outside", "fuera", "sin", "without", "salvo",
                            # round 3: closed, paused or not yet served
                            "excluded", "closed", "coming", "soon", "pending", "temporarily", "paused", "cerrado",
                            "cerrada", "próximamente", "proximamente", "pronto", "pausado", "pausada",
                            "temporalmente"})
# Lowercase words that may sit inside a city name ("Ciudad de México"), and only before a capitalised word.
AREA_CONNECTORS = frozenset({"de", "del", "la", "las", "los", "el", "san", "santa"})
_UPPER = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZÁÉÍÓÚÑÜ")
AREA_MAX_WORDS = 4


def _area_item_ok(item: str) -> bool:
    """A city name, judged on the text with its letter case kept: one to ``AREA_MAX_WORDS`` words of letters, dots,
    apostrophes and hyphens; every word capitalised (its first character an uppercase letter), except a word of
    ``AREA_CONNECTORS`` that is not the first word and is followed by a capitalised word; and no region, negation or
    qualifier word in any case. So "never Mesa", "fuera de Mesa" and "Mesa by request" are never a city."""
    if not item or not _CITY.fullmatch(item):
        return False
    words = item.split()
    if not 1 <= len(words) <= AREA_MAX_WORDS:
        return False
    for n, w in enumerate(words):
        if w[0] in _UPPER:
            continue
        if w in AREA_CONNECTORS and 0 < n < len(words) - 1 and words[n + 1][0] in _UPPER:
            continue
        return False
    parts = set(re.split(r"[ .\-]+", item.casefold()))
    return not (parts & _AREA_STOP or parts & _AREA_NEGATION)


def read_area(text: str):
    """A frozenset of city keys (``nap.city_key``: "St." and "Saint", "Ft." and "Fort" read alike), or the
    unreadable / declines markers. The list must follow a fixed lead ("We serve", "Servimos", "Service area:" ...),
    and every item must pass ``_area_item_ok`` on the text with its letter case kept; any other item (a region such
    as "the whole valley" or "greater Phoenix area", a lowercase or negating word such as "never Mesa", "sin Mesa" or
    "Mesa by request", a word of ``_AREA_NEGATION`` in any case, more than ``AREA_MAX_WORDS`` words) makes the claim
    unreadable, and is never a city. Business Profile place names pass the same item check (``_gbp``)."""
    t = _norm_case(text)
    if t is None:
        return _UNREAD
    t = _strip_end(t)
    if t.casefold() in _NON_ANSWERS:
        return _DECLINE
    m = _AREA_LEAD.match(t)
    if not m:
        return _UNREAD
    items = _AREA_SPLIT.split(t[m.end():])
    keys = set()
    for item in items:
        item = item.strip()
        if not _area_item_ok(item):
            return _UNREAD
        key = nap.city_key(item, "", "")[0]
        if not key:
            return _UNREAD
        keys.add(key)
    return frozenset(keys) if keys else _UNREAD


_YES = frozenset({"yes", "yes, we do", "yes we do", "sí", "si", "sí, claro", "claro que sí", "sí, lo hacemos"})
_NO = frozenset({"no", "no, we don't", "no, we do not", "no, sorry", "no, lo sentimos", "no, no lo hacemos"})
_BOOL = {
    "service_offered": ({"we offer this service", "available", "ofrecemos este servicio", "disponible"},
                        {"we do not offer this service", "we don't offer this service", "not offered",
                         "not available", "no ofrecemos este servicio", "no disponible"}),
    "online_booking": ({"you can book online", "online booking is available", "online booking available",
                        "puede reservar en línea", "reservas en línea disponibles"},
                       {"online booking is not available", "you cannot book online", "no online booking",
                        "no hay reservas en línea", "no se puede reservar en línea"}),
    "parking": ({"free parking is available", "there is parking on site", "on-site parking",
                 "hay estacionamiento en el lugar", "estacionamiento gratis disponible"},
                {"there is no parking on site", "no on-site parking", "street parking only", "no hay estacionamiento",
                 "solo estacionamiento en la calle"}),
    "wheelchair_accessible": ({"the entrance is wheelchair accessible", "wheelchair accessible",
                               "wheelchair-accessible entrance", "la entrada es accesible para sillas de ruedas",
                               "accesible para sillas de ruedas"},
                              {"the entrance is not wheelchair accessible", "not wheelchair accessible",
                               "la entrada no es accesible para sillas de ruedas",
                               "no es accesible para sillas de ruedas"}),
    "credit_cards": ({"we accept credit cards", "credit cards accepted", "aceptamos tarjetas de crédito",
                      "se aceptan tarjetas"},
                     {"cash only", "we do not accept credit cards", "solo efectivo", "no aceptamos tarjetas de crédito"}),
    "spanish_spoken": ({"we speak spanish", "spanish spoken", "hablamos español", "se habla español"},
                       {"we do not speak spanish", "english only", "no hablamos español", "solo inglés"}),
    "emergency_service": ({"24/7 emergency service", "we offer emergency service", "servicio de emergencia 24/7",
                           "ofrecemos servicio de emergencia"},
                          {"no emergency service", "we do not offer emergency service",
                           "no ofrecemos servicio de emergencia", "sin servicio de emergencia"}),
}


def read_yes_no(text: str, topic: str):
    """True / False from a fixed set of whole sentences (generic yes / no, or the topic's own statements), else the
    unreadable / declines markers: "No problem!" is not "no", and "Yes and no" is neither."""
    t = _norm(text)
    if t is None:
        return _UNREAD
    t = _strip_end(t)
    if t in _NON_ANSWERS:
        return _DECLINE
    yes, no = _BOOL[topic]
    if t in _YES or t in yes:
        return True
    if t in _NO or t in no:
        return False
    return _UNREAD


_NON_ANSWERS = frozenset({"call for details", "contact us for details", "please call us to ask", "call us to ask",
                          "call for pricing", "contact us for a quote", "call for a quote", "it depends",
                          "please call for hours", "llame para más detalles", "contáctenos para más detalles",
                          "llame para cotizar", "llámenos para preguntar", "depende"})


# ---------------------------------------------------------------- input validation
def _str(v: object, what: str, limit: int = MAX_TEXT) -> str:
    if type(v) is not str or len(v) > limit:
        raise ValueError(f"{what} must be a string of at most {limit} characters")
    return v


def _ident(v: object, what: str) -> str:
    if type(v) is not str or not _ID.fullmatch(v):
        raise ValueError(f"{what} must be 1 to 128 printable ASCII characters without spaces")
    return v


def _int(v: object, what: str, lo: int, hi: int) -> int:
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError(f"{what} must be a whole number from {lo} to {hi}")
    return v


def _iso(v: object, what: str) -> date:
    m = _ISO_DATE.fullmatch(v) if type(v) is str else None
    if not m:
        raise ValueError(f"{what} must be a YYYY-MM-DD date")
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise ValueError(f"{what} is not a real date") from None
    if not 2000 <= d.year <= 2100:
        raise ValueError(f"{what} must fall between 2000 and 2100")
    return d


def _obj(v: object, what: str, required: set, optional: set = frozenset()) -> dict:
    if type(v) is not dict or any(type(k) is not str for k in v):
        raise ValueError(f"{what} must be an object")
    keys = set(v)
    if not required <= keys or keys - required - optional:
        raise ValueError(f"{what} must have the fields {sorted(required)} (optional {sorted(optional)})")
    return v


def _list(v: object, what: str, limit: int = MAX_LIST) -> list:
    if type(v) is not list or len(v) > limit:
        raise ValueError(f"{what} must be a list of at most {limit} items")
    return v


def _topic_param(item: dict, what: str) -> tuple[str, Optional[str]]:
    topic = item.get("topic")
    if type(topic) is not str or topic not in TOPICS:
        raise ValueError(f"{what}.topic must be one of {TOPICS}")
    if topic in PARAM_TOPICS:
        svc = item.get("service")
        if type(svc) is not str or not _PARAM.fullmatch(svc):
            raise ValueError(f"{what}.service must name the service ([a-z0-9_])")
        return topic, svc
    if "service" in item:
        raise ValueError(f"{what}: only price and service_offered take a service")
    return topic, None


class _Ids:
    def __init__(self):
        self.seen: set = set()

    def add(self, v: object, what: str) -> str:
        i = _ident(v, what)
        if i in self.seen:
            raise ValueError(f"{what}: id {i!r} is used twice")
        self.seen.add(i)
        return i


def _hours_periods(periods: list, what: str):
    days: dict = {d: [] for d in range(7)}
    if not _list(periods, what, 50):
        return _UNREAD                          # no periods at all: never read as "closed every day"
    for n, p in enumerate(periods):
        p = _obj(p, f"{what}[{n}]", {"open_day", "open_time", "close_day", "close_time"})
        od, cd = p["open_day"], p["close_day"]
        if type(od) is not str or od not in _WEEK or type(cd) is not str or cd not in _WEEK:
            raise ValueError(f"{what}[{n}]: days must be one of {_WEEK}")
        ot, ct = p["open_time"], p["close_time"]
        if type(ot) is not str or not _HHMM.fullmatch(ot) or type(ct) is not str or \
                not (_HHMM.fullmatch(ct) or ct == "24:00"):
            raise ValueError(f"{what}[{n}]: times must be HH:MM")
        o, c, d = _WEEK.index(od), _WEEK.index(cd), None
        s = int(ot[:2]) * 60 + int(ot[3:])
        e = 1440 if ct == "24:00" else int(ct[:2]) * 60 + int(ct[3:])
        if e == s:
            return _UNREAD                      # the same open and close time, on any days: never read as 24 hours
        if c == o and e > s:
            d = e
        elif c == (o + 1) % 7 and e <= s and ct != "24:00":
            d = e + 1440
        if d is None:
            return _UNREAD                      # closes before it opens, or more than a day later
        days[o].append((s, d))
    return _week(days)


def _special(f: dict, what: str):
    if type(f["closed"]) is not bool:
        raise ValueError(f"{what}.closed must be true or false")
    periods = _list(f["periods"], f"{what}.periods", 10)
    if f["closed"]:
        return "closed" if not periods else _UNREAD
    if not periods:
        return _UNREAD
    out = []
    for n, p in enumerate(periods):
        p = _obj(p, f"{what}.periods[{n}]", {"open", "close"})
        o, c = p["open"], p["close"]
        if type(o) is not str or not _HHMM.fullmatch(o) or type(c) is not str or \
                not (_HHMM.fullmatch(c) or c == "24:00"):
            raise ValueError(f"{what}.periods[{n}]: times must be HH:MM")
        s = int(o[:2]) * 60 + int(o[3:])
        e = 1440 if c == "24:00" else int(c[:2]) * 60 + int(c[3:])
        if e == s:
            return _UNREAD                      # "09:00 to 09:00": checked before any next-day reading
        if e < s:
            e += 1440
        out.append((s, e))
    return _merge(out)


def _gbp(src: dict, ids: _Ids) -> list[_Claim]:
    out: list[_Claim] = []
    kinds_once: set = set()
    for n, f in enumerate(_list(src["fields"], "gbp.fields")):
        what = f"gbp.fields[{n}]"
        if type(f) is not dict:
            raise ValueError(f"{what} must be an object")
        kind = f.get("kind")
        base = {"id", "kind", "updated_days_ago"}
        shapes = {"regular_hours": {"periods"}, "special_hours": {"date", "closed", "periods"},
                  "attribute": {"attribute", "value"}, "service": {"service", "price"},
                  "service_area": {"places"}}
        if type(kind) is not str or kind not in shapes:
            raise ValueError(f"{what}.kind must be one of {sorted(shapes)}")
        _obj(f, what, base | shapes[kind])
        fid = ids.add(f["id"], f"{what}.id")
        days = _int(f["updated_days_ago"], f"{what}.updated_days_ago", 0, MAX_DAYS)
        if kind == "regular_hours":
            if "regular_hours" in kinds_once:
                raise ValueError("gbp: one regular_hours field only")
            kinds_once.add("regular_hours")
            out.append(_Claim(fid, "gbp", days, "hours", None, None, _hours_periods(f["periods"], what + ".periods")))
        elif kind == "special_hours":
            d = _iso(f["date"], f"{what}.date")
            if ("special", d) in kinds_once:
                raise ValueError(f"gbp: two special_hours fields for {d}")
            kinds_once.add(("special", d))
            out.append(_Claim(fid, "gbp", days, "holiday_hours", d.isoformat(), None, _special(f, what)))
        elif kind == "attribute":
            name = f["attribute"]
            if type(name) is not str or not _PARAM.fullmatch(name):
                raise ValueError(f"{what}.attribute must be an identifier")
            if type(f["value"]) is not bool:
                raise ValueError(f"{what}.value must be true or false")
            if ("attr", name) in kinds_once:
                raise ValueError(f"gbp: attribute {name} twice")
            kinds_once.add(("attr", name))
            if name in ATTRIBUTE_TOPIC:
                out.append(_Claim(fid, "gbp", days, ATTRIBUTE_TOPIC[name], None, None, f["value"]))
        elif kind == "service":
            svc = f["service"]
            if type(svc) is not str or not _PARAM.fullmatch(svc):
                raise ValueError(f"{what}.service must be an identifier")
            if ("svc", svc) in kinds_once:
                raise ValueError(f"gbp: service {svc} twice")
            kinds_once.add(("svc", svc))
            out.append(_Claim(fid, "gbp", days, "service_offered", svc, None, True))
            price = f["price"]
            if price is not None:
                price = _obj(price, f"{what}.price", {"currency_code", "units", "nanos"})
                cur = _str(price["currency_code"], f"{what}.price.currency_code", 8)
                units = _int(price["units"], f"{what}.price.units", 0, 10**9)
                nanos = _int(price["nanos"], f"{what}.price.nanos", 0, 999_999_999)
                value = ("exact", units * 100 + nanos // 10_000_000) \
                    if cur == "USD" and nanos % 10_000_000 == 0 else _UNREAD
                out.append(_Claim(fid, "gbp", days, "price", svc, None, value))
        else:
            if "service_area" in kinds_once:
                raise ValueError("gbp: one service_area field only")
            kinds_once.add("service_area")
            keys, bad = set(), False
            for m, place in enumerate(_list(f["places"], f"{what}.places", 200)):
                place = _obj(place, f"{what}.places[{m}]", {"city", "state"})
                city = _str(place["city"], f"{what}.places[{m}].city", 200)
                state = _str(place["state"], f"{what}.places[{m}].state", 64)
                n_city = _norm_case(city)
                key = nap.city_key(city, state, "")[0] if n_city is not None and _area_item_ok(n_city) else ""
                if not key:
                    bad = True
                keys.add(key)
            value = _UNREAD if bad else frozenset(keys) if keys else _DECLINE
            out.append(_Claim(fid, "gbp", days, "service_area", None, None, value))
    return out


def _text_claim(item: dict, what: str, field: str, kind: str, days: int, ids: _Ids) -> _Claim:
    cid = ids.add(item["id"], f"{what}.id")
    topic, param = _topic_param(item, what)
    return _Claim(cid, kind, days, topic, param, _str(item[field], f"{what}.{field}"), None)


def _read_claims(sources: object) -> tuple[list[_Claim], list[str]]:
    src = _obj(sources, "sources", set(SOURCES))
    ids = _Ids()
    claims: list[_Claim] = []
    down: list[str] = []
    content = {"gbp": "fields", "website": "pages", "faq_pack": "entries", "reviews": "items"}
    for name in SOURCES:
        s = src[name]
        if type(s) is not dict or type(s.get("status")) is not str or s["status"] not in STATUSES:
            raise ValueError(f"sources.{name}.status must be one of {sorted(STATUSES)}")
        if s["status"] != "ok":
            _obj(s, f"sources.{name}", {"status"})
            down.append(name)
            continue
        _obj(s, f"sources.{name}", {"status", content[name]})
    if "gbp" not in down:
        claims += _gbp(src["gbp"], ids)
    if "website" not in down:
        for n, page in enumerate(_list(src["website"]["pages"], "website.pages")):
            page = _obj(page, f"website.pages[{n}]", {"id", "url", "updated_days_ago", "snippets"})
            ids.add(page["id"], f"website.pages[{n}].id")
            _str(page["url"], f"website.pages[{n}].url")
            days = _int(page["updated_days_ago"], f"website.pages[{n}].updated_days_ago", 0, MAX_DAYS)
            for m, sn in enumerate(_list(page["snippets"], f"website.pages[{n}].snippets", 50)):
                w = f"website.pages[{n}].snippets[{m}]"
                sn = _obj(sn, w, {"id", "topic", "text"}, {"service"})
                claims.append(_text_claim(sn, w, "text", "web", days, ids))
    if "faq_pack" not in down:
        for n, e in enumerate(_list(src["faq_pack"]["entries"], "faq_pack.entries")):
            w = f"faq_pack.entries[{n}]"
            e = _obj(e, w, {"id", "topic", "answer", "updated_days_ago"}, {"service", "question"})
            if "question" in e:
                _str(e["question"], w + ".question")
            days = _int(e["updated_days_ago"], w + ".updated_days_ago", 0, MAX_DAYS)
            claims.append(_text_claim(e, w, "answer", "faq", days, ids))
    if "reviews" not in down:
        for n, r in enumerate(_list(src["reviews"]["items"], "reviews.items")):
            w = f"reviews.items[{n}]"
            r = _obj(r, w, {"id", "days_ago", "mentions", "owner_reply"}, {"stars", "text"})
            ids.add(r["id"], w + ".id")
            days = _int(r["days_ago"], w + ".days_ago", 0, MAX_DAYS)
            if "stars" in r:
                _int(r["stars"], w + ".stars", 1, 5)
            if "text" in r:
                _str(r["text"], w + ".text")
            for m, mention in enumerate(_list(r["mentions"], w + ".mentions", 50)):
                mw = f"{w}.mentions[{m}]"
                mention = _obj(mention, mw, {"id", "topic", "text"}, {"service"})
                claims.append(_text_claim(mention, mw, "text", "review", days, ids))
            reply = r["owner_reply"]
            if reply is not None:
                rw = w + ".owner_reply"
                reply = _obj(reply, rw, {"id", "days_ago", "mentions"}, {"text"})
                ids.add(reply["id"], rw + ".id")
                rdays = _int(reply["days_ago"], rw + ".days_ago", 0, MAX_DAYS)
                if "text" in reply:
                    _str(reply["text"], rw + ".text")
                for m, mention in enumerate(_list(reply["mentions"], rw + ".mentions", 50)):
                    mw = f"{rw}.mentions[{m}]"
                    mention = _obj(mention, mw, {"id", "topic", "text"}, {"service"})
                    claims.append(_text_claim(mention, mw, "text", "reply", rdays, ids))
    if len(claims) > MAX_CLAIMS:
        raise ValueError(f"at most {MAX_CLAIMS} claims per business")
    return claims, down


# ---------------------------------------------------------------- judging
_PROFILE = frozenset({"gbp", "web", "faq"})


def _value(c: _Claim, q: dict, home: str, as_of: date):
    """The claim's value for this question, a marker, or None when the claim does not bear on it."""
    if c.topic != q["topic"] or (c.topic in PARAM_TOPICS and c.param != q["service"]):
        return None
    if c.topic == "holiday_hours":
        if c.text is None:
            return c.structured if c.param == q["date"] else None
        # a year-less date counts against the claim's own date (its page, entry or review), never the run date; an
        # unreadable claim bears on every holiday question (it may be about this date), and a claim about another
        # date (or another year) answers nothing here
        return read_holiday(c.text, home, as_of - timedelta(days=c.days), date.fromisoformat(q["date"]))
    if c.text is None:
        return c.structured
    reader = {"hours": lambda t: read_hours(t, home), "price": lambda t: read_price(t, c.param),
              "wait_time": read_wait,
              "service_area": read_area}.get(c.topic)
    return reader(c.text) if reader else read_yes_no(c.text, c.topic)


def _disagree(topic: str, a, b) -> bool:
    if topic == "hours" and a != APPT and b != APPT:
        return any(a[d] != b[d] for d in a.keys() & b.keys())
    return a != b


def _judge(q: dict, claims: list[_Claim], down: list[str], home: str, as_of: date, limit: int):
    topic = q["topic"]
    bearing = []
    for c in claims:
        v = _value(c, q, home, as_of)
        if v is not None:
            bearing.append((c, v))
    answers = [(c, v) for c, v in bearing if v not in (_UNREAD, _DECLINE)]
    unread = [c for c, v in bearing if v == _UNREAD]
    declined = [c for c, v in bearing if v == _DECLINE]
    profile = [(c, v) for c, v in answers if c.kind in _PROFILE]

    def old_profile(c: _Claim) -> bool:
        return c.kind in _PROFILE and c.days > limit

    def fresh_profile(c: _Claim) -> bool:
        return c.kind in _PROFILE and c.days <= limit

    pairs = [(a, b) for i, a in enumerate(answers) for b in answers[i + 1:] if _disagree(topic, a[1], b[1])]
    if pairs:
        superseded = not down and not unread and all(
            (old_profile(a[0]) and fresh_profile(b[0])) or (old_profile(b[0]) and fresh_profile(a[0]))
            for a, b in pairs)
        verdict, reason = ("stale", "contradicted_by_newer") if superseded else ("conflicting", "sources_disagree")
    elif down:
        verdict, reason = "needs_review", "source_unavailable"
    elif unread:
        verdict, reason = "needs_review", "unreadable"
    elif not answers:
        verdict, reason = "missing", ("only_non_answers" if declined else "no_source")
    elif not profile:
        verdict, reason = "unsafe", "review_only"
    elif topic == "hours" and not _covers_week(v for _c, v in profile):
        verdict, reason = "needs_review", "hours_incomplete"
    elif _parts(topic, (v for _c, v in profile)) - _parts(topic, (v for c, v in profile if c.days <= limit)):
        verdict, reason = "stale", "only_old_content"     # a part (a day of the week) has only old support
    elif topic == "service_area" and _lone_area_claims(answers, limit):
        verdict, reason = "needs_review", "area_uncorroborated"
    else:
        verdict, reason = "answered", "consistent"
    cited = tuple(sorted(c.id for c, _v in bearing))
    checks = unread + (_lone_area_claims(answers, limit) if reason == "area_uncorroborated" else [])
    return verdict, reason, cited, _fix(q, verdict, answers, checks, bearing, down, limit)


# a text claim's independent source: two pages of one website, or a review and its owner reply, are one source
_TEXT_SOURCE = {"web": "website", "faq": "faq_pack", "review": "reviews", "reply": "reviews"}


def _lone_area_claims(answers, limit: int) -> list:
    """The text claims holding a city that no fresh Business Profile service-area field and no text claim from
    another source (``_TEXT_SOURCE``) names. The Business Profile field alone may answer; a city named by one text
    source only is checked by a person (lead ruling before AEGIS round 6)."""
    structured: set = set()
    for c, v in answers:
        if c.kind == "gbp" and c.days <= limit:
            structured |= v
    lone = []
    for c, v in answers:
        if c.kind == "gbp":
            continue
        for city in v:
            others = {_TEXT_SOURCE[d.kind] for d, w in answers if d.kind != "gbp" and city in w}
            if city not in structured and others <= {_TEXT_SOURCE[c.kind]}:
                lone.append(c)
                break
    return lone


def _parts(topic: str, values) -> set:
    """The parts of an answer the values state, judged for freshness one by one (round 5). Hours: the days of the
    week each value states (by appointment: all seven). Every other topic: one part, as agreeing answers on a price,
    a yes / no, a wait time or a service area (compared as a whole set of cities) state the same single fact; a
    service area that differs in any city is a disagreement, never a partial answer."""
    out: set = set()
    for v in values:
        if topic != "hours":
            out.add("whole")
        else:
            out |= set(range(7)) if v == APPT else set(v)
    return out


def _covers_week(values) -> bool:
    days: set = set()
    for v in values:
        days |= set(range(7)) if v == APPT else set(v)
    return days == set(range(7))


def _fix(q, verdict, answers, unread, bearing, down, limit) -> Optional[tuple]:
    """(action, targets, fact, fact_from) or None. The fact is only ever a FAQ entry's own text."""
    topic = q["topic"]
    where = LOCATION.get(topic, "gbp:attributes")
    if verdict == "answered":
        return None
    if verdict == "needs_review":       # ``unread`` here also holds the uncorroborated service-area claims
        targets = sorted([c.id for c in unread] + [f"source:{n}" for n in down])
        return "person_checks", tuple(targets or [where]), None, None
    # an unavailable FAQ pack contributes no claims (``_read_claims``), so it can never be the source of a fact
    faq_bearing = [(c, v) for c, v in bearing if c.kind == "faq"]
    faq = [(c, v) for c, v in faq_bearing if v not in (_UNREAD, _DECLINE)]
    if faq and len(faq) == len(faq_bearing) and all(c.days <= limit for c, _v in faq) \
            and not any(_disagree(topic, a[1], b[1]) for a in faq for b in faq):
        source, value = min(faq, key=lambda cv: cv[0].id)
        change = sorted(c.id for c, v in answers if _disagree(topic, v, value))
        if change:
            return "update_sources", tuple(change), source.text, source.id
    owned = sorted(c.id for c, _v in answers if c.kind in _PROFILE)
    return "ask_owner", tuple(owned or [where]), None, None


# ---------------------------------------------------------------- the public entry points
def assess(business: object) -> ReadinessReport:
    """The readiness report for one business. ``business`` holds:

    - ``business_id``; ``timezone`` (one of ``ZONES``); ``as_of`` (YYYY-MM-DD: the run date, an input);
      ``stale_after_days`` (1 to 3650); optionally ``language`` ("en" / "es", reported only), ``vertical``,
      ``name``, ``website``, ``fixture`` and ``pool`` (not read);
    - ``questions``: {question_id, topic} plus ``service`` for price and service_offered, ``date`` for
      holiday_hours; one question per topic and parameter;
    - ``sources``: ``gbp``, ``website``, ``faq_pack`` and ``reviews``, each {"status": "ok", ...content} or a failed
      status ("unavailable", "timeout", "error") with nothing else.

    Malformed input raises ValueError and nothing else; the input is never modified."""
    try:
        return _assess(business)
    except ValueError:
        raise
    except Exception as exc:          # defence in depth: no TypeError, KeyError or RecursionError escapes
        raise ValueError("the business cannot be read") from exc


def _assess(business: object) -> ReadinessReport:
    b = _obj(business, "business", {"business_id", "timezone", "as_of", "stale_after_days", "questions", "sources"},
             {"language", "vertical", "name", "website", "fixture", "pool"})
    bid = _ident(b["business_id"], "business_id")
    home = b["timezone"]
    if type(home) is not str or home not in ZONES:
        raise ValueError(f"timezone must be one of {sorted(ZONES)}")
    as_of = _iso(b["as_of"], "as_of")
    limit = _int(b["stale_after_days"], "stale_after_days", 1, 3650)
    lang = b.get("language")
    if lang is not None and (type(lang) is not str or lang not in ("en", "es")):
        raise ValueError("language must be en or es")
    for k in ("vertical", "name", "website", "fixture", "pool"):
        if k in b:
            _str(b[k], k)
    raw_q = _list(b["questions"], "questions", MAX_QUESTIONS)
    if not raw_q:
        raise ValueError("questions must not be empty")
    questions, qids, keys = [], set(), set()
    for n, q in enumerate(raw_q):
        what = f"questions[{n}]"
        if type(q) is not dict:
            raise ValueError(f"{what} must be an object")
        topic = q.get("topic")
        extra = {"service"} if topic in PARAM_TOPICS else {"date"} if topic == "holiday_hours" else set()
        _obj(q, what, {"question_id", "topic"} | extra)
        qid = _ident(q["question_id"], what + ".question_id")
        tp = _topic_param(q, what)
        if topic == "holiday_hours":
            tp = (topic, _iso(q["date"], what + ".date").isoformat())
        if qid in qids or tp in keys:
            raise ValueError(f"{what}: a question id or a topic and parameter is asked twice")
        qids.add(qid)
        keys.add(tp)
        questions.append({"question_id": qid, "topic": topic, "service": tp[1] if topic in PARAM_TOPICS else None,
                          "date": tp[1] if topic == "holiday_hours" else None})
    claims, down = _read_claims(b["sources"])
    judged = []
    for q in questions:
        verdict, reason, cited, fix = _judge(q, claims, down, home, as_of, limit)
        judged.append((q, verdict, reason, cited, fix))
    ranked = sorted((j for j in judged if j[4]), key=lambda j: (SEVERITY.index(j[1]), TOPICS.index(j[0]["topic"]),
                                                                j[0]["question_id"]))
    priority = {j[0]["question_id"]: n for n, j in enumerate(ranked, 1)}
    verdicts = []
    for q, verdict, reason, cited, fix in sorted(judged, key=lambda j: j[0]["question_id"]):
        f = Fix(fix[0], fix[1], fix[2], fix[3], priority[q["question_id"]]) if fix else None
        verdicts.append(QuestionVerdict(q["question_id"], q["topic"], verdict, reason, cited, f))
    by_q = {v.question_id: v for v in verdicts}
    fixes = tuple((j[0]["question_id"], by_q[j[0]["question_id"]].fix) for j in ranked)
    return ReadinessReport(bid, lang, tuple(verdicts), fixes)


def answer_rows(report: ReadinessReport) -> list[dict[str, Any]]:
    """The report as plain rows, one per question (the shape of the shared pool's answer key, without its labels)."""
    if type(report) is not ReadinessReport:
        raise ValueError("answer_rows takes a ReadinessReport")
    rows = []
    for v in report.verdicts:
        fix = None if v.fix is None else {"action": v.fix.action, "targets": list(v.fix.targets), "fact": v.fix.fact,
                                          "fact_from": v.fix.fact_from, "priority": v.fix.priority}
        rows.append({"question_id": v.question_id, "verdict": v.verdict, "reason": v.reason, "cited": list(v.cited),
                     "fix": fix})
    return rows
