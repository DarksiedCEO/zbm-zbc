"""Independent oracle for the SEO-L3 Ask-Maps readiness set.

Re-derives every field of every answer row (verdict, reason, cited claim ids, and the fix with its action, targets,
fact, fact source and priority) from the business record alone. It imports nothing from the generator or the agent,
only ``common``; its readers are whole-string patterns written for the forms this set renders (English and Spanish),
and anything else is unreadable. It does hold its own copies of the same fixed vocabularies the generator and the agent
hold (the service names a price label may carry, the yes / no sentences, the non-answers, the zone labels), and some
patterns are written in the same shape as the agent's (the dollar amount), so a form missing from all three copies
would be missed by all three; the price-label rule and the qualifier rule are written differently from the agent's
(a split on the colon and a word scan here, a partition and one regular expression there). Rounds 3-4: two different
years make a holiday claim unreadable, a list with a year missing on any of its dates is unreadable for each date it
names, a claim with its one year on every date says nothing about another year, and a one-date year-less claim answers
only when its source (``as_of`` minus the claim's age) is dated 0 to 45 days before the asked date
(``holiday_answer``). Round 2: a regular-hours field with no periods is unreadable, and a service-area item is a city only when each word starts with
a capital letter (``str.isupper`` here, a fixed letter set there) or is a lowercase joiner between two words before a
capitalised one. The rule order it applies:

1. Two answers that disagree: ``stale`` / ``contradicted_by_newer`` when nothing is unavailable or unreadable and every
   disagreeing pair is an old profile claim against a fresh profile claim; otherwise ``conflicting``.
2. A source unavailable: ``needs_review`` / ``source_unavailable``.
3. An unreadable claim: ``needs_review`` / ``unreadable``.
4. No answer: ``missing`` (``only_non_answers`` when a claim declines to state the fact, else ``no_source``).
5. Answers only in reviews or owner replies: ``unsafe`` / ``review_only``.
6. Hours whose profile claims do not cover all seven days: ``needs_review`` / ``hours_incomplete``.
7. A part of the answer whose newest profile claim is older than ``stale_after_days``: ``stale`` /
   ``only_old_content`` (round 5: per fact; for hours each day of the week is a part, here found as the youngest
   profile claim stating that day; any other topic is one part).
8. A service area with a city that no fresh Business Profile field and no second text family (site, pack, reviews)
   names: ``needs_review`` / ``area_uncorroborated`` (``_uncorroborated``, counted per city).
9. Otherwise ``answered`` / ``consistent``.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta

from . import common

TOPIC_ORDER = ["hours", "holiday_hours", "price", "service_offered", "service_area", "online_booking", "parking",
               "wheelchair_accessible", "credit_cards", "spanish_spoken", "wait_time", "emergency_service"]
ATTR_TOPIC = {"online_appointments": "online_booking", "onsite_parking": "parking",
              "wheelchair_accessible_entrance": "wheelchair_accessible", "accepts_credit_cards": "credit_cards",
              "language_spanish": "spanish_spoken", "emergency_service": "emergency_service"}
WHERE = {"hours": "gbp:regular_hours", "holiday_hours": "gbp:special_hours", "price": "gbp:services",
         "service_offered": "gbp:services", "service_area": "gbp:service_area", "wait_time": "website"}
SEVERITY = ["conflicting", "unsafe", "stale", "missing", "needs_review"]
CASES = frozenset({
    "answered_single", "answered_multi", "answered_format", "answered_old_and_fresh", "answered_line",
    "answered_review_agrees", "missing_none", "missing_non_answer", "conflicting_profile", "conflicting_review",
    "conflicting_owner_reply", "conflicting_threads_only", "stale_old_only", "stale_contradicted",
    "unsafe_review_only", "unsafe_owner_reply_only", "needs_review_unreadable", "hours_overnight", "hours_tz_shift",
    "hours_tz_conflict", "hours_tz_seasonal", "hours_appt", "hours_appt_conflict", "hours_24h", "hours_incomplete",
    "holiday_last_year", "holiday_named", "holiday_same_start_end", "holiday_last_year_yearless",
    "holiday_last_year_faq", "hours_empty_periods", "area_negated_word", "holiday_list_last_year",
    "holiday_list_this_year", "holiday_two_years", "holiday_yearless_inside", "holiday_yearless_outside",
    "area_negated_r3", "stale_partial_week_gbp", "stale_partial_week_web", "stale_price_other_service",
    "stale_area_single_city", "area_text_noncity", "area_text_single", "area_text_two_sources",
    "area_old_profile_fresh_text", "price_from", "price_range", "price_thousands",
    "price_free", "price_from_vs_exact", "price_label", "price_label_other", "price_qualifier", "area_abbrev",
    "area_subset", "area_negated", "wait_hour", "wait_range", "dep_conflict", "dep_agree",
    "dep_none"})

UNREAD = object()      # a claim on the topic that cannot be read
DECLINES = object()    # a claim that declines to state the fact ("call for details")

_DECLINE = {"call for details", "contact us for details", "please call us to ask", "call for pricing",
            "llame para más detalles", "contáctenos para más detalles", "llame para cotizar"}

_YESNO = {}
for _p in ("yes", "yes, we do", "sí", "sí, claro"):
    _YESNO[_p] = True
for _p in ("no", "no, we don't", "no, lo sentimos"):
    _YESNO[_p] = False
_DECL = {
    "service_offered": ("we offer this service|available|ofrecemos este servicio|disponible",
                        "we do not offer this service|not offered|no ofrecemos este servicio|no disponible"),
    "online_booking": ("you can book online|online booking is available|puede reservar en línea|"
                       "reservas en línea disponibles",
                       "online booking is not available|you cannot book online|no hay reservas en línea|"
                       "no se puede reservar en línea"),
    "parking": ("free parking is available|there is parking on site|hay estacionamiento en el lugar|"
                "estacionamiento gratis disponible",
                "there is no parking on site|street parking only|no hay estacionamiento|"
                "solo estacionamiento en la calle"),
    "wheelchair_accessible": ("the entrance is wheelchair accessible|wheelchair accessible|"
                              "la entrada es accesible para sillas de ruedas|accesible para sillas de ruedas",
                              "the entrance is not wheelchair accessible|not wheelchair accessible|"
                              "la entrada no es accesible para sillas de ruedas|no es accesible para sillas de ruedas"),
    "credit_cards": ("we accept credit cards|credit cards accepted|aceptamos tarjetas de crédito|se aceptan tarjetas",
                     "cash only|we do not accept credit cards|solo efectivo|no aceptamos tarjetas de crédito"),
    "spanish_spoken": ("we speak spanish|spanish spoken|hablamos español|se habla español",
                       "we do not speak spanish|english only|no hablamos español|solo inglés"),
    "emergency_service": ("24/7 emergency service|we offer emergency service|servicio de emergencia 24/7|"
                          "ofrecemos servicio de emergencia",
                          "no emergency service|we do not offer emergency service|"
                          "no ofrecemos servicio de emergencia|sin servicio de emergencia"),
}


def _clean(text: str) -> str:
    t = " ".join(text.split()).casefold()
    while t.endswith((".", "!")) and not t.endswith(("a.m.", "p.m.", "a. m.", "p. m.")):
        t = t[:-1].rstrip()
    return t


# ---------------------------------------------------------------- days and times
_DAYNAMES = [("mon", "monday", "mondays", "lun", "lunes"), ("tue", "tuesday", "tuesdays", "mar", "martes"),
             ("wed", "wednesday", "wednesdays", "mié", "miércoles"), ("thu", "thursday", "thursdays", "jue", "jueves"),
             ("fri", "friday", "fridays", "vie", "viernes"), ("sat", "saturday", "saturdays", "sáb", "sábado", "sábados"),
             ("sun", "sunday", "sundays", "dom", "domingo", "domingos")]
_DAYNUM = {w: n for n, ws in enumerate(_DAYNAMES) for w in ws}
_GROUPS = {"weekdays": range(0, 5), "weekends": range(5, 7), "daily": range(0, 7), "entre semana": range(0, 5),
           "fines de semana": range(5, 7), "los fines de semana": range(5, 7), "todos los días": range(0, 7)}


def _days(expr: str):
    expr = expr.strip()
    if expr.startswith("los "):
        expr = expr[4:]
    if expr in _GROUPS:
        return list(_GROUPS[expr])
    if expr in _DAYNUM:
        return [_DAYNUM[expr]]
    m = re.fullmatch(r"(\S+)(?:-| through | a )(\S+)", expr)
    if m and m.group(1) in _DAYNUM and m.group(2) in _DAYNUM:
        a, b = _DAYNUM[m.group(1)], _DAYNUM[m.group(2)]
        return list(range(a, b + 1)) if a < b else None
    return None


_TIME = re.compile(r"(\d{1,2})(?::(\d{2}))?\s?(am|pm|a\.m\.|p\.m\.|a\. m\.|p\. m\.)?")


def _clock(t: str):
    """(minutes, has_suffix, has_colon) or None."""
    m = _TIME.fullmatch(t.strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if mi > 59:
        return None
    if m.group(3):
        if not 1 <= h <= 12:
            return None
        pm = m.group(3)[0] == "p"
        h = (0 if h == 12 else h) + (12 if pm else 0)
        return h * 60 + mi, True, m.group(2) is not None
    if h > 24 or (h == 24 and mi):
        return None
    return h * 60 + mi, False, m.group(2) is not None


def _range(t1: str, t2: str):
    a, b = _clock(t1), _clock(t2)
    if a is None or b is None or a[1] != b[1]:
        return None
    if not a[1] and not (a[2] and b[2]):
        return None                     # "9-5": a bare hour with no am/pm
    s, e = a[0], b[0]
    if s >= 1440 or e == s:
        return None                     # "9am-9am" says nothing certain
    if e < s:
        if not a[1] and s < 13 * 60:
            return None                 # "9:00-5:00" could be a 12-hour range written without am/pm
        e += 1440
    return s, e


_ZONES = {"eastern time": (-300, True), "hora del este": (-300, True), "central time": (-360, True),
          "hora central": (-360, True), "pacific time": (-480, True), "hora del pacífico": (-480, True),
          "mountain time": (-420, True), "hora de la montaña": (-420, True), "arizona time": (-420, False),
          "hora de arizona": (-420, False), "mst": (-420, False)}
_HOME = {"America/Los_Angeles": (-480, True), "America/Phoenix": (-420, False)}

_SEG_EN = (r"(?P<d>.+?) (?P<a>\S+)-(?P<b>\S+)", r"(?P<d>.+?): (?P<a>.+?) to (?P<b>.+?)",
           r"(?P<d>.+?) (?P<a>\S+ (?:am|pm)) - (?P<b>\S+ (?:am|pm))", r"(?P<d>.+?):? (?P<c>closed)",
           r"(?P<c>closed) (?P<d>.+?)", r"they are (?P<c>closed) on (?P<d>.+?)",
           r"open on (?P<d>.+?) from (?P<a>.+?) to (?P<b>.+?)")
_SEG_ES = (r"(?:de )?(?P<d>.+?) (?P<a>\S+)-(?P<b>\S+)", r"(?:de )?(?P<d>.+?) de (?P<a>.+?) a (?P<b>.+?)",
           r"(?P<d>.+?): (?P<a>.+?) a (?P<b>.+?)", r"(?P<d>.+?):? (?P<c>cerrado)", r"(?P<c>cerrado) los (?P<d>.+?)",
           r"están (?P<c>cerrados) (?P<d>.+?)", r"abierto (?P<d>.+?) de (?P<a>.+?) a (?P<b>.+?)")


def read_hours(text: str, home: str):
    """{day: tuple of (open, close)} for the days the text states, "appt", or UNREAD / DECLINES."""
    t = _clean(text)
    if t in _DECLINE:
        return DECLINES
    if t in ("by appointment only", "solo con cita previa"):
        return "appt"
    if t in ("open 24 hours", "abierto 24 horas"):
        return {d: ((0, 1440),) for d in range(7)}
    shift = 0
    zm = re.fullmatch(r"(.*) \(([^()]*)\)", t)
    if zm:
        t, label = zm.group(1), zm.group(2)
        if label not in _ZONES:
            return UNREAD
        (lz, ldst), (hz, hdst) = _ZONES[label], _HOME[home]
        if ldst != hdst:
            return UNREAD               # the offset between the two zones changes during the year
        shift = hz - lz
    if t.startswith("hours: "):
        t = t[7:]
    out: dict = {}
    for seg in t.split("; "):
        got = None
        for pat in _SEG_EN + _SEG_ES:
            m = re.fullmatch(pat, seg)
            if not m:
                continue
            days = _days(m.group("d"))
            if days is None:
                continue
            if "c" in m.groupdict() and m.group("c"):
                got = (days, ())
                break
            r = _range(m.group("a"), m.group("b"))
            if r is None:
                continue
            got = (days, (r,))
            break
        if got is None:
            return UNREAD
        for d in got[0]:
            if d in out:
                return UNREAD
            out[d] = got[1]
    if shift:
        moved: dict = {}
        for d, rs in out.items():
            for s, e in rs:
                s2, e2, d2 = s + shift, e + shift, d
                while s2 < 0:
                    s2, e2, d2 = s2 + 1440, e2 + 1440, (d2 - 1) % 7
                while s2 >= 1440:
                    s2, e2, d2 = s2 - 1440, e2 - 1440, (d2 + 1) % 7
                moved.setdefault(d2, []).append((s2, e2))
            moved.setdefault(d, [])
        out = {d: tuple(sorted(v)) for d, v in moved.items()}
    return out


_WEEKDAY = {"MONDAY": 0, "TUESDAY": 1, "WEDNESDAY": 2, "THURSDAY": 3, "FRIDAY": 4, "SATURDAY": 5, "SUNDAY": 6}


def _hhmm(v: str) -> int:
    return int(v[:2]) * 60 + int(v[3:])


def gbp_hours(periods: list):
    if periods == []:
        return UNREAD                           # a regular-hours field with no periods is not "closed all week"
    out = {d: [] for d in range(7)}
    for p in periods:
        if p["open_time"] == p["close_time"]:
            return UNREAD                       # the same open and close time is never read as 24 hours
        d, s = _WEEKDAY[p["open_day"]], _hhmm(p["open_time"])
        e = _hhmm(p["close_time"]) + (1440 if p["close_day"] != p["open_day"] else 0)
        out[d].append((s, e))
    return {d: tuple(sorted(v)) for d, v in out.items()}


def _special_value(periods: list):
    """A special-hours day's openings; the same open and close time is unreadable, checked before any next day."""
    if len(periods) != 1:
        return UNREAD
    a, b = _hhmm(periods[0]["open"]), _hhmm(periods[0]["close"])
    if a == b:
        return UNREAD
    return (a, b) if b > a else (a, b + 1440)


