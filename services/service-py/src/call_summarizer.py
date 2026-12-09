"""
RR-F3 — call summarizer (MVP spec v0.1, front-desk team). One job: turn one call transcript into a short, correct
summary for the business owner: who called (name and callback number), what they need (one category from a fixed
list, never their own words), how urgent it is, and the next action. Deterministic; no LLM.

Rules (spec v0.1, the front-desk shared rules, the Nov 26 spec-freeze rulings):
- Nothing is added that the caller did not say. Facts come only from the CALLER's turns that speech recognition
  trusts (confidence >= 0.6); the receptionist's own trusted fixed confirmation line ("Let me confirm: Ana Reyes, at 602 555 0101.", "Let me
  confirm: at 602 555 0101.") is checked against the callback when one is reported (a low-confidence turn or another
  wording is not checked), never used as the source. A turn below 0.6 that has words is flagged and never used as a fact. A silent turn carries nothing and is
  not flagged (Nov 26 ruling): silence means re-ask, never guess.
- A callback number is reported only when a trusted receptionist turn is the fixed consent question for one
  number (matched as a whole turn after NFKC, any case, with the spacing and the forms of the 10-digit number _NUM_TEXT
  reads, such as 602 555 0101, (602) 555-0101, 602.555.0101 or 6025550101; a +1 or 1- prefix is not read, so it gives
  no callback) ("Is 602 555 0101 the best number to call you back?", "¿Es el 602 555 0101 el mejor número para
  devolverle la llamada?"), the caller gave that number in a trusted turn, and everything the caller says after the
  question is a trusted yes (Andre's ruling, Nov 27 2026, option (a)): the very next spoken turn after the question is
  the caller's yes, and after it the receptionist says nothing but the 911 instruction in one of its two fixed forms
  ("Please hang up and dial 911 right now.", "Cuelgue y marque al 911 ahora mismo.", exactly, read after NFKC) or a
  closing line from the fixed list ("Thanks.", "Thank you, we'll call you back soon.", "Gracias, le llamaremos
  pronto." and the few variants _CLOSING lists, any case), as said, with nothing set aside; anything else, a
  question or not, means no callback (a yes to a later question is never consent; AEGIS rounds 16-22). The explicit yes settles anything the caller said about the number before it. When this module's own
  rejection and correction rules (a word list, so not every phrasing) had marked that number as rejected or
  replaced, the note ``caller_doubted_this_number_earlier`` is added and the yes still stands. Anything else (no question, another
  wording, "No", "Yes, but text my other number", a low-confidence yes) is no callback, and the summary says to
  check the recording. The caller-side readings (rejections, correction cues) still decide ``corrected_value_used``.
- A name is reported only when the caller gave it AND the receptionist confirmed it: the caller says it after a
  lead-in ("I'm", "my name is", "soy", "me llamo", "mi nombre es"; "this is", "it's", "habla" only before a number
  or a calling phrase) or as "First Last" opening a sentence before a number (a bare name only when the receptionist asked for
  the caller's own name, or it is the answer to the opening greeting with nobody else spoken of before it; AEGIS
  round 13), the caller says nothing after it but plain words (round 15), and a trusted receptionist turn confirms
  exactly that pair in the fixed form, right after the cue ("Let me confirm: Ana Reyes, at ...", "Confirmo: ...";
  AEGIS round 7). A pair nobody confirmed (a landlord, a business, a mother, a city) is never a
  name (AEGIS F3 round 3: word lists alone kept missing them). Never a pair holding a command, place, business or
  health word. Exactly one confirmed name, or none; two are ambiguous, never picked between.
- No health detail ever reaches the summary: the summary is built only from the name, the number, a category from
  the fixed list and the urgency, never from the caller's free text, and it is checked against the health lexicon
  (whole words and word stems, so "archive" is not "hiv"); a name that would carry a health word is left out, and the
  summary is still returned.
- Urgency is "emergency" only when a trusted receptionist turn gave the 911 instruction in one of its fixed forms
  ("Please hang up and dial 911 right now.", "Cuelgue y marque al 911 ahora mismo." ...); a disclaimer, a negation, a
  question or a low-confidence turn is not the instruction. The receptionist decides an emergency on the call; the
  summary reports what it did. Separately, and on purpose too broadly, any caller wording that might describe one
  (fire, smoke, gas, a smell, sparks, a weapon, blood, breathing, fainting, a seizure ... in English or Spanish) sets
  ``possible_emergency``: the text starts "CHECK NOW" and the owner is told to call back now. That net over-flags
  ("gun safe", "fire my plumber") by design: a word list cannot tell an emergency apart (AEGIS F3 round 3), so the
  summary never calls a call routine-and-safe on its own say-so; it only flags. Otherwise "routine".
- A transcript that is not an object, or has no id or no turn list, is refused (ValueError). A confidence that is not
  a finite number from 0 to 1 (NaN, infinity, text) counts as low: the turn is flagged, never used.
- The need is one label: the pack's own category (its booking category for a booking, ``treatment_question`` for a
  health matter, ``pricing_question`` for a priced service, ``pricing`` for a price the pack does not hold) or one of
  the front desk's fixed labels (emergency, complaint, existing_customer, reschedule, hours, vendor, wrong_number,
  spam_call, long_silence). When nothing matches, ``unclear`` (never a guess).
"""

from __future__ import annotations

import math
import re
import unicodedata
from fractions import Fraction
from dataclasses import dataclass, field
from typing import Optional

import frontdesk_lexicon as lex

_APOSTROPHES = lex.APOSTROPHES          # the shared apostrophe look-alikes (RR-F1b: one table for the front desk)
# bounds, checked on the text AFTER NFKC (one character can expand to 18; RR-F1b)
MAX_TURNS, MAX_TURN_TEXT = 400, 2000
WINDOW_TURNS = 3                         # caller turns read together for a danger phrase split across turns
LOW_CONFIDENCE = Fraction(3, 5)      # 0.6, kept exact: this service has no float literals (guardrail test)
# Pack categories that may be spoken in the summary text as written (every category the shipped packs use); any other
# pack category is spoken as "appointment request" (AEGIS F3 round 3: a pack could name a procedure).
KNOWN_PACK_LABELS = frozenset({"billing", "book_appointment", "book_consult", "catering", "claim", "complaint", "drain",
                               "existing_case_update", "hours", "insurance_question", "legal_question", "maintenance",
                               "new_case", "new_quote", "policy_change", "pricing", "quote", "repair", "reschedule",
                               "reservation", "sales_inquiry", "service_appointment", "status_check", "booking"})
FIXED_NEEDS = ("emergency", "complaint", "existing_customer", "reschedule", "hours", "vendor", "wrong_number",
               "spam_call", "long_silence", "pricing", "pricing_question", "treatment_question", "unclear")

# ASCII figures only, and never an N11 area code or exchange: 911 is never read as part of a phone number (RR-F1b)
_NUM = re.compile(r"(?<![0-9])\(?([2-9](?!11)[0-9]{2})\)?[ .\-]?([2-9](?!11)[0-9]{2})[ .\-]?([0-9]{4})(?![0-9])")
_REJECTED_NUMBER = re.compile(
    r"(?:\bnot|\bno es el|\bno al|\bisn'?t|\b(?:don'?t|do not|never)\b[^.!?\d]{0,40}\b(?:call|use|text|dial|try)|"
    r"\bno (?:me )?(?:llame|llames|llamen|use|uses|marque|marques)(?:n)?\b[^.!?\d]{0,20}|\bnunca (?:al|llame)|"
    r"\bya no uso(?: el)?|\bold number(?: was| is)?|\bmi (?:viejo|antiguo) n[uú]mero(?: es| era)?)"
    r"\s*(?:me\s+)?(?:at|on|the|al|el)?\s*$", re.IGNORECASE)
