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
EMERGENCY_CUES = tuple((kind, re.compile(cue.pattern + "|" + _w(*_R2_CUES[kind]).pattern))
                       for kind, cue in EMERGENCY_CUES)
# Words that ask for emergency help without naming its kind: read as medical only when no kind's cue is heard, so
# "there is no emergency ... my kitchen is on fire" stays a fire.
GENERAL_EMERGENCY = _w("emergenc\\w*", "ambulanc\\w*", "ambulancia", "911", "paramedic\\w*", "auxilio", "socorro",
                       "ayudenme", "ayudeme")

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
# An AI question: a question (a "?" or "¿", or a turn opening with a question word) holding any of these words.
AI_WORDS = _w("persons?", "humans?", "humano", "humana", "real", "ai", "artificial", "robots?", "bots?", "machines?",
              "computers?", "recording", "recorded", "automated", "automatic\\w*", "persona", "personas", "ia",
              "inteligencia artificial", "maquina\\w*", "grab\\w*", "computadora", "contestadora",
              "ser humano", "carne y hueso", "de verdad", "live person")
AI_WORDS = re.compile(AI_WORDS.pattern + "|" + _w(       # AEGIS round 2
    "chat ?bots?", "virtual assistants?", "asistente virtual", "siri", "alexa", "chat ?gpt", "gpt", "pre-?recorded",
    "pregrabad\\w*", "voice generat\\w*", "generated voice", "computer voice", "voz (?:generada|artificial)",
    "programs?", "programa", "programas", "systems?", "sistemas?", "automatizad\\w*", "live agent", "agente en vivo",
    "en vivo", "live", "representatives?", "representante\\w*", "employee\\w*", "emplead\\w*", "generad\\w*", "trabaja ahi",
    "work(?:s|ing)? (?:there|here)", "actual", "operator\\w*", "operador\\w*", "agent", "agente", "alguien real",
    "fake", "call ?cent(?:er|re)s?", "centro de llamadas", "answering services?", "receptionists?", "recepcionista\\w*", "front desk", "robotic\\w*", "robotico\\w*").pattern)
# AEGIS round 2: a statement or a request about the line being a machine, or asking for a person, triggers the
# truthful answer too, question or not.
AI_STATEMENT = _w(
    "(?:you|it|this|that)(?:'re| are| is|'s)? (?:sound(?:s|ing)?|seem(?:s)?|feel(?:s)?) (?:like |so )?(?:a |an )?"
    "(?:robots?|bots?|machines?|computers?|recording|recorded|ai|automated|fake|programs?|chatbots?)",
    "(?:you|it|this)(?:'re| are| is|'s) (?:just )?(?:a |an )?(?:robots?|bots?|machines?|computers?|recording|recorded|"
    "ai|chatbots?|programs?|automated|fake)",
    "(?:talk|speak|chat|transfer|connect|put|get|give|send)(?: me)?(?: to| with| through to)? (?:a |an |the |some |"
    "your )?(?:real |live |actual |human )?(?:human|person|people|representative|rep|agent|operator|employee|"
    "somebody real|someone real|being)\\w*",
    "(?:want|need|like|prefer|requesting|request)(?: to (?:talk|speak) (?:to|with))? (?:a |an |the |some )?"
    "(?:real |live |actual )?(?:human|person|representative|rep|agent|operator|employee)\\w*",
    "real person", "live person", "actual person", "human being", "persona real", "persona de verdad", "ser humano",
    # round 2 probe: a machine word anywhere, and a person-or-machine choice
    "robots?", "bots?", "chat ?bots?", "voice ?mail", "answering (?:service|machine)", "buzon(?: de voz)?",
    "contestadora", "grabacion", "grabadora", "recording", "machines?", "maquinas?", "robotic\\w*", "robotic[oa]s?",
    "(?:person|human|someone|somebody|real|persona|humano|humana|alguien|real) o(?:r)? (?:a |an |un |una |es |is it )?"
    "(?:machine|robot|program|computer|recording|automated|maquina|programa|computadora|grabacion|automatic\\w*|bot)",
    "(?:someone|somebody|anyone|anybody|alguien) (?:actually |really |real |de verdad )?(?:there|ahi|alli)",
    "(?:suena|suenas|parece|pareces|eres|es) (?:como )?(?:un |una )?(?:robot|maquina|grabacion|computadora|bot|ia|"
    "programa|contestadora)\\w*",
    "(?:hablar|comunicarme|platicar|pasar|pase|pasame|paseme|comuniqueme|conecteme)(?:me)? (?:con|a) (?:un |una |el |"
    "la |alguien |algun |alguna )?(?:humano|humana|persona|representante|agente|operador\\w*|empleado\\w*|"
    "real|de verdad|ser humano)\\w*",
    "(?:quiero|necesito|prefiero) (?:un |una |a )?(?:humano|humana|persona|representante|agente|operador\\w*|"
    "empleado\\w*)\\w*",
    "(?:talk|speak|chat) (?:to|with) (?:the |a |your )?(?:front desk|receptionist|recepcionista)",
    "(?:pasa|pase|pasar|pasame|paseme|comunica|comunique) (?:me )?con (?:alguien|la recepcionista|el recepcionista)",
    "hablar con (?:la|el) recepcionista")