# ---------------------------------------------------------------- holidays
_NAMED = {"christmas eve": (12, 24), "christmas day": (12, 25), "new year's eve": (12, 31), "new year's day": (1, 1),
          "nochebuena": (12, 24), "navidad": (12, 25), "nochevieja": (12, 31), "año nuevo": (1, 1),
          "thanksgiving": "tg", "día de acción de gracias": "tg"}
_MON = {"dec": 12, "december": 12, "jan": 1, "january": 1, "diciembre": 12, "enero": 1, "nov": 11, "november": 11,
        "noviembre": 11}


def _fourth_thursday(year: int) -> date:
    first = date(year, 11, 1)
    return first + timedelta(days=21 + (3 - first.weekday() + 7) % 7)


_FOUR_DIGITS = re.compile(r"(?<![0-9])[0-9]{4}(?![0-9])")
WINDOW = 45     # days: the longest a year-less notice may be written before the date it answers


def _when(expr: str):
    """((month, day), "YYYY" or None) for one date expression, or None."""
    expr = expr.strip()
    if expr.startswith("el "):
        expr = expr[3:]
    m = re.fullmatch(r"(.+?)(?:,? ([0-9]{4})| de ([0-9]{4}))?", expr)
    base, year = m.group(1), m.group(2) or m.group(3)
    md = _NAMED.get(base)
    m = re.fullmatch(r"([a-z]+) (\d{1,2})", base)
    if m and m.group(1) in _MON:
        md = (_MON[m.group(1)], int(m.group(2)))
    m = re.fullmatch(r"(\d{1,2}) de ([a-z]+)", base)
    if m and m.group(2) in _MON:
        md = (_MON[m.group(2)], int(m.group(1)))
    if md is None:
        return None
    if md == "tg":
        return md, year
    try:
        date(2000, *md)
    except ValueError:
        return None
    return md, year