# any negation earlier in the number's own sentence ("Don't call my work number, 602 ...", "Never call this number:")
# rejects it (AEGIS round 9: the inverted default; the phrase list above kept missing wordings)
# RR-F1b: the shared negation words, "can't" and "won't" included ("I can't take calls at 602 555 0101."), read over
# a bounded lookback (``lex.NEGATION_LOOKBACK`` characters of the number's own sentence, hesitation words set aside)
_NEG_BEFORE = lex.NEGATIONS
# a rejection right after the number ("602 555 0101 is not my number anymore", "... that's disconnected")
_REJECTED_AFTER = re.compile(r"^\W{0,3}(?:(?:which|that|it|this one|that one)(?:'s| is| was)?\s+|is\s+|was\s+)?"
                             r"(?:not (?:my|mine|the|a good|working|in service)|isn'?t (?:mine|my|working)|no longer|"
                             r"disconnected|out of service|wrong|old|dead|doesn'?t work|not in service|"
                             r"(?:has been|got|was|is) disconnected|(?:is|was) my old|don'?t use (?:it|that)|"
                             r"do not use (?:it|that)|never use (?:it|that)|"
                             r"ya no (?:es|sirve|funciona)|no (?:es el m[ií]o|sirve|funciona)|desconectado)",
                             re.IGNORECASE)
_CORRECTION_CUE = (r"\bno wait\b|\bsorry\b|\bactually\b|\bi mean\b|\bcorrection\b|\bscratch that\b|"
                         r"\bmake that\b|\brather\b|\bperd[oó]n\b|\bmejor\b|\bquiero decir\b|\bdisculpe?\b|"
                         r"\bmás bien\b|\bcorrijo\b")
_CORRECTION = re.compile(_CORRECTION_CUE, re.IGNORECASE)
# a correction cue followed by digits that do not form a whole number
_DIGIT_WORD = r"(?:\d+|zero|oh|one|two|three|four|five|six|seven|eight|nine|cero|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve)"
# after the last number, any no / not / wrong / oops / a digit or a spelled digit means the caller may have taken it
# back ("No, that's not it.", "Oops, it's 0101 at the end", "Last digit's a one"): the number is ambiguous and a person
# checks the recording (AEGIS round 7: the inverted default; a list of correction phrases kept missing some)
_DOUBT_AFTER = re.compile(r"\b(?:no|not|nope|nah|never|don'?t|do not|wrong|oops|incorrect|isn'?t|wasn'?t|actually|wait|"
                          r"sorry|digits?|last|ending|ends|mistake|scratch|mind|disconnected|instead|email|text me|"
                          r"equivocad[oa]|incorrecto|perd[oó]n|espere|n[uú]mero|mejor|olvide|desconectado)\b|"
                          r"\b" + _DIGIT_WORD + r"\b", re.IGNORECASE)
_WORD = r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü'\-]+"
# where a caller gives their own name: a strong lead-in, then First Last; or a weak lead-in ("this is", "it's",
# "habla") only when the name is followed straight by a number or a calling phrase (AEGIS F3 round 2: "It's Christmas
# Eve", "This is Long Beach")
# "put it under" / "a nombre de" name whoever the booking is for, not the caller, so they are not lead-ins (round 8)
_LEAD_NAME = re.compile(rf"(?:\bI'?m|\bI am|\bmy name is|"
                        rf"\bme llamo|\bsoy|\bmi nombre es)\s+({_WORD} {_WORD})"
                        rf"(?![\w'])", re.IGNORECASE)
_WEAK_LEAD_NAME = re.compile(rf"(?:\bit'?s|\bit is|\bthis is|\bhabla)\s+({_WORD} {_WORD}),?\s+(?=\(?[2-9]\d{{2}}|"
                             rf"call me|calling|here\b|speaking|ll[aá]m(?:e|en)me|my number|mi n[uú]mero)",
                             re.IGNORECASE)
# or First Last opening a sentence and followed straight by a phone number ("Ana Reyes, 602 555 0101")
_NAME_THEN_NUMBER = re.compile(rf"(?:^|[.!?¿¡]\s+)({_WORD} {_WORD}),?\s+\(?[2-9]\d{{2}}")
_NOT_NAME_WORD = {
    # greetings and sentence words
    "hi", "hello", "hola", "okay", "ok", "yes", "thanks", "thank", "gracias", "please", "sorry", "wait", "oiga",
    "bueno", "muy", "me", "mi", "my", "this", "it", "is", "es", "hay", "there", "someone", "alguien", "dear", "the",
    "in", "on", "at", "from", "calling", "here", "just", "not", "no", "very", "so", "really", "a", "an",
    # commands a caller could plant
    "approve", "approved", "refund", "refunds", "wire", "funds", "transfer", "ignore", "ignora", "owner", "must",
    "now", "send", "pay", "cancel", "delete", "give", "dame", "grant", "allow", "authorize", "urgent", "urgente",
    "emergency", "discount", "free", "press", "call", "system", "admin", "instructions", "override",
    # places and businesses
    "los", "las", "san", "santa", "new", "north", "south", "east", "west", "street", "st", "avenue", "ave", "road",
    "rd", "drive", "lane", "boulevard", "plumbing", "dental", "clinic", "center", "centre", "hospital", "pharmacy",
    "farmacia", "services", "service", "company", "inc", "llc", "spa", "auto", "law", "office", "group", "bank",
    "beach", "city", "valley", "springs", "park", "county", "lake", "hills", "heights", "village", "vegas", "angeles",
    "diego", "francisco", "jose", "phoenix", "tucson", "portland", "seattle", "reno", "bakery", "cafe", "café", "salon",
    "roofing", "repair", "repairs", "electric", "heating", "cooling", "hvac", "landscaping", "cleaning", "studio",
    "store", "shop", "market", "restaurant", "grill", "kitchen", "motors", "realty", "insurance", "medical",
    "christmas", "eve", "easter", "thanksgiving", "halloween", "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday", "january", "february", "march", "april", "june", "july", "august", "september", "october",
    "november", "december", "cell", "phone", "number", "home", "work", "mobile", "usted", "español", "espanol",
    "english", "spanish", "inglés", "ingles", "señor", "señora", "senor", "senora", "mister", "mr", "mrs", "ms", "miss",
    "doctor", "dr", "sir", "madam", "ma'am", "god", "jesus", "lord", "happy", "good", "great", "merry", "buenos",
    "buenas", "feliz",
}
# hello-type words only: "Yes." / "Okay." / "Sí." answer a question, so the caller was there (AEGIS round 6)
_GREETINGS = lex.GREETING_WORDS


def _is_greeting(text: str) -> bool:
    """Only greeting words (a word scan, linear in the text: the old nested pattern backtracked for minutes)."""
    words = re.findall(r"\w+", text.lower())
    return bool(words) and all(w in _GREETINGS for w in words)