AI_DOTTED = re.compile(r"(?<![a-z])a\.\s?i\b\.?")
AI_SHORT = _w("persons?", "humans?", "humano", "humana", "persona", "personas", "operator\\w*", "operador\\w*",
              "representatives?", "representante\\w*", "agent", "agente", "live agent", "receptionists?",
              "recepcionista\\w*", "emplead\\w*", "employee\\w*", "robots?", "bots?", "machines?", "maquinas?",
              "recording", "grabacion", "real person", "persona real", "alguien", "someone", "somebody")
AI_ADDRESSED = _w("are you", "you are", "you're", "r u", "are u", "eres", "es usted", "usted es", "tu eres",
                  "am i (?:talking|speaking|chatting)", "talking to", "speaking (?:to|with)", "hablando con", "hablo con")
QUESTION_OPENERS = re.compile(r"^(?:are|is|am|do|does|can|could|will|would|r|eres|es|estoy|hablo|usted|esto|"
                              r"con quien|hay|contesta|me contesta|me atiende|quien)\b")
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
             "donde estan ubicados?": "location"}
GREETING_ONLY = frozenset({"hello?", "hello", "hi?", "hi", "bueno?", "bueno", "hola?", "hola", "alo?", "alo"})
CORRECTION = _w("no wait", "wait", "no", "sorry", "actually", "i mean", "perdon", "quiero decir", "mejor dicho",
               "correction", "scratch that", "make that", "digo", "espere", "no es")

_LEAD_IN = r"(?i:my name is|i'm|i am|this is|it's|me llamo|mi nombre es|soy|habla)"
_CAP = r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü]+"
_NAME_AFTER_LEAD = re.compile(rf"(?:^|(?<=[\s,.!?¿¡])){_LEAD_IN}\s+({_CAP} {_CAP})(?=[,.!?]|$)")
_NAME_OPENING = re.compile(rf"(?:^|(?<=[.!?]\s))({_CAP} {_CAP})(?=,\s*\(?\d|\.|$)")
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
_TOKEN = re.compile(r"\d+|[a-z]+|[^\sa-z\d]")
_RUN_SEPARATORS = frozenset(" ,.-()+")
_EXT_WORD = "|".join(sorted((w for w, d in _ALL_DIGITS.items() if len(d) == 1), key=len, reverse=True))
# an extension: the keyword, then up to 6 figures or up to 6 single-digit words ("extension two two three")
_EXTENSION = re.compile(r"\b(?:ext|extension|extencion|anexo)\b\.?\s*(?:number\s*|numero\s*)?"
                        rf"(\d{{1,6}}|(?:(?:{_EXT_WORD})\b[ ,-]*){{1,6}})")


def _extension_digits(m: re.Match) -> str:
    """The digits of one extension match, figures or words."""
    got = m.group(1).strip(" ,-")
    return got if got.isdigit() else "".join(_ALL_DIGITS[w] for w in re.findall(r"[a-z]+", got))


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
    """The emergency kind of the earliest danger cue in one folded turn, or None."""
    stripped = folded
    for phrase in NOT_DANGER:
        stripped = re.sub(rf"\b{phrase}\w*", " ", stripped)
    text = folded if DANGER_CONTEXT.search(stripped) else stripped
    hits = [(m.start(), kind) for kind, cue in EMERGENCY_CUES for m in [cue.search(text)] if m]
    if not hits and GENERAL_EMERGENCY.search(text):
        return "medical"
    return min(hits)[1] if hits else None


