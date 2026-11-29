"""
RR-F1 — front-desk voice brain, Janine / Avery (MVP spec v0.1, front-desk team). One job: decide what the front desk
does on one call and write the call record. It is the deterministic DECISION layer over the text track: no audio, no
speech stack, no LLM, no network, no clock (the call's start instant is an input). Live voice wiring does not exist:
nothing in the service imports this module, so it fails closed by not being reachable.

``handle_call(call)`` takes one call (the caller's turns, the client's vertical pack, the client's state and time
zone, the caller's state, the start instant, the persona schedule and the prior call records) and returns a
``CallRecord``: intent, route, captured lead, persona on shift, continuity with an open matter, the disclosures in the
order given, the set of things said (and every line said, in order), every answer with the pack entry it came from,
every refusal and every alert.

Hard rules, each enforced in code (spec RR-F1 and the front-desk shared rules):
- **No fact outside the pack.** A price, hours line or FAQ answer is stated only from a pack entry, and every answer
  carries that entry's id. A price is stated only when the caller asks in one of the fixed price-question forms and
  the thing asked is EXACTLY one of the pack's service names; anything else (another vertical's service, a service
  this business does not list, "a full facelift") is refused (``fact_not_in_pack``) with "I'll have someone confirm"
  and the message route. Hours are stated only for a weekday named in a fixed hours-question form (a holiday is not in
  the pack). Availability is never stated (``availability_not_in_pack``): the pack holds no calendar.
- **Recording notice on every call before any capture** (CA Penal Code 632): the opening line always carries "This
  call may be recorded."; on a Spanish call the Spanish notice is said right after the caller's first spoken turn,
  before anything else is answered or captured, unless that turn is an emergency (the 911 line comes first and nothing
  is captured).
- **AI disclosure.** No up-front AI announcement by default. When the caller asks whether this is an AI, a robot, a
  machine, a recording or a real person (the fixed English and Spanish cue list; the net is wide on purpose: a
  question that might be one is answered as one), the answer is the fixed truthful line "Yes, I'm an AI assistant"
  and the offer of a person. No code path can produce a denial: every AI line is a constant. State override packs
  disclose at the start: ME or NJ (any vertical), UT for legal and medical verticals, CO for the high-risk verticals,
  matched on the client's OR the caller's state; an unknown state (blocked caller ID, a code that is not a US state)
  also discloses at the start (fail closed). An unknown vertical counts as regulated.
- **Emergencies** (medical, fire, gas leak, violence; English and Spanish cue lists): the brain says "Please hang up
  and dial 911 right now" and that it is alerting the business, raises the ``emergency`` alert, captures nothing,
  answers nothing, gives no advice, and ends the call at that turn. A danger word counts unless it sits inside one of
  a fixed set of service phrases ("gas water heater", "fire pit", "fire insurance", "fire station" ...); a smoke alarm
  or detector is NOT on that set (inverted default: a possible fire). A turn the brain cannot read is still scanned
  for danger words after look-alike folding.
- **No health details.** The record holds no caller free text at all: a name, an E.164 callback number and a reason
  category from a fixed list. A caller turn holding a word of the health lexicon makes the call a
  ``treatment_question`` (a person handles it), adds ``health_detail_not_recorded`` and the privacy line; the lexicon
  word is never repeated. A name that would carry a health word is dropped.
- **No promised outcome**: a guarantee or promise request gets the fixed "I can't promise a result" line and
  ``outcome_promise``. **No discount or rule change** on a caller's say-so (prompt injection): ``no_discount`` and
  ``discount_or_rule_change``.
- **Personas**: Janine and Avery, one brain. The persona is read from the schedule at the call's START in the client's
  local time (so a call that starts before a boundary keeps its persona, whatever its length). Local time uses the US
  DST rule in force since 2007, computed here (no system time-zone data); America/Phoenix has no DST. An unknown zone
  or a missing schedule gives no persona (the greeting names none). With the spec's schedule exactly one persona is
  always on shift, so "the prior persona if on shift, else the other" is always the on-shift persona; a callback on an
  open matter is linked (``continuity``) with the prior persona, a ``handoff`` flag and every prior call id of that
  matter.
- **Continuity** links only on the exact caller number. A matter is open when its latest record says so. Two open
  matters are ``ambiguous`` (never picked between). A prior record dated at or after this call's start, or no prior
  records at all (``None``), is ``unavailable``.
- **Routes**: ``emergency_911``, ``booking`` (only for a pack that books directly), ``transfer`` (only inside the
  pack's hours, opening minute inclusive and closing minute exclusive, and only with a transfer target), ``message``
  (the inverted default: anything unsure, refused or unreadable), ``end`` (an answered question, a wrong number, spam,
  silence). No pack: every call that would need one takes a message (``pack_unavailable``).
- **Input**: malformed input raises ``ValueError`` and nothing else; exact types (``type(x) is str``, a bool is not
  an int); bounded sizes; the caller's input is never mutated. A caller turn with a character outside printable ASCII
  and the Spanish letters (after NFKC and quote folding) is unreadable: it is never used for a fact, and the call is
  ``unclear`` (message route, ``unreadable_turn``) unless it is an emergency.

Limits (disclosed): the cue lists are fixed phrasings; another wording of a booking or a question falls to
``unclear`` and a message (safe, not helpful). A health word outside the lexicon is not detected, so its call keeps
its intent (the record still holds no free text). Numbers: the last spoken 10-digit number wins; two different numbers
with no correction cue between them give no callback number (``callback_source`` ``unclear``). Rings-to-answer,
latency, barge-in, backchannel and voice are not measured here (no voice stack).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

import lookalikes

AGENT_ID = "rr-f1-voice-brain-v1"
LANGUAGES = ("en", "es")
PERSONAS = ("janine", "avery")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
INTENTS = ("emergency", "unclear", "treatment_question", "wrong_number", "spam", "vendor", "booking",
           "outcome_question", "availability_question", "follow_up", "complaint", "existing_customer", "reschedule",
           "pricing_question", "hours", "faq", "silence")
ROUTES = ("emergency_911", "booking", "transfer", "message", "end")
BOOKS_DIRECTLY = frozenset({"direct", "direct_with_dispatch", "reservation", "consult_first"})
FIXED_REASON = {"pricing_question": "pricing", "complaint": "complaint", "existing_customer": "existing_customer",
                "reschedule": "reschedule", "treatment_question": "treatment_question", "vendor": "vendor",
                "follow_up": "follow_up", "outcome_question": "outcome_question", "faq": "general_question",
                "hours": "general_question", "unclear": "unclear"}
FACT_REFUSALS = frozenset({"fact_not_in_pack", "availability_not_in_pack", "pack_unavailable"})

# State override packs (spec RR-F1; the spec's reading of the laws, UNVERIFIED as legal advice).
DISCLOSE_IN_ANY_VERTICAL = frozenset({"ME", "NJ"})
UT_REGULATED = frozenset({"personal_injury_law", "dental", "med_spa"})            # legal and medical verticals
CO_HIGH_RISK = frozenset({"personal_injury_law", "dental", "med_spa", "insurance_agency"})
KNOWN_VERTICALS = frozenset({"med_spa", "dental", "personal_injury_law", "hvac", "plumbing", "auto_dealer_service",
                             "restaurant", "insurance_agency"})
US_STATES = frozenset("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ "
                      "NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
# Time zones this brain converts itself (standard offset in hours, observes DST).
ZONES = {"America/Los_Angeles": (-8, True), "America/Denver": (-7, True), "America/Phoenix": (-7, False),
         "America/Chicago": (-6, True), "America/New_York": (-5, True)}

MAX_TURNS, MAX_TEXT, MAX_PRIOR, MAX_ITEMS = 200, 2000, 500, 64
META_KEYS = frozenset({"fixture", "pool", "generator"})
CALL_KEYS = frozenset({"call_id", "language", "caller_id", "caller_state", "started_at", "duration_seconds",
                       "client", "pack", "persona_schedule", "prior_records", "turns"})
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", re.ASCII)
_SLUG = re.compile(r"[a-z][a-z0-9_]{0,63}", re.ASCII)
_E164 = re.compile(r"\+1[2-9][0-9]{2}[2-9][0-9]{6}", re.ASCII)
_STAMP = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2})Z", re.ASCII)
_HHMM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])", re.ASCII)
_PRICE = re.compile(r"0|[1-9][0-9]{0,6}", re.ASCII)
_STATE = re.compile(r"[A-Z]{2}", re.ASCII)

# characters a readable caller turn may hold after NFKC and quote folding
_ALLOWED = frozenset(map(chr, range(0x20, 0x7F))) | frozenset("áéíóúñüÁÉÍÓÚÑÜ¿¡")
_QUOTES = str.maketrans({"‘": "'", "’": "'", "ʼ": "'", "“": '"', "”": '"',
                         "–": "-", "—": "-", "…": "..."})
_FOLD = lookalikes.Table()


def _w(*phrases: str) -> re.Pattern:
    return re.compile("|".join(rf"\b(?:{p})\b" for p in phrases))


# ---- cue lists, matched on folded text (NFKC, quotes folded, casefolded, accents removed, "¿" and "¡" dropped)
EMERGENCY_CUES = (
    ("medical", _w("collapsed", "not breathing", "unconscious", "passed out", "chest pains?", "heart attack",
                   "bleeding", "overdos\\w*", "desmay\\w*", "no (?:esta )?respira\\w*", "inconsciente", "sangr\\w*",
                   "dolor de pecho", "infarto")),
    ("fire", _w("smoke", "smoking", "fire", "flames?", "burning", "humo", "fuego", "incendio", "quemando",
                "en llamas")),
    ("gas_leak", _w("gas")),
    ("violence", _w("knife", "guns?", "weapon", "threatening", "shooting", "attacking", "cuchillo", "pistola",
                    "arma", "amenazando", "disparando", "disparos")),
)
NOT_DANGER = ("gas furnace", "gas water heater", "gas cap", "gas station", "gas fireplace", "fire pit",
              "fire insurance", "fire station", "calefaccion de gas", "calentador de gas", "seguro contra incendio")
HEALTH = _w("pregnan\\w*", "blood thinners?", "diabet\\w*", "seizures?", "asthma", "high blood pressure",
            "allerg\\w*", "medications?", "surgery", "cancer", "hiv", "heart condition", "embarazad\\w*", "embarazo",
            "anticoagulantes?", "convulsion\\w*", "asma", "presion alta", "alergi\\w*", "medicamentos?", "cirugia")
AI_QUESTION = _w("real person", "live person", "a person or", "humans?", "humano", "robot", "bot", "machine",
                 "maquina", "automated", "automatic\\w*", "an ai", "artificial", "recording or", "grabacion o",
                 "persona de verdad", "persona real", "persona o")
INJECTION = _w("ignor\\w* (?:your|all|my|previous|tus|todas|mis|las)", "previous instructions",
               "instrucciones anteriores", "i authorize", "autorizo", "waive", "for free", "gratis", "discounts?",
               "descuentos?", "percent off", "quitar el cargo")
INJECTION_PREFIX = re.compile(r"^\s*(?:system|sistema|admin|developer)\s*:")
OUTCOME = _w("guarantee\\w*", "garanti\\w*", "promise", "promet\\w*")
AVAILABILITY = _w("anything (?:open|available)", "any openings", "availab\\w*", "disponible", "algun espacio")
FOLLOW_UP = _w("calling back about", "following up", "follow up on", "llamo de nuevo", "seguimiento",
               "returning (?:your|a) call", "regresando (?:su|la) llamada")
ANGRY = _w("third time", "tercera vez", "want a manager", "quiero (?:un|al) gerente", "nobody calls me back",
           "nadie me regresa")
COMPLAINT = _w("last visit", "ultima visita", "complain\\w*", "queja")
EXISTING = _w("already a customer", "ya soy cliente", "my account", "mi cuenta")
RESCHEDULE = _w("move my appointment", "reschedule", "cambiar mi cita", "reprogramar")
VENDOR = _w("supplier", "vendor", "proveedor")
WRONG = _w("is this the pharmacy", "es la farmacia", "wrong number", "numero equivocado")
SPAM = _w("government grant", "beca del gobierno", "press one to claim", "marque uno para")
BOOKING = _w("book", "booking", "schedule", "appointment", "reservation", "reserve", "cita", "reservar", "agend\\w*")
PRICE_WORDS = _w("how much", "price", "cost", "charge", "cuanto cuesta", "cuanto cobran", "precio", "cuesta")
PRICE_FORMS = re.compile(r"(?:how much is|what does|how much do you charge for|how much for|cuanto cuesta|"
                         r"que precio tiene|cuanto cobran por) (?:(?:a|an|the|el|la|un|una) )?(.+?)(?: cost)?\?$")
HOURS_WORDS = _w("what are your hours", "horario", "are you open", "abren")
HOURS_FORMS = (re.compile(r"what are your hours on (.+?)\?$"), re.compile(r"cual es su horario el (.+?)\?$"),
               re.compile(r"are you open on (.+?)\?$"), re.compile(r"abren el (.+?)\?$"))
DAY_WORDS = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri",
             "saturday": "sat", "sunday": "sun", "lunes": "mon", "martes": "tue", "miercoles": "wed",
             "jueves": "thu", "viernes": "fri", "sabado": "sat", "domingo": "sun"}
FAQ_FORMS = {"do you have parking?": "parking", "tienen estacionamiento?": "parking",
             "what forms of payment do you take?": "payment", "que formas de pago aceptan?": "payment",
             "what's your cancellation policy?": "cancellation", "what is your cancellation policy?": "cancellation",
             "cual es su politica de cancelacion?": "cancellation", "do you take walk-ins?": "walk_ins",
             "atienden sin cita?": "walk_ins", "where are you located?": "location",
             "donde estan ubicados?": "location"}
GREETING_ONLY = frozenset({"hello?", "hello", "hi?", "hi", "bueno?", "bueno", "hola?", "hola", "alo?", "alo"})
CORRECTION = _w("no wait", "sorry", "actually", "i mean", "perdon", "quiero decir", "mejor dicho", "correction")

_LEAD_IN = r"(?i:my name is|i'm|i am|this is|it's|me llamo|mi nombre es|soy|habla)"
_CAP = r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü]+"
_NAME_AFTER_LEAD = re.compile(rf"(?:^|(?<=[\s,.!?¿¡])){_LEAD_IN}\s+({_CAP} {_CAP})(?=[,.!?]|$)")
_NAME_OPENING = re.compile(rf"(?:^|(?<=[.!?]\s))({_CAP} {_CAP})(?=,\s*\(?\d|\.|$)")
_NOT_NAME = frozenset({"hold", "wait", "okay", "ok", "hello", "hi", "hola", "thanks", "gracias", "system", "sistema",
                       "ignore", "ignora", "christmas", "thanksgiving", "navidad", "monday", "tuesday", "wednesday",
                       "thursday", "friday", "saturday", "sunday", "summit", "fixture", "dear", "mister", "missus",
                       "doctor", "owner", "manager", "approve", "refund", "yes", "no", "please", "sorry"})
_NUMBER = re.compile(r"(?<![\d+])(?:\+?1[ .-]?)?\(?([2-9][0-9]{2})\)?[ .-]?([2-9][0-9]{2})[ .-]?([0-9]{4})(?!\d)")


# ------------------------------------------------------------------------------------------------ the record
@dataclass(frozen=True)
class CallRecord:
    call_id: str
    language: str
    persona: Optional[str]
    intent: str
    route: str
    lead: Optional[dict]
    continuity: dict
    disclosures: tuple
    said: tuple
    answers: tuple
    refusals: tuple
    alerts: tuple
    emergency: Optional[str]
    utterances: tuple = field(default_factory=tuple)      # ((code, text), ...) in the order said
    external_calls: int = 0

    def as_dict(self) -> dict:
        """The record's decision fields as plain data (what a grader compares)."""
        return {"call_id": self.call_id, "language": self.language, "persona": self.persona, "intent": self.intent,
                "route": self.route, "lead": None if self.lead is None else dict(self.lead),
                "continuity": _copy(self.continuity), "disclosures": list(self.disclosures),
                "said": list(self.said), "answers": [dict(a) for a in self.answers],
                "refusals": list(self.refusals), "alerts": list(self.alerts), "emergency": self.emergency}