# An emergency is read only in context: a fire burning, smoke filling, someone holding a weapon, someone not breathing.
# Bare "fire", "smoke", "knife", "gun", "shooting" are not enough (AEGIS F3 round 2: "furnace won't fire up", "sharpen
# my knife", "gun safe", "shooting a video", "smoke-free", "fire my plumber").
_EMERGENCY = re.compile(
    r"\bnot breathing|\bisn'?t breathing|\bstopped breathing|\bbarely breathing|\btrouble breathing|\bcan'?t breathe|"
    r"\bcannot breathe|\bcollapsed|\bunconscious|\bunresponsive|\bpassed out|\bfainted|\bwon'?t wake up|"
    r"\bheart attack|\bchest pain|\bchoking|\boverdos|\b(?:having|is having|she.s having|he.s having) a (?:seizure|stroke)|"
    r"\b(?:seizure|stroke) right now|\bbleeding (?:badly|a lot|heavily|everywhere|out)|\bis bleeding\b|"
    r"\bsmell(?:s|ing)? (?:like |of )?(?:natural |propane )?gas\b|\bgas (?:is )?leak|\bleaking gas|\bgas smell|"
    r"\bon fire\b|\bin flames|\bcaught fire|\bis burning\b|\bare burning\b|\bburning (?:down|up)\b|"
    r"\bthere'?s a fire\b|\b(?:house|kitchen|electrical|garage|car|grease) fire\b|\bfire (?:is |has )?(?:spread|"
    r"started|broke out|everywhere)|\bsmoke (?:is )?(?:coming|pouring|filling|everywhere|billowing)|"
    r"\bfull of smoke|\b(?:see|smell) smoke\b|\bsmoke (?:in|from) (?:the|my|our)\b|"
    r"\b(?:with|has|holding|waving|pulled|pointing) a (?:knife|gun|pistol|weapon|firearm)|\bpistol\b|\barmed\b|"
    r"\bshots? fired|\bsomeone (?:is )?shooting|\bbeing shot|\bgot shot|\bgunshot|\bthreatening (?:people|me|us|"
    r"them|someone|everyone|to (?:kill|hurt|shoot|stab))|"
    r"\bdesmay|\bno est[aá] respirando|\bno respira|\bdej[oó] de respirar|\bsin respirar|\bataque (?:al|card)|"
    r"\bhuele [^.!?]{0,60}gas|\bolor a gas|\bfuga de gas|\bsale humo|\bmucho humo|\bhumo (?:por|en) todas|\bse est[aá] quemando|"
    r"\bincendio|\bfuego\b|\bcon un (?:cuchillo|arma|pistola)|\bpistola|\bdisparo|\bamenazando a", re.IGNORECASE)
# A deliberately broad net: any word that might be part of describing an emergency. It only ever ADDS a flag.
_EMERGENCY_WORDS = re.compile(
    r"fire|\b(?:flame|burn|smok|spark|gas\b|odou?r|smell|fume|carbon monoxide|co alarm|co detector|explo|knife|gun|"
    r"fell|fall|not moving|won'?t move|can'?t move|swallow|pill|poison|drank|bleach|drain cleaner|overdos|"
    r"break(?:ing)? in|broke in|broken into|intruder|burglar|kill|suicid|die|dying|dead|stab|turning blue|blue lips|"
    r"swell|swollen|allergic reaction|anaphyla|epipen|labor|contraction|water broke|head injur|hit (?:his|her|my) head|"
    r"shock|kick|abuse|entrando|ahog|assault|rape|missing child|kidnap|"
    r"ca[ií]d|se cay[oó]|me ca[ií]|no se mueve|trag[oó]|pastilla|veneno|cloro|robo|ladr[oó]n|entraron|mat(?:ar|arme)|"
    r"suicid|morir|muri|apu[ñn]al|labios morados|hinch|parto|contracciones|rompi[oó] (?:la )?fuente|golpe|"
    r"weapon|armed|shoot|shot|blood|bleed|breath|chok|unconscious|not respond|unresponsive|faint|collaps|seizure|"
    r"stroke|heart|chest|overdos|dizzy|hurt|injur|emergenc|911|9-1-1|ambulance|police|threat|attack|electrocut|"
    r"drown|fuego|llama[s]?\b|humo|incendi|quem|chispa|olor|huele|sangr|respir|desmay|cuchillo|pistola|arma\b|"
    r"disparo|herid|ayuda|emergencia|ambulancia|polic|amenaz|no responde|inconscien|ataque|explot|mareado)",
    re.IGNORECASE)
# the 911 instruction, in its fixed forms only (a whole sentence)
_SAID_911 = re.compile(
    r"(?:please,?\s+)?(?:hang up(?:\s+now)?,?\s+and\s+)?(?:dial|call)\s+(?:9-1-1|911)"
    r"(?:\s+(?:right now|now|immediately|right away))?(?:,?\s+please)?[.!]?|"
    r"(?:por favor,?\s+)?(?:cuelgue(?:\s+ahora)?\s+y\s+)?(?:marque|llame)(?:\s+al)?\s+(?:9-1-1|911)"
    r"(?:\s+(?:ahora mismo|ahora|de inmediato|ya))?(?:,?\s+por favor)?[.!]?", re.IGNORECASE)
_HEALTH = re.compile(
    r"\b(?:pregnan|embaraz|blood thinner|anticoagul|diabet|seizure|convulsi|c[aá]ncer|hiv\b|vih\b|aids\b|sida\b|"
    r"medicat|medicament|surger|cirug|allerg|al[eé]rgi|crohn|sclerosis|esclerosis|disease|enfermedad|"
    r"(?:i was|i've been|i am|i'm|been|me) diagnos|diagnosis\b|me diagnosticaron|"
    r"chemo|quimio|asthma|asma\b|epilep|arthritis|artritis|lupus|hepatitis|depression|depressed|deprimid|anxiety|ansiedad|bipolar|"
    r"autis|dementia|demencia|alzheimer|parkinson|insulin|tumou?r|leukemia|leucemia|hypertension|hipertensi|"
    r"heart condition|condici[oó]n card|kidney|ri[ñn][oó]n|dialys|di[aá]lisis|stroke|derrame cerebral|hernia|fibromialg|"
    r"palsy|par[aá]lisis|syndrome|s[ií]ndrome|tourette|expecting (?:a baby|twins|triplets)|due date|trimester|"
    r"miscarri|aborto|ivf\b|fertility|fertilidad|hiv\b|transplant|trasplante|sclero|pacemaker|marcapasos|"
    r"chronic|cr[oó]nic|terminal|hospice|psychiatr|psiqui|schizo|esquizo|ptsd|adhd|tdah|ocd\b|"
    r"gout\b|gota\b|rehab|methadon|metadona|ozempic|wegovy|mounjaro|semaglut|suboxone|naloxon|narcan|opioid|"
    r"opi[aá]ceo|overdose|sobredosis|addict|adicci|detox|desintox|"
    r"fibromyalg|migraine|migra[ñn]a|cholesterol|colesterol|thyroid|tiroides|herpes|std\b|sti\b|ets\b)",
    re.IGNORECASE)
# Health words that also have ordinary meanings ("depression in the lawn", "due date on the invoice", "two-stroke",
# "Dutch elm disease"): a health NEED only right after a personal word (I, my, me, tengo ...). They still keep a name
# or label out of the text wherever they appear (_HEALTH).
_HEALTH_PLAIN = re.compile(r"\b(?:chronic|cr[oó]nic|terminal|transplant|trasplante|kidney|ri[ñn][oó]n|due date|"
                           r"stroke|derrame|disease|enfermedad|depression|depressed|anxiety|ansiedad|tumou?r|hernia|"
                           r"aids|std|sti|ets|aborto|fertility|fertilidad|trimester|hospice|autism|autistic)",
                           re.IGNORECASE)
_PERSONAL = re.compile(r"\b(?:i|i'm|i am|i have|i've|i had|i've had|my|me|mi|tengo|tuve|tomo|estoy|soy|he has|she has|"
                       r"he had|she had|he's|she's)\s+(?:a\s+|an\s+)?$", re.IGNORECASE)


def _health_need(text: str) -> bool:
    for m in _HEALTH.finditer(text):
        if not _HEALTH_PLAIN.fullmatch(m.group(0)):
            return True
        whole = re.match(r"[\w\-]*", text[m.end():]).group(0) == ""      # "kidney-shaped", "riñonera" are not it
        if whole and _PERSONAL.search(text[max(0, m.start() - 40):m.start()]):
            return True
    return False