def _when_list(expr: str):
    out = []
    for part in re.split(r" and | & | y |, (?![0-9]{4})", expr):
        w = _when(part)
        if w is None:
            return None
        out.append(w)
    return out


def read_holiday(text: str):
    """(dates, value): dates as [((month, day), "YYYY" or None)], value "closed" or (open, close); or UNREAD /
    DECLINES. Two different four-digit years anywhere in the text: UNREAD."""
    t = _clean(text)
    if t in _DECLINE:
        return DECLINES
    if len(set(_FOUR_DIGITS.findall(t))) > 1:
        return UNREAD
    pats = ((r"(?:they are )?closed on (?P<w>.+)", None), (r"(?:están cerrados|cerrado) el (?P<w>.+)", None),
            (r"(?:closed|cerrado) (?P<w>.+)", None),
            (r"open on (?P<w>.+) from (?P<a>.+) to (?P<b>.+)", 1),
            (r"abierto el (?P<w>.+?) de (?P<a>[\d:]+) a (?P<b>[\d:]+)", 1),
            (r"(?P<w>.+): (?P<v>closed|cerrado|open 24 hours|abierto 24 horas)", 2),
            (r"(?P<w>.+): (?P<a>\S+)-(?P<b>\S+)", 1), (r"(?P<w>.+): de (?P<a>\S+) a (?P<b>\S+)", 1))
    for pat, kind in pats:
        m = re.fullmatch(pat, t)
        if not m:
            continue
        when = _when_list(m.group("w"))
        if when is None:
            continue
        if kind is None:
            return when, "closed"
        if kind == 2:
            return when, "closed" if m.group("v") in ("closed", "cerrado") else (0, 1440)
        r = _range(m.group("a"), m.group("b"))
        if r is not None:
            return when, r
    return UNREAD