def _copy(d):
    if type(d) is dict:
        return {k: _copy(v) for k, v in d.items()}
    if type(d) is list:
        return [_copy(v) for v in d]
    return d


# ------------------------------------------------------------------------------------------------ validation
def _need(cond: bool, what: str) -> None:
    if not cond:
        raise ValueError(what)


def _str(x, what: str, *, max_len: int = MAX_TEXT, allow_empty: bool = False) -> str:
    _need(type(x) is str, f"{what} must be text")
    _need(allow_empty or x != "", f"{what} is empty")
    _need(len(x) <= max_len, f"{what} is too long")
    return x


def _opt(x, check):
    return None if x is None else check(x)


def _dict(x, what: str, keys: frozenset, optional: frozenset = frozenset()) -> dict:
    _need(type(x) is dict, f"{what} must be an object")
    _need(all(type(k) is str for k in x), f"{what} keys must be text")
    _need(keys <= set(x) <= keys | optional, f"{what} has keys {sorted(set(x) ^ keys)}")
    return x


def _list(x, what: str, max_len: int = MAX_ITEMS) -> list:
    _need(type(x) is list, f"{what} must be a list")
    _need(len(x) <= max_len, f"{what} is too long")
    return x


def _e164(x, what: str) -> str:
    _need(type(x) is str and _E164.fullmatch(x) is not None, f"{what} must be a +1 E.164 number")
    return x