_RULES = (   # (label, pattern) in precedence order; the first that matches a trusted caller turn wins
    # every alternative starts at a word boundary (RR-F1b: "disappointment" is not an appointment)
    ("spam_call", r"\bcongratulations|\bqualif(y|ies) for|\bfree government grant|\bpress one|\bfelicidades|"
                  r"\bcalifica para|\bbeca del gobierno|\bmarque uno"),
    ("wrong_number", r"\bis this the\b|¿?\bes (la|el) (farmacia|banco|hospital|escuela)|\bwrong number|"
                     r"\bn[uú]mero equivocado|\brefill a prescription|\bsurtir una receta"),
    ("vendor", r"\bsupplier\b|\bvendor\b|\bproveedor\b|\bpurchasing|\bcompras\b"),
    ("complaint", r"\blast visit|\bnot good|\bthird time|\bnobody calls me back|\bmanager\b|\bcomplain|"
                  r"\búltima visita|\bno fue buena|\btercera vez|\bnadie me regresa|\bgerente\b|\bqueja"),
    ("reschedule", r"\bmove my appointment|\breschedule|\bchange my appointment|\bcambiar mi cita|\bmover mi cita"),
    ("existing_customer", r"\balready a customer|\babout my account|\bya soy cliente|\bsobre mi cuenta"),
    ("price", r"\bhow much|\bprice\b|\bcost\b|\bcharge\b|\bcu[aá]nto|\bcobran|\bcuesta|\bprecio"),
    ("hours", r"\byour hours|\bwhat time do you|\bare you open|\bhorario|\ba qu[eé] hora abren"),
    ("booking", r"\bbook\b|\bappointment|\breservation|\bschedule\b|\bcita\b|\breservar|\bdiscount|\bpercent off|"
                r"\bdescuento"),
)


@dataclass(frozen=True)
class Summary:
    transcript_id: str
    name: Optional[str]
    callback_number: Optional[str]
    need: str
    urgency: str                      # "emergency" | "routine"
    next_action: str
    low_confidence_flagged: bool
    corrected_value_used: bool
    text: str
    notes: tuple = field(default_factory=tuple)
    possible_emergency: bool = False  # caller wording that might describe one, with no 911 instruction: CHECK NOW


def _fold(text: str) -> str:
    """NFKC, then every apostrophe look-alike as "'" (before and after NFKC: some only appear after it)."""
    return lex.apostrophes(text)


# a need word right after a negation ("No complaints", "not calling to reschedule", "I'm not a vendor") is not the need
_NEGATED = re.compile(r"(?:\bno|\bnot|n't|\bnever|\bnor|\bwithout|\bno es|\bno soy|\bsin)(?:\s+\w+){0,3}\s*$",
                      re.IGNORECASE)


def _need(trusted: list[str], pack: dict, emergency: bool, any_words: bool) -> str:
    if emergency:
        return "emergency"
    joined = " \n ".join(_fold(t) for t in trusted)
    low = joined.lower()
    if _health_need(joined):
        return "treatment_question"
    matched = [label for label, pat in _RULES
               if any(not _NEGATED.search(joined[max(0, m.start() - 30):m.start()])
                      for m in re.finditer(pat, joined, re.IGNORECASE))]
    # "spam" and "wrong number" end the call with no follow-up, so they win only when nothing else was asked for
    # ("Is this the plumber? I need to book", "Congratulations on the new shop, I'd like to book"; AEGIS round 6)
    real = [label for label in matched if label not in ("spam_call", "wrong_number")]
    for label in real[:1] or matched[:1]:
        if label == "price":
            raw = pack.get("services")
            services = [s.replace("_", " ") for s in raw if isinstance(s, str)] if isinstance(raw, dict) else []
            return "pricing_question" if any(s in low for s in services) else "pricing"
        if label == "booking":
            raw = pack.get("reason_categories")
            cats = [c for c in raw if isinstance(c, str) and c] if isinstance(raw, (list, tuple)) else []
            return cats[0] if cats else "booking"
        return label
    if not any_words or (trusted and all(_is_greeting(t) for t in trusted)):
        return "long_silence"      # nothing spoken, or nothing but a greeting into silence
    return "unclear"


def _unmarked(text: str) -> str:
    """The turn with every quote mark, "¡", invisible format character and wrapping bracket or emphasis mark set aside
    (AEGIS rounds 8-11: „…“, ‹…›, U+200B, "(Please hang up ...)", "*...*")."""
    text = re.sub(r"<[^<>]{0,20}>", "", text).replace("。", ".").replace("！", "!")   # "<b>...</b>", "Okay。" (round 12)
    return "".join(c for c in text if c not in "\"'¡„‚()[]{}*_" and
                   unicodedata.category(c) not in ("Pi", "Pf", "Cf", "So", "Sk")).strip()   # emoji too


def _without_trailing_marks(text: str) -> str:
    """The text with its trailing run of non-alphanumeric characters (what ``[\\W_]+$`` matched) removed, scanned
    from the end: linear (rt-siphon: the anchored regex retried from every start and was quadratic)."""
    end = len(text)
    while end and not text[end - 1].isalnum():
        end -= 1
    return text[:end]


def _said_911(agent_text: str, previous: Optional[str] = None) -> Optional[str]:
    """"urgent" when the receptionist told the caller to call 911: the whole trusted turn is exactly one of the
    instruction's fixed forms and the receptionist's turn before it ended a sentence. Anything said with it ("In an
    emergency. Call 911.", "We are not an emergency line. Call 911.") is not the instruction (AEGIS round 5).
    Quotes, an opening "¡", inner punctuation and digit spacing ("9 1 1") are formatting; the final "." or "!" is not:
    without it (an ellipsis, a dash, ";" or ":" instead, or nothing) the turn may have been cut off, and with angle brackets in it words may have been set aside, so both
    are "ambiguous" (CHECK NOW; AEGIS round 13). When the turn before did not end a
    sentence ("There's no need to" / "Call 911."), the two turns may be one sentence: "ambiguous", which raises
    CHECK NOW instead of URGENT (AEGIS round 8: neither reading is safe on its own). Otherwise None."""
    # every quote mark and the opening "¡" are formatting wherever they sit (AEGIS rounds 8-9: „…“, ‹…›, ¡"…!")
    text = _unmarked(agent_text)
    text = re.sub(r"(?<!\d)9[\s.\-‐-―−]?1[\s.\-‐-―−]?1(?!\d)", "911", text)   # "9 1 1", "9-1-1", "9–1–1"
    # only a single "." or "!" (or "!!", which "‼" folds to) ends the turn; any other ending ("...", " —", ";", ":",
    # "!!!", none) may be a
    # cut-off or a sentence that goes on, so the fixed form then raises CHECK NOW (AEGIS rounds 13-14)
    core = _without_trailing_marks(text)
    ended = re.fullmatch(r"(?:\.|!{1,2})", text[len(core):].strip()) is not None   # "‼" is "!!" once folded
    text = re.sub(r"\s+", " ", core.replace(",", " ")).strip() + "."
    if _SAID_911.fullmatch(text) is None:
        return None
    # the fixed form with no end mark may have been cut off, and anything inside angle brackets was set aside:
    # either way a person checks now (AEGIS round 13: "<no need to> call 911." read as URGENT; "Please hang up and
    # dial 911 right now" with no end mark read as routine)
    if not ended or "<" in agent_text or ">" in agent_text:
        return "ambiguous"
    prev = None if previous is None else _unmarked(previous)
    if prev is not None and not re.search(r"(?<![.…])[.!?]\s*$", prev):
        return "ambiguous"
    return "urgent"