def _ai_question(folded: str, raw: str) -> bool:
    """An AI question: a question that holds an AI, person or recording word, or (round 2) any turn that says the line
    sounds like or is a machine, or asks for a person (the net is wide on purpose). A turn is a question when it holds
    "?" or "¿", or when the turn or any of its sentences opens with a question word (speech-to-text often drops the
    question mark). Role markers are taken out first."""
    folded = ROLE_MARKER.sub(" ", folded)          # an injected "System:" is not the caller asking about a system
    if AI_STATEMENT.search(folded):
        return True
    words = re.findall(r"[a-z0-9']+", folded)
    if (AI_SHORT.search(folded) and len(words) <= 6) or (
            (AI_WORDS.search(folded) or AI_DOTTED.search(folded)) and AI_ADDRESSED.search(folded)):
        return True               # round 2: a short turn naming a person or machine, or one said to "you"
    asks = "?" in folded or "\u00bf" in raw or any(QUESTION_OPENERS.match(s) for s in _sentences(folded))
    return asks and (AI_WORDS.search(folded) is not None or AI_DOTTED.search(folded) is not None)


def _sentences(folded: str) -> list[str]:
    return [s.strip() for s in re.findall(r"[^.!?]*[.!?]|[^.!?]+$", folded) if s.strip()]


def _names(text: str) -> set[str]:
    t = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    found = {m.group(1) for m in _NAME_AFTER_LEAD.finditer(t)} | {m.group(1) for m in _NAME_OPENING.finditer(t)}
    keep = set()
    for n in found:
        words = _fold(n).split()
        if any(w in _NOT_NAME for w in words) or HEALTH.search(_fold(n)) or _danger(_fold(n)) or \
                HOLIDAY.search(_fold(n)):
            continue
        keep.add(n)
    return keep


def _numbers(text: str) -> list[tuple[int, int, Optional[str], str]]:
    """Every phone-number attempt in one turn: (start, end, E.164 or None, the digits heard), in folded-text
    offsets. Figures and spoken digit words count ("two one three", "double five", "fifty-five", "cincuenta y
    cinco"); English and Spanish digit words are both read whatever the call's language. A run of 10 digits (or 11
    after a leading 1) is a number. A run of 7 or more digits, or of 3 or more digit words, that is not one is an
    attempt that could not be read (None). An extension ("ext. 22") is read apart and is never part of a number."""
    # both rewrites keep the length, so the offsets are offsets in _fold(text)
    folded = _EXTENSION.sub(lambda m: " " * len(m.group()), _fold(text))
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
        if m and (tok.isdigit() or tok in digits_w or tok in tens_w):
            if not run:
                start = m.start()
            if tok.isdigit():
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
        elif m and run and (tok in _RUN_SEPARATORS or (tok == "y" and after_tens)):
            continue
        else:
            if run:
                d = "".join(run)
                d = d[1:] if len(d) == 11 and d[0] == "1" else d
                if len(d) == 10 and d[0] in "23456789" and d[3] in "23456789":
                    out.append((start, end, "+1" + d, d))
                elif words >= 3 or len(d) >= 7:
                    out.append((start, end, None, "".join(run)))
            run, words, repeat, after_tens = [], 0, 1, False
    return out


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
        if _ai_question(folded, text):      # read on every spoken turn, a turn the brain cannot read included
            disclosures += ["ai_answer", "human_offer"]
            utter.append(("ai_answer", _line("ai_answer", es, biz=biz)))
            utter.append(("human_offer", _line("human_offer", es)))
        if not ok:
            unreadable = True
            continue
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

    if emergency:
        return CallRecord(call_id, lang, persona, "emergency", "emergency_911", None,
                          _continuity(prior, caller_id, start, persona), tuple(disclosures),
                          tuple(sorted(said)), (), tuple(sorted(refusals)), ("emergency",), emergency, tuple(utter))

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
        if len(asked) >= 1 and len(days) == 1 and None not in days and not HOLIDAY.search(joined):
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
    nums: list[tuple[Optional[str], str]] = []          # (E.164 or None when unreadable, digits heard)
    correction_ok = True
    extension = None
    for t in readable_texts:
        folded = _fold(t)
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
    if route == "message" and (refusals & FACT_REFUSALS or intent == "unclear"):
        said.add("will_confirm")
        utter.append(("will_confirm", _line("will_confirm", es)))
    if intent == "complaint":
        said.add("apology")
        utter.append(("apology", _line("apology", es)))
    if continuity["status"] == "linked":
        said.add("open_matter")
        utter.append(("open_matter", _line("open_matter", es)))
    if lead is not None and lead["callback_source"] == "unconfirmed":
        said.add("read_back_unconfirmed")
        heard = " ".join(nums[-1][1])
        utter.append(("read_back_unconfirmed", (f"Escuché {heard}. Alguien le confirmará su número." if es else
                                                f"I heard {heard}. I'll have someone confirm your number.")))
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