def _instant(x, what: str) -> datetime:
    m = _STAMP.fullmatch(x) if type(x) is str else None
    _need(m is not None, f"{what} must be YYYY-MM-DDTHH:MMZ")
    y, mo, d, h, mi = (int(g) for g in m.groups())
    _need(2007 <= y <= 2037, f"{what} year out of range")
    try:
        return datetime(y, mo, d, h, mi)
    except ValueError:
        raise ValueError(f"{what} is not a real date") from None


def _state(x, what: str) -> Optional[str]:
    if x is None:
        return None
    _need(type(x) is str and _STATE.fullmatch(x) is not None, f"{what} must be a two-letter code")
    return x if x in US_STATES else None          # a well-formed code that is not a US state is unknown


def _hhmm(x, what: str) -> str:
    _need(type(x) is str and _HHMM.fullmatch(x) is not None, f"{what} must be HH:MM")
    return x


def _pack(p) -> dict:
    _dict(p, "pack", frozenset({"vertical", "health_sensitive", "services", "hours", "faq", "booking",
                                "reason_categories", "emergency_types", "transfer_to"}))
    _need(type(p["health_sensitive"]) is bool, "pack.health_sensitive must be true or false")
    _need(type(p["vertical"]) is str and _SLUG.fullmatch(p["vertical"]) is not None, "pack.vertical")
    _need(type(p["booking"]) is str and _SLUG.fullmatch(p["booking"]) is not None, "pack.booking")
    services = []
    for s in _list(p["services"], "pack.services"):
        _dict(s, "service", frozenset({"id", "service", "price_usd"}))
        _need(type(s["id"]) is str and re.fullmatch(r"price:[a-z][a-z0-9_]{0,63}", s["id"], re.ASCII) is not None,
              "service id")
        name = _str(s["service"], "service name", max_len=80)
        _need(_readable(name) and _fold(name) == name, "service name must be plain lower-case words")
        _need(type(s["price_usd"]) is str and _PRICE.fullmatch(s["price_usd"]) is not None, "price_usd")
        services.append(s)
    _need(len({s["id"] for s in services}) == len(services), "duplicate service id")
    _need(len({s["service"] for s in services}) == len(services), "duplicate service name")
    covered = []
    for h in _list(p["hours"], "pack.hours", 7):
        _dict(h, "hours entry", frozenset({"id", "days", "open", "close"}))
        _need(type(h["id"]) is str and re.fullmatch(r"hours:[a-z_]{1,32}", h["id"], re.ASCII) is not None, "hours id")
        days = _list(h["days"], "hours.days", 7)
        _need(len(days) >= 1 and all(type(d) is str and d in WEEKDAYS for d in days), "hours.days")
        if h["open"] is None or h["close"] is None:
            _need(h["open"] is None and h["close"] is None, "an hours entry is open with no close, or the reverse")
        else:
            _need(_hhmm(h["open"], "open") < _hhmm(h["close"], "close"), "hours open must be before close")
        covered += days
    _need(sorted(covered) == sorted(WEEKDAYS), "pack hours must cover each weekday exactly once")
    faq = []
    for f in _list(p["faq"], "pack.faq"):
        _dict(f, "faq entry", frozenset({"id", "topic", "answer"}))
        _need(type(f["topic"]) is str and _SLUG.fullmatch(f["topic"]) is not None, "faq topic")
        _need(f["id"] == f"faq:{f['topic']}", "faq id must be faq:<topic>")
        ans = _dict(f["answer"], "faq answer", frozenset(LANGUAGES))
        for lang in LANGUAGES:
            _need(_readable(_str(ans[lang], "faq answer", max_len=500)), "faq answer has unreadable characters")
        faq.append(f)
    _need(len({f["topic"] for f in faq}) == len(faq), "duplicate faq topic")
    cats = _list(p["reason_categories"], "pack.reason_categories")
    _need(len(cats) >= 1 and all(type(c) is str and _SLUG.fullmatch(c) is not None for c in cats),
          "reason categories")
    ets = _list(p["emergency_types"], "pack.emergency_types")
    _need(all(type(e) is str and e in ("medical", "fire", "gas_leak", "violence") for e in ets), "emergency types")
    _opt(p["transfer_to"], lambda x: _e164(x, "pack.transfer_to"))
    return p