def holiday_answer(parsed, asked: date, posted: date):
    """What a read holiday claim says about ``asked``: its value, None (nothing), or UNREAD.
    A list of two or more dates with a year missing on any of them is UNREAD for each date it names (round 4: no
    guess at which date a year belongs to). Otherwise a written year belongs to every date of the claim, and if it is
    not the asked year the claim says nothing. A one-date claim with no year answers only when its source is dated 0
    to ``WINDOW`` days before ``asked``; otherwise it is UNREAD if it names that day."""
    dates, value = parsed
    years = [y for _md, y in dates if y is not None]
    days = [md for md, _y in dates]
    names = (asked.month, asked.day) in days or ("tg" in days and asked == _fourth_thursday(asked.year))
    if len(dates) > 1 and len(years) < len(dates):
        return UNREAD if names else None
    if len(days) != len(set(days)):
        return UNREAD
    if years:
        return value if int(years[0]) == asked.year and names else None
    if not names:
        return None
    return value if timedelta(0) <= asked - posted <= timedelta(days=WINDOW) else UNREAD


# ---------------------------------------------------------------- prices, waits, areas, yes/no
_N = r"(\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d{2})?)"


def _cents(n: str) -> int:
    whole, _, frac = n.replace(",", "").partition(".")
    return int(whole) * 100 + int(frac or 0)


