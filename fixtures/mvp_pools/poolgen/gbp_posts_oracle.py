"""Independent oracle for the SEO-L2 Business Profile posts set.

Re-derives every field of every answer row (each item's outcome and reason, the whole draft with its summary parts,
facts, schedule window and digest, and each schedule request's status, reason and publish window) from the client
record alone. It imports nothing from the generator or the agent, only ``common``. It is written differently from the
agent on purpose: the rules are a table of named checks applied in order; times are compared as "YYYY-MM-DDTHH:MM"
strings (which sort as times do); contact details are found by scanning whitespace tokens and digit runs, not by the
agent's regular expressions; links are split by hand, not matched by one pattern. It holds its own copy of the
published contracts the agent and the generator also hold: the rule order, the discount template, the 1500-character
summary cap, the seven-day update window and the digest's field list, so a wrong contract would be wrong in all three.

How its text rules differ from the agent's (lead rulings seo-l2-r2 item 4 and seo-l2-r3 item 4):
- contact shape: a fixed whitelist string of characters (ASCII letters and digits, the Spanish letters, ¿ ¡, space and
  ``, ! ? ' - .``) checked one by one, then the text split at every "." (``dots_ok``): the piece before each dot must
  end in a letter or digit, and the piece after it must be empty at the end of the text or start with a space and a capital
  (optionally after one ¿ or ¡); the agent walks the text and tests ``str.isalpha`` / ``str.isupper`` with a look at
  the next characters.
- contact words (lead ruling seo-l2-r3 item 4): built here, not copied. The top-level words come from an IANA-style
  list written out by kind (legacy, commerce, new generic, country codes) less this file's own ``ORDINARY`` words,
  with the commerce TLDs always kept; the spelled dots are named by language; the apps are a table of display names
  and the spellings a post may use, made into one set by lower-casing and removing spaces. Joined spellings are found
  by cutting the text's words, concatenated, at word boundaries over spans of one to three words (``names_app``); a
  spelled dot at a word's end, or inside it, by cutting none or two to twelve letters off its end
  (``spelled_dot_inside``); "arroba" anywhere in a word with ``str.find``; the handle phrases (lead ruling seo-l2-r4)
  from a table of spoken phrases cut like the apps, and a follow verb with us / nos by searching the space-joined
  words (``asks_to_be_followed``). The agent uses literal sets, a regular expression and joined windows.
- number words: no stems. ``_written_numbers`` writes out every number from 0 to 1000 in English and Spanish
  (masculine and feminine), every ordinal from 1st to 100th in both (Spanish compounds joined and spaced, both
  genders, both numbers), the Spanish partitives 11 to 20 (-avo, -ava and plurals), the plurals of the English
  ordinals and of hundred and thousand, and a fixed list of fraction, multiplier and money words, less "uno" and
  "una" (also the articles); a text is refused when one of its words is in that set. The agent matches stems inside words instead,
  so it refuses more ("familia", "weight"); the oracle refuses only what it wrote out.
- date words: month and weekday names built from parts (day stems plus "day", names cut to three letters for the
  abbreviations) plus fixed day, year and holiday words.

Rule order (first that holds): regulated vertical, regulated goods, any hotel item, text not plain, phone, email,
link, handle, the contact shape or a contact word, a digit or a number word, a date word, a missing title (offer,
event) or text (update), missing offer dates then times, missing event dates, one event time only, an inverted window,
an end at or before ``now``, an offer with a button, a CALL button with a link, another button without one, a link off
the client's https host, a summary over 1500 characters, a duplicate of an earlier item. Schedule: tampered draft
(never, here: the oracle builds the draft), no approval, a spent approval id, an approval naming another client, item
or digest, not approved, an approver with no letter or digit or not plain, ``now`` at or after the window end;
otherwise planned from the later of ``now`` and the window start.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import date, timedelta

from . import common

CASES = frozenset({
    "offer_percent", "offer_amount", "offer_plain", "offer_extras", "offer_ongoing", "offer_last_minute",
    "offer_discount_only", "offer_redeem_subdomain", "event_timed", "event_all_day", "event_today", "event_button",
    "event_multi_day", "update_plain", "update_button", "update_call", "summary_at_limit", "update_subdomain_link",
    "regulated_goods", "text_not_plain", "phone_in_text", "link_in_text", "handle_in_text", "number_in_text",
    "contact_spelled", "contact_class", "number_word_in_text", "date_in_text", "aegis_contact", "aegis_number",
    "aegis_date", "hotel_offer", "hotel_deal", "hotel_plain", "hotel_aegis",
    "offer_needs_title", "event_needs_title", "update_needs_text", "offer_needs_dates", "offer_needs_times",
    "event_needs_dates", "event_times_partial", "window_inverted", "offer_expired", "offer_expired_edge", "event_over",
    "event_over_edge", "offer_takes_no_button", "call_takes_no_link", "button_needs_link", "link_offsite",
    "link_lookalike", "link_not_https", "summary_too_long", "duplicate_item", "regulated_vertical"})
SCHEDULE_CASES = frozenset({"sched_approved", "sched_missing", "sched_reused", "sched_wrong_digest",
                            "sched_other_item", "sched_rejected", "sched_unnamed", "sched_window_passed",
                            "sched_window_after"})
FIELDS = ("title", "details", "start", "start_time", "end", "end_time", "discount", "coupon_code", "terms",
          "redeem_url", "cta")
SPANISH_LETTERS = "áéíóúñüÁÉÍÓÚÑÜ¿¡"
CAP = 1500
UPDATE_DAYS = 7
SIGNED = ["client_id", "item_id", "kind", "language", "title", "summary", "summary_parts", "start", "start_time",
          "end", "end_time", "cta", "coupon_code", "terms", "redeem_url", "window_start", "window_end", "facts",
          "free_text_present", "approver_checks", "approval_required"]
# The published approver checks, this file's own copy of the contract (lead ruling seo-l2-r4 item 1: signed).
CHECKS = [
    "The text contains nothing offensive, sexually explicit, violent or otherwise prohibited by Google's content "
    "policies.",
    "Every claim in the details is true and current.",
    "The item's regulated-goods declaration is right.",
    "The text holds no contact detail in any form: no phone number, email address, web address or domain (also "
    "spelled out, split by spaces or dots, or joined into one word, such as \"elcafe punto es\" or \"elcafedotco\"), "
    "and no social or messaging handle or app name, however written. This module's contact checks cannot be "
    "complete.",
    "The text holds no price, count or date in any form; those come only from the structured fields.",
]


# ---------------------------------------------------------------- text checks
def plain(t: str) -> bool:
    if unicodedata.normalize("NFKC", t) != t:
        return False
    for ch in t:
        if not (32 <= ord(ch) <= 126) and ch not in SPANISH_LETTERS:
            return False
    return not (t.startswith(" ") or t.endswith(" ") or "  " in t)


def has_phone(t: str) -> bool:
    """Seven or more digits in a run where at most three phone separators sit between two digits."""
    digits, gap = 0, 0
    for ch in t:
        if ch.isdigit():
            digits, gap = digits + 1, 0
            if digits >= 7:
                return True
        elif ch in " ().+-\t" and digits:
            gap += 1
            if gap > 3:
                digits, gap = 0, 0
        else:
            digits, gap = 0, 0
    return False


def _tokens(t: str) -> list:
    return [w.strip(",;:!?()\"'") for w in t.split()]


def has_email(t: str) -> bool:
    for w in _tokens(t):
        user, at, dom = w.partition("@")
        if at and user and "." in dom.strip(".") and dom.split(".")[0]:
            return True
    return False


def has_link(t: str) -> bool:
    for w in _tokens(t):
        low = w.lower()
        if low.startswith(("http://", "https://", "www.")) or "://" in low:
            return True
        core = low.rstrip(".")
        if "." in core:
            last = core.rsplit(".", 1)[1]
            head = core.rsplit(".", 1)[0]
            if len(last) >= 2 and last.isalpha() and last.isascii() and head and \
                    all(ch.isascii() and (ch.isalnum() or ch in "-.") for ch in head):
                return True
    return False


def has_handle(t: str) -> bool:
    return any(w.startswith("@") and len(w) > 1 and (w[1].isascii() and (w[1].isalnum() or w[1] == "_"))
               for w in t.split())


# ---------------------------------------------------------------- word lists (built here, not copied from the agent)
_ACCENTS = str.maketrans("áéíóúüñÁÉÍÓÚÜÑ", "aeiouunaeiouun")


def words_of(t: str) -> set:
    """Lower-cased runs of letters with the Spanish accents and the tilde taken off."""
    spaced = "".join(ch if ch.isalpha() else " " for ch in t)
    return set(spaced.lower().translate(_ACCENTS).split())


_EN_UNITS = "zero one two three four five six seven eight nine".split()
_EN_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_EN_TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty", 7: "seventy", 8: "eighty", 9: "ninety"}
_EN_NTH = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
           "twelve": "twelfth"}
_ES_UNITS = "cero uno dos tres cuatro cinco seis siete ocho nueve".split()
_ES_TEENS = "diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve".split()
_ES_TWENTIES = ["veinte", "veintiuno", "veintidos", "veintitres", "veinticuatro", "veinticinco", "veintiseis",
                "veintisiete", "veintiocho", "veintinueve"]
_ES_TENS = {3: "treinta", 4: "cuarenta", 5: "cincuenta", 6: "sesenta", 7: "setenta", 8: "ochenta", 9: "noventa"}
_ES_HUNDREDS = {1: "ciento", 2: "doscientos", 3: "trescientos", 4: "cuatrocientos", 5: "quinientos",
                6: "seiscientos", 7: "setecientos", 8: "ochocientos", 9: "novecientos"}
_ES_ORD_UNITS = ["", "primero", "segundo", "tercero", "cuarto", "quinto", "sexto", "septimo", "octavo", "noveno"]
_ES_ORD_TENS = {1: "decimo", 2: "vigesimo", 3: "trigesimo", 4: "cuadragesimo", 5: "quincuagesimo",
                6: "sexagesimo", 7: "septuagesimo", 8: "octogesimo", 9: "nonagesimo"}


def _en(n: int) -> str:
    if n < 10:
        return _EN_UNITS[n]
    if n < 20:
        return _EN_TEENS[n - 10]
    if n < 100:
        return _EN_TENS[n // 10] + ("-" + _EN_UNITS[n % 10] if n % 10 else "")
    if n < 1000:
        return _EN_UNITS[n // 100] + " hundred" + (" " + _en(n % 100) if n % 100 else "")
    return "one thousand"


def _en_nth(n: int) -> str:
    if n == 100:
        return "hundredth"
    if n >= 20 and n % 10:
        return _EN_TENS[n // 10] + "-" + _en_nth(n % 10)
    w = _en(n)
    if w in _EN_NTH:
        return _EN_NTH[w]
    return w[:-1] + "ieth" if w.endswith("y") else w + "th"


def _es(n: int) -> str:
    if n < 10:
        return _ES_UNITS[n]
    if n < 20:
        return _ES_TEENS[n - 10]
    if n < 30:
        return _ES_TWENTIES[n - 20]
    if n < 100:
        return _ES_TENS[n // 10] + (" y " + _ES_UNITS[n % 10] if n % 10 else "")
    if n == 100:
        return "cien"
    if n < 1000:
        return _ES_HUNDREDS[n // 100] + (" " + _es(n % 100) if n % 100 else "")
    return "mil"


def _es_nth(n: int) -> list:
    """Every spelling of the Spanish ordinal (1..100): joined and spaced compounds, both genders, both numbers."""
    if n == 100:
        bases = ["centesimo"]
    elif n < 10:
        bases = [_ES_ORD_UNITS[n]] + (["primer"] if n == 1 else ["tercer"] if n == 3 else [])
    else:
        tens, unit = _ES_ORD_TENS[n // 10], _ES_ORD_UNITS[n % 10]
        bases = [tens] if not unit else [tens + unit, tens + " " + unit]
        if n == 11:
            bases.append("undecimo")
        if n == 12:
            bases.append("duodecimo")
    out = []
    for b in bases:
        out.append(b)
        if b.endswith("o"):
            out += [b[:-1] + "a", b + "s", b[:-1] + "as"]
            if " " in b:
                head, tail = b.split(" ")
                out += [head[:-1] + "a " + tail[:-1] + "a", head + "s " + tail + "s",
                        head[:-1] + "as " + tail[:-1] + "as"]
    return out


def _feminine(t: str) -> str:
    """"uno" -> "una", "veintiuno" -> "veintiuna", "doscientos" -> "doscientas"."""
    out = []
    for w in t.split():
        if w.endswith("uno"):
            w = w[:-1] + "a"
        out.append(w.replace("ientos", "ientas"))
    return " ".join(out)


def _written_numbers() -> set:
    cardinals, ordinals = [], []
    for n in range(1001):
        cardinals += [_en(n), _es(n), _feminine(_es(n))]
    for n in range(1, 101):
        ordinals.append(_en_nth(n))
        ordinals += _es_nth(n)
    for n in range(11, 21):
        base = _es(n) if n < 20 else "veinte"
        ordinals += [base + "avo", base + "ava", base + "avos", base + "avas"]
    words = set()
    for t in cardinals + ordinals:
        words |= words_of(t)
    words.discard("y")                                    # "treinta y uno": the joiner is not a number
    words |= {w + "s" for t in ordinals for w in words_of(t) if w.endswith("th")}
    words |= {"hundreds", "thousands"}
    words |= {"veintiun", "veintiuna", "zeroth", "thousandth", "millionth", "billionth", "million", "millions",
              "billion", "billions", "trillion", "trillions", "half", "halves", "quarter", "quarters", "dozen",
              "dozens", "percent", "percentage", "dollar", "dollars", "cent", "cents", "couple", "couples", "double",
              "doubles", "doubled", "twice", "thrice", "triple", "triples", "tripled", "quadruple", "pair", "pairs",
              "millon", "millones", "billon", "billones", "milesimo", "milesima", "milesimos", "milesimas", "mitad",
              "mitades", "medio", "media", "docena", "docenas", "porciento", "dolar", "dolares", "centavo",
              "centavos", "doble", "dobles", "par", "pares"}
    return words - {"uno", "una"}                       # also the Spanish articles: not number words here


FIGURES = _written_numbers()
_DAYS_EN = ("mon", "tues", "wednes", "thurs", "fri", "satur", "sun")
_MONTHS_EN = "january february march april may june july august september october november december".split()
_MONTHS_ES = ("enero febrero marzo abril mayo junio julio agosto septiembre setiembre octubre noviembre "
              "diciembre").split()
_DAYS_ES = "lunes martes miercoles jueves viernes sabado domingo".split()
CALENDAR = ({d + "day" for d in _DAYS_EN} | {d + "days" for d in _DAYS_EN} | set(_MONTHS_EN) | set(_MONTHS_ES) |
            set(_DAYS_ES) | {"sabados", "domingos"} |
            {m[:3] for m in _MONTHS_EN + _MONTHS_ES if m != "setiembre"} |
            {"sept", "tue", "tues", "wed", "thu", "thur", "thurs", "sat"} |
            {d[:3] for d in _DAYS_EN} | {d[:3] for d in _DAYS_ES} |
            set("today tonight tomorrow yesterday weekend weekends weekday weekdays year years christmas xmas eve "
                "halloween thanksgiving easter hoy manana mananas ayer anoche semana semanas finde findes ano anos "
                "navidad navidades nochebuena nochevieja pascua pascuas".split()))
# Top-level domains, IANA-style, written out here by kind (lead ruling seo-l2-r3 item 4: not copied from the agent).
# A TLD is a contact word when it stands alone, unless it is an ordinary English or Spanish word or abbreviation
# (ORDINARY); the commerce TLDs always count, since "shop online" style text names a web shop.
IANA_LEGACY = "com net org edu gov mil int info biz name pro aero coop museum mobi jobs travel tel cat asia post"
IANA_COMMERCE = "shop store app site online"
IANA_NEW = "xyz top club web blog cafe bar menu pizza restaurant salon dental clinic auto"
IANA_COUNTRY = "us mx es co ar cl pe ve ec gt cr pa do pr uy py bo hn sv ni cu ca io tv me ai gg"
ORDINARY = frozenset(("name pro coop museum jobs travel tel cat asia post top club web blog cafe bar menu pizza "
                      "restaurant salon dental clinic auto mil us es co ve pa do pr ca tv me ai ni").split())
TLDS = (set((IANA_LEGACY + " " + IANA_NEW + " " + IANA_COUNTRY).split()) - ORDINARY) | set(IANA_COMMERCE.split())
SPELLED_DOT = ("dot", "dott", "punto", "pto", "ponto")        # English, Italian, Spanish, abbreviated, Portuguese
CONTACT_TALK = set(SPELLED_DOT) | {"arroba", "www", "http", "https"}
# Apps a handle lives on, by display name, with the spellings a post may use (spaces kept as written).
APPS = {"Instagram": ("Instagram", "Insta", "IG"), "Facebook": ("Face Book", "FB", "Face"), "TikTok": ("Tik Tok",),
        "Twitter": ("Twitter",), "YouTube": ("You Tube",), "WhatsApp": ("Whats App",),
        "Snapchat": ("Snap Chat", "Snap"), "Telegram": ("Telegram",), "LinkedIn": ("Linked In",),
        "Pinterest": ("Pinterest",), "Threads": ("Threads",), "Messenger": ("Messenger",), "Venmo": ("Venmo",),
        "Cash App": ("Cash App",), "Zelle": ("Zelle",), "Discord": ("Discord",), "Reddit": ("Reddit",),
        "OnlyFans": ("Only Fans",), "Linktree": ("Link Tree",), "Bitly": ("Bit Ly", "Bit", "Ly")}
APP_NAMES = {sp.lower().replace(" ", "") for spellings in APPS.values() for sp in spellings}
# Handle phrases (lead ruling seo-l2-r4 item 3), as written, made into one set by lower-casing, taking the accents off
# and removing spaces; found joined across one to three words like the apps. And a verb that asks to be followed,
# with "us" / "nos" as one of the next two words, found by searching the space-joined words.
HANDLE_SPOKEN = ("follow us", "find us", "find us at", "add us", "síguenos", "síganos", "búscanos", "búsquenos",
                 "encuéntranos", "agréganos")
HANDLE_NAMES = {h.lower().translate(_ACCENTS).replace(" ", "") for h in HANDLE_SPOKEN}
HANDLE_VERBS = ("follow", "sigue", "busca", "agrega")
WHITELIST = frozenset("abcdefghijklmnopqrstuvwxyz" "ABCDEFGHIJKLMNOPQRSTUVWXYZ" "0123456789" "áéíóúñüÁÉÍÓÚÑÜ"
                      " ,!?'-.¿¡")
LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZáéíóúñüÁÉÍÓÚÑÜ")
CAPITALS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZÁÉÍÓÚÑÜ")


def word_list(t: str) -> list:
    """``words_of`` in text order, repeats kept."""
    spaced = "".join(ch if ch.isalpha() else " " for ch in t)
    return spaced.lower().translate(_ACCENTS).split()


def dots_ok(t: str) -> bool:
    """Every dot follows a letter or digit and either ends the text or starts a new sentence: a space, then a capital,
    optionally after one inverted mark."""
    pieces = t.split(".")
    for k in range(len(pieces) - 1):
        before, after = pieces[k], pieces[k + 1]
        if not before or (before[-1] not in LETTERS and before[-1] not in "0123456789"):
            return False
        if k + 1 == len(pieces) - 1 and after == "":
            continue
        rest = after[1:]
        if rest[:1] in ("¿", "¡"):
            rest = rest[1:]
        if not after.startswith(" ") or rest[:1] not in CAPITALS or rest == "":
            return False
    return True


def names_one_of(ws: list, names: set) -> bool:
    """One of ``names`` spelled across one to three adjacent words, cut at word boundaries."""
    joined, cuts = "".join(ws), [0]
    for w in ws:
        cuts.append(cuts[-1] + len(w))
    for i in range(len(ws)):
        for j in range(i + 1, min(i + 3, len(ws)) + 1):
            if joined[cuts[i]:cuts[j]] in names:
                return True
    return False


def names_app(ws: list) -> bool:
    """An app name (or "www") spelled across one to three adjacent words."""
    return names_one_of(ws, APP_NAMES | {"www"})


def spelled_dot_inside(w: str) -> bool:
    """A word that ends in a spelled dot ("elcafepunto"), or in a spelled dot plus two to twelve letters
    ("elcafepuntoes", "elcafedotrestaurant")."""
    return w.endswith(SPELLED_DOT) or any(w[:-k].endswith(SPELLED_DOT) for k in range(2, 13) if len(w) > k)


def asks_to_be_followed(ws: list) -> bool:
    """Handle phrases joined or split (``HANDLE_NAMES``), or a ``HANDLE_VERBS`` verb with "us" or "nos" one or two
    words later."""
    if names_one_of(ws, HANDLE_NAMES):
        return True
    spoken = " " + " ".join(ws) + " "
    for v in HANDLE_VERBS:
        for o in ("us", "nos"):
            if f" {v} {o} " in spoken or any(f" {v} {w} {o} " in spoken for w in set(ws)):
                return True
    return False


def has_contact_class(t: str) -> bool:
    """The allowed shape (whitelist, then the dot rule) and the contact words, apps and handle phrases."""
    if not set(t) <= WHITELIST or not dots_ok(t):
        return True
    ws = word_list(t)
    if set(ws) & (TLDS | CONTACT_TALK | APP_NAMES) or \
            any(w[:3] == "www" or spelled_dot_inside(w) or w.find("arroba") >= 0 for w in ws):
        return True
    if names_app(ws) or "X" in "".join(ch if ch.isalpha() else " " for ch in t).split():
        return True
    return asks_to_be_followed(ws)


def on_site(url, host: str) -> bool:
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    rest = url[len("https://"):]
    h = rest.split("/", 1)[0]
    if not h or any(not (ch.islower() or ch.isdigit() or ch in ".-") or not ch.isascii() for ch in h):
        return False
    if " " in rest:
        return False
    return h == host or h.endswith("." + host)


# ---------------------------------------------------------------- times as strings
def _plus_day(d: str) -> str:
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


def bounds(it: dict) -> tuple[str, str]:
    if it.get("start_time") is None and it["kind"] == "event":
        return it["start"] + "T00:00", _plus_day(it["end"]) + "T00:00"
    return f"{it['start']}T{it['start_time']}", f"{it['end']}T{it['end_time']}"


def _add_days(stamp: str, n: int) -> str:
    return (date.fromisoformat(stamp[:10]) + timedelta(days=n)).isoformat() + stamp[10:]


# ---------------------------------------------------------------- drafting
def money(disc: dict, lang: str) -> str:
    tail = " off" if lang == "en" else " de descuento"
    if "percent" in disc:
        return str(disc["percent"]) + "%" + tail
    dollars, cents = divmod(disc["amount_cents"], 100)
    return "$" + f"{dollars:,}" + ("" if cents == 0 else "." + str(cents).zfill(2)) + tail


def parts_of(it: dict, iid: str, lang: str) -> list:
    out = []
    if it.get("discount"):
        out.append([money(it["discount"], lang), iid + "#discount"])
    if it.get("details"):
        out += ([[". ", None]] if out else []) + [[it["details"], iid + "#details"]]
    return out


def _texts(it: dict) -> list:
    return [it[f] for f in ("title", "details", "terms") if it.get(f) is not None]


def _links(it: dict) -> list:
    out = []
    cta = it.get("cta")
    if cta and cta["type"] != "CALL":
        out.append(cta["url"])
    if it.get("redeem_url") is not None:
        out.append(it["redeem_url"])
    return out


def _same(it: dict) -> str:
    return json.dumps([it["kind"]] + [it.get(f) for f in ("title", "details", "discount", "start", "start_time",
                                                           "end", "end_time")], sort_keys=True)


RULES = (
    ("regulated_vertical", lambda it, b: b["vertical"] == "insurance_agency"),
    ("regulated_goods", lambda it, b: it["regulated"] != "none"),
    ("hotel_person_writes", lambda it, b: b["vertical"] == "hotel"),
    ("text_not_plain", lambda it, b: not all(plain(t) for t in _texts(it))),
    ("phone_in_text", lambda it, b: any(has_phone(t) for t in _texts(it))),
    ("email_in_text", lambda it, b: any(has_email(t) for t in _texts(it))),
    ("link_in_text", lambda it, b: any(has_link(t) for t in _texts(it))),
    ("handle_in_text", lambda it, b: any(has_handle(t) for t in _texts(it))),
    ("contact_in_text", lambda it, b: any(has_contact_class(t) for t in _texts(it))),
    ("number_in_text", lambda it, b: any(ch in "0123456789" for t in _texts(it) for ch in t) or
     any(words_of(t) & FIGURES for t in _texts(it))),
    ("date_in_text", lambda it, b: any(words_of(t) & CALENDAR for t in _texts(it))),
    ("offer_needs_title", lambda it, b: it["kind"] == "offer" and not it.get("title")),
    ("event_needs_title", lambda it, b: it["kind"] == "event" and not it.get("title")),
    ("update_needs_text", lambda it, b: it["kind"] == "update" and not it.get("details")),
    ("offer_needs_dates", lambda it, b: it["kind"] == "offer" and (it.get("start") is None or it.get("end") is None)),
    ("offer_needs_times", lambda it, b: it["kind"] == "offer" and
     (it.get("start_time") is None or it.get("end_time") is None)),
    ("event_needs_dates", lambda it, b: it["kind"] == "event" and (it.get("start") is None or it.get("end") is None)),
    ("event_times_partial", lambda it, b: it["kind"] == "event" and
     ((it.get("start_time") is None) ^ (it.get("end_time") is None))),
    ("window_inverted", lambda it, b: it["kind"] != "update" and bounds(it)[0] >= bounds(it)[1]),
    ("offer_expired", lambda it, b: it["kind"] == "offer" and bounds(it)[1] <= b["now"]),
    ("event_over", lambda it, b: it["kind"] == "event" and bounds(it)[1] <= b["now"]),
    ("offer_takes_no_button", lambda it, b: it["kind"] == "offer" and it.get("cta") is not None),
    ("call_takes_no_link", lambda it, b: bool(it.get("cta")) and it["cta"]["type"] == "CALL" and
     it["cta"]["url"] is not None),
    ("button_needs_link", lambda it, b: bool(it.get("cta")) and it["cta"]["type"] != "CALL" and
     it["cta"]["url"] is None),
    ("link_offsite", lambda it, b: any(not on_site(u, b["website"][len("https://"):-1]) for u in _links(it))),
    ("summary_too_long", lambda it, b: len("".join(p[0] for p in parts_of(it, it["id"], b["language"]))) > CAP),
)


def sign(b: dict, iid: str, d: dict) -> str:
    body = {k: d.get(k) for k in SIGNED}
    body.update(client_id=b["client_id"], item_id=iid, language=b["language"])
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def draft_of(b: dict, it: dict) -> dict:
    iid = it["id"]
    parts = parts_of(it, iid, b["language"])
    end = _add_days(b["now"], UPDATE_DAYS) if it["kind"] == "update" else bounds(it)[1]
    d = {"kind": it["kind"], "title": it.get("title"), "summary": "".join(p[0] for p in parts),
         "summary_parts": parts}
    for f in ("start", "start_time", "end", "end_time", "cta", "coupon_code", "terms", "redeem_url"):
        d[f] = it.get(f)
    d["window_start"], d["window_end"] = b["now"], end
    facts = {p[1] for p in parts if p[1]}
    facts |= {iid + "#" + f for f in ("title", "start", "start_time", "end", "end_time", "cta", "coupon_code", "terms",
                                      "redeem_url") if it.get(f) is not None}
    d["facts"] = sorted(facts)
    d["free_text_present"] = any(t != "" for t in _texts(it))
    d["approver_checks"] = list(CHECKS)
    d["approval_required"] = True
    d["draft_sha256"] = sign(b, iid, d)
    return d


def derive(b: dict) -> tuple[list, list]:
    if b["pack"]["status"] != "ok":
        return [], []
    rows, seen, drafts = [], [], {}
    for it in b["pack"]["items"]:
        reason = next((name for name, test in RULES if test(it, b)), None)
        if reason is None and _same(it) in seen:
            reason = "duplicate_item"
        seen.append(_same(it))
        d = None if reason else draft_of(b, it)
        if d:
            drafts[it["id"]] = d
        rows.append({"item_id": it["id"], "outcome": "refused" if reason else "draft", "reason": reason, "draft": d})
    plans = []
    for req in b["schedule_requests"]:
        d, a, at = drafts.get(req["item_id"]), req["approval"], req["now"]
        if d is None:
            plans.append({"item_id": req["item_id"], "status": "refused", "reason": "no_draft",
                          "publish_from": None, "publish_until": None})
            continue
        if a is None:
            why = "approval_missing"
        elif a["approval_id"] in req["spent"]:
            why = "approval_reused"
        elif [a["client_id"], a["item_id"], a["draft_sha256"]] != [b["client_id"], req["item_id"], d["draft_sha256"]]:
            why = "approval_mismatch"
        elif a["decision"] != "approved":
            why = "not_approved"
        elif not plain(a["approver"]) or not any(ch.isalnum() for ch in a["approver"]):
            why = "approver_unnamed"
        elif at >= d["window_end"]:
            why = "window_passed"
        else:
            why = None
        plans.append({"item_id": req["item_id"], "status": "refused" if why else "planned", "reason": why,
                      "publish_from": None if why else max(at, d["window_start"]),
                      "publish_until": None if why else d["window_end"]})
    return rows, plans


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    errors: list[str] = []
    if sorted(s["client_id"] for s in subjects) != sorted(k["client_id"] for k in key) or \
            len({k["client_id"] for k in key}) != len(key):
        errors.append("L2: answer rows do not match the clients one to one")
    by_id = {k["client_id"]: k for k in key}
    for s in subjects:
        k = by_id.get(s["client_id"])
        if k is None:
            continue
        if set(k) != {"client_id", "run_refusal", "items", "schedules"} or not isinstance(k["items"], list) or \
                not isinstance(k["schedules"], list):
            errors.append(f"L2 {s['client_id']}: key row has the wrong shape")
            continue
        down = s["pack"]["status"] != "ok"
        if common.differs(k["run_refusal"], "pack_unavailable" if down else None):
            errors.append(f"L2 {s['client_id']}: run refusal {k['run_refusal']!r}")
        rows, plans = derive(s)
        for name, got, want, labels in (("item", k["items"], rows, CASES), ("schedule", k["schedules"], plans,
                                                                            SCHEDULE_CASES)):
            if len(got) != len(want) or any(not isinstance(r, dict) for r in got):
                errors.append(f"L2 {s['client_id']}: key lists other {name}s")
                continue
            for g, w in zip(got, want):
                if g.get("case") not in labels:
                    errors.append(f"L2 {s['client_id']} {g.get('item_id')}: unknown {name} case label")
                stripped = {f: v for f, v in g.items() if f != "case"}
                if common.differs(stripped, w):
                    errors.append(f"L2 {s['client_id']} {w['item_id']}: {name} key {stripped} differs from {w}")
    return errors