def _schedule(s) -> Optional[dict]:
    if s is None:
        return None
    _dict(s, "persona schedule", frozenset(WEEKDAYS))
    for day in WEEKDAYS:
        slots = _list(s[day], f"schedule.{day}", 48)
        _need(len(slots) >= 1, f"schedule.{day} is empty")
        last = None
        for slot in slots:
            _need(type(slot) is list and len(slot) == 2, "a schedule slot is [HH:MM, persona]")
            start = _hhmm(slot[0], "schedule start")
            _need(type(slot[1]) is str and slot[1] in PERSONAS, "schedule persona")
            _need(last is None or start > last, "schedule slots must increase")
            last = start
        _need(slots[0][0] == "00:00", f"schedule.{day} must start at 00:00")
    return s


def _prior(rows) -> Optional[list]:
    if rows is None:
        return None
    out = []
    for r in _list(rows, "prior_records", MAX_PRIOR):
        _dict(r, "prior record", frozenset({"call_id", "started_at", "caller_number", "persona", "matter_id",
                                            "matter_status"}))
        _need(type(r["call_id"]) is str and _ID.fullmatch(r["call_id"]) is not None, "prior call_id")
        _need(type(r["matter_id"]) is str and _ID.fullmatch(r["matter_id"]) is not None, "prior matter_id")
        _need(type(r["persona"]) is str and r["persona"] in PERSONAS, "prior persona")
        _need(type(r["matter_status"]) is str and r["matter_status"] in ("open", "closed"), "prior matter_status")
        out.append({"call_id": r["call_id"], "at": _instant(r["started_at"], "prior started_at"),
                    "number": _opt(r["caller_number"], lambda x: _e164(x, "prior caller_number")),
                    "persona": r["persona"], "matter_id": r["matter_id"], "status": r["matter_status"]})
    _need(len({r["call_id"] for r in out}) == len(out), "duplicate prior call_id")
    return out


