"""
SEO-L2 — Business Profile posts (MVP spec, wave 3). One job: draft Google Business Profile posts (offer, event,
update) from the client's own news-and-offers pack, one draft per eligible pack item, or a refusal with a reason; and,
as a separate step, plan the schedule of a draft only against an approval record that names the draft's digest.

Nothing is posted. There is no Business Profile API call in this module and no live wiring: ``publish`` always
refuses (``live_posting_off``), ``draft_posts`` writes nothing, and ``schedule`` returns a plan only. Time is an
input (``now``, the business's local wall-clock time); there is no network or clock use and no randomness.

Facts. Every value the post would show (title, summary, dates, times, button, coupon code, terms, redeem link) is
copied from a pack field of its own item, and the draft lists each field it used (``facts``, as
``<item id>#<field>``). The schedule window is computed, not copied: from ``now`` to the offer's or event's end,
or ``UPDATE_WINDOW_DAYS`` (7) days for an update. The summary is the item's ``details`` verbatim, preceded, when the
item has a structured ``discount``, by the discount rendered by a fixed template ("15% off", "$20 off", "15% de
descuento"); the only text the module adds is that template and the joiner ``". "`` (``summary_parts`` lists each
part with its field, or None for the joiner). Free-text pack fields (title, details, terms) may hold no digit and no
number or date word (rules 6 and 7), so a price, percentage, count or date written as digits or as one of those words
reaches a post only from a structured field. Nothing is composed, completed or reformatted.

Words. Rules 5b, 6 and 7 read a text as words: each maximal run of letters (``str.isalpha``), case folded and with
accents removed (NFD, combining marks dropped), so "Año" is "ano" and "VEINTIÚN" is "veintiun".

Refusals, in the order the rules are applied (the first that holds is the reason; ``REASONS``):
 1. ``regulated_vertical``: the client's vertical is in ``REGULATED_VERTICALS`` (financial services, which Google
    names among restricted content): every item goes to a person.
 2. ``regulated_goods``: the item declares a restricted class (``REGULATED``); the class is the pack's declaration,
    not detected from the text.
 3. ``hotel_person_writes``: every item of a hotel client, whatever its kind or text. Google does not allow offer
    posts for hotels, nor hotel posts that mention or link to deals or promotions; no word list can show a text is
    free of them, so this module drafts nothing for a hotel and a person writes those posts.
 4. ``text_not_plain``: a title, details or terms value that is not already plain: it changes under NFKC, holds a
    character outside printable ASCII and the Spanish letters (``_SPANISH``), or has a leading, trailing or doubled
    space. Plain text is copied verbatim; anything else is checked by a person, never cleaned up here.
 5. Contact details in the post text (Google may remove posts with unverified contact information; a CALL button
    uses the verified number instead), checked over all three fields in this order:
    a. ``phone_in_text``, ``email_in_text``, ``link_in_text``, ``handle_in_text``: fixed ASCII patterns
       (``_CONTACT``), kept so the common forms get a precise reason. A phone is seven or more digits with at most
       three spaces, parentheses, dots, plus signs or hyphens between any two (so a written date such as 2026-12-10 is
       refused under this reason too); an email is ASCII name@host.tld; a link is ``http://``, ``https://``,
       ``www.`` or an ASCII ``name.tld`` token; a handle is ``@`` and a letter, digit or underscore, not preceded by
       a letter, digit, underscore or dot.
    b. ``contact_in_text``: an allowed shape, not a pattern list. Each character must be a letter, a digit (digits
       are refused by rule 6), a space, one of ``, ! ? ' - ¿ ¡``, or a ``.`` that directly follows a letter or digit and either
       ends the text or is followed by one space and then an upper-case letter, optionally after one "¿" or "¡" (a new
       sentence); any other character (``( ) [ ] { } / \\ @ # : ; _ = + * & % $ "``) and every other ``.`` (". co",
       " . es", "e.g.") is refused. Then, over the folded words of each field (lead ruling seo-l2-r3):
       - a word in ``TLD_WORDS`` (com, net, org, edu, gov, int, info, biz, aero, mobi, xyz, shop, store, app, site,
         online, and the country codes io, mx, ar, cl, pe, ec, gt, cr, uy, py, bo, hn, sv, cu, gg; not "es", "us" or
         "co", which are ordinary words) or in ``CONTACT_TALK`` (dot, dott, punto, pto, ponto, arroba, www, http,
         https);
       - a word that starts with "www"; that contains "arroba" ("ventasarrobaelcafe"); or that ends in dot, dott,
         punto, pto or ponto, alone or followed by two to twelve letters (``DOT_ENDING``: "elcafepunto",
         "elcafepuntoes", "elcafedotco", "elcafedotrestaurant");
       - an app name (``APP_WORDS``) as one word, or as two or three adjacent words joined ("Tik Tok", "You Tube",
         "Whats App"), "www" written as two or three adjacent words ("w w w"), or the letter "X" standing alone as a
         capital (the app), a lower-case "x" is not refused;
       - a phrase that introduces a handle: one to three adjacent words joined that equal a ``HANDLE_JOINED`` form
         (followus, findus, findusat, addus, siguenos, siganos, buscanos, busquenos, encuentranos, agreganos: "Follow
         us", "Followus", "Fin dus at"), or follow, sigue, busca or agrega with "us" or "nos" as one of the next two
         words ("Sigue nos", "Follow on us").
 6. ``number_in_text``: any digit, or a number word (``is_number_word``): a word that is in ``NUMBER_WORDS``
    (English one to twelve except eight, which is a stem, and their plurals except "ones"; first, second, third,
    fourth, ninth, tenth, eleventh, twelfth and their plurals; couple, double, twice, thrice, triple, quadruple, pair
    and their listed forms; cent, cents; Spanish dos to quince, medio, media, doble, dobles, triples, par,
    pares), or that contains one of ``NUMBER_STEMS`` anywhere in it (English zero, teen, twent, thirt, fort, fift,
    sixt, sevent, eight, ninet, hundred, thousand, million, billion, trillion, half, halv, quarter, dozen, percent,
    dollar; Spanish cero, dieci, veint, trein, cuarent, cincuent, sesent, setent, ochent, novent, cien, cient,
    doscient to novecient, quinient, mil, millon, billon, primer, segund, tercer, cuart, quint, sext, septim, setim,
    octav, noven, decim, gesim, centesim, mitad, docena, porciento, dolar, centavo), or that is a Spanish once to
    quince plus -avo, -ava, -avos or -avas ("onceava"). The English one-word ordinals are the listed words or carry a
    stem ("fifth", "sixth", "seventh", "eighth", "thirteenth", "twentieth", "hundredth", "zeroth"). "un", "uno" and
    "una" (also the Spanish articles) are not refused, so a standalone Spanish one reaches the approver.
 7. ``date_in_text``: a word in ``DATE_WORDS``: English and Spanish month and weekday names and their common
    abbreviations (jan ... dec, sept, mon ... sun, tues, thur, thurs; ene, abr, ago, dic, lun, mie, jue, vie, sab,
    dom), day words (today, tonight, tomorrow, yesterday, weekend, weekday and plurals; hoy, manana, ayer, anoche,
    semana, finde and plurals), year words (year, ano and plurals) and holiday names (christmas, xmas, eve, halloween,
    thanksgiving, easter; navidad, nochebuena, nochevieja, pascua and plurals).
 8. ``offer_needs_title`` / ``event_needs_title`` (no title), ``update_needs_text`` (an update with no details).
 9. ``offer_needs_dates`` (a start or end date missing), ``offer_needs_times`` (a start or end time missing: Google:
    an offer "requires a title, dates, and time"), ``event_needs_dates``, ``event_times_partial`` (one of the two
    event times only; an event with neither lasts its whole dates, as Google shows it).
10. ``window_inverted``: the start is at or after the end.
11. ``offer_expired`` / ``event_over``: the end is at or before ``now`` (an all-day event ends at midnight after its
    end date).
12. ``offer_takes_no_button`` (an offer with an action button: Google adds "View Offer" itself), ``call_takes_no_link``
    (a CALL button with a URL), ``button_needs_link`` (any other button without one), ``link_offsite`` (a button or
    redeem link that is not ``https://`` on the client's own website host or a subdomain of it, or cannot be read).
13. ``summary_too_long``: the summary is longer than ``MAX_SUMMARY`` (1500) characters. This limit is this module's
    own conservative cap; the Google pages read for the ADR state no limit.
14. ``duplicate_item``: the same kind, title, details, discount, dates and times as an earlier item in the pack
    (Google does not allow repetitive content).
A pack whose source is not ``ok`` yields no drafts and the run refusal ``pack_unavailable``. Rules 5b, 6 and 7 refuse
much ordinary text on purpose (a person writes those posts): "online", "shop", "once", "familia" (mil), "comfort"
(fort), "weight" (eight), "ciencia" (cien), "cuarto" (a room), "e.g.", "St.Louis", "social media", "sun", "mar",
"$", "%", "&", ":", parentheses, a lower-case word after ". ", "a bit", "face", "snap", "threads", "follow us",
"anecdotes", "dotted", "symptoms", "pontoon", "interruptores", "concepto", "excepto", "apto" (a dot word at the end
or plus letters), "Find us downtown" and "Add us to your list".

What this module does not judge (every draft carries ``APPROVER_CHECKS`` for the person who approves it,
``approval_required`` True, and ``free_text_present`` True on every draft that shows pack free text, so the approver
knows the contact check applies; all three are inside the digest the approval names): offensive, sexually explicit, misleading or otherwise prohibited content that needs judgement; whether a
claim in the details is true; whether an item's ``regulated`` declaration is right; contact details written only with
letters, spaces and the allowed marks in a form the rules above do not name (a domain under a top-level word not in
``TLD_WORDS``, such as "othershop, la", a handle given as a bare name, an app not in ``APP_WORDS``, "period co");
figures or dates in words this module does not list. Free-text contact detection cannot be proven complete: a person
approves every draft before any schedule, and nothing is posted.

Schedule (``schedule``): a draft is planned only with an approval record whose client id, item id and
``draft_sha256`` equal the draft's, decision ``approved``, a named approver, an approval id not already spent, and a
``now`` before the draft's window end. First (``draft_tampered``): every Draft field, and every element of every tuple
field, must have its exact type (``_exact_types``: ``type(x) is str``, ``is tuple``, ``is bool``, or None where the
field allows None; a str subclass, a list for a tuple or a bool-like object is tampered), before any comparison; then
the draft's digest is recomputed over every field (``DIGEST_FIELDS``), and the fields ``schedule`` and the approver rely
on are re-derived from the draft's own content (``_consistent``: the summary parts' shape and source labels, the
summary, the facts, ``free_text_present``, ``approver_checks`` exactly ``APPROVER_CHECKS``, ``approval_required``
True, and the window: ``window_end`` from the post type and its dates and times exactly as ``draft_posts`` derives it,
seven days after ``window_start`` for an update). A planned result carries the ``draft_sha256`` it was approved for. The re-derivation reads the draft, not
the pack item, which ``schedule`` is not given. A named approver is plain text (rule 4's test) holding at least one letter or digit.
The schedule is a plan, never a post: ``posted`` is always False.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

NOTICE = ("Drafts only. Nothing is posted: live posting is off and no Business Profile API call exists. A draft is "
          "scheduled only against an owner's approval that names its exact digest.")
APPROVER_CHECKS = (("The text contains nothing offensive, sexually explicit, violent or otherwise prohibited by "
                    "Google's content policies."),
                   "Every claim in the details is true and current.",
                   "The item's regulated-goods declaration is right.",
                   ("The text holds no contact detail in any form: no phone number, email address, web address or "
                    "domain (also spelled out, split by spaces or dots, or joined into one word, such as \"elcafe "
                    "punto es\" or \"elcafedotco\"), and no social or messaging handle or app name, however written. "
                    "This module's contact checks cannot be complete."),
                   "The text holds no price, count or date in any form; those come only from the structured fields.")

KINDS = ("offer", "event", "update")
VERTICALS = frozenset({"med_spa", "dental", "personal_injury_law", "hvac", "plumbing", "auto_dealer_service",
                       "restaurant", "insurance_agency", "hotel"})
REGULATED_VERTICALS = {"insurance_agency": "financial_services"}
REGULATED = ("none", "alcohol", "gambling", "tobacco", "guns", "health_and_medical_devices",
             "regulated_pharmaceuticals", "adult_services", "financial_services")
CTA_TYPES = ("BOOK", "ORDER", "SHOP", "LEARN_MORE", "SIGN_UP", "CALL")
LANGUAGES = ("en", "es")
REASONS = ("regulated_vertical", "regulated_goods", "hotel_person_writes", "text_not_plain", "phone_in_text",
           "email_in_text", "link_in_text", "handle_in_text", "contact_in_text", "number_in_text", "date_in_text",
           "offer_needs_title", "event_needs_title", "update_needs_text", "offer_needs_dates", "offer_needs_times",
           "event_needs_dates",
           "event_times_partial", "window_inverted", "offer_expired", "event_over", "offer_takes_no_button",
           "call_takes_no_link", "button_needs_link", "link_offsite", "summary_too_long", "duplicate_item")
SCHEDULE_REASONS = ("draft_tampered", "approval_missing", "approval_reused", "approval_mismatch", "not_approved",
                    "approver_unnamed", "window_passed")

UPDATE_WINDOW_DAYS = 7      # an update's schedule window: from ``now`` for this many days
MAX_SUMMARY = 1500          # this module's own cap (UNVERIFIED as a Google limit)
MAX_ITEMS = 200
MAX_TEXT = 4000             # characters in any free-text field; longer is malformed input
MAX_CENTS = 10 ** 8

_ID = re.compile(r"[!-~]{1,128}")
_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_TIME = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_NOW = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}:[0-9]{2})")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
_WEBSITE = re.compile(r"https://(" + _HOST.pattern + r")/")
_URL = re.compile(r"https://(" + _HOST.pattern + r")(?:/[!-~]*)?")
_COUPON = re.compile(r"[A-Z0-9]{3,20}")
_HEX64 = re.compile(r"[0-9a-f]{64}")

_SPANISH = frozenset("áéíóúñüÁÉÍÓÚÑÜ¿¡")
_PHONE = re.compile(r"\d(?:[\s().+\-]{0,3}\d){6,}")          # seven or more digits joined by phone separators
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_LINK = re.compile(r"https?://|www\.|(?<![A-Za-z0-9\-])[A-Za-z0-9][A-Za-z0-9\-]*(?:\.[A-Za-z0-9\-]+)*"
                   r"\.[A-Za-z]{2,}(?![A-Za-z0-9\-])", re.IGNORECASE)
_HANDLE = re.compile(r"(?<![A-Za-z0-9_.])@[A-Za-z0-9_]")
_CONTACT = (("phone_in_text", _PHONE), ("email_in_text", _EMAIL), ("link_in_text", _LINK),
            ("handle_in_text", _HANDLE))
_TEXT_FIELDS = ("title", "details", "terms")


def _fold(word: str) -> str:
    """Case-folded, accents removed: the form every word list below is written in."""
    return "".join(c for c in unicodedata.normalize("NFD", word.casefold()) if not unicodedata.combining(c))


def _words(text: str) -> list[str]:
    """Each maximal run of letters (any script), folded."""
    out, cur = [], []
    for c in text + " ":
        if c.isalpha():
            cur.append(c)
        elif cur:
            out.append(_fold("".join(cur)))
            cur = []
    return out


# ---- rule 5b: the allowed shape of free text, and the contact words
_MARKS = frozenset(" ,!?'-¿¡")              # with letters, digits and a "." as rule 5b says
TLD_WORDS = frozenset((
    "com net org edu gov int info biz aero mobi xyz shop store app site online "
    "io mx ar cl pe ec gt cr uy py bo hn sv cu gg").split())
CONTACT_TALK = frozenset("dot dott punto pto ponto arroba www http https".split())
CONTACT_WORDS = TLD_WORDS | CONTACT_TALK
APP_WORDS = frozenset((
    "instagram insta ig facebook fb face tiktok twitter youtube whatsapp snapchat snap telegram linkedin pinterest "
    "threads messenger venmo cashapp zelle discord reddit onlyfans linktree bit ly bitly").split())
DOT_ENDING = re.compile(r"(?:dot|dott|punto|pto|ponto)(?:[a-z]{2,12})?\Z")
HANDLE_JOINED = frozenset(("followus findus findusat addus siguenos siganos buscanos busquenos encuentranos "
                           "agreganos").split())
HANDLE_VERBS = frozenset(("follow", "sigue", "busca", "agrega"))
HANDLE_OBJECTS = frozenset(("us", "nos"))


def _sentence_follows(t: str, j: int) -> bool:
    """``t[j:]`` is one space, an optional "¿" or "¡", then an upper-case letter."""
    if t[j:j + 1] != " ":
        return False
    k = j + 2 if t[j + 1:j + 2] in ("¿", "¡") else j + 1
    return k < len(t) and t[k].isalpha() and t[k].isupper()


def _shape_ok(t: str) -> bool:
    """Rule 5b, characters: a letter, a digit, a space, one of ``, ! ? ' - ¿ ¡``, or a dot directly after a letter
    or digit that ends the text or starts a new sentence (one space, then an upper-case letter, optionally after "¿" / "¡")."""
    last = len(t) - 1
    for i, c in enumerate(t):
        if c.isalpha() or c.isdigit() or c in _MARKS:
            continue
        if c == "." and i > 0 and (t[i - 1].isalpha() or t[i - 1].isdigit()) and (i == last or _sentence_follows(t, i + 1)):
            continue
        return False
    return True


def _contact_word(w: str) -> bool:
    return w in CONTACT_WORDS or w in APP_WORDS or w.startswith("www") or "arroba" in w or \
        DOT_ENDING.search(w) is not None


def _letter_runs(text: str) -> list[str]:
    """Each maximal run of letters, as written (not folded)."""
    out, cur = [], []
    for c in text + " ":
        if c.isalpha():
            cur.append(c)
        elif cur:
            out.append("".join(cur))
            cur = []
    return out


def _contact_in_words(text: str) -> bool:
    """Rule 5b, words, for one field."""
    ws = _words(text)
    if any(_contact_word(w) for w in ws):
        return True
    for n in (1, 2, 3):
        for i in range(len(ws) - n + 1):
            joined = "".join(ws[i:i + n])
            if joined in APP_WORDS or joined == "www" or joined in HANDLE_JOINED:
                return True
    if "X" in _letter_runs(text):
        return True
    return any(w in HANDLE_VERBS and any(x in HANDLE_OBJECTS for x in ws[i + 1:i + 3]) for i, w in enumerate(ws))


# ---- rule 6: number words, by stem
NUMBER_STEMS = tuple((
    "zero teen twent thirt fort fift sixt sevent eight ninet hundred thousand million billion trillion half halv "
    "quarter dozen percent dollar "
    "cero dieci veint trein cuarent cincuent sesent setent ochent novent cien cient doscient trescient cuatrocient "
    "quinient seiscient setecient ochocient novecient mil millon billon primer segund tercer cuart quint sext septim "
    "setim octav noven decim gesim centesim mitad docena porciento dolar centavo").split())
_EN_SMALL = ("one", "two", "three", "four", "five", "six", "seven", "nine", "ten", "eleven", "twelve")
_ES_SMALL = ("dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "once", "doce", "trece",
             "catorce", "quince")
NUMBER_WORDS = frozenset(_EN_SMALL) | frozenset(_ES_SMALL) | \
    frozenset(w + ("es" if w == "six" else "s") for w in _EN_SMALL if w != "one") | \
    frozenset(w + "s" for w in ("first", "second", "third", "fourth", "ninth", "tenth", "eleventh", "twelfth")) | \
    frozenset((
        "first second third fourth ninth tenth eleventh twelfth couple couples double doubles doubled twice thrice "
        "triple triples tripled quadruple pair pairs cent cents "
        "medio media doble dobles triples par pares").split())
_PARTITIVE_BASES = frozenset(("once", "doce", "trece", "catorce", "quince"))


def is_number_word(w: str) -> bool:
    """Rule 6 for one folded word: in ``NUMBER_WORDS``, containing a ``NUMBER_STEMS`` stem, or a Spanish
    once..quince plus -avo/-ava/-avos/-avas."""
    if w in NUMBER_WORDS or any(stem in w for stem in NUMBER_STEMS):
        return True
    return any(w.endswith(end) and w[:-len(end)] in _PARTITIVE_BASES for end in ("avos", "avas", "avo", "ava"))


# ---- rule 7: date words
DATE_WORDS = frozenset((
    "january february march april may june july august september october november december "
    "jan feb mar apr jun jul aug sep sept oct nov dec "
    "monday tuesday wednesday thursday friday saturday sunday mondays tuesdays wednesdays thursdays fridays "
    "saturdays sundays mon tue tues wed thu thur thurs fri sat sun "
    "today tonight tomorrow yesterday weekend weekends weekday weekdays year years "
    "christmas xmas eve halloween thanksgiving easter "
    "enero febrero marzo abril mayo junio julio agosto septiembre setiembre octubre noviembre diciembre "
    "ene abr ago dic "
    "lunes martes miercoles jueves viernes sabado sabados domingo domingos lun mie jue vie sab dom "
    "hoy manana mananas ayer anoche semana semanas finde findes ano anos "
    "navidad navidades nochebuena nochevieja pascua pascuas").split())


_ITEM_KEYS = frozenset({"id", "kind", "regulated", "title", "details", "start", "start_time", "end", "end_time",
                        "discount", "coupon_code", "terms", "redeem_url", "cta"})
_OFFER_ONLY = ("discount", "coupon_code", "terms", "redeem_url")
_DATED = ("start", "start_time", "end", "end_time")
JOINER = ". "


# ---------------------------------------------------------------- results
@dataclass(frozen=True, slots=True)   # no instance __dict__: attribute reads cannot be steered (AEGIS round 7)
class Draft:
    client_id: str
    item_id: str
    kind: str
    language: str
    title: str | None
    summary: str
    summary_parts: tuple[tuple[str, str | None], ...]     # (text, pack field or None for the joiner)
    start: str | None
    start_time: str | None
    end: str | None
    end_time: str | None
    cta: tuple[str, str | None] | None                  # (type, url)
    coupon_code: str | None
    terms: str | None
    redeem_url: str | None
    window_start: str                                         # YYYY-MM-DDTHH:MM, local
    window_end: str
    facts: tuple[str, ...]                                    # every pack field the draft shows, sorted
    draft_sha256: str
    free_text_present: bool                                   # a title, details or terms from the pack is shown
    approver_checks: tuple[str, ...] = APPROVER_CHECKS
    approval_required: bool = True


@dataclass(frozen=True)
class ItemResult:
    item_id: str
    outcome: str                      # draft | refused
    reason: str | None
    draft: Draft | None


@dataclass(frozen=True)
class DraftReport:
    client_id: str
    run_refusal: str | None
    results: tuple[ItemResult, ...]   # in pack order
    notice: str = NOTICE
    writes: tuple = ()                # always empty: this agent writes nothing
    network_calls: int = 0
    model_calls: int = 0
    live_posting: bool = False


@dataclass(frozen=True)
class ScheduleResult:
    client_id: str
    item_id: str
    status: str                       # planned | refused
    reason: str | None
    publish_from: str | None
    publish_until: str | None
    draft_sha256: str | None = None   # planned: the digest the approval named (the content planned); refused: None
    posted: bool = False              # always: a plan, never a post
    network_calls: int = 0


# ---------------------------------------------------------------- validation
def _ident(v: object, what: str) -> str:
    if type(v) is not str or not _ID.fullmatch(v):
        raise ValueError(f"{what} must be 1 to 128 printable ASCII characters without spaces")
    return v


def _obj(v: object, what: str, required: frozenset, optional: frozenset = frozenset()) -> dict:
    if type(v) is not dict or any(type(k) is not str for k in v):
        raise ValueError(f"{what} must be an object")
    keys = set(v)
    if not required <= keys or keys - required - optional:
        raise ValueError(f"{what} must have the fields {sorted(required)} (optional {sorted(optional)})")
    return v


def _opt_text(v: object, what: str) -> str | None:
    if v is None:
        return None
    if type(v) is not str or len(v) > MAX_TEXT:
        raise ValueError(f"{what} must be null or a string of at most {MAX_TEXT} characters")
    return v


def _date(v: object, what: str) -> date | None:
    if v is None:
        return None
    m = _DATE.fullmatch(v) if type(v) is str else None
    if not m:
        raise ValueError(f"{what} must be null or a YYYY-MM-DD date")
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise ValueError(f"{what} is not a real date") from None
    if not 2000 <= d.year <= 2100:
        raise ValueError(f"{what} must fall between 2000 and 2100")
    return d


def _time(v: object, what: str) -> str | None:
    if v is None:
        return None
    if type(v) is not str or not _TIME.fullmatch(v):
        raise ValueError(f"{what} must be null or HH:MM (00:00 to 23:59)")
    return v


def _minutes(d: date, hhmm: str) -> int:
    """A local wall-clock time as whole minutes since day 1 of the proleptic calendar (no time zone: every time this
    module compares is the business's own local time)."""
    return d.toordinal() * 1440 + int(hhmm[:2]) * 60 + int(hhmm[3:])


def _now(v: object) -> int:
    m = _NOW.fullmatch(v) if type(v) is str else None
    if not m:
        raise ValueError("now must be YYYY-MM-DDTHH:MM (the business's local time)")
    d = _date(m.group(1), "now")
    _time(m.group(2), "now")
    return _minutes(d, m.group(2))


def _stamp(minutes: int) -> str:
    day, rest = divmod(minutes, 1440)
    return f"{date.fromordinal(day).isoformat()}T{rest // 60:02d}:{rest % 60:02d}"


def _int(v: object, what: str, lo: int, hi: int) -> int:
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError(f"{what} must be a whole number from {lo} to {hi}")
    return v


def _item(raw: object, n: int) -> dict:
    what = f"pack.items[{n}]"
    it = _obj(raw, what, frozenset({"id", "kind", "regulated"}), _ITEM_KEYS - {"id", "kind", "regulated"})
    out = {k: it.get(k) for k in _ITEM_KEYS}
    out["id"] = _ident(it["id"], what + ".id")
    if type(it["kind"]) is not str or it["kind"] not in KINDS:
        raise ValueError(f"{what}.kind must be one of {KINDS}")
    if type(it["regulated"]) is not str or it["regulated"] not in REGULATED:
        raise ValueError(f"{what}.regulated must be one of {REGULATED}")
    kind = it["kind"]
    for f in _TEXT_FIELDS:
        out[f] = _opt_text(it.get(f), f"{what}.{f}")
    out["start"], out["end"] = _date(it.get("start"), what + ".start"), _date(it.get("end"), what + ".end")
    out["start_time"] = _time(it.get("start_time"), what + ".start_time")
    out["end_time"] = _time(it.get("end_time"), what + ".end_time")
    disc = it.get("discount")
    if disc is not None:
        if type(disc) is not dict or len(disc) != 1 or not set(disc) <= {"percent", "amount_cents"}:
            raise ValueError(f"{what}.discount must be null, {{percent}} or {{amount_cents}}")
        if "percent" in disc:
            disc = {"percent": _int(disc["percent"], what + ".discount.percent", 1, 99)}
        else:
            disc = {"amount_cents": _int(disc["amount_cents"], what + ".discount.amount_cents", 1, MAX_CENTS)}
    out["discount"] = disc
    code = it.get("coupon_code")
    if code is not None and (type(code) is not str or not _COUPON.fullmatch(code)):
        raise ValueError(f"{what}.coupon_code must be null or 3 to 20 of A-Z and 0-9")
    url = it.get("redeem_url")
    if url is not None and (type(url) is not str or len(url) > 2048):
        raise ValueError(f"{what}.redeem_url must be null or a string of at most 2048 characters")
    cta = it.get("cta")
    if cta is not None:
        cta = _obj(cta, what + ".cta", frozenset({"type", "url"}))
        if type(cta["type"]) is not str or cta["type"] not in CTA_TYPES:
            raise ValueError(f"{what}.cta.type must be one of {CTA_TYPES}")
        if cta["url"] is not None and (type(cta["url"]) is not str or len(cta["url"]) > 2048):
            raise ValueError(f"{what}.cta.url must be null or a string of at most 2048 characters")
        cta = (cta["type"], cta["url"])
    out["cta"] = cta
    if kind != "offer" and any(out[f] is not None for f in _OFFER_ONLY):
        raise ValueError(f"{what}: only an offer takes {', '.join(_OFFER_ONLY)}")
    if kind == "update" and (out["title"] is not None or any(out[f] is not None for f in _DATED)):
        raise ValueError(f"{what}: an update takes no title, dates or times")
    return out


# ---------------------------------------------------------------- policy rules
def _plain(t: str) -> bool:
    if unicodedata.normalize("NFKC", t) != t:
        return False
    if any(not (" " <= c <= "~" or c in _SPANISH) for c in t):
        return False
    return t == " ".join(t.split())


def _host_ok(url: str | None, site: str) -> bool:
    if url is None:
        return False
    m = _URL.fullmatch(url)
    if not m:
        return False
    host = m.group(1)
    return host == site or host.endswith("." + site)


def render_discount(disc: dict, language: str) -> str:
    """The fixed discount template: "15% off" / "15% de descuento", "$20 off" / "$1,250.50 de descuento"."""
    if "percent" in disc:
        amount = f"{disc['percent']}%"
    else:
        c = disc["amount_cents"]
        amount = f"${c // 100:,}" + (f".{c % 100:02d}" if c % 100 else "")
    return amount + (" off" if language == "en" else " de descuento")


def _window(it: dict) -> tuple[int, int]:
    s, e = it["start"], it["end"]
    if it["kind"] == "offer" or it["start_time"] is not None:
        return _minutes(s, it["start_time"]), _minutes(e, it["end_time"])
    return _minutes(s, "00:00"), _minutes(e, "00:00") + 1440    # all-day: to midnight after the end date


def _summary(it: dict, language: str) -> tuple[tuple[str, str | None], ...]:
    parts: list = []
    if it["discount"] is not None:
        parts.append((render_discount(it["discount"], language), it["id"] + "#discount"))
    if it["details"] is not None and it["details"] != "":
        if parts:
            parts.append((JOINER, None))
        parts.append((it["details"], it["id"] + "#details"))
    return tuple(parts)


def _content_key(it: dict) -> str:
    return json.dumps([it["kind"], it["title"], it["details"], it["discount"],
                       *[None if it[f] is None else str(it[f]) for f in _DATED]], sort_keys=True)


def _refusal(it: dict, vertical: str, lang: str, site: str, now: int, earlier: set) -> str | None:
    kind = it["kind"]
    if vertical in REGULATED_VERTICALS:
        return "regulated_vertical"
    if it["regulated"] != "none":
        return "regulated_goods"
    if vertical == "hotel":
        return "hotel_person_writes"
    texts = [it[f] for f in _TEXT_FIELDS if it[f] is not None]
    if not all(_plain(t) for t in texts):
        return "text_not_plain"
    for reason, pat in _CONTACT:
        if any(pat.search(t) for t in texts):
            return reason
    words = [w for t in texts for w in _words(t)]
    if not all(_shape_ok(t) for t in texts) or any(_contact_in_words(t) for t in texts):
        return "contact_in_text"
    if any(c.isdigit() for t in texts for c in t) or any(is_number_word(w) for w in words):
        return "number_in_text"
    if any(w in DATE_WORDS for w in words):
        return "date_in_text"
    if kind in ("offer", "event") and not it["title"]:
        return kind + "_needs_title"
    if kind == "update" and not it["details"]:
        return "update_needs_text"
    if kind == "offer":
        if it["start"] is None or it["end"] is None:
            return "offer_needs_dates"
        if it["start_time"] is None or it["end_time"] is None:
            return "offer_needs_times"
    if kind == "event":
        if it["start"] is None or it["end"] is None:
            return "event_needs_dates"
        if (it["start_time"] is None) != (it["end_time"] is None):
            return "event_times_partial"
    if kind != "update":
        start, end = _window(it)
        if start >= end:
            return "window_inverted"
        if end <= now:
            return "offer_expired" if kind == "offer" else "event_over"
    cta = it["cta"]
    if kind == "offer" and cta is not None:
        return "offer_takes_no_button"
    if cta is not None and cta[0] == "CALL" and cta[1] is not None:
        return "call_takes_no_link"
    if cta is not None and cta[0] != "CALL" and cta[1] is None:
        return "button_needs_link"
    links = ([cta[1]] if cta is not None and cta[0] != "CALL" else []) + \
        ([it["redeem_url"]] if it["redeem_url"] is not None else [])
    if not all(_host_ok(u, site) for u in links):
        return "link_offsite"
    if len("".join(p for p, _r in _summary(it, lang))) > MAX_SUMMARY:
        return "summary_too_long"
    if _content_key(it) in earlier:
        return "duplicate_item"
    return None


# ---------------------------------------------------------------- digest
def draft_digest(fields: dict) -> str:
    """SHA-256 of the canonical JSON (sorted keys, no spaces, UTF-8) of the fields an approval covers:
    ``DIGEST_FIELDS``, which is every Draft field but the digest itself, with ``cta`` as {"type", "url"} or null and
    ``summary_parts`` (each part with its source label), ``facts`` and ``approver_checks`` as JSON arrays. The pool's
    generator and oracle compute it from the same published contract."""
    body = {k: fields[k] for k in DIGEST_FIELDS}
    text = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


DIGEST_FIELDS = ("client_id", "item_id", "kind", "language", "title", "summary", "summary_parts", "start",
                 "start_time", "end", "end_time", "cta", "coupon_code", "terms", "redeem_url", "window_start",
                 "window_end", "facts", "free_text_present", "approver_checks", "approval_required")


def _digest_of(d: Draft) -> str:
    fields = {k: getattr(d, k) for k in DIGEST_FIELDS}
    fields["cta"] = None if d.cta is None else {"type": d.cta[0], "url": d.cta[1]}
    return draft_digest(fields)


_SHOWN = ("title", "start", "start_time", "end", "end_time", "cta", "coupon_code", "terms", "redeem_url")
_DISCOUNT_TEXT = {lang: re.compile(r"(?:[1-9][0-9]?%|\$(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3})*)(?:\.[0-9]{2})?)" + tail)
                  for lang, tail in (("en", " off"), ("es", " de descuento"))}


_STR_FIELDS = ("client_id", "item_id", "kind", "language", "summary", "window_start", "window_end", "draft_sha256")
_OPT_STR_FIELDS = ("title", "start", "start_time", "end", "end_time", "coupon_code", "terms", "redeem_url")
_TUPLE_FIELDS = ("summary_parts", "cta", "facts", "approver_checks")
_BOOL_FIELDS = ("free_text_present", "approval_required")


def _opt_str(v: object) -> bool:
    return v is None or type(v) is str


def _pair(v: object) -> bool:
    """An exact tuple of an exact str and an exact str or None."""
    return type(v) is tuple and len(v) == 2 and type(v[0]) is str and _opt_str(v[1])


def _exact_types(d: Draft) -> bool:
    """Every field of the draft, and every element of every tuple field, has its exact type: no str subclass, no
    list for a tuple, no bool-like object. Checked before any comparison, so no field's own ``__eq__`` runs."""
    if not all(type(getattr(d, f)) is str for f in _STR_FIELDS) or \
            not all(_opt_str(getattr(d, f)) for f in _OPT_STR_FIELDS) or \
            not all(type(getattr(d, f)) is bool for f in _BOOL_FIELDS):
        return False
    if type(d.summary_parts) is not tuple or not all(_pair(p) for p in d.summary_parts):
        return False
    if d.cta is not None and not _pair(d.cta):
        return False
    return all(type(getattr(d, f)) is tuple and all(type(x) is str for x in getattr(d, f))
               for f in ("facts", "approver_checks"))


def _window_end(d: Draft) -> int | None:
    """The window end re-derived from the draft's post type and its dates and times exactly as ``draft_posts`` does
    (an offer to its end date and end time, a timed event to its end date and end time, an all-day event to midnight
    after its end date, an update seven days after ``window_start``), in minutes; None when the stored
    ``window_end`` differs, the dates and times do not have the shape ``draft_posts`` drafts for that kind, the item's
    start is not before its end, or ``window_start`` is not before the end."""
    try:
        ws = _now(d.window_start)
        dated = (d.start, d.start_time, d.end, d.end_time)
        if d.kind == "update":
            if dated != (None, None, None, None):
                return None
            end = ws + UPDATE_WINDOW_DAYS * 1440
        else:
            s, e = _date(d.start, "start"), _date(d.end, "end")
            st, et = _time(d.start_time, "start_time"), _time(d.end_time, "end_time")
            if s is None or e is None or (st is None) != (et is None) or (d.kind == "offer" and st is None):
                return None
            start, end = _window({"kind": d.kind, "start": s, "end": e, "start_time": st, "end_time": et})
            if start >= end or ws >= end:
                return None
    except ValueError:
        return None
    return end if d.window_end == _stamp(end) else None


def _consistent(d: Draft) -> bool:
    """The fields ``schedule`` and the approver rely on, re-derived from the draft's own content and compared: the
    summary parts have exactly the shape ``draft_posts`` builds (an optional discount part that is the fixed template,
    the joiner only between it and a details part, each labelled with this draft's item id), the summary is their
    join, the facts are the labels plus the shown fields, ``free_text_present`` is re-derived, the approver checks
    are exactly ``APPROVER_CHECKS``, ``approval_required`` is True and the window is re-derived (``_window_end``).
    Call it only on a draft that passed ``_exact_types``."""
    parts, iid = d.summary_parts, d.item_id
    if d.language not in LANGUAGES or d.kind not in KINDS or _window_end(d) is None:
        return False
    disc, det = (iid + "#discount", iid + "#details")
    shapes = ((), (disc,), (det,), (disc, None, det)) if d.kind == "offer" else ((), (det,))
    if tuple(r for _p, r in parts) not in shapes:
        return False
    for p, r in parts:
        if (r is None and p != JOINER) or (r == det and p == "") or \
                (r == disc and not _DISCOUNT_TEXT[d.language].fullmatch(p)):
            return False
    if d.summary != "".join(p for p, _r in parts):
        return False
    shown = {"title": d.title, "start": d.start, "start_time": d.start_time, "end": d.end, "end_time": d.end_time,
             "cta": d.cta, "coupon_code": d.coupon_code, "terms": d.terms, "redeem_url": d.redeem_url}
    facts = tuple(sorted({r for _p, r in parts if r is not None} |
                         {f"{iid}#{f}" for f in _SHOWN if shown[f] is not None}))
    free_text = bool(d.title) or bool(d.terms) or any(r == det for _p, r in parts)
    return d.facts == facts and d.free_text_present is free_text and \
        d.approver_checks == APPROVER_CHECKS and d.approval_required is True


def _draft(cid: str, lang: str, it: dict, now: int) -> Draft:
    parts = _summary(it, lang)
    if it["kind"] == "update":
        w_start, w_end = now, now + UPDATE_WINDOW_DAYS * 1440
    else:
        w_start, w_end = now, _window(it)[1]
    iso = {f: (None if it[f] is None else it[f].isoformat()) for f in ("start", "end")}
    fields = {"client_id": cid, "item_id": it["id"], "kind": it["kind"], "language": lang, "title": it["title"],
              "summary": "".join(p for p, _r in parts), "start": iso["start"], "start_time": it["start_time"],
              "end": iso["end"], "end_time": it["end_time"],
              "cta": None if it["cta"] is None else {"type": it["cta"][0], "url": it["cta"][1]},
              "coupon_code": it["coupon_code"], "terms": it["terms"], "redeem_url": it["redeem_url"],
              "window_start": _stamp(w_start), "window_end": _stamp(w_end)}
    facts = sorted({r for _p, r in parts if r is not None} |
                   {f"{it['id']}#{f}" for f in _SHOWN if it[f] is not None})
    free_text = any(bool(it[f]) for f in _TEXT_FIELDS)
    fields.update(summary_parts=parts, facts=tuple(facts), free_text_present=free_text,
                  approver_checks=APPROVER_CHECKS, approval_required=True)
    return Draft(cid, it["id"], it["kind"], lang, fields["title"], fields["summary"], parts, fields["start"],
                 fields["start_time"], fields["end"], fields["end_time"], it["cta"], fields["coupon_code"],
                 fields["terms"], fields["redeem_url"], fields["window_start"], fields["window_end"], tuple(facts),
                 draft_digest(fields), free_text, APPROVER_CHECKS, True)


# ---------------------------------------------------------------- entry points
def draft_posts(run: object) -> DraftReport:
    """Drafts for one client's pack. ``run`` holds ``client_id``; ``vertical`` (one of ``VERTICALS``); ``language``
    ("en" / "es": the discount template's language); ``website`` ("https://<host>/", the client's own site); ``now``
    (YYYY-MM-DDTHH:MM, the business's local time); ``pack``: {"status": "ok", "items": [...]} or a failed status
    ("unavailable", "timeout", "error") with nothing else; optionally ``name``, ``fixture`` and ``pool`` (not read).

    Each item: ``id``, ``kind`` (``KINDS``), ``regulated`` (``REGULATED``), and optionally ``title``, ``details``,
    ``start`` / ``end`` (YYYY-MM-DD), ``start_time`` / ``end_time`` (HH:MM), and for offers only ``discount``
    ({"percent": 1..99} or {"amount_cents": 1..10**8}), ``coupon_code``, ``terms``, ``redeem_url``; ``cta``
    ({"type": ``CTA_TYPES``, "url": str or null}). An update takes no title, dates or times.

    Malformed input raises ValueError and nothing else; the input is never modified."""
    try:
        return _draft_posts(run)
    except ValueError:
        raise
    except Exception as exc:          # defence in depth: no TypeError, KeyError or RecursionError escapes
        raise ValueError("the run cannot be read") from exc


def _draft_posts(run: object) -> DraftReport:
    r = _obj(run, "run", frozenset({"client_id", "vertical", "language", "website", "now", "pack"}),
             frozenset({"name", "fixture", "pool"}))
    cid = _ident(r["client_id"], "client_id")
    if type(r["vertical"]) is not str or r["vertical"] not in VERTICALS:
        raise ValueError(f"vertical must be one of {sorted(VERTICALS)}")
    if type(r["language"]) is not str or r["language"] not in LANGUAGES:
        raise ValueError("language must be en or es")
    m = _WEBSITE.fullmatch(r["website"]) if type(r["website"]) is str else None
    if not m:
        raise ValueError("website must be https://<lowercase host>/")
    site = m.group(1)
    now = _now(r["now"])
    for k in ("name", "fixture", "pool"):
        if k in r:
            _opt_text(r[k], k)
    pack = r["pack"]
    if type(pack) is not dict or type(pack.get("status")) is not str or \
            pack["status"] not in ("ok", "unavailable", "timeout", "error"):
        raise ValueError("pack.status must be ok, unavailable, timeout or error")
    if pack["status"] != "ok":
        _obj(pack, "pack", frozenset({"status"}))
        return DraftReport(cid, "pack_unavailable", ())
    _obj(pack, "pack", frozenset({"status", "items"}))
    raw = pack["items"]
    if type(raw) is not list or len(raw) > MAX_ITEMS:
        raise ValueError(f"pack.items must be a list of at most {MAX_ITEMS} items")
    items = [_item(x, n) for n, x in enumerate(raw)]
    if len({it["id"] for it in items}) != len(items):
        raise ValueError("pack item ids must be unique")
    results, earlier = [], set()
    for it in items:
        reason = _refusal(it, r["vertical"], r["language"], site, now, earlier)
        earlier.add(_content_key(it))
        if reason:
            results.append(ItemResult(it["id"], "refused", reason, None))
        else:
            results.append(ItemResult(it["id"], "draft", None, _draft(cid, r["language"], it, now)))
    return DraftReport(cid, None, tuple(results))


_APPROVAL_KEYS = frozenset({"approval_id", "client_id", "item_id", "draft_sha256", "approver", "decision"})


def schedule(draft: object, approval: object, now: object, spent: object = ()) -> ScheduleResult:
    """A schedule plan for one draft, or a refusal (``SCHEDULE_REASONS``, in that order). ``approval`` is None or
    {approval_id, client_id, item_id, draft_sha256, approver, decision}; ``spent`` holds approval ids already used.
    An approval is caller data here: nothing in this module proves a person made it, so live wiring must check it
    against the approval store first. A planned result carries the draft's ``draft_sha256`` (the approved digest). A
    ``draft_tampered`` refusal echoes the draft's client id and item id only when each is an exact str (else "").
    Malformed input raises ValueError and nothing else."""
    try:
        return _schedule(draft, approval, now, spent)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("the schedule request cannot be read") from exc


def _schedule(draft: object, approval: object, now: object, spent: object) -> ScheduleResult:
    if type(draft) is not Draft:
        raise ValueError("schedule takes a Draft")
    at = _now(now)
    # exact identity checks: a `type(x) in (...)` test would compare classes with ==, which a metaclass can fake
    if not (type(spent) is tuple or type(spent) is list or type(spent) is frozenset or type(spent) is set) \
            or any(type(s) is not str for s in spent):
        raise ValueError("spent must be a collection of approval ids")
    if approval is not None:
        a = _obj(approval, "approval", _APPROVAL_KEYS)
        _ident(a["approval_id"], "approval.approval_id")
        for k in ("client_id", "item_id", "decision"):
            _ident(a[k], f"approval.{k}")
        if type(a["draft_sha256"]) is not str or not _HEX64.fullmatch(a["draft_sha256"]):
            raise ValueError("approval.draft_sha256 must be 64 lowercase hex digits")
        if type(a["approver"]) is not str or len(a["approver"]) > 200:
            raise ValueError("approval.approver must be a string of at most 200 characters")

    if not _exact_types(draft):
        cid, iid = draft.client_id, draft.item_id
        return ScheduleResult(cid if type(cid) is str else "", iid if type(iid) is str else "", "refused",
                              "draft_tampered", None, None)

    def refuse(reason: str) -> ScheduleResult:
        return ScheduleResult(draft.client_id, draft.item_id, "refused", reason, None, None)

    if not _consistent(draft) or _digest_of(draft) != draft.draft_sha256:
        return refuse("draft_tampered")
    if approval is None:
        return refuse("approval_missing")
    if approval["approval_id"] in spent:
        return refuse("approval_reused")
    if (approval["client_id"], approval["item_id"], approval["draft_sha256"]) != \
            (draft.client_id, draft.item_id, draft.draft_sha256):
        return refuse("approval_mismatch")
    if approval["decision"] != "approved":
        return refuse("not_approved")
    name = approval["approver"]
    if not _plain(name) or not any(c.isalnum() for c in name):
        return refuse("approver_unnamed")
    end = _window_end(draft)
    if end is None or at >= end:      # end is never None here: _consistent passed
        return refuse("window_passed")
    start = max(at, _now(draft.window_start))
    return ScheduleResult(draft.client_id, draft.item_id, "planned", None, _stamp(start), draft.window_end,
                          draft_sha256=draft.draft_sha256)


def publish(*_args: Any, **_kwargs: Any) -> dict:
    """Live posting is OFF. There is no Business Profile API call; this always refuses, whatever it is given."""
    return {"status": "refused", "reason": "live_posting_off", "posted": False, "network_calls": 0}


def answer_rows(report: DraftReport) -> list[dict[str, Any]]:
    """The report as plain rows, one per pack item (the shape of the shared pool's answer key, without its labels)."""
    if type(report) is not DraftReport:
        raise ValueError("answer_rows takes a DraftReport")
    rows = []
    for res in report.results:
        d = res.draft
        draft = None if d is None else {
            "kind": d.kind, "title": d.title, "summary": d.summary,
            "summary_parts": [[p, ref] for p, ref in d.summary_parts], "start": d.start, "start_time": d.start_time,
            "end": d.end, "end_time": d.end_time,
            "cta": None if d.cta is None else {"type": d.cta[0], "url": d.cta[1]}, "coupon_code": d.coupon_code,
            "terms": d.terms, "redeem_url": d.redeem_url, "window_start": d.window_start, "window_end": d.window_end,
            "facts": list(d.facts), "draft_sha256": d.draft_sha256, "free_text_present": d.free_text_present,
            "approver_checks": list(d.approver_checks), "approval_required": d.approval_required}
        rows.append({"item_id": res.item_id, "outcome": res.outcome, "reason": res.reason, "draft": draft})
    return rows