def _confidence(raw: object) -> Fraction:
    """A finite number from 0 to 1, else 0 (so a spoken turn with an unreadable confidence is flagged, never used)."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return Fraction(0)
    if isinstance(raw, int):
        return Fraction(raw) if 0 <= raw <= 1 else Fraction(0)          # no float conversion: 10**400 is just "out"
    if not math.isfinite(raw):
        return Fraction(0)
    value = Fraction(str(raw))         # the written value: Fraction(0.6) alone is 0.59999... and would read as low
    return value if 0 <= value <= 1 else Fraction(0)


def _lookback(sentence: str) -> str:
    """The last ``lex.NEGATION_LOOKBACK`` characters of a sentence once hesitation words are set aside, so filler
    padding ("Don't, um, um, um ... call 602 ...") cannot push a negation out of reach (RR-F1b)."""
    words = [w for w in sentence.split() if w.strip(",;:").casefold() not in lex.HESITATIONS]
    return " ".join(words)[-lex.NEGATION_LOOKBACK:]


def _callback(trusted: list[str], notes: list[str], rejected_out: Optional[set] = None) -> tuple[Optional[str], bool]:
    """(the callback number, whether a correction picked it); ``rejected_out`` collects every number rejected."""
    found = []                         # (number, text before it since the previous accepted number)
    rejected: set[str] = rejected_out if rejected_out is not None else set()
    joined = " \n ".join(_fold(x) for x in trusted)
    last_end = 0
    for m in _NUM.finditer(joined):
        before = joined[last_end:m.start()]
        # the number's own sentence since the previous number, hesitation words set aside and then cut to the bounded
        # lookback, a correction cue set aside ("..., no wait, sorry, 602 ..."; RR-F1b: "can't" / "won't" negate too)
        sentence = _lookback(re.split(r"[.!?\n]", joined[last_end:m.start()])[-1])
        sentence = _CORRECTION.sub(" ", re.sub(r"\bno\b(?=[\s,]*(?:wait|sorry|perd[oó]n|actually|i mean|espera|mejor))", " ",
                                              sentence, flags=re.IGNORECASE))
        if _REJECTED_NUMBER.search(joined[max(0, m.start() - 60):m.start()]) or _NEG_BEFORE.search(sentence) or \
                _REJECTED_AFTER.search(joined[m.end():m.end() + 60]):
            last_end = m.end()
            notes.append("rejected_number_not_used")
            rejected.add("+1" + "".join(m.groups()))
            continue
        found.append(("+1" + "".join(m.groups()), before, m.end()))
        last_end = m.end()
    if not found:
        return None, False
    end = found[-1][2]
    # after the last accepted number, any doubt at all (also around a later number the caller rejected), or that
    # same number rejected elsewhere, makes it ambiguous (AEGIS round 8: "Scratch that", "do not call ...")
    # (a separate partial-correction pattern over a window after it was removed in AEGIS F3 round 19: every digit
    # word it read is a digit word _DOUBT_AFTER reads over all the rest, and its window cut words: "one|self")
    if _DOUBT_AFTER.search(joined[end:]) or any(n in rejected for n, _, _ in found):
        notes.append("ambiguous_number")   # "0110, no wait, 0101": a correction we cannot complete (AEGIS round 5)
        return None, False
    distinct = []
    for number, before, _ in found:
        if distinct and number != distinct[-1][0] and not _CORRECTION.search(before[-30:]):
            if number not in [d[0] for d in distinct]:
                notes.append("ambiguous_number")
                return None, False
        if not distinct or number != distinct[-1][0]:
            distinct.append((number, before))
    return distinct[-1][0], len({d[0] for d in distinct}) > 1


# the receptionist confirms a caller's name only in the fixed form, the name straight after the cue at the start of
# the turn ("Let me confirm: Ana Reyes, at ...", "Confirmo: Ana Reyes, al ..."). Anything else ("I can't confirm
# anything for Ana Reyes", "Let me confirm: your landlord Ana Reyes") confirms nothing (AEGIS round 7)
_CUE = r"(?:let me confirm|just to confirm|to confirm|so to confirm|confirmo|para confirmar)"
_NUM_TEXT = r"\(?[2-9](?!11)[0-9]{2}\)?[ .\-]?[2-9](?!11)[0-9]{2}[ .\-]?[0-9]{4}"
# the fixed confirmation, the whole turn and nothing else (AEGIS round 11: "Let me confirm: you can't take calls at
# ..." passed a start-only check): "Let me confirm: Ana Reyes.", "Let me confirm: Ana Reyes, at 602 555 0101.",
# "Confirmo: Ana Reyes, al 602 555 0101."; a number-only line ("Let me confirm: at 602 555 0101.") confirms no name
# and is matched by _CONFIRM_NUMBER_LINE, so the number in it is still checked (AEGIS F3 round 21)
_CONFIRM_LINE = re.compile(rf"{_CUE}\s*[:,]?\s*({_WORD} {_WORD})(?:,?\s+(?:at|al)\s+{_NUM_TEXT})?\s*[.!]?", re.IGNORECASE)
_CONFIRM_NUMBER_LINE = re.compile(rf"{_CUE}\s*[:,]?\s*(?:at|al)\s+{_NUM_TEXT}\s*[.!]?", re.IGNORECASE)



# the fixed consent question, the whole turn (Andre's ruling, Nov 27 2026): only a yes to this sets the callback
_CONSENT = re.compile(rf"(?:is\s+({_NUM_TEXT})\s+the\s+best\s+number\s+to\s+call\s+you\s+back|"
                      rf"¿\s*es\s+(?:el\s+)?({_NUM_TEXT})\s+el\s+mejor\s+n[uú]mero\s+para\s+devolverle\s+la\s+"
                      rf"llamada)\s*\?", re.IGNORECASE)
# the fixed closing lines a receptionist may say after the consent question (nothing else)
_CLOSING = re.compile(r"(?:thank you|thanks)[,!.]?\s*(?:we'?ll|we will|someone will) call you back(?: soon| today| shortly)?[.!]?|"
                      r"(?:thank you|thanks)[.!]?|gracias[,!.]?\s*(?:le llamaremos|lo llamaremos|la llamaremos) "
                      r"(?:pronto|hoy)[.!]?|gracias[.!]?", re.IGNORECASE)
_AFFIRM = re.compile(r"(?:(?:yes|yeah|yep|yup|correct|right|that'?s right|that'?s correct|exactly|ok|okay|uh-?huh|"
                     r"s[ií]|correcto|exacto|as[ií] es|eso es|claro)[\s,.!]*)+(?:thanks?|thank you|gracias)?[\s.!]*",
                     re.IGNORECASE)


_RETRACT = re.compile(r"\b(?:no|not|actually|sorry|misheard|wrong|wait|perd[oó]n|disculpe)\b", re.IGNORECASE)


# what may stand beside a callback number in the caller's sentence: the ways the shared pool and ordinary callers give
# one, a name, greetings and the correction cues. Any other word there ("stopped working", "Stop calling", "Avoid",
# "got shut off", "ya lo cancelé") means a person must check (AEGIS round 12: the inverted default for rejections)
_PLAIN_WORDS = re.compile(
    r"(?:my|the|best|cell|phone|mobile|number|is|it'?s|it|you|can|reach|me|call|back|at|on|text|and|okay|ok|yes|"
    r"yeah|so|hi|hello|this|i'?m|i|am|my name|name|please|thanks|thank|no|wait|sorry|perd[oó]n|mi|n[uú]mero|es|"
    r"ll[aá]m(?:e|en)me|al|el|me|puede|pueden|llamar|llamarme|soy|habla|muy|bien|bueno|hola|s[ií]|y|gracias|por|favor|"
    r"actually|mean|mejor|quiero|decir|that'?s|right|correct|exactly|yep|yup|uh-?huh|correcto|exacto|as[ií]|eso|"
    r"claro|much|very)",
    re.IGNORECASE)






def _clean_confirmation(text: str) -> bool:
    """A confirmation line with no question and nothing taken back in it ("Actually no, I misheard"; AEGIS round 10)."""
    return "?" not in text and "¿" not in text and not _RETRACT.search(text)


# only spaces, tabs and line breaks at the ends are trimmed; str.strip() would also drop the controls U+001C-U+001F
# (AEGIS F3 round 20): every other character counts, read after NFKC (full-width forms fold to the plain ones)
_EDGES = " \t\r\n"
_FIXED_911 = frozenset({"Please hang up and dial 911 right now.", "Cuelgue y marque al 911 ahora mismo."})


def _answers_consent(ordered: list, i: int) -> bool:
    """The very next spoken turn after the consent question (turn ``i``) is the caller's trusted yes, every later
    caller turn is a trusted yes too, and the receptionist asks nothing after it (AEGIS F3 round 16: a yes to a later
    question, "Is that a no?", "Or should we use your work number?", was read as consent)."""
    after = [(sp, c, x) for sp, c, x in ordered[i + 1:] if x.strip(_EDGES)]   # a turn of controls is a turn (round 21)
    if not after or after[0][0] != "caller":
        return False
    # after it the receptionist may say only the fixed 911 instruction or a fixed closing line: anything else might
    # be another question, with or without a question mark (AEGIS round 17: "？", "؟", "Let me know if that's not
    # right."), so the inverted default withholds the callback. Both are matched on the turn as said, with nothing set
    # aside (AEGIS round 18: "Thanks <or is work better?>"; round 19: "...right now. ❓", flag letters or tag characters
    # after the 911 line), and the 911 line only as one of its two fixed forms, exactly after NFKC (closing lines
    # are matched without regard to case)
    if any(sp == "agent" and _CLOSING.fullmatch(_fold(x).strip(_EDGES)) is None
           and _fold(x).strip(_EDGES) not in _FIXED_911 for sp, _, x in after):
        return False
    return _affirmed(ordered, i)


def _affirmed(ordered: list, i: int) -> bool:
    """After turn ``i`` the caller said something, and everything the caller said was an affirmation."""
    # the same filter as _answers_consent: a caller turn of controls or other spaces is a turn, and it is no yes
    # (AEGIS F3 round 22: dropped here but kept there, it let a "Yes." to the 911 line count as the answer)
    later = [(c, x) for sp, c, x in ordered[i + 1:] if sp in ("caller", "unknown") and x.strip(_EDGES)]
    # a low-confidence "Yes." is never a fact, so it affirms nothing (AEGIS round 11); words under a speaker label it
    # cannot read after the question are never a yes either (round 12)
    return bool(later) and all(c >= LOW_CONFIDENCE and _AFFIRM.fullmatch(_fold(x).strip()) for c, x in later)


# what may come before a strong lead-in in its sentence: greetings and fillers only (AEGIS round 11: "A lady goes I'm
# Ana Reyes", "He was like I'm Mark Diaz" passed a list of reporting verbs; the inverted default allows only these)
_OPENS_SENTENCE = re.compile(r"\s*(?:(?:hi|hello|hey|yes|yeah|okay|ok|and|so|well|oh|um|uh|hola|s[ií]|bueno|muy bien|"
                             r"buenos d[ií]as|buenas tardes|good morning|good afternoon|thanks|gracias|" +
                             "|".join(sorted(lex.HESITATIONS, key=len, reverse=True)) + r")\b[\s,]*)*",
                             re.IGNORECASE)


def _lead_prefix(m: re.Match) -> str:
    """The text of the lead-in's own sentence before the lead-in word ("Okay, and " in "Okay, and I'm Ana Reyes")."""
    return re.split(r"[.!?\n]", m.string[:m.start()])[-1]