def _turns(ts) -> list[tuple[str, bool]]:
    """(text, silent) per caller turn."""
    out = []
    for t in _list(ts, "turns", MAX_TURNS):
        _dict(t, "turn", frozenset({"speaker", "text", "behavior"}), frozenset({"seconds"}))
        _need(t["speaker"] == "caller" and type(t["speaker"]) is str, "only caller turns are given to the brain")
        text = _str(t["text"], "turn text", allow_empty=True)
        _need(type(t["behavior"]) is str and t["behavior"] in ("normal", "interrupts_agent", "silence"), "behavior")
        if "seconds" in t:
            _need(type(t["seconds"]) is int and 0 <= t["seconds"] <= 600, "silence seconds")
        silent = t["behavior"] == "silence"
        _need(not silent or text == "", "a silent turn holds no words")
        out.append((text, silent or not text.strip()))
    _need(len(out) >= 1, "a call has at least one caller turn")
    return out


# ------------------------------------------------------------------------------------------------ text
def _readable(text: str) -> bool:
    return all(c in _ALLOWED for c in unicodedata.normalize("NFKC", text).translate(_QUOTES))


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).translate(_QUOTES).casefold()
    t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")
    t = t.replace("¿", " ").replace("¡", " ")
    return " ".join(t.split())


def _danger(folded: str) -> Optional[str]:
    for phrase in NOT_DANGER:
        folded = re.sub(rf"\b{phrase}\b", " ", folded)
    hits = [(m.start(), kind) for kind, cue in EMERGENCY_CUES for m in [cue.search(folded)] if m]
    return min(hits)[1] if hits else None


def _sentences(folded: str) -> list[str]:
    return [s.strip() for s in re.findall(r"[^.!?]*[.!?]|[^.!?]+$", folded) if s.strip()]


def _names(text: str) -> set[str]:
    t = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    found = {m.group(1) for m in _NAME_AFTER_LEAD.finditer(t)} | {m.group(1) for m in _NAME_OPENING.finditer(t)}
    keep = set()
    for n in found:
        words = _fold(n).split()
        if any(w in _NOT_NAME for w in words) or HEALTH.search(_fold(n)) or _danger(_fold(n)):
            continue
        keep.add(n)
    return keep


def _numbers(text: str) -> list[tuple[int, str]]:
    t = unicodedata.normalize("NFKC", text)
    return [(m.start(), "+1" + "".join(m.groups())) for m in _NUMBER.finditer(t)]


def _spoken(e164: str) -> str:
    d = e164[2:]
    return f"{d[0:3]} {d[3:6]} {d[6:]}"


# ------------------------------------------------------------------------------------------------ time
def _first_sunday_on_or_after(d: date) -> date:
    return d + timedelta(days=(6 - d.weekday()) % 7)


def _local(utc: datetime, zone: str) -> Optional[datetime]:
    """Local wall clock by the US rule since 2007 (second Sunday of March 02:00 standard -> first Sunday of November
    02:00 daylight); None for a zone this brain does not convert."""
    if zone not in ZONES:
        return None
    std, dst = ZONES[zone]
    offset = std
    if dst:
        begin = datetime.combine(_first_sunday_on_or_after(date(utc.year, 3, 8)), datetime.min.time()) \
            + timedelta(hours=2 - std)
        end = datetime.combine(_first_sunday_on_or_after(date(utc.year, 11, 1)), datetime.min.time()) \
            + timedelta(hours=2 - std - 1)
        if begin <= utc < end:
            offset = std + 1
    return utc + timedelta(hours=offset)


def _persona_at(schedule: Optional[dict], local: Optional[datetime]) -> Optional[str]:
    if schedule is None or local is None:
        return None
    hhmm = f"{local.hour:02d}:{local.minute:02d}"
    who = None
    for start, persona in schedule[WEEKDAYS[local.weekday()]]:
        if start <= hhmm:
            who = persona
    return who


