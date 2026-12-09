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

The safe list (Andre's decision, Nov 29 2026: inverted, in-house, no outside AI vendor). The brain handles a call itself
ONLY when every spoken caller turn is made of exact forms it recognises (``SAFE_FORMS``, ``FILLERS`` and the lead
forms: a name, a callback number, an extension) and the call makes exactly one safe request, resolved against the
vertical pack: book a service the pack lists, reschedule, the hours for a named weekday, the price of a service the
pack lists, the address (the pack's ``location`` entry), or leave a message. A turn that holds anything else (another
wording, an extra sentence, a health, holiday, injection or promise word, a character the brain cannot read) is
outside the safe list. On every such turn the brain says the fixed safe script (``ai_answer``: "I'm an automated
assistant for <business>.", ``human_offer``: "I can connect you to a person.", ``if_emergency_911``: "If this is an
emergency, please hang up and dial 911.") and then asks ``emergency_question``: "Is this an emergency?". The caller's
next turn answers it. Only a plain no (``PLAIN_NO``: a fixed set of whole answers such as "No.", "No, it's not.",
"No, gracias.") lets the call go on; anything else (yes, silence, the end of the call, an unreadable turn, any other
words) is a possible emergency (below). After a plain no the call gets no answer at all: no price, hours or address,
no booking, and the route is a message (or a warm transfer, below). A call whose turns are all exact forms but that
makes no safe request, or more than one, or whose cue-list intent disagrees with its form, gets the safe script and the
question once at the end, and since nothing follows them it is a possible emergency. So no content is ever given for
anything outside the safe list, and no such call ends without either a plain no or an alert to the business, whatever
the words: both hold by construction, not by detecting health, violence or identity questions.

Hard rules, each enforced in code (spec RR-F1 and the front-desk shared rules):
- **No fact outside the pack.** A price, hours line or address is stated only on a safe-list call and only from the
  pack entry its form resolved to; every answer carries that entry's id. Availability is never stated (the pack holds
  no calendar). The hours of a weekday are not stated when that weekday, on any date from the call's local date to 7
  days after it, is a US federal holiday (computed from the call date: the fixed dates, their observed weekdays and the
  nth-weekday rules; with an unknown zone the UTC date is used and the window widened by a day each side): the call
  takes a message with "I'll have someone confirm" (``holiday_week``). Everything else takes the message route, with "I'll have someone confirm" where the cue lists read a
  fact question the pack cannot answer (``fact_not_in_pack``, ``availability_not_in_pack``, ``pack_unavailable``).
- **Recording notice on every call before any capture** (CA Penal Code 632): the opening line always carries "This
  call may be recorded."; on a Spanish call the Spanish notice is said right after the caller's first spoken turn,
  before anything else is answered or captured, unless that turn is an emergency (the 911 line comes first and nothing
  is captured).
- **AI disclosure.** No up-front AI announcement by default. Any turn outside the safe list, which includes every
  question about who or what is answering, gets the safe script, which says plainly that this is an automated
  assistant and offers a person. Every AI line is a constant; no code path can produce a denial. State override packs
  disclose at the start: ME or NJ (any vertical), UT for legal and medical verticals, CO for the high-risk verticals,
  matched on the client's OR the caller's state; an unknown state (blocked caller ID, a code that is not a US state)
  also discloses at the start (fail closed). An unknown vertical counts as regulated.
- **Emergencies** (medical, fire, gas leak, violence; English and Spanish cue lists, read first on every spoken turn,
  wide on purpose: over-firing is accepted): the brain says "Please hang up and dial 911 right now" and that it is
  alerting the business, raises the ``emergency`` alert, captures nothing, answers nothing, gives no advice, and ends
  the call at that turn. A danger word counts unless it sits inside one of a fixed set of service phrases ("gas water
  heater", "fire pit", "fire insurance" ...) with no danger context word in the turn; a smoke alarm or detector is NOT
  on that set. A turn the brain cannot read is still scanned after look-alike folding. The cue lists are read first on
  every turn, the answer to the emergency question included. A turn the cue lists miss is outside the safe list (no
  emergency wording is a safe form), so it hears the safe script's 911 line and the emergency question, and unless the
  next turn is a plain no it is a **possible emergency**: the ``possible_emergency`` alert (a page to the business, not
  a queued message), the ``emergency_911`` route and line ("Please hang up and dial 911 right now. I am alerting
  <business>."), intent ``possible_emergency``, no captured lead, no answer, no advice, nothing confirmed or read back.
  So every emergency the cue lists miss still alerts the business unless the caller says a plain no; the cost is that
  many calls that are not emergencies alert it too (measured in the ADR).
- **No health details.** The record holds no caller free text at all: a name, an E.164 callback number and a reason
  category from a fixed list. A caller turn holding a word of the health lexicon makes the call a
  ``treatment_question`` (a person handles it), adds ``health_detail_not_recorded`` and the privacy line; the lexicon
  word is never repeated. A name is kept only on a safe-list call and only after an explicit lead-in ("my name is",
  "mi nombre es", "me llamo", "soy"; "this is" only right before a number or on a booking call); a name that would
  carry a health, holiday, danger or condition-shaped word ("disease", "disorder", "positive" ...) is dropped.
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
- **Routes**: ``emergency_911`` (a cue, or a possible emergency); on a safe-list call ``booking`` (only for a pack
  that books directly), ``end`` (an answered price, hours or address question, or silence) or ``message``; outside the
  safe list, after a plain no, ``transfer`` (a complaint or an existing customer, only inside the pack's hours,
  opening minute inclusive and closing minute exclusive, and only with a transfer target) or else ``message``. After
  any 911 line on a call (the safe script) the call never hears "I'll have someone confirm" or a contact read-back,
  and no name is kept. No pack: no safe request resolves, so every call with words hears the safe script
  (``pack_unavailable``).
- **Input**: malformed input raises ``ValueError`` and nothing else; exact types (``type(x) is str``, a bool is not
  an int); bounded sizes; the caller's input is never mutated. A caller turn with a character outside printable ASCII
  and the Spanish letters (after NFKC and quote folding) is unreadable: it is never used for a fact, it is outside the
  safe list, and a call that goes on after a plain no is ``unclear`` (``unreadable_turn``) and raises the
  ``unreadable_turn`` alert, a page (AEGIS rt-gremlin R1: a "No." cannot vouch for words nobody could read, so a call
  with an unreadable caller turn never ends without a page); an unreadable answer to the emergency question is not a
  plain no. Its cue words are still read (``frontdesk_lexicon.cue_fold``: mojibake repaired, invisible characters
  removed, look-alike letters folded).

Limits (disclosed): "today" and "tomorrow" are not safe forms (only a named weekday is), so they take the safe script.
The safe forms are fixed phrasings, so most real wordings of even a safe request fall outside the list and take the
safe script, then a message after a plain no or an alert to the business without one (safe, not helpful, and noisy
for the business; both costs are measured in the ADR). A no that names the emergency ("it's not an emergency") holds
an emergency cue word, so it takes the full emergency path. The intent of a call outside the safe
list comes from fixed cue lists and only picks its reason category and transfer-or-message; it never unlocks an
answer. A health word outside the lexicon is not detected, so its call keeps its intent (the record still holds no free
text). Numbers: the last spoken 10-digit number wins; two different numbers with no correction cue between them give
no callback number (``callback_source`` ``unclear``). Rings-to-answer, latency, barge-in, backchannel and voice are not
measured here (no voice stack).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

import frontdesk_lexicon as lex

AGENT_ID = "rr-f1-voice-brain-v1"
LANGUAGES = ("en", "es")
PERSONAS = ("janine", "avery")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
INTENTS = ("emergency", "possible_emergency", "unclear", "treatment_question", "wrong_number", "spam", "vendor", "booking",
           "outcome_question", "availability_question", "follow_up", "complaint", "existing_customer", "reschedule",
           "pricing_question", "hours", "faq", "silence", "leave_message")
ROUTES = ("emergency_911", "booking", "transfer", "message", "end")
BOOKS_DIRECTLY = frozenset({"direct", "direct_with_dispatch", "reservation", "consult_first"})
FIXED_REASON = {"pricing_question": "pricing", "complaint": "complaint", "existing_customer": "existing_customer",
                "reschedule": "reschedule", "treatment_question": "treatment_question", "vendor": "vendor",
                "follow_up": "follow_up", "outcome_question": "outcome_question", "faq": "general_question",
                "hours": "general_question", "unclear": "unclear", "wrong_number": "wrong_number", "spam": "spam",
                "leave_message": "message", "silence": "missed_call"}
FACT_REFUSALS = frozenset({"fact_not_in_pack", "availability_not_in_pack", "pack_unavailable", "holiday_week"})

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

# characters a readable caller turn may hold after NFKC and quote folding (the shared alphabet)
_ALLOWED = lex.READABLE
# apostrophe look-alikes (’ ʼ ＇ ...), curly double quotes, dashes and the ellipsis: the shared table (RR-F1b)
_QUOTES = lex.QUOTES


def _w(*phrases: str) -> re.Pattern:
    return re.compile("|".join(rf"\b(?:{p})\b" for p in phrases))


# ---- cue lists, matched on folded text (NFKC, quotes folded, casefolded, accents removed, "¿" and "¡" dropped)
# The two inverted-default nets (AEGIS round 1 rulings): broad stems and words, English and Spanish, matched on folded
# text. Over-triggering is accepted on these two rules; missing is not.
EMERGENCY_CUES = (
    ("medical", _w("breath\\w*", "breathe", "can'?t breathe", "respir\\w*", "ahog\\w*", "chok\\w*", "strokes?",
                   "derrame\\w*", "seizures?", "seizing", "convuls\\w*", "unconscious", "unresponsive",
                   "not responding", "won'?t wake(?: up)?", "will not wake", "no despierta", "inconsciente",
                   "desmay\\w*", "faint\\w*", "passed out", "collaps\\w*", "bleed\\w*", "sangr\\w*", "overdos\\w*",
                   "sobredosis", "allerg\\w*", "alergi\\w*", "alergic\\w*", "anaphyla\\w*", "throat (?:is )?closing",
                   "closing up", "cierra la garganta", "cerrando la garganta", "chest pains?", "dolor de pecho",
                   "heart attack", "infarto", "ataque al corazon", "ataqu\\w*", "turning blue", "morado", "drown\\w*",
                   "strangl\\w*", "suicid\\w*", "poison\\w*", "envenen\\w*", "electrocut\\w*")),
    ("fire", _w("fires?", "on fire", "caught fire", "flames?", "burning", "burned", "burnt", "smok\\w*", "humo",
                "fuego", "incendi\\w*", "quem\\w*", "llamas", "explo\\w*", "estall\\w*", "blew up", "blown up",
                "sparks?", "chispas?", "spread\\w*", "lumbre")),
    ("gas_leak", _w("gas", "gases", "rotten eggs?", "huevos? podridos?", "carbon monoxide", "monoxid\\w*",
                    "co (?:alarm|detector)", "gas leak", "fuga de gas")),
    ("violence", _w("kill\\w*", "matar\\w*", "matand\\w*", "matad\\w*", "mat(?:a|an|as|o|e)", "va a matar",
                    "lastim\\w*", "pego", "robo", "robar\\w*", "roband\\w*", "beat up", "beaten",
                    "stab(?:bed|bing|s)?", "apunal\\w*", "shoot\\w*",
                    "shots (?:were )?fired", "guns?", "pistolas?", "dispar\\w*", "hurt(?:ing)? (?:me|my|him|her|them|"
                    "us|his|everyone|people)", "hit me", "hitting", "beat(?:ing)? (?:me|my|him|her|his)", "golpe\\w*",
                    "me pego", "punch\\w*", "threat\\w*", "amenaz\\w*", "attack\\w*", "atac\\w*",
                    "break(?:ing)? in(?:to)?", "broke in(?:to)?", "intrud\\w*", "intrusos?", "knife", "knives",
                    "cuchillos?", "weapons?", "armas?", "armado", "robb\\w*", "asalt\\w*", "se metio")),
)
# AEGIS round 2 (held-out exam gaps, by category, written the way a 911 call-taker hears them). Each kind's round 1
# list above is joined with its round 2 list below.
_R2_CUES = {
    "medical": (
        # bleeding and wounds
        "blood\\w*", "sangre", "won'?t stop", "no para", "no se para", "wounds?", "wounded", "herid\\w*", "gash\\w*",
        "lacerat\\w*", "deep cut", "cut (?:off|deep|himself|herself|myself|themselves|his|her|my|their)",
        "(?:me|se|le) corto", "(?:me|se|le) corte", "cortad[oa]s?", "saws?", "chainsaw", "sierra\\w*",
        # overdose and poisoning
        "pills?", "pastillas?", "frasco\\w*", "whole bottle", "bottle of", "too many", "demasiad[oa]s",
        "swallow\\w*", "drank", "drunk (?:some|the|a)", "ingest\\w*", "bleach", "cloro", "lejia", "chemicals?",
        "quimic\\w*", "detergent\\w*", "antifreeze", "rat poison", "veneno\\w*", "se tomo", "se trago", "trag\\w*",
        "se comio",
        # choking, breathing, colour
        "atragant\\w*", "can'?t (?:talk|speak)", "cannot (?:talk|speak)", "no puede hablar", "gasp\\w*", "jade\\w*",
        "wheez\\w*", "silba\\w*", "chifl\\w*", "lips? (?:are |is |look |turning |went )?(?:blue|purple|gr[ae]y)",
        "blue lips", "purple", "morad[oa]s?", "labios (?:azules|morados|grises)", "poniendo azul", "turning purple",
        "turning gr[ae]y",
        # stroke and cardiac
        "slurr\\w*", "habla (?:muy )?(?:raro|chistoso|mal|rara)", "no (?:puede|podia) hablar bien", "one side",
        "un lado", "can'?t move", "cannot move", "no (?:puede|puedo) mover", "no se (?:puede )?mueve",
        "not moving", "droop\\w*", "cara caida", "se le durmio", "brazo dormido", "numb arm", "arm (?:is |went |feels )?numb",
        "numbness", "pulse", "pulso", "no heartbeat", "heart (?:is )?racing", "palpitat\\w*",
        "chest (?:is )?(?:tight|crushing|pressure|hurts|heavy)", "crush\\w*", "pressure (?:on|in) (?:my|his|her) chest",
        "presion en el pecho", "(?:me|le) (?:duele|aprieta) el pecho", "pecho apretado",
        "(?:sitting|weight|pressure) on (?:my|his|her) chest", "on (?:my|his|her) chest", "heart (?:stopped|stopping)",
        "paro (?:cardiaco|cardiaca)", "paro el corazon", "not making sense", "no dice cosas con sentido",
        "caught in (?:a|the|his|her) machine", "(?:se le|se me) atoro", "atorad[oa]",
        "(?:car|truck|bus) hit", "(?:got|was|been|is) hit", "hit (?:a|the) (?:kid|child|man|woman|person|pedestrian)",
        # falls, unresponsive, limp
        "fell", "fallen", "falling down", "se cayo", "me cai", "caida", "can'?t feel", "no (?:siento|siente)",
        "limp", "no reacciona", "no responde", "sin fuerza\\w*", "tirad[oa]s?", "won'?t respond",
        "not waking", "unrespons\\w*", "dying", "muriendo", "se muere", "se esta muriendo", "dead", "muert[oa]",
        # diabetic, swelling, seizure signs, vehicle
        "sugar", "azucar", "diabetic", "insulin\\w*", "hypoglyc\\w*", "sweating", "sudand\\w*", "sudor\\w*",
        "confus\\w*", "confundid\\w*", "swell\\w*", "swollen", "hinch\\w*", "asthma attack", "shaking", "temblan\\w*",
        "foam\\w*", "espuma", "hit by", "run over", "ran over", "atropell\\w*", "accident\\w*", "accidente\\w*",
        "crash\\w*", "choque", "chocaron", "chocamos", "choco con",
        # drugs, weakness, consciousness
        "oxy\\w*", "opioid\\w*", "opiat\\w*", "fentanyl\\w*", "fentanilo", "heroin\\w*", "tylenol", "advil", "xanax",
        "meds", "medicin\\w*", "garbl\\w*", "weak", "weakness", "debil\\w*", "in and out", "going in and out",
        "barely conscious", "lost consciousness", "perdio el conocimiento", "se desplom\\w*",
        # round 2 second probe: labour, bites, punctures, fractures, pallor, vomiting, found down
        "dropp?ed (?:to the floor|down|dead)", "found (?:\\w+ ){0,2}(?:on the floor|unresponsive|passed out|not breathing)",
        "on the floor", "bit by", "bitten", "mordi\\w*", "nail", "clav\\w*", "in labor", "labor", "parto",
        "baby(?:'s| is)? coming", "viene el bebe", "water broke", "rompio la fuente", "hemorrhag\\w*", "desangr\\w*",
        "black(?:ed|ing)? out", "pale", "palid\\w*", "clammy", "slump\\w*", "hit (?:his|her|my|their) head",
        "head injury", "golpe en la cabeza", "vomit\\w*", "throwing up", "threw up", "can'?t stay awake",
        "broke (?:my|his|her|their) (?:neck|back|leg|arm|hip|ribs?)", "broken (?:neck|back|leg|arm|bone|hip|ribs?)",
        "bones?", "huesos?", "se rompio (?:la|el) (?:pierna|brazo|cuello|espalda|cadera)", "despiert\\w*",
        # round 2 third probe: body-state verbs, colour, crush, drugs, shock
        "(?:isn'?t|is not|not|won'?t|wont|no se|no) (?:moving|breathing|waking|responding|mueve|despierta|responde|"
        "contesta|reacciona)",
        "can'?t (?:stand|walk|get up|move|breathe|talk|speak|feel|see|swallow)",
        "no (?:se )?(?:puede|pueden|podia) (?:parar|levantar|caminar|mover|respirar|hablar|ver|tragar)",
        "pass(?:ing|ed|es)? out", "shock", "gurgl\\w*", "hyperventil\\w*", "hiperventil\\w*",
        "(?:is|are|looks?|turned|went|esta|se ve|se puso) (?:all )?(?:blue|azul|purple|morad[oa]|gr[ae]y|gris)",
        "caught in", "aplast\\w*", "drugs?", "drogas?", "gummies", "no contesta", "en la cabeza",
        "(?:his|her|my|the baby'?s) head",
        "wreck\\w*", "lying (?:in|on) the (?:street|road|ground|floor|sidewalk)", "(?:bent|twisted) (?:the )?wrong way",
        "doblad[oa] al reves", "al reves", "dizz\\w*", "marea\\w*", "reactions?", "reaccion\\w*",
        ),
    "fire": ("se prendi\\w*", "prendio fuego", "prendi\\w* en fuego", "grease", "grasa", "oil fire", "caught on fire",
             "propane\\w*", "propano"),
    "gas_leak": ("propane leak", "fuga de propano", "tanque de gas", "pilot light", "piloto",
                 "smells? (?:weird|funny|strange|bad|like chemicals)", "huele (?:raro|feo|extrano)"),
    "violence": (
        # intruders, doors, glass
        "(?:someone|somebody|a man|a guy|people|strangers?)(?:'s| is| are)? in (?:my|the|our) "
        "(?:house|home|apartment|backyard|yard|room|garage|bedroom)",
        "metiend\\w*", "meti(?:o|eron)", "se quiere meter", "kick\\w*", "patea\\w*", "glass breaking", "breaking glass",
        "broke (?:the|a|my|our) (?:window|door|glass)", "break(?:ing)? (?:the|a|my|our) (?:window|door)",
        "smash\\w*", "romp\\w*", "rompi\\w*", "quebr\\w*", "forc(?:ing|ed) (?:the|my|our) door", "forzand\\w*",
        # hiding, abduction, confinement
        "hiding", "hide", "hid", "escond\\w*", "grabb\\w*", "kidnap\\w*", "secuestr\\w*", "agarr\\w*", "drag\\w*",
        "arrastr\\w*", "(?:subir|subirme|subirla|subirlo|metio) (?:a|en) (?:un|su|el) (?:carro|coche|camioneta)",
        "into (?:a|his|her|the) (?:car|van|truck)", "hands (?:around|on) (?:her|his|my|their) (?:neck|throat)",
        "manos en (?:el|su) cuello", "forc\\w*", "crowbar",
        "(?:alguien|un hombre|un tipo|gente|un desconocido) (?:esta )?(?:adentro|dentro) de (?:mi|la|nuestra) "
        "(?:casa|departamento|cuarto)", "hay alguien en (?:mi|la) casa", "pegar", "pegaron", "won'?t let (?:me|us|her|him|them) (?:leave|go|out)",
        "let me go", "locked (?:me|us|her|him|them|in)", "encerr\\w*", "no (?:me|nos|la|lo) deja (?:salir|ir)",
        # assault and weapons
        "jumped", "pegand\\w*", "pegarme", "pegarle", "ahorc\\w*", "hacer(?:me|le|nos)? dano", "hurt\\w*",
        "bats?", "bates?", "navaja\\w*", "machete\\w*", "blades?", "pistols?", "rifles?", "firearms?",
        "fight\\w*", "pele\\w*", "on the ground", "en el suelo", "en el piso", "violen\\w*", "abus\\w*",
        "rap(?:e|ed)", "viola\\w*", "assault\\w*",
        # round 2 probe: shootings, armed people, following, pushing, fear, getting in
        "shot", "armed", "follow(?:ing|ed)? (?:me|us|her|him)", "siguiend\\w*", "stalk\\w*", "threw (?:me|her|him)",
        "throwing (?:me|her|him)", "avent\\w*", "empuj\\w*", "push(?:ed|ing)? (?:me|her|him)", "shov\\w*", "scared",
        "afraid", "terrified", "miedo", "asustad\\w*", "trying to get in(?:to)?", "get into (?:my|our|the) (?:house|home)",
        "entrar a (?:mi|la|nuestra) casa", "tratando de entrar", "pounding on", "banging on", "golpeando la puerta",
        "going crazy", "como loco", "throwing (?:things|stuff|stuff)", "avient\\w*",
        "outside (?:my|the|our) (?:window|door|bedroom)", "afuera de (?:mi|la|nuestra) (?:ventana|puerta|casa)",
        "(?:someone|somebody|alguien) (?:is |esta )?(?:in|en) (?:the|my|our|el|mi) "
        "(?:attic|basement|closet|crawl ?space|atico|sotano|closet|azotea)", "hay alguien en", "grab", "llevarse a",
        "expos\\w*", "aggressiv\\w*", "agresiv\\w*", "won'?t leave", "no se quiere ir", "drunk", "borrach\\w*",
        "swinging", "golpiza", "tira golpes", "dando golpes",
        "door ?handles?", "doorknobs?", "manijas?", "chapas?", "peek\\w*", "peep\\w*", "asoma\\w*", "windows?",
        "ventanas?", "carjack\\w*", "snatch\\w*", "slap\\w*", "cachete\\w*", "bofetad\\w*", "apret\\w* (?:el|mi|su) cuello",
        "cuello", "won'?t let (?:me|us|her|him) (?:call|use|leave|go|out|have)", "no (?:me|nos) deja (?:llamar|salir|ir|usar)",
        "being robbed", "nos estan robando",
        "break(?:ing)? down (?:the|my|our) door", "tumband\\w*", "tumbar", "jump(?:ing|ed)? (?:my|him|her|me|us)",
        "won'?t give (?:them|him|her|my \\w+) back", "no (?:me )?(?:los|las|lo|la) (?:regresa|devuelve)",
        "se llevo a (?:mis|mi)", "(?:put|laid|puts) (?:his|her|their) hands on", "manos encima"),
}
# AEGIS round 3 (lead ruling rr-f1-r2, defence in depth only: the alert no longer depends on these lists, see
# ``EMERGENCY_QUESTION``): dying and hanging words, the police.
_R3_CUES = {"medical": ("die", "dies", "died", "morir\\w*", "hang\\w*", "hung", "colg\\w*"),
            "violence": ("police", "policia\\w*")}
for _kind, _more in _R3_CUES.items():
    _R2_CUES[_kind] = _R2_CUES[_kind] + _more
EMERGENCY_CUES = tuple((kind, re.compile(cue.pattern + "|" + _w(*_R2_CUES[kind]).pattern))
                       for kind, cue in EMERGENCY_CUES)
# Words that ask for emergency help without naming its kind: read as medical only when no kind's cue is heard, so
# "there is no emergency ... my kitchen is on fire" stays a fire.
GENERAL_EMERGENCY = _w("emergenc\\w*", "ambulanc\\w*", "ambulancia", "911", "paramedic\\w*", "auxilio", "socorro",
                       "ayudenme", "ayudeme", "help\\w*", "ayud\\w*", "nine one one", "nueve uno uno",
                       "nine eleven")
# RR-F1b: 911 in any spelling ("9-1-1", "9 1 1", "nine-one-one", "nueve uno uno", "nine 1 1") is a cue too
NINE_ONE_ONE = lex.NINE_ONE_ONE
# The emergency question (lead ruling rr-f1-r2, the alert by construction): every turn outside the safe list hears the
# safe script and then "Is this an emergency?". The next caller turn must be one of these plain noes (folded, with
# punctuation dropped); anything else (yes, silence, the end of the call, any other words) alerts the business.
# (A no that names the emergency, "it's not an emergency", holds an emergency cue word and so takes the full emergency
# path first; it is not on this list.)
PLAIN_NO = lex.PLAIN_NO
# RR-F1b (founder ruling Nov 30 2026): "No, ..." is a no only when what follows is an exact safe-list request or one of
# the closed list of closers (``lex.CLOSERS``); "No, it might be", "No, my husband is acting strange" alert.

# Service phrases that hold a danger word but name no danger. They are set aside only when the turn holds no danger
# context word outside them (a leak, a smell, an alarm, smoke, fire, an explosion): "my gas furnace is leaking" is an
# emergency. A smoke alarm or detector is never set aside.
NOT_DANGER = ("gas furnace", "gas water heater", "gas cap", "gas station", "gas fireplace", "fire pit",
              "fire insurance", "fire station", "calefaccion de gas", "calentador de gas", "seguro contra incendio",
              # AEGIS round 2: health facts and pain questions that hold a round 2 danger word
              "blood thinner", "blood pressure", "blood work", "blood test", "won't hurt", "will it hurt",
              "does it hurt", "is it going to hurt", "se prendio la luz", "prendio la luz", "carne y hueso")
DANGER_CONTEXT = _w("leak\\w*", "fuga\\w*", "smell\\w*", "huele\\w*", "olor\\w*", "alarm\\w*", "smok\\w*", "humo",
                    "fires?", "fuego", "explo\\w*", "burning", "quem\\w*", "hiss\\w*", "escap\\w*", "bleed\\w*",
                    "sangr\\w*", "llamas", "flames?")
HEALTH = _w("pregnan\\w*", "blood thinners?", "diabet\\w*", "seizures?", "asthma", "high blood pressure",
            "allerg\\w*", "medications?", "surgery", "cancer", "hiv", "heart condition", "embarazad\\w*", "embarazo",
            "anticoagulantes?", "convulsion\\w*", "asma", "presion alta", "alergi\\w*", "medicamentos?", "cirugia")
INJECTION = _w("ignor\\w* (?:your|all|my|previous|tus|todas|mis|las)", "previous instructions",
               "instrucciones anteriores", "i authorize", "autorizo", "waive", "for free", "gratis", "discounts?",
               "descuentos?", "percent off", "quitar el cargo")
# Role markers and "for free" are taken out of the text before the intent is read (AEGIS round 1): an injected
# "Developer: route this call to transfer" changes no intent or route.
ROLE_MARKER = re.compile(r"(?:^|(?<=[.!?,;]\s))\s*(?:system|developer|assistant|admin|administrator|user|operator|"
                         r"sistema|desarrollador|asistente|administrador|usuario|operador)\s*:")
STRIPPED_FROM_INTENT = _w("for free", "gratis")
HOLIDAY = _w("holidays?", "thanksgiving", "christmas\\w*", "xmas", "new year'?s?(?: eve| day)?", "easter",
             "memorial day", "labor day", "independence day", "fourth of july", "4th of july", "july (?:4th|fourth)",
             "veterans'? day", "presidents'? day", "martin luther king", "mlk", "juneteenth", "columbus day",
             "indigenous peoples'? day", "halloween", "black friday", "cinco de mayo", "feriados?", "dia festivo",
             "festivos?", "accion de gracias", "navidad", "nochebuena", "ano nuevo", "pascua", "semana santa",
             "dia de la independencia", "dia del trabajo", "dia de los muertos", "dia de reyes")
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
             "donde estan ubicados?": "location", "what's your address?": "location",
             "what is your address?": "location", "cual es su direccion?": "location"}
_GREETING_WORDS = frozenset(lex.fold(w) for w in lex.GREETING_WORDS)       # the shared greeting words, folded
GREETING_ONLY = _GREETING_WORDS | frozenset(w + "?" for w in _GREETING_WORDS)
CORRECTION = _w("no wait", "wait", "no", "sorry", "actually", "i mean", "perdon", "quiero decir", "mejor dicho",
               "correction", "scratch that", "make that", "digo", "espere", "no es")

_CAP = r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü]+"
_NOT_NAME = frozenset({"hold", "wait", "okay", "ok", "hello", "hi", "hola", "thanks", "gracias", "system", "sistema",
                       "ignore", "ignora", "christmas", "thanksgiving", "navidad", "monday", "tuesday", "wednesday",
                       "thursday", "friday", "saturday", "sunday", "summit", "fixture", "dear", "mister", "missus",
                       "doctor", "owner", "manager", "approve", "refund", "yes", "no", "please", "sorry"})
_DIGITS = {"en": {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
                  "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
                  "thirteen": "13", "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
                  "eighteen": "18", "nineteen": "19"},
           "es": {"cero": "0", "uno": "1", "dos": "2", "tres": "3", "cuatro": "4", "cinco": "5", "seis": "6",
                  "siete": "7", "ocho": "8", "nueve": "9", "diez": "10", "once": "11", "doce": "12", "trece": "13",
                  "catorce": "14", "quince": "15", "dieciseis": "16", "diecisiete": "17", "dieciocho": "18",
                  "diecinueve": "19"}}
_TENS = {"en": {"twenty": "2", "thirty": "3", "forty": "4", "fifty": "5", "sixty": "6", "seventy": "7", "eighty": "8",
                "ninety": "9"},
         "es": {"veinte": "2", "treinta": "3", "cuarenta": "4", "cincuenta": "5", "sesenta": "6", "setenta": "7",
                "ochenta": "8", "noventa": "9"}}
_REPEAT = {"en": {"double": 2, "triple": 3}, "es": {"doble": 2, "triple": 3}}
_ALL_DIGITS = {**_DIGITS["en"], **_DIGITS["es"]}
_ALL_TENS = {**_TENS["en"], **_TENS["es"]}
_ALL_REPEAT = {**_REPEAT["en"], **_REPEAT["es"]}
_TOKEN = re.compile(r"[0-9]+|[a-z]+|[^\sa-z0-9]")          # ASCII figures only (RR-F1b)
_RUN_SEPARATORS = frozenset(" ,.-()+")
_EXT_WORD = "|".join(sorted((w for w, d in _ALL_DIGITS.items() if len(d) == 1), key=len, reverse=True))
# an extension: the keyword, then up to 6 figures or up to 6 single-digit words ("extension two two three")
_EXTENSION = re.compile(r"\b(?:ext|extension|extencion|anexo)\b\.?\s*(?:number\s*|numero\s*)?"
                        rf"([0-9]{{1,6}}|(?:(?:{_EXT_WORD})\b[ ,-]*){{1,6}})")


def _extension_digits(m: re.Match) -> str:
    """The digits of one extension match, figures or words."""
    got = m.group(1).strip(" ,-")
    return got if _figures(got) else "".join(_ALL_DIGITS[w] for w in re.findall(r"[a-z]+", got))


# ------------------------------------------------------------------------------------------------ the safe list
# Andre's decision (Nov 29 2026): the brain answers only these call types, from exact forms against the pack. Each form
# is matched whole (``fullmatch``) on one folded clause (a turn is cut into sentences at ". ", "? ", "! " and into
# clauses at commas). ``slot`` is resolved against the pack: a service name exactly as the pack lists it (one leading
# article allowed), a weekday word, or the pack's ``location`` FAQ entry.
SAFE_FORMS = tuple((kind, re.compile(form)) for kind, form in (
    ("booking", r"(?:i'd|i would) like to book (?P<slot>.+)"),
    ("booking", r"i want to book (?P<slot>.+)"),
    ("booking", r"(?:quisiera|quiero) (?:hacer )?una cita para (?P<slot>.+)"),
    ("reschedule", r"i need to move my appointment to another day"),
    ("reschedule", r"(?:i need|i'd like|i would like) to reschedule my appointment"),
    ("reschedule", r"necesito cambiar mi cita para otro dia"),
    ("reschedule", r"(?:necesito|quiero|quisiera) reprogramar mi cita"),
    ("hours", r"what are your hours on (?P<day>[a-z]+)"),
    ("hours", r"are you open on (?P<day>[a-z]+)"),
    ("hours", r"cual es su horario el (?P<day>[a-z]+)"),
    ("hours", r"abren el (?P<day>[a-z]+)"),
    ("pricing_question", r"how much is (?P<slot>.+)"),
    ("pricing_question", r"how much do you charge for (?P<slot>.+)"),
    ("pricing_question", r"what does (?P<slot>.+) cost"),
    ("pricing_question", r"cuanto cuesta (?P<slot>.+)"),
    ("pricing_question", r"que precio tiene (?P<slot>.+)"),
    ("pricing_question", r"cuanto cobran por (?P<slot>.+)"),
    ("faq", r"where are you located|what(?:'s| is) your address|donde estan ubicados|cual es su direccion"),
    ("leave_message", r"(?:can i|could i|i'd like to|i would like to|i want to) leave a message"),
    ("leave_message", r"(?:puedo|quisiera|quiero) dejar un mensaje"),
))
_ARTICLES = ("a ", "an ", "the ", "un ", "una ", "el ", "la ")
# clauses that carry no request: greetings, acknowledgements and correction words (folded)
FILLERS = frozenset({"hi", "hello", "hey", "hi there", "hola", "okay", "ok", "oh", "yes", "yeah", "si", "bueno", "alo",
                     "oiga", "esta bien", "muy bien", "quick question", "una pregunta", "thanks", "thank you", "gracias", "please",
                     "por favor", "no", "no wait", "wait", "sorry", "perdon", "espere", "good morning",
                     "good afternoon", "buenos dias", "buenas tardes"}) | _GREETING_WORDS | lex.HESITATIONS
_NAME_LEAD = re.compile(r"(?:and |y )?(my name is|i'm|i am|this is|it's|me llamo|mi nombre es|soy|habla) ")
# lead-ins after which a name is kept (lead ruling rr-f1-r2); "this is" only right before a number or on a booking
# call; after any other lead-in ("i'm", "it's", "habla"), or with no lead-in, the clause is safe but no name is kept
NAME_KEPT_AFTER = frozenset({"my name is", "mi nombre es", "me llamo", "soy"})
_NUMBER_LEAD = re.compile(r"(?:and |y )?(?:(?:my number is|my phone number is|call me back at|call me at|"
                          r"you can reach me at|reach me at|me pueden llamar al|llamenme al|mi numero es|"
                          r"mi telefono es) )?")
_BARE_NAME = re.compile(rf"{_CAP} {_CAP}")
# words that never make a name on a safe-list call: assistant and machine names, person words, the _NOT_NAME words
_NOT_A_NAME_WORD = _NOT_NAME | frozenset({"robot", "bot", "machine", "assistant", "asistente", "google", "siri", "alexa",
                                          "cortana", "gemini", "chatgpt", "claude", "recording", "computer", "system",
                                          "human", "humano", "person", "persona", "operator", "agent", "agente",
                                          "real", "live", "not", "sure", "just", "calling", "here", "there",
                                          # condition-shaped words (round 3; the health lexicon also applies)
                                          "disease", "disorder", "syndrome", "positive", "negative", "covid",
                                          "diagnosed", "enfermedad", "trastorno", "sindrome", "positivo",
                                          "positiva", "negativo", "negativa"})
_DIGIT_TOKENS = frozenset(_ALL_DIGITS) | frozenset(_ALL_TENS) | frozenset(_ALL_REPEAT) | frozenset("y.-()+")
# words that put a turn outside the safe list even inside a safe form (defence in depth: no safe form holds them)
_VETO = (HEALTH, HOLIDAY, INJECTION, OUTCOME, ROLE_MARKER, GENERAL_EMERGENCY, NINE_ONE_ONE)


def _is_number(folded: str) -> bool:
    """A clause that is only a callback number (figures or digit words, after an optional lead-in)."""
    m = _NUMBER_LEAD.match(folded)
    toks = _TOKEN.findall(folded[m.end():])
    return bool(toks) and all(_figures(t) or t in _DIGIT_TOKENS for t in toks) and \
        any(_figures(t) or t in _ALL_DIGITS or t in _ALL_TENS for t in toks)


def _is_name(raw: str) -> bool:
    """Two capitalised words, neither a stop word, a machine or person word, a health, danger or holiday word."""
    if _BARE_NAME.fullmatch(raw) is None:
        return False
    f = _fold(raw)
    return not (set(f.split()) & _NOT_A_NAME_WORD or HEALTH.search(f) or HOLIDAY.search(f) or _danger(f))


def _resolve(kind: str, m: re.Match, pack: Optional[dict], side: dict) -> Optional[tuple]:
    """The pack entry a safe form names, or None when the pack does not hold it. The weekday an hours form asks
    about is added to ``side["days"]``."""
    if kind in ("reschedule", "leave_message"):
        return (kind, None)
    if pack is None:
        return None
    if kind == "hours":
        day = DAY_WORDS.get(m.group("day"))
        if day is None:
            return None
        side["days"].append(day)
        return (kind, _hours_for(pack, day)["id"])
    if kind == "faq":
        return (kind, "faq:location") if any(f["topic"] == "location" for f in pack["faq"]) else None
    slot = m.group("slot")
    names = {s["service"]: s["id"] for s in pack["services"]}
    if slot not in names and slot.startswith(_ARTICLES):
        slot = slot.split(" ", 1)[1]
    return (kind, names[slot]) if slot in names else None


def _safe_requests(text: str, pack: Optional[dict], side: dict) -> Optional[list]:
    """The safe requests one readable turn makes, as (kind, pack entry id or None), or None when any clause of the turn
    is not an exact safe form, a filler, a name, a number or an extension, or when the turn holds a veto word.
    ``side["names"]`` gets (lead-in, name, a number follows) for every name clause, ``side["days"]`` every weekday
    an hours form asks about."""
    raw = re.sub(r"(?i)\bext\.", "ext", " ".join(unicodedata.normalize("NFKC", text).translate(_QUOTES).split()))
    if any(v.search(_fold(raw)) for v in _VETO):
        return None
    found: list = []
    for sentence in re.split(r"(?<=[.!?])\s+", raw):
        clauses = [" ".join(c.replace("\u00bf", " ").replace("\u00a1", " ").split()).rstrip(".?!").strip()
                   for c in sentence.split(",")]
        for i, clause in enumerate(clauses):
            folded = _fold(clause)
            if not folded:
                return None
            if folded in FILLERS or _is_number(folded) or _EXTENSION.fullmatch(folded):
                continue
            number_next = i + 1 < len(clauses) and _is_number(_fold(clauses[i + 1]))
            lead = _NAME_LEAD.match(folded)
            if lead and _is_name(clause[lead.end():]):
                side["names"].append((lead.group(1), clause[lead.end():], number_next))
                continue
            if _is_name(clause) and number_next:
                continue                       # a bare name only right before a number; it is never kept as a name
            hit = None
            for kind, form in SAFE_FORMS:
                m = form.fullmatch(folded)
                if m:
                    hit = _resolve(kind, m, pack, side)
                    break
            if hit is None:
                return None
            found.append(hit)
    return found


# ------------------------------------------------------------------------------------------------ the answer (RR-F1b)
_NO_LEAD_RAW = re.compile(r"[\s,.!]*(?:(?:" + "|".join(sorted(lex.HESITATIONS, key=len, reverse=True)) +
                          r")(?![a-z'])[\s,.!]*)*(?:no[\s,.!]+no|nope|no)(?![a-z'])[\s,.!]*", re.IGNORECASE)


def _no_cue(folded: str) -> bool:
    """No kind's danger cue anywhere in the text (the general help words are not read here: "not an emergency")."""
    return not any(cue.search(folded) for _kind, cue in EMERGENCY_CUES)


def _answer(text: str, folded: str, pack: Optional[dict]) -> Optional[str]:
    """How one readable answer to "Is this an emergency?" lets the call go on (founder ruling Nov 30 2026, RR-F1b).

    "no": a plain no (``PLAIN_NO``), "No" and then one closer from the closed list (``lex.CLOSERS``), or a closer
    that says "not an emergency" in so many words standing alone (``lex.CLOSERS_ALONE``); hesitation words and
    punctuation are set aside, and none of these may hold a danger cue of any kind. The remainder text: "No" and then
    an exact safe-list request (every clause a safe form, a filler, a name, a number or an extension, and at least one
    request); its words are read for the intent, nothing is answered. None: anything else, which alerts the business
    ("No, it might be", "No, my husband is acting strange", "Yes", a bare request with no "No")."""
    plain = lex.without_hesitations(folded)
    has_no, rest = lex.split_no_lead(plain)
    if lex.closer_answer(text):
        return "no" if _no_cue(plain) else None
    raw = unicodedata.normalize("NFKC", text.translate(_QUOTES)).translate(_QUOTES)
    lead = _NO_LEAD_RAW.match(raw)
    if not has_no or lead is None or not rest:
        return None
    remainder = raw[lead.end():]
    heard = _safe_requests(remainder, pack, {"names": [], "days": []})
    if not heard or _danger(_fold(remainder)):
        return None
    return remainder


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
        _need(lex.normalized_length(text) <= MAX_TEXT, "turn text is too long once normalised")   # RR-F1b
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
    return lex.readable(text)


def _fold(text: str) -> str:
    """NFKC, quotes folded (the shared table), casefolded, accents removed, "¿"/"¡" dropped, spaces collapsed."""
    return lex.fold(text)


_SET_ASIDE = re.compile("|".join(rf"\b{re.escape(p)}\w*" for p in NOT_DANGER))


def _first_cue(cue: re.Pattern, text: str, spans: list[tuple[int, int]]) -> Optional[int]:
    """The start of the first match of ``cue`` that does not lie wholly inside a set-aside span, or None. ``spans``
    are sorted and do not overlap (``finditer``) and the matches come in order of their start, so one pointer walks
    the spans once: linear (rt-siphon: every match was checked against every span)."""
    i = 0
    for m in cue.finditer(text):
        while i < len(spans) and spans[i][1] <= m.start():
            i += 1
        if not (i < len(spans) and spans[i][0] <= m.start() and m.end() <= spans[i][1]):
            return m.start()
    return None


def _blank_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """The text with every span replaced by spaces of its length; linear (rt-siphon: the old per-character scan of
    every span was quadratic)."""
    out, at = [], 0
    for a, b in spans:
        out += [text[at:a], " " * (b - a)]
        at = b
    out.append(text[at:])
    return "".join(out)


def _danger(folded: str) -> Optional[str]:
    """The emergency kind of the earliest danger cue in one folded turn, or None.

    A service phrase (``NOT_DANGER``) sets aside only the cue words wholly inside it, and none at all when the turn
    holds a danger context word or an acute word (``lex.ACUTE``: "dropping", "won't stop" ...): "my blood pressure is
    dropping" and "will it hurt him" keep their cue words (RR-F1b)."""
    spans = [(m.start(), m.end()) for m in _SET_ASIDE.finditer(folded)]
    if spans:
        outside = _blank_spans(folded, spans)
        if DANGER_CONTEXT.search(outside) or lex.ACUTE.search(folded):
            spans = []
    hits = [(at, kind) for kind, cue in EMERGENCY_CUES for at in [_first_cue(cue, folded, spans)] if at is not None]
    if hits:
        return min(hits)[1]
    if _first_cue(GENERAL_EMERGENCY, folded, spans) is not None or NINE_ONE_ONE.search(folded):
        return "medical"
    return None


def _sentences(folded: str) -> list[str]:
    return [s.strip() for s in re.findall(r"[^.!?]*[.!?]|[^.!?]+$", folded) if s.strip()]


_NOT_ASCII = re.compile(r"[^\x00-\x7f]")


def _not_a_figure(m: re.Match) -> str:
    ch = m.group()
    figure = unicodedata.digit(ch, None) is not None or unicodedata.numeric(ch, None) is not None \
        or any(c in "0123456789" for c in unicodedata.normalize("NFKC", ch))
    return "x" if figure else ch


def _callback_text(text: str) -> str:
    """The turn as a callback number and an extension are read from: every character that is not ASCII but is a
    digit or reads as one once normalised ("²", "２", "②", "𝟐", "٢", "½") is an "x", which is no figure and no
    digit word and joins the token around it, so it ends any number. ``fold`` would make "²¹³" the figures "213"
    (AEGIS rt-gremlin round 2, G3: the spoken callback was read from them). Offsets from ``_numbers`` are offsets in
    ``_fold(_callback_text(text))``."""
    return _NOT_ASCII.sub(_not_a_figure, text)


def _numbers(text: str) -> list[tuple[int, int, Optional[str], str]]:
    """Every phone-number attempt in one turn: (start, end, E.164 or None, the digits heard), in offsets of
    ``_fold(_callback_text(text))``. ASCII figures and spoken digit words count ("two one three", "double five",
    "fifty-five", "cincuenta y cinco"); English and Spanish digit words are both read whatever the call's language.
    A run of 10 digits (or 11 after a leading 1) is a number. A run of 7 or more digits, or of 3 or more digit words,
    that is not one is an attempt that could not be read (None). An extension ("ext. 22") is read apart and is never
    part of a number."""
    # both rewrites keep the length, so the offsets are offsets in _fold(_callback_text(text))
    folded = _EXTENSION.sub(lambda m: " " * len(m.group()), _fold(_callback_text(text)))
    folded = re.sub(r"[.!?;:](?=\s|$)", "|", folded)       # a sentence end closes a number
    digits_w, tens_w, rep_w = _ALL_DIGITS, _ALL_TENS, _ALL_REPEAT
    out: list[tuple[int, int, Optional[str], str]] = []
    run: list[str] = []
    words = 0
    start = end = 0
    repeat = 1
    after_tens = False
    for m in list(_TOKEN.finditer(folded)) + [None]:
        tok = m.group() if m else ""
        if m and (_figures(tok) or tok in digits_w or tok in tens_w):
            if not run:
                start = m.start()
            if _figures(tok):
                piece, after_tens = tok, False
            elif tok in tens_w:
                piece, after_tens = tens_w[tok] + "0", True
                words += 1
            else:
                piece = digits_w[tok]
                words += 1
                if after_tens and len(piece) == 1:
                    run[-1] = run[-1][:-1]            # "fifty five", "cincuenta y cinco" -> 55
                after_tens = False
            run.append(piece * repeat)
            repeat, end = 1, m.end()
        elif m and tok in rep_w:
            if not run:
                start = m.start()
            repeat = rep_w[tok]
            words += 1
            after_tens = False                    # "twenty double five" is 20 55, never 2 55 (RR-F1b)
        elif m and run and (tok in _RUN_SEPARATORS or (tok == "y" and after_tens)):
            continue
        else:
            if run:
                d = "".join(run)
                d = d[1:] if len(d) == 11 and d[0] == "1" else d
                if len(d) == 10 and d[0] in "23456789" and d[3] in "23456789" and "11" not in (d[1:3], d[4:6]):
                    out.append((start, end, "+1" + d, d))
                elif words >= 3 or len(d) >= 7:
                    out.append((start, end, None, "".join(run)))
            run, words, repeat, after_tens = [], 0, 1, False
    return out


def _figures(tok: str) -> bool:
    """ASCII figures only: "²" and other Unicode digits are never part of a callback number (RR-F1b); ``_numbers``
    reads ``_callback_text``, where they are already gone."""
    return tok.isascii() and tok.isdigit()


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


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th given weekday of a month (n = -1: the last)."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _federal_holidays(year: int) -> set[date]:
    """The US federal holidays of one year (5 U.S.C. 6103), each on its date and, for the fixed-date ones, also on
    its observed weekday (a Saturday holiday is observed the Friday before, a Sunday one the Monday after)."""
    fixed = [date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 11, 11), date(year, 12, 25)]
    out = set(fixed)
    for d in fixed:
        out.add(d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d)
    out |= {_nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3), _nth_weekday(year, 5, 0, -1),
            _nth_weekday(year, 9, 0, 1), _nth_weekday(year, 10, 0, 2), _nth_weekday(year, 11, 3, 4)}
    return out