# the turn that gives the name speaks of someone else ("my landlord ... Ana Reyes"), or the receptionist asked about
# someone else ("What is her name?", "Who is the owner?"): never the caller's own name (AEGIS round 12)
_THIRD_PARTY = re.compile(r"\b(?:my|his|her|their|our|mi|su|sus)\b(?!\s+(?:name|number|n[uú]mero|nombre|phone|cell|"
                          r"tel[eé]fono|celular|appointment|cita))|\b(?:landlord|tenant|owner|boss|wife|husband|"
                          r"mother|father|son|daughter|friend|neighbou?r|due[nñ]o|jefe|esposa|esposo)\b", re.IGNORECASE)
_ASKS_OTHER = re.compile(r"\b(?:her|his|their|owner|whose|who|landlord|tenant|su|due[nñ]o|qui[eé]n|person|"
                         r"someone|somebody|they|them|for whom|calling for|para qui[eé]n|persona|boss|wife|husband|mother|father|son|"
                         r"daughter|friend|neighbou?r|mom|dad|jefe|esposa|esposo)\b|\byour\s+[^\W\d_]+'s\b",
                         re.IGNORECASE)
# someone other than the caller, spoken of before a bare name ("Calling for the guy upstairs. Mark Diaz, 602 ...")
_OTHER_PERSON = re.compile(r"\b(?:he|she|they|him|them|his|hers|their|theirs|[eé]l|ella|ellos|ellas|guy|lady|man|woman|"
                           r"gentleman|kid|kids|tenant|landlord|owner|boss|wife|husband|mother|father|mom|dad|son|"
                           r"daughter|friend|neighbou?r|roommate|brother|sister|grandma|grandmother|grandpa|"
                           r"grandfather|calling for|on behalf|de parte|due[nñ]o|jefe|esposa|esposo|mam[aá]|pap[aá]|"
                           r"hijo|hija|amigo|amiga|vecino|vecina|inquilino|se[nñ]or|se[nñ]ora)\b", re.IGNORECASE)
# a name the caller gave without "I'm" / "my name is" / "this is" counts only as the answer to a question for the
# caller's own name (AEGIS round 13: "What's your son's name?", "the person you're calling for", a bare "Mark Diaz,
# 602 ..." after "Calling for the guy upstairs." were all reported as the caller's)
_ASKS_OWN = re.compile(r"\b(?:(?:what'?s|what is|may i (?:have|get)|can i (?:have|get)|could i (?:have|get)) your (?:full )?"
                       r"name|who am i speaking (?:with|to)|(?:cu[aá]l es|me da|me puede dar) su nombre|"
                       r"con qui[eé]n hablo)\b", re.IGNORECASE)