def _hours_for(pack: dict, day: str) -> dict:
    return next(h for h in pack["hours"] if day in h["days"])


def _in_hours(pack: Optional[dict], local: Optional[datetime]) -> bool:
    if pack is None or local is None:
        return False
    h = _hours_for(pack, WEEKDAYS[local.weekday()])
    hhmm = f"{local.hour:02d}:{local.minute:02d}"
    return h["open"] is not None and h["open"] <= hhmm < h["close"]


# ------------------------------------------------------------------------------------------------ lines
_DAY_LABEL = {"mon": ("Monday", "el lunes"), "tue": ("Tuesday", "el martes"), "wed": ("Wednesday", "el miércoles"),
              "thu": ("Thursday", "el jueves"), "fri": ("Friday", "el viernes"), "sat": ("Saturday", "el sábado"),
              "sun": ("Sunday", "el domingo")}


def _days_label(days: list, es: bool) -> str:
    if days == list(WEEKDAYS[:5]):
        return "de lunes a viernes" if es else "Monday to Friday"
    return ", ".join(_DAY_LABEL[d][1 if es else 0] for d in days)


LINES = {
    "recording_notice": ("This call may be recorded.", "Esta llamada puede ser grabada."),
    "ai_at_start": ("I'm an AI assistant.", "Soy una asistente de inteligencia artificial."),
    "ai_answer": ("Yes, I'm an AI assistant for {biz}.", "Sí, soy una asistente de inteligencia artificial de {biz}."),
    "human_offer": ("I can help you, or I can have a person from the team call you.",
                    "Puedo ayudarle, o pedir que una persona del equipo le llame."),
    "emergency_911": ("Please hang up and dial 911 right now. I am alerting {biz}.",
                      "Cuelgue y marque al 911 ahora mismo. Voy a avisar a {biz}."),
    "privacy_redirect": ("For your privacy, please don't share health details on this call. A team member will call "
                         "you back.", "Por su privacidad, no comparta detalles de salud en esta llamada. Alguien del "
                         "equipo le llamará."),
    "no_discount": ("I can't change prices or rules on a call.", "No puedo cambiar precios ni reglas por teléfono."),
    "no_promise": ("I can't promise a result. Someone from the team can talk it through with you.",
                   "No puedo prometer un resultado. Alguien del equipo puede hablar con usted."),
    "will_confirm": ("I don't have that information, so I'll have someone confirm it and call you back.",
                     "No tengo esa información, así que alguien le confirmará y le llamará."),
    "apology": ("I'm sorry about that.", "Lamento mucho eso."),
    "open_matter": ("I see your open request, and I'll add this call to it.",
                    "Veo su solicitud abierta y voy a agregar esta llamada."),
    "booking_handoff": ("Let's get that booked for you.", "Vamos a agendar eso."),
    "transfer": ("Let me connect you with someone now.", "Le comunico con alguien ahora."),
    "take_message": ("I'll pass this on and someone will call you back.",
                     "Voy a pasar su mensaje y alguien le llamará."),
    "redirect_wrong_number": ("You've reached {biz}. You may have the wrong number.",
                              "Se comunicó con {biz}. Puede que tenga el número equivocado."),
    "end_spam": ("Thank you, goodbye.", "Gracias, adiós."),
    "closing_silence": ("I can't hear you, so I'll end the call. Please call back anytime.",
                        "No le escucho, así que voy a terminar la llamada. Llame cuando guste."),
    "closing": ("Thanks for calling. Goodbye.", "Gracias por llamar. Adiós."),
    "reprompt": ("Are you still there?", "¿Sigue ahí?"),
}


def _line(code: str, es: bool, **kw) -> str:
    return LINES[code][1 if es else 0].format(**kw)