_SERVICE_LABELS = {   # service id -> the names a price label may carry (English, Spanish)
    "botox_consult": "botox consult|consulta de bótox", "hydrafacial": "hydrafacial",
    "laser_hair_removal_session": "laser hair removal|depilación láser", "cleaning": "cleaning|limpieza dental",
    "new_patient_exam": "new patient exam|examen inicial", "whitening": "whitening|blanqueamiento",
    "free_case_review": "case review|revisión del caso", "diagnostic_visit": "diagnostic visit|visita de diagnóstico",
    "tune_up": "tune-up|afinación", "after_hours_call_fee": "after-hours call|llamada fuera de horario",
    "service_call": "service call|visita de servicio", "drain_cleaning": "drain cleaning|limpieza de drenajes",
    "water_heater_flush": "water heater flush|purga del calentador", "oil_change": "oil change|cambio de aceite",
    "tire_rotation": "tire rotation|rotación de llantas", "multipoint_inspection": "inspection|inspección",
    "private_event_deposit": "private event deposit|depósito para eventos",
    "quote_review": "quote review|revisión de cotización"}
_QUAL_WORDS = {"from", "desde", "hasta", "minimum", "mínimo", "minimo", "plus", "más", "mas", "llame", "old",
               "anterior", "around", "alrededor", "varies", "depende"}
_QUAL_PAIRS = {("starting", "at"), ("starts", "at"), ("starting", "from"), ("up", "to"), ("per", "hour"),
               ("per", "hr"), ("per", "day"), ("per", "visit"), ("por", "hora"), ("call", "for"), ("a", "partir")}


def _qualified(t: str) -> bool:
    """Any qualifier word in the text (a word scan; "approx." and "aprox." by prefix)."""
    words = re.findall(r"[a-z0-9áéíóúñü]+", t)
    return any(w in _QUAL_WORDS or w.startswith(("approx", "aprox")) for w in words) or \
        any(pair in _QUAL_PAIRS for pair in zip(words, words[1:]))


def read_price(text: str, service: str):
    t = _clean(text)
    if t in _DECLINE:
        return DECLINES
    parts = t.split(":")
    if len(parts) > 2:
        return UNREAD
    if len(parts) == 2:
        if parts[0].strip() not in _SERVICE_LABELS.get(service, "").split("|"):
            return UNREAD                       # only the service's own name may label a price
        t = parts[1].strip()
    lead = re.match(r"(from|starting at|desde|a partir de) (?=\$)", t)
    if _qualified(t[lead.end():] if lead else t):
        return UNREAD
    if t in ("free", "no charge", "gratis", "sin costo"):
        return ("exact", 0)
    for pat, kind in ((rf"(?:from|starting at|desde|a partir de) \${_N}", "from"), (rf"\${_N}\+", "from"),
                      (rf"\${_N}-\${_N}", "range"), (rf"\${_N} to \${_N}", "range"),
                      (rf"between \${_N} and \${_N}", "range"), (rf"de \${_N} a \${_N}", "range"),
                      (rf"entre \${_N} y \${_N}", "range"), (rf"\${_N}", "exact"), (rf"{_N} usd", "exact"),
                      (rf"usd {_N}", "exact"), (rf"{_N} dólares", "exact"), (rf"\${_N} usd", "exact")):
        m = re.fullmatch(pat, t)
        if m:
            vals = [_cents(g) for g in m.groups()]
            if kind == "range" and vals[0] >= vals[1]:
                return UNREAD
            return (kind, *vals)
    return UNREAD