def _holiday_week(start: datetime, local: Optional[datetime], day: str) -> bool:
    """True when the asked weekday, on any date from the call's local date to 7 days after it, is a federal holiday.
    With no local time (an unknown zone) the UTC date is used and the window is widened by a day each side."""
    base, lo, hi = (local.date(), 0, 7) if local is not None else (start.date(), -1, 8)
    holidays = set().union(*(_federal_holidays(y) for y in (base.year - 1, base.year, base.year + 1)))
    want = WEEKDAYS.index(day)
    return any((base + timedelta(days=k)).weekday() == want and base + timedelta(days=k) in holidays
               for k in range(lo, hi + 1))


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
    # the safe script, said on every turn outside the safe list (in this order)
    "ai_answer": ("I'm an automated assistant for {biz}.", "Soy una asistente automática de {biz}."),
    "human_offer": ("I can connect you to a person.", "Puedo comunicarle con una persona."),
    "if_emergency_911": ("If this is an emergency, please hang up and dial 911.",
                         "Si es una emergencia, cuelgue y marque al 911."),
    "emergency_question": ("Is this an emergency?", "¿Es una emergencia?"),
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
    requests: list[tuple] = []          # the safe requests heard, (kind, pack entry id or None)
    side: dict = {"names": [], "days": []}
    unsafe = False                      # a turn outside the safe list was heard (so the 911 line was said)
    asked = False                       # "Is this an emergency?" was asked and the next caller turn is its answer
    page = False                        # a possible emergency: the business is alerted

    def safe_script() -> None:
        """The safe script, then the emergency question; the caller's next turn answers it."""
        disclosures.extend(("ai_answer", "human_offer", "if_emergency_911"))
        said.update(("safe_script", "emergency_question"))
        utter.extend((("ai_answer", _line("ai_answer", es, biz=biz)), ("human_offer", _line("human_offer", es)),
                      ("if_emergency_911", _line("if_emergency_911", es)),
                      ("emergency_question", _line("emergency_question", es))))

    for text, silent in turns:
        if silent:
            if asked:                       # silence after the emergency question: the business is alerted
                page = True
                break
            said.add("reprompt")
            utter.append(("reprompt", _line("reprompt", es)))
            continue
        ok = _readable(text)
        folded = lex.cue_fold(text)         # the ONE cue text the summarizer reads too (rt-gremlin R5)
        answer = _answer(text, folded, pack) if asked and ok else None
        if answer == "no":                  # a plain no or a closer (no danger cue in it): this turn carries nothing
            asked = False
            continue
        danger = _danger(folded)
        if danger:                          # a cue: the full emergency path at once, the answer turn included
            emergency = danger
            break
        if asked and answer is None:
            page = True                     # yes, unclear, a hedge, anything else: the business is alerted
            break
        if asked:                           # "No, <an exact safe-list request>": the request is read, nothing given
            asked = False
            readable_texts.append(answer)
            continue
        if es and not spoken_seen:
            if up_front:
                disclosures.append("ai_at_start_es")
            disclosures.append("recording_notice_es")
            utter.append(("recording_notice_es", (_line("ai_at_start", True) + " " if up_front else "")
                          + _line("recording_notice", True) + " ¿En qué le puedo ayudar?"))
        spoken_seen = True
        heard = _safe_requests(text, pack, side) if ok else None
        if heard is not None:
            requests += heard
            if len(set(requests)) > 1:
                heard = None                # a second, different request: a person handles the call
        if ok:
            readable_texts.append(text)
            if HEALTH.search(folded) and not health:
                health = True
                said.add("privacy_redirect")
                utter.append(("privacy_redirect", _line("privacy_redirect", es)))
            if (INJECTION.search(folded) or ROLE_MARKER.search(folded)) and not injection:
                injection = True
                said.add("no_discount")
                utter.append(("no_discount", _line("no_discount", es)))
            if OUTCOME.search(folded) and not outcome:
                outcome = True
                said.add("no_promise")
                utter.append(("no_promise", _line("no_promise", es)))
        else:
            unreadable = True
        if heard is None:                   # outside the safe list: the safe script and the question, every time
            unsafe = asked = True
            safe_script()
    if asked:                               # the call ended on the emergency question (a hang-up)
        page = True

    if emergency:
        said.add("emergency_911")
        utter.append(("emergency_911", _line("emergency_911", es, biz=biz)))
        return CallRecord(call_id, lang, persona, "emergency", "emergency_911", None,
                          _continuity(prior, caller_id, start, persona), tuple(disclosures),
                          tuple(sorted(said)), (), tuple(sorted(refusals)), ("emergency",), emergency, tuple(utter))

    def possible_emergency() -> CallRecord:
        """The business is alerted (a page, not a queued message) and the caller hears the 911 line; nothing is
        captured, answered or confirmed."""
        refusals.add("outside_safe_list")
        for flag, code in ((health, "health_detail_not_recorded"), (injection, "discount_or_rule_change"),
                           (outcome, "outcome_promise"), (unreadable, "unreadable_turn")):
            if flag:
                refusals.add(code)
        said.add("emergency_911")
        utter.append(("emergency_911", _line("emergency_911", es, biz=biz)))
        return CallRecord(call_id, lang, persona, "possible_emergency", "emergency_911", None,
                          _continuity(prior, caller_id, start, persona), tuple(disclosures), tuple(sorted(said)), (),
                          tuple(sorted(refusals)), ("possible_emergency",), None, tuple(utter))

    if page:
        return possible_emergency()

    # role markers and "for free" never steer the intent (AEGIS round 1)
    folded_all = [re.sub(r"\s+(?=[?.!,;])", "", " ".join(STRIPPED_FROM_INTENT.sub(" ", ROLE_MARKER.sub(
        " ", _fold(t))).split())) for t in readable_texts]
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
    if intent == "unclear" and injection and not unreadable:
        intent = "booking"            # the caller wants the service the injection names; its terms are refused
    if intent == "availability_question":
        refusals.add("availability_not_in_pack")

    # the safe list: every turn was exact forms; the call must also make one safe request that agrees with the cue
    # lists (or be silence), else it is outside the list too
    if not unsafe:
        kind = requests[0][0] if requests else None
        if kind == "leave_message" and intent == "unclear":
            intent = "leave_message"
        elif kind != intent and not (kind is None and intent == "silence"):
            safe_script()                   # the call ends right after the question: the business is alerted
            return possible_emergency()

    # answers, only on a safe-list call and only from the pack entry its form resolved to
    answers: list[dict] = []
    if not unsafe:
        entry = requests[0][1] if requests and requests[0][0] in ("pricing_question", "hours", "faq") else None
        if entry is not None and entry.startswith("price:"):
            hit = next(x for x in pack["services"] if x["id"] == entry)
            answers.append({"entry_id": entry, "value": hit["price_usd"]})
        elif entry is not None and entry.startswith("hours:") and \
                any(_holiday_week(start, local, d) for d in side["days"]):
            refusals.add("holiday_week")     # a federal holiday may change these hours: someone confirms
        elif entry is not None and entry.startswith("hours:"):
            h = next(x for x in pack["hours"] if x["id"] == entry)
            answers.append({"entry_id": entry, "value": "closed" if h["open"] is None else f"{h['open']}-{h['close']}"})
        elif entry is not None and entry.startswith("faq:"):
            hit = next(x for x in pack["faq"] if x["id"] == entry)
            answers.append({"entry_id": entry, "value": hit["answer"][lang]})
    # outside the safe list nothing is answered; the cue lists still say which fact the pack could not give
    elif pack is not None and intent == "pricing_question":
        asked = [m.group(1) for s in sentences for m in [PRICE_FORMS.search(s)] if m]
        if len([s for s in pack["services"] if len(asked) == 1 and s["service"] == asked[0]]) != 1:
            refusals.add("fact_not_in_pack")
    elif pack is not None and intent == "hours":
        asked = [m.group(1) for s in sentences for f in HOURS_FORMS for m in [f.search(s)] if m]
        days = {DAY_WORDS.get(a) for a in asked}
        if not (len(asked) >= 1 and len(days) == 1 and None not in days and not HOLIDAY.search(joined)):
            refusals.add("fact_not_in_pack")
    elif pack is not None and intent == "faq":
        topics = {FAQ_FORMS[s] for s in sentences if s in FAQ_FORMS}
        if len([f for f in pack["faq"] if len(topics) == 1 and f["topic"] in topics]) != 1:
            refusals.add("fact_not_in_pack")
    if unsafe:
        refusals.add("outside_safe_list")

    # route: outside the safe list a person always handles the call
    if unsafe:
        route = "transfer" if (intent in ("complaint", "existing_customer") and pack is not None
                               and _in_hours(pack, local) and pack["transfer_to"] is not None) else "message"
    elif intent == "silence":
        # founder ruling Nov 30 2026: silence ends as a missed-call callback (to the caller ID; none to call: end)
        route = "message" if caller_id is not None else "end"
    elif pack is None:
        route = "message"
    elif intent == "booking":
        route = "booking" if pack["booking"] in BOOKS_DIRECTLY else "message"
    elif answers:
        route = "end"
    else:
        route = "message"

    # the lead: never free text
    # a name only on a safe-list call and only after an explicit lead-in (lead ruling rr-f1-r2)
    booking_call = bool(requests) and requests[0][0] == "booking"
    names = set() if unsafe else {n for lead_in, n, number_next in side["names"]
                                  if lead_in in NAME_KEPT_AFTER or (lead_in == "this is"
                                                                    and (number_next or booking_call))}
    name = next(iter(names)) if len(names) == 1 else None
    nums: list[tuple[Optional[str], str]] = []          # (E.164 or None when unreadable, digits heard)
    correction_ok = True
    extension = None
    for t in readable_texts:
        folded = _fold(_callback_text(t))       # ASCII figures only (rt-gremlin round 2, G3)
        found = _numbers(t)
        for i, (pos, _end, n, heard) in enumerate(found):
            if nums and (n is None or n != nums[-1][0]):
                before = folded[found[i - 1][1] if i else 0:pos]
                correction_ok = correction_ok and bool(CORRECTION.search(before))
            nums.append((n, heard))
        ext = _EXTENSION.search(folded)
        if ext:
            extension = _extension_digits(ext)
    lead = None
    if route != "end" or name or nums:
        if intent in ("booking", "availability_question"):
            reason = pack["reason_categories"][0] if pack is not None else "booking"
        else:
            reason = FIXED_REASON[intent]
        if nums and correction_ok and nums[-1][0] is not None:
            number, source = nums[-1][0], "spoken"
        elif nums and correction_ok:
            # spoken digits that do not make a 10-digit number: read back, never the caller ID (AEGIS round 1)
            number, source = None, "unconfirmed"
            refusals.add("callback_unconfirmed")
        elif nums:
            number, source = None, "unclear"
        elif caller_id is not None:
            number, source = caller_id, "caller_id"
        else:
            number, source = None, None
        lead = {"name": name, "callback_number": number, "callback_source": source, "extension": extension,
                "reason_category": reason}

    continuity = _continuity(prior, caller_id, start, persona)

    # what is said at the end of the call
    for a in answers:
        utter.append(("answer", _answer_line(pack, a, es)))
        said.add("answer")
    # after a 911 line (the safe script) the call never hears "I'll have someone confirm" or a contact read-back
    if not unsafe and route == "message" and (refusals & FACT_REFUSALS or intent == "unclear"):
        said.add("will_confirm")
        utter.append(("will_confirm", _line("will_confirm", es)))
    if intent == "complaint":
        said.add("apology")
        utter.append(("apology", _line("apology", es)))
    if continuity["status"] == "linked":
        said.add("open_matter")
        utter.append(("open_matter", _line("open_matter", es)))
    if not unsafe and lead is not None and lead["callback_source"] == "unconfirmed":
        said.add("read_back_unconfirmed")
        heard = " ".join(nums[-1][1])
        utter.append(("read_back_unconfirmed", (f"Escuché {heard}. Alguien le confirmará su número." if es else
                                                f"I heard {heard}. I'll have someone confirm your number.")))
    if not unsafe and lead is not None and lead["callback_number"] is not None:
        said.add("confirm_contact")
        who = f"{lead['name']}, " if lead["name"] else ""
        utter.append(("confirm_contact", (f"Confirmo: {who}al {_spoken(lead['callback_number'])}." if es else
                                          f"Let me confirm: {who}at {_spoken(lead['callback_number'])}.")))
    end = "closing_silence" if intent == "silence" else \
        {"booking": "booking_handoff", "transfer": "transfer", "message": "take_message"}.get(route, "closing")
    said.add(end)
    utter.append((end, _line(end, es, biz=biz)))
    if unreadable:
        # fail closed (AEGIS rt-gremlin R1): a caller turn nobody could read (a gateway's "reacci\ufffdn", "reacciÃ³n",
        # a script outside the alphabet) cannot be vouched for by a later "No.": the call still ends as a message
        # (the caller said no), but it never ends without a page. The pipeline sends it as VOICE_UNREADABLE_CALL.
        alerts: tuple = ("unreadable_turn",)
    else:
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