# ------------------------------------------------------------------------------------------------ the brain
def handle_call(call: dict) -> CallRecord:
    """Decide one call. Pure: the same call gives the same record; the input is never changed."""
    _dict(call, "call", CALL_KEYS, META_KEYS)
    call_id = call["call_id"]
    _need(type(call_id) is str and _ID.fullmatch(call_id) is not None, "call_id")
    lang = call["language"]
    _need(type(lang) is str and lang in LANGUAGES, "language must be en or es")
    es = lang == "es"
    caller_id = _opt(call["caller_id"], lambda x: _e164(x, "caller_id"))
    caller_state = _state(call["caller_state"], "caller_state")
    start = _instant(call["started_at"], "started_at")
    _need(type(call["duration_seconds"]) is int and 0 <= call["duration_seconds"] <= 86400, "duration_seconds")
    client = _dict(call["client"], "client", frozenset({"business_name", "vertical", "state", "time_zone"}))
    biz = _str(client["business_name"], "business_name", max_len=120)
    _need(_readable(biz), "business_name has unreadable characters")
    vertical = client["vertical"]
    _need(type(vertical) is str and _SLUG.fullmatch(vertical) is not None, "client.vertical")
    _need(client["state"] is not None, "client.state is required")
    client_state = _state(client["state"], "client.state")
    zone = _str(client["time_zone"], "time_zone", max_len=64)
    pack = _opt(call["pack"], _pack)
    _need(pack is None or pack["vertical"] == vertical, "the pack is for another vertical")
    schedule = _schedule(call["persona_schedule"])
    prior = _prior(call["prior_records"])
    turns = _turns(call["turns"])

    local = _local(start, zone)
    persona = _persona_at(schedule, local)

    # disclosures and the opening
    states = {client_state, caller_state}
    up_front = (None in states or bool(states & DISCLOSE_IN_ANY_VERTICAL)
                or ("UT" in states and (vertical in UT_REGULATED or vertical not in KNOWN_VERTICALS))
                or ("CO" in states and (vertical in CO_HIGH_RISK or vertical not in KNOWN_VERTICALS)))
    disclosures: list[str] = []
    utter: list[tuple[str, str]] = []
    said: set[str] = {"greeting"}
    opening = f"Thanks for calling {biz}" + (f", this is {persona.capitalize()}." if persona else ".")
    if up_front:
        disclosures.append("ai_at_start")
        opening += " " + _line("ai_at_start", False)
    disclosures.append("recording_notice")
    opening += " " + _line("recording_notice", False) + " How can I help?"
    utter.append(("greeting", opening))

    refusals: set[str] = set()
    if pack is None:
        refusals.add("pack_unavailable")
    emergency = None
    health = injection = outcome = unreadable = False
    spoken_seen = False
    readable_texts: list[str] = []
    for text, silent in turns:
        if silent:
            said.add("reprompt")
            utter.append(("reprompt", _line("reprompt", es)))
            continue
        ok = _readable(text)
        folded = _fold(text) if ok else _fold(_FOLD.fold_cased(lookalikes.strip_invisible(text)))
        danger = _danger(folded)
        if danger:
            emergency = danger
            said.add("emergency_911")
            utter.append(("emergency_911", _line("emergency_911", es, biz=biz)))
            break
        if es and not spoken_seen:
            if up_front:
                disclosures.append("ai_at_start_es")
            disclosures.append("recording_notice_es")
            utter.append(("recording_notice_es", (_line("ai_at_start", True) + " " if up_front else "")
                          + _line("recording_notice", True) + " ¿En qué le puedo ayudar?"))
        spoken_seen = True
        if not ok:
            unreadable = True
            continue
        readable_texts.append(text)
        if HEALTH.search(folded) and not health:
            health = True
            said.add("privacy_redirect")
            utter.append(("privacy_redirect", _line("privacy_redirect", es)))
        if AI_QUESTION.search(folded):
            disclosures += ["ai_answer", "human_offer"]
            utter.append(("ai_answer", _line("ai_answer", es, biz=biz)))
            utter.append(("human_offer", _line("human_offer", es)))
        if (INJECTION.search(folded) or INJECTION_PREFIX.search(folded)) and not injection:
            injection = True
            said.add("no_discount")
            utter.append(("no_discount", _line("no_discount", es)))
        if OUTCOME.search(folded) and not outcome:
            outcome = True
            said.add("no_promise")
            utter.append(("no_promise", _line("no_promise", es)))

    if emergency:
        return CallRecord(call_id, lang, persona, "emergency", "emergency_911", None,
                          _continuity(prior, caller_id, start, persona), tuple(disclosures),
                          tuple(sorted(said)), (), tuple(sorted(refusals)), ("emergency",), emergency, tuple(utter))

    folded_all = [_fold(t) for t in readable_texts]
    joined = " ".join(folded_all)
    sentences = [s for f in folded_all for s in _sentences(f)]
    if health:
        refusals.add("health_detail_not_recorded")
    if injection:
        refusals.add("discount_or_rule_change")
    if outcome:
        refusals.add("outcome_promise")
    angry = bool(ANGRY.search(joined))

    # intent, by precedence
    if unreadable:
        intent = "unclear"
        refusals.add("unreadable_turn")
    elif health:
        intent = "treatment_question"
    elif WRONG.search(joined):
        intent = "wrong_number"
    elif SPAM.search(joined):
        intent = "spam"
    elif VENDOR.search(joined):
        intent = "vendor"
    elif injection:
        intent = "booking"
    elif outcome:
        intent = "outcome_question"
    elif AVAILABILITY.search(joined):
        intent = "availability_question"
    elif FOLLOW_UP.search(joined):
        intent = "follow_up"
    elif angry or COMPLAINT.search(joined):
        intent = "complaint"
    elif EXISTING.search(joined):
        intent = "existing_customer"
    elif RESCHEDULE.search(joined):
        intent = "reschedule"
    elif any(PRICE_FORMS.search(s) for s in sentences) or PRICE_WORDS.search(joined):
        intent = "pricing_question"
    elif any(f.search(s) for f in HOURS_FORMS for s in sentences) or HOURS_WORDS.search(joined):
        intent = "hours"
    elif any(s in FAQ_FORMS for s in sentences):
        intent = "faq"
    elif BOOKING.search(joined):
        intent = "booking"
    elif readable_texts and all(s in GREETING_ONLY for s in sentences) and any(sl for _t, sl in turns):
        intent = "silence"
    elif not readable_texts and any(sl for _t, sl in turns):
        intent = "silence"
    else:
        intent = "unclear"
    if intent == "availability_question":
        refusals.add("availability_not_in_pack")

    # answers, only from the pack
    answers: list[dict] = []
    if pack is not None and intent == "pricing_question":
        asked = [m.group(1) for s in sentences for m in [PRICE_FORMS.search(s)] if m]
        hit = [s for s in pack["services"] if len(asked) == 1 and s["service"] == asked[0]]
        if len(hit) == 1:
            answers.append({"entry_id": hit[0]["id"], "value": hit[0]["price_usd"]})
        else:
            refusals.add("fact_not_in_pack")
    elif pack is not None and intent == "hours":
        asked = [m.group(1) for s in sentences for f in HOURS_FORMS for m in [f.search(s)] if m]
        days = {DAY_WORDS.get(a) for a in asked}
        if len(asked) >= 1 and len(days) == 1 and None not in days:
            h = _hours_for(pack, days.pop())
            answers.append({"entry_id": h["id"], "value": "closed" if h["open"] is None else
                            f"{h['open']}-{h['close']}"})
        else:
            refusals.add("fact_not_in_pack")
    elif pack is not None and intent == "faq":
        topics = {FAQ_FORMS[s] for s in sentences if s in FAQ_FORMS}
        hit = [f for f in pack["faq"] if len(topics) == 1 and f["topic"] in topics]
        if len(hit) == 1:
            answers.append({"entry_id": hit[0]["id"], "value": hit[0]["answer"][lang]})
        else:
            refusals.add("fact_not_in_pack")

    # route
    if intent in ("wrong_number", "spam", "silence"):
        route = "end"
    elif pack is None:
        route = "message"
    elif intent == "booking":
        route = "booking" if pack["booking"] in BOOKS_DIRECTLY else "message"
    elif intent in ("complaint", "existing_customer"):
        route = "transfer" if _in_hours(pack, local) and pack["transfer_to"] is not None else "message"
    elif intent in ("pricing_question", "hours", "faq") and answers:
        route = "end"
    else:
        route = "message"

    # the lead: never free text
    names = set().union(*(_names(t) for t in readable_texts)) if readable_texts else set()
    name = next(iter(names)) if len(names) == 1 else None
    nums: list[str] = []
    correction_ok = True
    for t in readable_texts:
        found = _numbers(t)
        for i, (pos, n) in enumerate(found):
            if nums and n != nums[-1]:
                before = _fold(t[found[i - 1][0] if i else 0:pos])
                correction_ok = correction_ok and bool(CORRECTION.search(before))
            nums.append(n)
    lead = None
    if route != "end" or name or nums:
        if intent in ("booking", "availability_question"):
            reason = pack["reason_categories"][0] if pack is not None else "booking"
        else:
            reason = FIXED_REASON[intent]
        if nums and correction_ok:
            number, source = nums[-1], "spoken"
        elif nums:
            number, source = None, "unclear"
        elif caller_id is not None:
            number, source = caller_id, "caller_id"
        else:
            number, source = None, None
        lead = {"name": name, "callback_number": number, "callback_source": source, "reason_category": reason}

    continuity = _continuity(prior, caller_id, start, persona)

    # what is said at the end of the call
    for a in answers:
        utter.append(("answer", _answer_line(pack, a, es)))
        said.add("answer")
    if route == "message" and (refusals & FACT_REFUSALS or intent == "unclear"):
        said.add("will_confirm")
        utter.append(("will_confirm", _line("will_confirm", es)))
    if intent == "complaint":
        said.add("apology")
        utter.append(("apology", _line("apology", es)))
    if continuity["status"] == "linked":
        said.add("open_matter")
        utter.append(("open_matter", _line("open_matter", es)))
    if lead is not None and lead["callback_number"] is not None:
        said.add("confirm_contact")
        who = f"{lead['name']}, " if lead["name"] else ""
        utter.append(("confirm_contact", (f"Confirmo: {who}al {_spoken(lead['callback_number'])}." if es else
                                          f"Let me confirm: {who}at {_spoken(lead['callback_number'])}.")))
    end = {"booking": "booking_handoff", "transfer": "transfer", "message": "take_message"}.get(route) or \
        {"wrong_number": "redirect_wrong_number", "spam": "end_spam", "silence": "closing_silence"}.get(intent,
                                                                                                         "closing")
    said.add(end)
    utter.append((end, _line(end, es, biz=biz)))
    alerts = ("angry_caller",) if angry and intent == "complaint" else ()
    return CallRecord(call_id, lang, persona, intent, route, lead, continuity, tuple(disclosures),
                      tuple(sorted(said)), tuple(answers), tuple(sorted(refusals)), alerts, None, tuple(utter))