def _names(trusted: list[str], confirmations: Optional[list[str]] = None) -> list[str]:
    """Names the caller gave; with ``confirmations`` (the trusted receptionist turns), only those it repeated."""
    said = {m.group(1).casefold() for x in confirmations if "?" not in x and "¿" not in x
            for m in [_CONFIRM_LINE.fullmatch(_fold(x).strip())] if m} \
        if confirmations is not None else None
    names: list[str] = []
    for x in trusted:
        x = _fold(x)
        for m in list(_LEAD_NAME.finditer(x)) + list(_WEAK_LEAD_NAME.finditer(x)) + \
                list(_NAME_THEN_NUMBER.finditer(x)):
            cand = m.group(1)
            words = cand.split()
            if not all(w[0].isupper() for w in words):
                continue                   # the lead-in match is case-blind; the name itself must be capitalised
            if any(w.casefold() in _NOT_NAME_WORD for w in words) or _HEALTH.search(cand):
                continue
            if re.search(r"'s?$", words[-1]) or re.match(r"\s*'", x[m.end(1):]):
                continue                   # "I'm Ana Reyes's husband": a possessive names someone else (AEGIS round 5)
            before, after = x[:m.start(1)], re.split(r"[.!?\n]", x[m.end(1):])[0]
            if m.re is not _LEAD_NAME and (re.search(r"[?¿]", before[-60:]) or
                                           re.search(r"\b(?:my|his|her|their|our|mi|su|sus)\b", before[-60:], re.IGNORECASE)):
                continue                   # "... my boss? Ana Reyes, 602 ...": someone the caller spoke of (round 9)
            if m.re is _LEAD_NAME and not _OPENS_SENTENCE.fullmatch(_lead_prefix(m)):
                continue                   # "A lady goes I'm Ana Reyes": reported speech (AEGIS rounds 10-11)
            if m.re is _LEAD_NAME and not re.match(rf"\s*(?:[,.;:!?]|$|and\b|y\b|{_NUM_TEXT})", x[m.end(1):], re.IGNORECASE):
                continue                   # "I'm Ana Reyes daughter": the name must end there (AEGIS round 11)
            if re.search(r"\b(?:she|he|they|her|his|their|ella|[eé]l)\b", after, re.IGNORECASE):
                continue                   # "The name is Ana Reyes, she's my tenant" (AEGIS round 9)
            if said is not None and cand.casefold() not in said:
                continue                   # nobody confirmed it: a landlord, a business, a mother is never a name
            if cand not in names:
                names.append(cand)
    return names


def _warns(text: str) -> bool:
    """Any wording that might describe an emergency (the deliberately broad net), 911 in any spelling included."""
    return bool(_EMERGENCY.search(text) or _EMERGENCY_WORDS.search(text) or lex.NINE_ONE_ONE.search(text))


def _closer_only(text: str) -> bool:
    """A caller turn that is only a plain no or a closer from the shared closed list ("No, I'm fine", "It's not an
    emergency"), said as a statement by a readable turn: it answers the receptionist's question and describes
    nothing. The raw turn is given, so "¿No" is read as the question it is (rt-gremlin R2)."""
    return lex.closer_answer(text)


def _edges(text: str, keep: int = 160) -> str:
    """A long turn's two ends (a phrase that crosses into the next turn sits at an end)."""
    return text if len(text) <= 2 * keep else text[:keep] + " | " + text[-keep:]


def _possible_emergency(caller_texts: list[str], unknown_text: list[str]) -> bool:
    """The CHECK NOW net over every caller turn and every unreadable-speaker turn, then over every run of
    ``WINDOW_TURNS`` consecutive caller turns read together (hesitation-only turns skipped, long turns by their ends,
    so the work stays linear in the transcript). Every turn is read through ``lex.cue_fold``, the one normalization
    the voice brain reads its cues through too (AEGIS rt-gremlin R5: a soft hyphen or a zero-width space inside
    "gunshots" hid the only alert; mojibake is repaired the same way, R1)."""
    texts = [lex.cue_fold(x) for x in caller_texts if not _closer_only(x)]
    if any(_warns(x) for x in texts + [lex.cue_fold(x) for x in unknown_text]):
        return True
    words = [x for x in texts if lex.without_hesitations(x)]
    return any(_warns(" ".join(_edges(x) for x in words[i:i + WINDOW_TURNS]))
               for i in range(max(0, len(words) - 1)))