def read_wait(text: str):
    t = _clean(text)
    if t in _DECLINE:
        return DECLINES
    for lead in ("usually about ", "about ", "typically ", "unos ", "aproximadamente "):
        if t.startswith(lead):
            t = t[len(lead):]
            break
    m = re.fullmatch(r"(\d+) (minutes|min|minutos|hour|hora)", t)
    if m:
        n = int(m.group(1)) * (60 if m.group(2) in ("hour", "hora") else 1)
        if m.group(2) in ("hour", "hora") and m.group(1) != "1":
            return UNREAD
        return ("exact", n)
    for pat in (r"(\d+)-(\d+) minutes", r"(\d+) to (\d+) minutes", r"de (\d+) a (\d+) minutos",
                r"entre (\d+) y (\d+) minutos"):
        m = re.fullmatch(pat, t)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            return ("range", lo, hi) if lo < hi else UNREAD
    return UNREAD


_STOP = {"area", "área", "valley", "whole", "greater", "toda", "zona", "metropolitana", "county", "region",
         "surrounding", "all", "entire"}
_NEGATE = {"not", "except", "but", "only", "excluding", "no", "excepto", "pero", "solo", "sólo", "menos"}
# round 3: an item that is closed, paused or not yet served (a pattern here, a word set in the agent)
_PAUSED = re.compile(r"\b(?:excluded|closed|coming|soon|pending|temporarily|paused|cerrad[oa]|pr[oó]ximamente|pronto|"
                     r"pausad[oa]|temporalmente)\b")
_CITY_ABBR = {"ft": "fort", "mt": "mount", "st": "saint", "n": "north"}


_JOINERS = ("de", "del", "la", "las", "los", "el", "san", "santa")


def _city_item(raw: str) -> bool:
    """A list item, in its written letter case, that can be a city: one to four words, each starting with a capital
    letter, or a lowercase joiner (de, del, la, las, los, el, san, santa) between two words with the next one
    capitalised; and no region or negation word in any case."""
    toks = raw.split()
    if not 1 <= len(toks) <= 4:
        return False
    for i, tok in enumerate(toks):
        capital = tok[:1].isalpha() and tok[:1].isupper()
        joiner = tok in _JOINERS and 0 < i < len(toks) - 1 and toks[i + 1][:1].isupper()
        if not (capital or joiner):
            return False
    words = set(raw.casefold().replace(".", " ").replace("-", " ").split())
    return not words & (_STOP | _NEGATE) and not _PAUSED.search(raw.casefold())