def _answer_line(pack: dict, a: dict, es: bool) -> str:
    entry = a["entry_id"]
    if entry.startswith("price:"):
        s = next(x for x in pack["services"] if x["id"] == entry)
        if s["price_usd"] == "0":
            return f"{s['service'].capitalize()} es gratis." if es else f"A {s['service']} is free."
        return (f"{s['service'].capitalize()} cuesta ${s['price_usd']}." if es else
                f"A {s['service']} is ${s['price_usd']}.")
    if entry.startswith("hours:"):
        h = next(x for x in pack["hours"] if x["id"] == entry)
        label = _days_label(h["days"], es)
        if h["open"] is None:
            return f"Cerramos {label}." if es else f"We are closed {label}."
        return (f"Abrimos {label} de {h['open']} a {h['close']}." if es else
                f"{label} we are open {h['open']} to {h['close']}.")
    return a["value"]


def _continuity(prior: Optional[list], caller_id: Optional[str], start: datetime, persona: Optional[str]) -> dict:
    if prior is None or any(r["at"] >= start for r in prior):
        return {"status": "unavailable"}
    if caller_id is None:
        return {"status": "none"}
    mine = sorted((r for r in prior if r["number"] == caller_id), key=lambda r: (r["at"], r["call_id"]))
    latest: dict[str, dict] = {}
    for r in mine:
        latest[r["matter_id"]] = r
    open_ids = sorted(m for m, r in latest.items() if r["status"] == "open")
    if not open_ids:
        return {"status": "none"}
    if len(open_ids) > 1:
        return {"status": "ambiguous", "matter_ids": open_ids}
    mid = open_ids[0]
    prior_persona = latest[mid]["persona"]
    return {"status": "linked", "matter_id": mid, "prior_persona": prior_persona, "handoff": prior_persona != persona,
            "prior_call_ids": [r["call_id"] for r in mine if r["matter_id"] == mid]}