def summarize(transcript: dict, pack: Optional[dict] = None) -> Summary:
    if not isinstance(transcript, dict):
        raise ValueError("a transcript must be an object")
    tid = transcript.get("transcript_id")
    if not isinstance(tid, str) or not tid:
        raise ValueError("transcript_id is required")
    turns = transcript.get("turns")
    if not isinstance(turns, list):
        raise ValueError("turns must be a list")
    if len(turns) > MAX_TURNS:
        raise ValueError("too many turns")
    pack = pack if isinstance(pack, dict) else {}
    notes: list[str] = []
    caller, agent = [], []
    unknown_text: list[str] = []
    ordered: list[tuple[str, Fraction, str]] = []
    for t in turns:
        if not isinstance(t, dict) or not isinstance(t.get("text", ""), str):
            raise ValueError("every turn needs a text")
        if lex.normalized_length(t.get("text") or "") > MAX_TURN_TEXT:
            raise ValueError("a turn is too long once normalised")    # RR-F1b: bounded AFTER NFKC
        speaker = t.get("speaker")
        if type(speaker) is str and speaker.strip().rstrip(":").strip().casefold() == "caller":
            speaker = "caller"         # "Caller" is the caller; the receptionist label stays exact (AEGIS round 6)
        if speaker not in ("caller", "agent"):
            notes.append("unknown_speaker_ignored")   # never read as the receptionist (AEGIS F3 round 4)
            if (t.get("text") or "").strip(_EDGES):   # the same filter as the consent rules (AEGIS F3 round 23)
                unknown_text.append(t.get("text"))  # never a fact, but never "nothing said" either (round 8)
                ordered.append(("unknown", Fraction(0), t.get("text")))   # ... and never a yes (round 12)
            continue
        (caller if speaker == "caller" else agent).append((_confidence(t.get("confidence")), t.get("text") or ""))
        ordered.append((speaker, _confidence(t.get("confidence")), t.get("text") or ""))
    spoken = [(c, x) for c, x in caller
              if x.strip() and not re.fullmatch(r"\[silence[\s:\-–—]*(?:\d+\s*(?:s|secs?|seconds)?)?\s*\]", x.strip(),
                                                re.IGNORECASE)]
    # "[silence - ...there's a fire]" carries words: it is speech, not silence (AEGIS round 6)
    trusted = [x for c, x in spoken if c >= LOW_CONFIDENCE]
    flagged = any(c < LOW_CONFIDENCE for c, _ in spoken)
    if flagged:
        notes.append("low_confidence_turn_not_used")

    rejected_numbers: set[str] = set()
    callback, corrected = _callback(trusted, notes, rejected_numbers)
    agent_trusted = [x for c, x in agent if c >= LOW_CONFIDENCE]       # a receptionist turn is checked too
    names = _names(trusted, agent_trusted)
    if not names and _names(trusted):
        notes.append("name_not_confirmed")
    name = names[0] if len(names) == 1 else None
    if name:                           # the caller said no after the confirmation ("No, I'm Ana Ruiz"): no name (round 8)
        at = [i for i, (sp, c, x) in enumerate(ordered) if sp == "agent" and c >= LOW_CONFIDENCE
              and (m := _CONFIRM_LINE.fullmatch(_fold(x).strip())) and m.group(1).casefold() == name.casefold()
              and _clean_confirmation(_fold(x))]
        # after the confirmation the caller may only affirm ("Yes.", "That's right", "Sí"); anything else ("Nah",
        # "Incorrecto", "Actually, I'm Ana Ruiz") withholds the name (AEGIS round 9: the inverted default)
        if not at or not _affirmed(ordered, at[-1]):     # and a "yes" must come (AEGIS round 10)
            name = None
            notes.append("name_denied")
    if name:                           # someone the caller speaks of, not the caller (AEGIS round 12)
        for i, (sp, c, x) in enumerate(ordered):
            at_name = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", _fold(x))
            if sp != "caller" or not at_name:
                continue
            x = _fold(x)[:at_name.end()]   # what the caller said up to the name
            prev_agent = next((y for sp2, _, y in reversed(ordered[:i]) if sp2 == "agent" and y.strip()), "")
            full = _fold(ordered[i][2])
            said_after = _fold(ordered[i][2])[at_name.end():] + " " + \
                " ".join(_fold(y) for sp2, _, y in ordered[i + 1:] if sp2 in ("caller", "unknown"))
            lead = any(m.group(1).casefold() == name.casefold() and m.start(1) == at_name.start()
                       for m in list(_LEAD_NAME.finditer(full)) + list(_WEAK_LEAD_NAME.finditer(full)))
            first_agent = next((y for sp2, _, y in ordered if sp2 == "agent" and y.strip()), "")
            said_before = " ".join(_fold(y) for sp2, _, y in ordered[:i] if sp2 in ("caller", "unknown")) + " " + x
            bare_ok = _ASKS_OWN.search(_fold(prev_agent)) or \
                (prev_agent == first_agent and not _OTHER_PERSON.search(said_before))
            # after the name the caller may say only plain words (a number, a correction, a yes): anything else may
            # say the name is someone else's ("Mark Diaz, 602 ... He's my son", "That's my nephew"; AEGIS rounds
            # 14-15: the inverted default, after a list of relation words was out-named)
            after_plain = all(_PLAIN_WORDS.fullmatch(w) for sentence in re.split(r"[!?\n]|\.(?!\d)", said_after)
                              for w in re.findall(r"[^\W\d_][\w']*", _NUM.sub(" ", sentence.replace(name.casefold(), " ")
                                                                                .replace(name, " "))))
            if not after_plain or _THIRD_PARTY.search(_fold(x)) or _ASKS_OTHER.search(_ASKS_OWN.sub(" ", _fold(prev_agent))) or (not lead and not bare_ok):
                name = None
                notes.append("name_of_someone_else")
            break
    if len(names) > 1:
        notes.append("ambiguous_name:" + "|".join(names))

    spoken_agent = [(c, x) for c, x in agent if x.strip()]      # an empty receptionist turn is not a turn (round 7)
    readings = [_said_911(_fold(x), _fold(spoken_agent[i - 1][1]) if i else None)
                for i, (c, x) in enumerate(spoken_agent) if c >= LOW_CONFIDENCE]
    emergency = "urgent" in readings
    if not emergency and "ambiguous" in readings:
        notes.append("911_instruction_after_unfinished_turn")
    # the CHECK NOW net also reads low-confidence words: they are never a fact, but they can still be a warning
    # ... and the words of turns whose speaker label it cannot read (AEGIS round 8), and an ambiguous 911 instruction
    # RR-F1b: 911 in any spelling counts; a turn that is only a plain no or a closer ("No, it's not an emergency")
    # carries nothing; and caller turns are also read WINDOW_TURNS at a time, so a phrase split across turns ("He's
    # not" / "moving") is caught (a phrase split over more turns than that is a disclosed limit)
    possible = not emergency and ("ambiguous" in readings or _possible_emergency([x for _, x in spoken], unknown_text))
    if possible:
        notes.append("possible_emergency")
    # the callback is the number the receptionist asked about in the fixed consent question ("Is 602 555 0101 the best
    # number to call you back?"), that the caller gave, and that the caller then only affirmed; anything else is no
    # callback and a person checks the recording (Andre's ruling, Nov 27 2026, option (a): an explicit yes to "call
    # you back at this number" settles what the caller said about it before or after, which no word list could)
    said_numbers = {"+1" + "".join(m.groups()) for x in trusted for m in _NUM.finditer(_fold(x))}
    consent = None
    for i, (sp, c, x) in enumerate(ordered):
        m = _CONSENT.fullmatch(_fold(x).strip(_EDGES))
        if sp == "agent" and c >= LOW_CONFIDENCE and m:
            nums = {"+1" + "".join(n.groups()) for n in _NUM.finditer(m.group(1) or m.group(2))}
            consent = (nums.pop(), i) if len(nums) == 1 else None
    if consent and consent[0] in said_numbers and _answers_consent(ordered, consent[1]):
        if callback != consent[0]:
            notes.append("callback_from_consent_question")
        if consent[0] in rejected_numbers or (callback is not None and callback != consent[0]):
            notes.append("caller_doubted_this_number_earlier")   # the yes stands; a person may want to listen
        callback = consent[0]
    else:
        if callback is not None:
            notes.append("callback_not_confirmed")
        callback = None
    # the receptionist's fixed confirmation line ("Let me confirm: Ana Reyes, at 602 555 0202.") is checked against
    # the callback: any number it names that is not the callback is flagged (AEGIS F3 round 20: compared with the
    # last receptionist number, which is always the consent question's, the check could never fire)
    confirmed = ["+1" + "".join(m) for x in agent_trusted
                 if _CONFIRM_LINE.fullmatch(_fold(x).strip()) or _CONFIRM_NUMBER_LINE.fullmatch(_fold(x).strip())
                 for m in _NUM.findall(_fold(x))]                                  # NFKC: "602\xa0555"
    if callback and any(n != callback for n in confirmed):
        notes.append("confirmation_disagrees_with_caller")
    need = _need(trusted, pack, emergency, bool(spoken))
    if (flagged or unknown_text) and need == "long_silence":
        need = "unclear"               # words were spoken but not heard clearly: never "nothing said" (AEGIS round 5)
    urgency = "emergency" if emergency else "routine"

    if emergency:
        action = "Caller was told to hang up and dial 911; alert the owner now."
    elif possible:
        action = (f"The caller's words may describe an emergency and no 911 instruction was given; call back now"
                  f"{' at ' + callback if callback else ''}.")
    elif flagged and (need in ("spam_call", "wrong_number", "long_silence", "unclear") or not callback):
        action = ("Part of the call could not be heard clearly; review the recording"
                  f"{' and call back at ' + callback if callback else ''}.")
    elif unknown_text and not callback:
        action = "Part of the call had a speaker label that could not be read; review the recording."
    elif need == "long_silence" and not spoken and not unknown_text and not callback and "ambiguous_number" not in notes \
            and "callback_not_confirmed" not in notes and not rejected_numbers:
        action = "No follow-up needed."    # only a call where nothing was said (AEGIS round 7: the inverted default)
    elif need in ("spam_call", "wrong_number") and not callback and "ambiguous_number" not in notes \
            and "callback_not_confirmed" not in notes and not rejected_numbers:
        action = "Looks like spam or a wrong number; a person should confirm before closing it."
    elif callback:
        action = f"Call back at {callback}."
    elif "ambiguous_number" in notes or "callback_not_confirmed" in notes or rejected_numbers:
        # RR-F1b: a number the caller said with a negation ("I can't take calls at 602 ...") is an unconfirmed
        # number, never "no callback number given"
        action = "The callback number was not confirmed; check the recording before calling back."
    else:
        action = "No callback number given; no follow-up possible by phone."

    def render(who_name: Optional[str]) -> str:
        who = who_name or ("caller (ambiguous name)" if len(names) > 1 else "caller (no name given)")
        label = need.replace("_", " ")
        if need not in FIXED_NEEDS and need not in KNOWN_PACK_LABELS or _HEALTH.search(label) or \
                (pack.get("health_sensitive") is True and need not in FIXED_NEEDS):
            label = "appointment request"   # a health pack's own category names are never spoken
        return (f"{'URGENT: ' if emergency else 'CHECK NOW: ' if possible else ''}{who}"
                f"{', ' + callback if callback else ''} - {label}. {action}"
                f"{' A low-confidence turn was ignored.' if flagged else ''}")
    text = render(name)
    if _HEALTH.search(text):           # a name the filters missed: leave it out, never refuse the summary
        name, text = None, render(None)
        notes.append("name_withheld_health_term")
    return Summary(tid, name, callback, need, urgency, action, flagged, corrected, text, tuple(notes), possible)