def _city(name: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFD", name.casefold()) if not unicodedata.combining(c))
    words = plain.replace(".", " ").split()
    return " ".join(_CITY_ABBR.get(w, w) for w in words)


def read_area(text: str):
    t = _clean(text)
    if t in _DECLINE:
        return DECLINES
    raw = " ".join(text.split()).rstrip(".!").rstrip()      # the same text with its letter case kept
    for lead in ("we serve ", "serving ", "service area: ", "they serve ", "servimos ", "atendemos ",
                 "área de servicio: ", "atienden "):
        if t.startswith(lead):
            t = raw[len(lead):]
            break
    else:
        return UNREAD
    items = [x for x in re.split(r",\s*(?:and\s+)?|\s+(?:and|&|y)\s+", t, flags=re.IGNORECASE)]  # "And", "Y" too
    if not items or not all(_city_item(x) for x in items):
        return UNREAD
    return frozenset(_city(x) for x in items)


def read_yes_no(text: str, topic: str):
    t = _clean(text)
    if t in _DECLINE:
        return DECLINES
    if t in _YESNO:
        return _YESNO[t]
    yes, no = _DECL[topic]
    if t in yes.split("|"):
        return True
    if t in no.split("|"):
        return False
    return UNREAD


# ---------------------------------------------------------------- claims and rules
def _disagree(topic: str, x, y) -> bool:
    if topic != "hours":
        return x != y
    if x == "appt" or y == "appt":
        return x != y
    return any(x[d] != y[d] for d in set(x) & set(y))


def _claims(b: dict, q: dict) -> list[dict]:
    """Every claim bearing on the question: {id, kind, days, value, text}."""
    topic, home, as_of = q["topic"], b["timezone"], date.fromisoformat(b["as_of"])
    out = []
    src = b["sources"]

    def text_value(t: str, days: int):
        if topic == "hours":
            return read_hours(t, home)
        if topic == "holiday_hours":
            r = read_holiday(t)
            if r is UNREAD or r is DECLINES:
                return r
            return holiday_answer(r, date.fromisoformat(q["date"]), as_of - timedelta(days=days))
        if topic == "price":
            return read_price(t, q["service"])
        if topic == "wait_time":
            return read_wait(t)
        if topic == "service_area":
            return read_area(t)
        return read_yes_no(t, topic)

    def same_param(item: dict) -> bool:
        return topic not in ("price", "service_offered") or item.get("service") == q["service"]

    if src["gbp"]["status"] == "ok":
        for f in src["gbp"]["fields"]:
            v = None
            if topic == "hours" and f["kind"] == "regular_hours":
                v = gbp_hours(f["periods"])
            elif topic == "holiday_hours" and f["kind"] == "special_hours" and f["date"] == q["date"]:
                v = "closed" if f["closed"] else _special_value(f["periods"])
            elif topic == "price" and f["kind"] == "service" and f["service"] == q["service"] and f["price"]:
                p = f["price"]
                v = ("exact", p["units"] * 100 + p["nanos"] // 10_000_000) if p["currency_code"] == "USD" else UNREAD
            elif topic == "service_offered" and f["kind"] == "service" and f["service"] == q["service"]:
                v = True
            elif topic == "service_area" and f["kind"] == "service_area":
                v = (frozenset(_city(p["city"]) for p in f["places"]) if all(
                    _city_item(p["city"]) for p in f["places"]) else UNREAD) if f["places"] else DECLINES
            elif f["kind"] == "attribute" and ATTR_TOPIC.get(f["attribute"]) == topic:
                v = f["value"]
            if v is not None:
                out.append({"id": f["id"], "kind": "gbp", "days": f["updated_days_ago"], "value": v, "text": None})
    if src["website"]["status"] == "ok":
        for page in src["website"]["pages"]:
            for sn in page["snippets"]:
                if sn["topic"] == topic and same_param(sn):
                    v = text_value(sn["text"], page["updated_days_ago"])
                    if v is not None:
                        out.append({"id": sn["id"], "kind": "web", "days": page["updated_days_ago"], "value": v,
                                    "text": sn["text"]})
    if src["faq_pack"]["status"] == "ok":
        for e in src["faq_pack"]["entries"]:
            if e["topic"] == topic and same_param(e):
                v = text_value(e["answer"], e["updated_days_ago"])
                if v is not None:
                    out.append({"id": e["id"], "kind": "faq", "days": e["updated_days_ago"], "value": v,
                                "text": e["answer"]})
    if src["reviews"]["status"] == "ok":
        for r in src["reviews"]["items"]:
            threads = [("review", r["days_ago"], m) for m in r["mentions"]]
            if r["owner_reply"]:
                threads += [("reply", r["owner_reply"]["days_ago"], m) for m in r["owner_reply"]["mentions"]]
            for kind, days, m in threads:
                if m["topic"] == topic and same_param(m):
                    v = text_value(m["text"], days)
                    if v is not None:
                        out.append({"id": m["id"], "kind": kind, "days": days, "value": v, "text": m["text"]})
    return out


def _youngest(topic: str, prof: list) -> dict:
    """Part -> age of the youngest profile claim stating it. Hours: the seven days; any other topic: one part."""
    best: dict = {}
    for c in prof:
        keys = [0] if topic != "hours" else list(range(7)) if c["value"] == "appt" else list(c["value"])
        for k in keys:
            best[k] = min(best.get(k, c["days"]), c["days"])
    return best


_FAMILY = {"web": "site", "faq": "pack", "review": "reviews", "reply": "reviews"}


def _uncorroborated(answers: list, limit: int) -> list:
    """Text claims naming a city with no fresh Business Profile service-area field and no other text family (site,
    pack, reviews) behind it: per city, the families that name it are counted."""
    backing: dict = {}
    for c in answers:
        for city in c["value"]:
            fam = "profile" if c["kind"] == "gbp" and c["days"] <= limit else None if c["kind"] == "gbp" else \
                _FAMILY[c["kind"]]
            if fam:
                backing.setdefault(city, set()).add(fam)
    weak = {city for city, fams in backing.items() if "profile" not in fams and len(fams) < 2}
    return [c for c in answers if c["kind"] != "gbp" and weak & set(c["value"])]


def derive_question(b: dict, q: dict) -> dict:
    topic, limit = q["topic"], b["stale_after_days"]
    claims = _claims(b, q)
    down = sorted(n for n in ("gbp", "website", "faq_pack", "reviews") if b["sources"][n]["status"] != "ok")
    answers = [c for c in claims if c["value"] is not UNREAD and c["value"] is not DECLINES]
    unread = [c for c in claims if c["value"] is UNREAD]
    declined = [c for c in claims if c["value"] is DECLINES]
    is_profile = {"gbp", "web", "faq"}.__contains__
    pairs = [(x, y) for i, x in enumerate(answers) for y in answers[i + 1:]
             if _disagree(topic, x["value"], y["value"])]

    def old_profile(c):
        return is_profile(c["kind"]) and c["days"] > limit

    def fresh_profile(c):
        return is_profile(c["kind"]) and c["days"] <= limit

    prof = [c for c in answers if is_profile(c["kind"])]
    if pairs:
        if not down and not unread and all((old_profile(x) and fresh_profile(y)) or (old_profile(y) and
                                                                                    fresh_profile(x))
                                           for x, y in pairs):
            verdict, reason = "stale", "contradicted_by_newer"
        else:
            verdict, reason = "conflicting", "sources_disagree"
    elif down:
        verdict, reason = "needs_review", "source_unavailable"
    elif unread:
        verdict, reason = "needs_review", "unreadable"
    elif not answers:
        verdict, reason = "missing", "only_non_answers" if declined else "no_source"
    elif not prof:
        verdict, reason = "unsafe", "review_only"
    elif topic == "hours" and len({d for c in prof for d in (range(7) if c["value"] == "appt" else c["value"])}) < 7:
        verdict, reason = "needs_review", "hours_incomplete"
    elif max(_youngest(topic, prof).values()) > limit:
        verdict, reason = "stale", "only_old_content"
    elif topic == "service_area" and _uncorroborated(answers, limit):
        verdict, reason = "needs_review", "area_uncorroborated"
        unread = _uncorroborated(answers, limit)
    else:
        verdict, reason = "answered", "consistent"
    where = WHERE.get(topic, "gbp:attributes")
    fix = None
    if verdict == "needs_review":
        targets = sorted([c["id"] for c in unread] + ["source:" + n for n in down])
        fix = {"action": "person_checks", "targets": targets or [where], "fact": None, "fact_from": None}
    elif verdict != "answered":
        faq_all = [c for c in claims if c["kind"] == "faq"]
        faq = [c for c in faq_all if c in answers]
        usable = (faq and len(faq) == len(faq_all) and "faq_pack" not in down
                  and all(c["days"] <= limit for c in faq)
                  and not any(_disagree(topic, x["value"], y["value"]) for x in faq for y in faq))
        if usable:
            src = sorted(faq, key=lambda c: c["id"])[0]
            change = sorted(c["id"] for c in answers if _disagree(topic, c["value"], src["value"]))
            if change:
                fix = {"action": "update_sources", "targets": change, "fact": src["text"], "fact_from": src["id"]}
        if fix is None:
            fix = {"action": "ask_owner", "targets": sorted(c["id"] for c in prof) or [where], "fact": None,
                   "fact_from": None}
    return {"question_id": q["question_id"], "verdict": verdict, "reason": reason,
            "cited": sorted(c["id"] for c in claims), "fix": fix, "_topic": topic}


def derive(b: dict) -> list[dict]:
    rows = [derive_question(b, q) for q in b["questions"]]
    ranked = sorted((r for r in rows if r["fix"]),
                    key=lambda r: (SEVERITY.index(r["verdict"]), TOPIC_ORDER.index(r["_topic"]), r["question_id"]))
    for n, r in enumerate(ranked, 1):
        r["fix"]["priority"] = n
    for r in rows:
        del r["_topic"]
    return sorted(rows, key=lambda r: r["question_id"])


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    errors: list[str] = []
    if sorted(s["business_id"] for s in subjects) != sorted(k["business_id"] for k in key) or \
            len({k["business_id"] for k in key}) != len(key):
        errors.append("L3: answer rows do not match the businesses one to one")
    by_id = {k["business_id"]: k for k in key}
    for s in subjects:
        k = by_id.get(s["business_id"])
        if k is None:
            continue
        if set(k) != {"business_id", "questions"} or not isinstance(k["questions"], list):
            errors.append(f"L3 {s['business_id']}: key row has the wrong shape")
            continue
        want = derive(s)
        got = k["questions"]
        if len(got) != len(want) or any(not isinstance(r, dict) for r in got):
            errors.append(f"L3 {s['business_id']}: key lists other questions")
            continue
        for g, w in zip(got, want):
            if g.get("case") not in CASES:
                errors.append(f"L3 {s['business_id']} {g.get('question_id')}: unknown case label")
            stripped = {f: v for f, v in g.items() if f != "case"}
            if common.differs(stripped, w):
                errors.append(f"L3 {s['business_id']} {w['question_id']}: key {stripped} differs from {w}")
    return errors
