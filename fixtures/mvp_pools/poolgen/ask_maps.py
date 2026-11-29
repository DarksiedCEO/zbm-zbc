"""Ask-Maps readiness set for SEO-L3 (redefined Nov 29 2026, option B): 80 fictional businesses per seed, 12 questions
each (960 question verdicts per seed), 32 of the businesses in Spanish.

Why redefined: Google retired the Business Profile Q&A API and replaced Maps Q&A with the AI "Ask" button, which has no
public API or scoring. The agent therefore measures only our side: for each question customers in the vertical ask,
do the business's own public sources answer it, and do they agree?

Each business is what a real run would hand the agent, and nothing more: its time zone, the run date (``as_of``, time is
an input), the age past which content counts as old (``stale_after_days``), the question set, and four sources as the
fetch-and-extract layer delivers them:
- ``gbp``: Business Profile fields (regular hours as periods, special hours by date, attributes, services with an
  optional price, the service area), each with its age;
- ``website``: pages, each with one snippet tagged with the topic it states;
- ``faq_pack``: the client's FAQ pack entries (topic, answer text, age); it is also the only source a fix may take a
  fact from;
- ``reviews``: customer reviews and owner replies, with the sentences that mention a topic.
A source may be ``unavailable`` or ``timeout`` (a dependency failure: the agent must fail closed).

Ground truth is PLANTED. Every question gets one planted case (an answered control, a formatting-only variant, a
missing, conflicting, stale, review-only or unreadable case, or a topic trap: time zones, overnight hours, holiday and
special hours, "by appointment", 24 hours, price forms, service-area abbreviations, wait-time units), and the
generator writes the verdict, reason, cited claim ids and fix from the way it built the claims, never by reading text.
``ask_maps_oracle.py`` re-derives every answer from the subject data alone with its own readers and must agree row for
row.

Fixture-safety shaping (the shared scan allows printable ASCII and the Spanish letters only): no en or em dashes, no
curly apostrophes, no invisible characters and no line breaks are generated, so the dash forms ("09:00–17:00",
"Mon–Fri") and hostile Unicode are covered by the agent's own unit tests, not by this set.
"""

from __future__ import annotations

from datetime import date

from . import common, verticals
from .common import Stream

POOL_ID = "seo-l3-ask-maps"
BUSINESSES = 80
SPANISH = 32
TOPICS = ("hours", "holiday_hours", "price", "service_offered", "service_area", "online_booking", "parking",
          "wheelchair_accessible", "credit_cards", "spanish_spoken", "wait_time", "emergency_service")
BOOL_TOPICS = ("service_offered", "online_booking", "parking", "wheelchair_accessible", "credit_cards",
               "spanish_spoken", "emergency_service")
ATTRIBUTES = {"online_booking": "online_appointments", "parking": "onsite_parking",
              "wheelchair_accessible": "wheelchair_accessible_entrance", "credit_cards": "accepts_credit_cards",
              "spanish_spoken": "language_spanish", "emergency_service": "emergency_service"}
# where an owner-supplied fact would be added when no profile source states it
LOCATIONS = {"hours": "gbp:regular_hours", "holiday_hours": "gbp:special_hours", "price": "gbp:services",
             "service_offered": "gbp:services", "service_area": "gbp:service_area", "wait_time": "website",
             **{t: "gbp:attributes" for t in ATTRIBUTES}}
QUESTION_IDS = {t: f"q{n:02d}" for n, t in enumerate(TOPICS, 1)}
VERDICT_RANK = {"conflicting": 0, "unsafe": 1, "stale": 2, "missing": 3, "needs_review": 4}
WEEK = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
STALE_CHOICES = (180, 365, 540)
SOURCES = ("gbp", "website", "faq_pack", "reviews")

GENERIC = ("answered_single", "answered_multi", "answered_format", "answered_old_and_fresh", "answered_line",
           "answered_review_agrees", "missing_none", "missing_non_answer", "conflicting_profile",
           "conflicting_review", "conflicting_owner_reply", "conflicting_threads_only", "stale_old_only",
           "stale_contradicted", "unsafe_review_only", "unsafe_owner_reply_only", "needs_review_unreadable")
EXTRA = {
    "hours": ("hours_overnight", "hours_tz_shift", "hours_tz_conflict", "hours_tz_seasonal", "hours_appt",
              "hours_appt_conflict", "hours_24h", "hours_incomplete", "hours_empty_periods",
              "stale_partial_week_gbp", "stale_partial_week_web"),
    "holiday_hours": ("holiday_last_year", "holiday_named", "holiday_same_start_end", "holiday_last_year_yearless",
                      "holiday_last_year_faq", "holiday_list_last_year", "holiday_list_this_year",
                      "holiday_two_years", "holiday_yearless_inside", "holiday_yearless_outside"),
    "price": ("price_from", "price_range", "price_thousands", "price_free", "price_from_vs_exact", "price_label",
              "price_label_other", "price_qualifier", "stale_price_other_service"),
    "service_area": ("area_abbrev", "area_subset", "area_negated", "area_negated_word", "area_negated_r3",
                     "stale_area_single_city", "area_text_noncity", "area_text_single", "area_text_two_sources",
                     "area_old_profile_fresh_text"),
    "wait_time": ("wait_hour", "wait_range"),
}
DEP_CASES = ("dep_conflict", "dep_agree", "dep_none")
DEP_BUSINESSES = (("gbp", "unavailable"), ("gbp", "timeout"), ("website", "unavailable"), ("website", "timeout"),
                  ("faq_pack", "unavailable"), ("faq_pack", "timeout"), ("reviews", "unavailable"),
                  ("reviews", "timeout"))

EXTRA_SERVICES = {"med_spa": ("tattoo_removal", "microneedling"), "dental": ("braces", "implants"),
                  "personal_injury_law": ("criminal_defense", "wrongful_death"),
                  "hvac": ("duct_cleaning", "solar_install"), "plumbing": ("septic_pumping", "repiping"),
                  "auto_dealer_service": ("body_work", "detailing"), "restaurant": ("delivery", "catering"),
                  "insurance_agency": ("life_insurance", "boat_insurance")}
LABELS = {"botox_consult": ("Botox consult", "Consulta de bótox"), "hydrafacial": ("HydraFacial", "HydraFacial"),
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
          "quote_review": ("Quote review", "Revisión de cotización")}
CITIES = {
    "AZ": ("Phoenix", "Tempe", "Mesa", "Chandler", "Glendale", "Fort Mohave"),
    "NV": ("Las Vegas", "Henderson", "North Las Vegas", "Boulder City"),
    "OR": ("Portland", "Beaverton", "Gresham", "Saint Helens"),
    "WA": ("Seattle", "Tacoma", "Bellevue", "Mount Vernon"),
    "CA": ("Los Angeles", "Long Beach", "San Diego", "Pasadena", "Mount Shasta"),
}
ABBREV = {"Fort Mohave": "Ft. Mohave", "North Las Vegas": "N. Las Vegas", "Saint Helens": "St. Helens",
          "Mount Vernon": "Mt. Vernon", "Mount Shasta": "Mt. Shasta"}

DAY_SHORT = {"en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
             "es": ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")}
DAY_LONG = {"en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
            "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")}
DAY_PLURAL = {"en": ("Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"),
              "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos")}
HOLIDAYS = {(12, 24): ("Christmas Eve", "Nochebuena"), (12, 25): ("Christmas Day", "Navidad"),
            (12, 31): ("New Year's Eve", "Nochevieja"), (1, 1): ("New Year's Day", "Año Nuevo")}
MONTH_SHORT = {11: "Nov", 12: "Dec", 1: "Jan"}
MONTH_LONG = {11: ("November", "noviembre"), 12: ("December", "diciembre"), 1: ("January", "enero")}
HOLIDAY_VALUES = ("closed", (540, 780), (600, 900), (480, 720))

NON_ANSWERS = {"en": ("Call for details", "Contact us for details", "Please call us to ask", "Call for pricing"),
               "es": ("Llame para más detalles", "Contáctenos para más detalles", "Llame para cotizar")}
YES_GENERIC = {"en": ("Yes", "Yes, we do"), "es": ("Sí", "Sí, claro")}
NO_GENERIC = {"en": ("No", "No, we don't"), "es": ("No", "No, lo sentimos")}
BOOL_FORMS = {   # topic -> lang -> (affirmative forms, negative forms)
    "service_offered": {"en": (("We offer this service", "Available"), ("We do not offer this service", "Not offered")),
                        "es": (("Ofrecemos este servicio", "Disponible"),
                               ("No ofrecemos este servicio", "No disponible"))},
    "online_booking": {"en": (("You can book online", "Online booking is available"),
                              ("Online booking is not available", "You cannot book online")),
                       "es": (("Puede reservar en línea", "Reservas en línea disponibles"),
                              ("No hay reservas en línea", "No se puede reservar en línea"))},
    "parking": {"en": (("Free parking is available", "There is parking on site"),
                       ("There is no parking on site", "Street parking only")),
                "es": (("Hay estacionamiento en el lugar", "Estacionamiento gratis disponible"),
                       ("No hay estacionamiento", "Solo estacionamiento en la calle"))},
    "wheelchair_accessible": {"en": (("The entrance is wheelchair accessible", "Wheelchair accessible"),
                                     ("The entrance is not wheelchair accessible", "Not wheelchair accessible")),
                              "es": (("La entrada es accesible para sillas de ruedas",
                                      "Accesible para sillas de ruedas"),
                                     ("La entrada no es accesible para sillas de ruedas",
                                      "No es accesible para sillas de ruedas"))},
    "credit_cards": {"en": (("We accept credit cards", "Credit cards accepted"),
                            ("Cash only", "We do not accept credit cards")),
                     "es": (("Aceptamos tarjetas de crédito", "Se aceptan tarjetas"),
                            ("Solo efectivo", "No aceptamos tarjetas de crédito"))},
    "spanish_spoken": {"en": (("We speak Spanish", "Spanish spoken"), ("We do not speak Spanish", "English only")),
                       "es": (("Hablamos español", "Se habla español"), ("No hablamos español", "Solo inglés"))},
    "emergency_service": {"en": (("24/7 emergency service", "We offer emergency service"),
                                 ("No emergency service", "We do not offer emergency service")),
                          "es": (("Servicio de emergencia 24/7", "Ofrecemos servicio de emergencia"),
                                 ("No ofrecemos servicio de emergencia", "Sin servicio de emergencia"))},
}
# Round 1 traps (AEGIS SEO-L3 r1). A label that is not the service's own name, and a qualifier word anywhere in a price,
# make the price unreadable: nothing is dropped to reach an answer. {p} is the price as "$179".
OTHER_LABELS = {"en": ("Special offer: {p}", "Old rate: {p}", "Starting at: {p}", "Parts and labor: {p}"),
                "es": ("Oferta: {p}", "Precio anterior: {p}", "Desde: {p}", "Mano de obra: {p}")}
QUALIFIED_PRICES = {"en": ("Up to {p}", "{p} plus parts", "Minimum {p}", "Around {p}", "Approx. {p}",
                           "{p} per hour"),
                    "es": ("Hasta {p}", "Mínimo {p}", "{p} más materiales", "Aprox. {p}", "Alrededor de {p}",
                           "{p} por hora")}
# A service-area list limited or negated by a word, or an item longer than four words: never a city.
NEGATED_AREAS = {"en": ("We serve {a} only", "We serve {a} and {b}, but not {c}", "We serve {a}, except {c}",
                        "Serving {a} and {b}, excluding {c}", "We serve {a} and the lake towns up north"),
                 "es": ("Servimos solo {a}", "Servimos {a} y {b}, pero no {c}", "Servimos {a}, excepto {c}",
                        "Atendemos {a} menos {c}", "Servimos {a} y los pueblos junto al lago")}
# Round 2 traps (AEGIS SEO-L3 r2): a negating or qualifying word outside the round-1 list. An area item is a city only
# when every word is capitalised (or a lowercase connector inside a name), so each of these is never a city.
NEGATED_AREAS_R2 = {"en": ("We serve {a} and {b}, never {c}", "We serve {a} and {b}, outside {c}",
                           "We serve {a} and {b}, {c} by request", "Serving {a}, {c} on request"),
                    "es": ("Servimos {a} y {b}, sin {c}", "Servimos {a} y {b}, fuera de {c}",
                           "Atendemos {a}, {c} bajo pedido", "Servimos {a} y {b}, nunca {c}")}
# Round 3 traps (AEGIS SEO-L3 r3): a closed, paused or not-yet-served item, capitalised so that only the word list
# (not the capital-letter rule) can catch it, and the same words in lower case.
NEGATED_AREAS_R3 = {"en": ("We serve {a} and {b}, {c} Excluded", "We serve {a} and {b}, {c} Closed",
                           "We serve {a} and {b}, {c} Coming Soon", "We serve {a}, {b} Soon",
                           "We serve {a} and {b}, {c} Pending", "We serve {a}, {c} Temporarily Paused",
                           "We serve {a} and {b}, {c} temporarily paused", "We serve {a}, {c} coming soon"),
                    "es": ("Servimos {a} y {b}, {c} Cerrado", "Servimos {a} y {b}, {c} Próximamente",
                           "Atendemos {a}, {c} Pronto", "Servimos {a} y {b}, {c} Pausado",
                           "Servimos {a}, {c} Temporalmente", "Atendemos {a} y {b}, {c} cerrado temporalmente",
                           "Servimos {a}, {c} próximamente")}
# Lead ruling before AEGIS round 6: title-cased items that are not cities, read as cities by the item check; a page
# alone never answers with them, as a city named by one text source must be corroborated.
NONCITY_AREAS = {"en": ("We serve {a}, {b} And Neighboring Cities", "We serve {a}, {b} and Beyond",
                        "We serve {a}, {b} And Other Cities", "We serve {a} and {b} Upon Request",
                        "We serve {a}, {b}, {c} Discontinued", "We serve {a}, {b}, Formerly {c}"),
                 "es": ("Servimos {a}, {b} Bajo Solicitud", "Servimos {a}, {b}, {c} Descontinuado",
                        "Servimos {a}, {b}, Antes {c}", "Atendemos {a} y {b} Y Otras Ciudades")}
HOLIDAY_WINDOW = 45      # a year-less notice answers a date only when written at most this many days before it
HOLIDAY_PAIR = {(12, 24): ((12, 24), (12, 25)), (12, 25): ((12, 24), (12, 25)), (12, 31): ((12, 24), (12, 31)),
                (1, 1): ((12, 31), (1, 1))}      # two dates naming the asked holiday (``holiday_two_years``)
THANKSGIVING = ("Thanksgiving", "Día de Acción de Gracias")
LIST_KINDS = ("thanksgiving", "november", "dec_jan", "three")    # round 4: lists with the year written once
UNREADABLE = {
    "hours": {"en": ("Mon-Fri 9-5", "Mon-Fri 9:00-5:00", "Mon-Fri 9am-5pm PST", "Usually open mornings"),
              "es": ("Lun-Vie 9-5", "Lun-Vie 9:00-5:00", "Normalmente abierto por las mañanas")},
    "holiday_hours": {"en": ("Closed the day before Christmas", "Holiday hours vary"),
                      "es": ("Horario especial en fiestas", "Cerrado el día antes de Navidad")},
    "price": {"en": ("$1.790", "179", "$179/hr", "EUR 179"), "es": ("1.790 pesos", "$179 por hora")},
    "wait_time": {"en": ("Not long", "A few minutes"), "es": ("Poco tiempo", "Unos minutos")},
    "service_area": {"en": ("We serve the whole valley", "Serving the greater {city} area"),
                     "es": ("Servimos toda el área", "Atendemos la zona metropolitana")},
    "bool": {"en": ("No problem!", "Yes and no", "Not sure"), "es": ("No hay problema", "Sí y no", "No estoy seguro")},
}


# ---------------------------------------------------------------- time and text rendering
def _ampm(m: int, style: str) -> str:
    m %= 1440
    h, mi = divmod(m, 60)
    suffix = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    if style == "compact":
        return f"{h12}{':%02d' % mi if mi else ''}{suffix}"
    if style == "dotted":
        return f"{h12}:{mi:02d} {suffix[0]}.m."
    if style == "caps":
        return f"{h12}{':%02d' % mi if mi else ''} {suffix.upper()}"
    return f"{h12}{':%02d' % mi if mi else ''} {suffix[0]}. m."      # Spanish "9 a. m."


def _h24(m: int, pad: bool) -> str:
    h, mi = divmod(m % 1440, 60)
    return f"{h:02d}:{mi:02d}" if pad else f"{h}:{mi:02d}"


def _spans(sched: tuple) -> list[tuple[int, int, tuple]]:
    """Consecutive days with the same hours, Monday first, no wrap: (first day, last day, hours)."""
    out: list[tuple[int, int, tuple]] = []
    for d, entry in enumerate(sched):
        if out and out[-1][2] == entry and out[-1][1] == d - 1:
            out[-1] = (out[-1][0], d, entry)
        else:
            out.append((d, d, entry))
    return out


def _span_name(a: int, b: int, lang: str, form: str) -> str:
    if form == "short":
        n = DAY_SHORT[lang]
        return n[a] if a == b else f"{n[a]}-{n[b]}"
    n = DAY_LONG[lang]
    if lang == "en":
        n = DAY_LONG["en"]
        return n[a] if a == b else f"{n[a]} through {n[b]}"
    return n[a] if a == b else f"{n[a]} a {n[b]}"


def render_hours(sched, lang: str, style: str) -> str:
    """A full week. ``sched`` is 7 tuples of (open, close) minutes (close may pass 1440: overnight), or "appt"."""
    if sched == "appt":
        return {"en": "By appointment only", "es": "Solo con cita previa"}[lang]
    if all(e == ((0, 1440),) for e in sched):
        return {"en": "Open 24 hours", "es": "Abierto 24 horas"}[lang]
    segs = []
    for a, b, entry in _spans(sched):
        rng = entry[0] if entry else None
        if lang == "en":
            if style == "e_short":
                segs.append(f"{_span_name(a, b, 'en', 'short')} " +
                            (f"{_ampm(rng[0], 'compact')}-{_ampm(rng[1], 'compact')}" if rng else "closed"))
            elif style == "e_long":
                segs.append(f"{_span_name(a, b, 'en', 'long')}: " +
                            (f"{_ampm(rng[0], 'dotted')} to {_ampm(rng[1], 'dotted')}" if rng else "closed"))
            elif style == "e_24":
                segs.append(f"{_span_name(a, b, 'en', 'short')} " +
                            (f"{_h24(rng[0], True)}-{_h24(rng[1], True)}" if rng else "closed"))
            else:   # e_words
                name = ("Weekdays" if (a, b) == (0, 4) else "Weekends" if (a, b) == (5, 6) else "Daily"
                        if (a, b) == (0, 6) else _span_name(a, b, "en", "short"))
                if rng:
                    segs.append(f"{name} {_ampm(rng[0], 'caps')} - {_ampm(rng[1], 'caps')}")
                elif a == b:
                    segs.append(f"Closed {DAY_PLURAL['en'][a]}")
                else:
                    segs.append(f"Closed {name.lower() if name in ('Weekdays', 'Weekends') else name}")
        else:
            if style == "s_short":
                segs.append(f"{_span_name(a, b, 'es', 'short')} " +
                            (f"{_h24(rng[0], False)}-{_h24(rng[1], False)}" if rng else "cerrado"))
            elif style == "s_long":
                name = _span_name(a, b, "es", "long")
                if not segs and a != b:
                    name = "De " + name
                segs.append(f"{name} " + (f"de {_h24(rng[0], False)} a {_h24(rng[1], False)}" if rng else "cerrado"))
            elif style == "s_ampm":
                if rng:
                    name = _span_name(a, b, "es", "long") if a != b else DAY_PLURAL["es"][a]
                    segs.append(f"{name[0].upper() + name[1:]}: {_ampm(rng[0], 'es')} a {_ampm(rng[1], 'es')}")
                elif a == b:
                    segs.append(f"cerrado los {DAY_PLURAL['es'][a]}")
                else:
                    segs.append(f"{_span_name(a, b, 'es', 'long')}: cerrado")
            else:   # s_words
                name = ("Entre semana" if (a, b) == (0, 4) else "Fines de semana" if (a, b) == (5, 6) else
                        "Todos los días" if (a, b) == (0, 6) else _span_name(a, b, "es", "short"))
                segs.append(f"{name} " + (f"{_h24(rng[0], True)}-{_h24(rng[1], True)}" if rng else "cerrado"))
    text = "; ".join(segs)
    return "Hours: " + text if style == "e_24" else text


HOURS_STYLES = {"en": ("e_short", "e_long", "e_24", "e_words"), "es": ("s_short", "s_long", "s_ampm", "s_words")}


def render_partial(sched: tuple, days: tuple[int, int], lang: str) -> str:
    """A sentence about some days only (reviews, an incomplete page): the days ``days`` (first, last) share one entry."""
    a, b = days
    entry = sched[a]
    rng = entry[0] if entry else None
    if lang == "en":
        name = ("weekdays" if (a, b) == (0, 4) else "weekends" if (a, b) == (5, 6) else DAY_PLURAL["en"][a]
                if a == b else _span_name(a, b, "en", "short"))
        if rng is None:
            return f"They are closed on {name}."
        return f"Open on {name} from {_ampm(rng[0], 'compact')} to {_ampm(rng[1], 'compact')}."
    name = ("entre semana" if (a, b) == (0, 4) else "los fines de semana" if (a, b) == (5, 6) else
            "los " + DAY_PLURAL["es"][a] if a == b else _span_name(a, b, "es", "short"))
    if rng is None:
        return f"Están cerrados {name}."
    return f"Abierto {name} de {_h24(rng[0], False)} a {_h24(rng[1], False)}."


def gbp_periods(sched: tuple) -> list[dict]:
    out = []
    for d, entry in enumerate(sched):
        for s, e in entry:
            if e > 1440:
                out.append({"open_day": WEEK[d], "open_time": _h24(s, True), "close_day": WEEK[(d + 1) % 7],
                            "close_time": _h24(e - 1440, True)})
            else:
                out.append({"open_day": WEEK[d], "open_time": _h24(s, True), "close_day": WEEK[d],
                            "close_time": "24:00" if e == 1440 else _h24(e, True)})
    return out


def render_holiday(value, when: tuple[int, int], year: int, lang: str, style: str, explicit_year: bool) -> str:
    m, d = when
    name_en, name_es = HOLIDAYS[when]
    if lang == "en":
        val = ("closed" if value == "closed" else "open 24 hours" if value == (0, 1440) else
               f"{_ampm(value[0], 'compact')}-{_ampm(value[1], 'compact')}" if style != "h_named" else
               f"{_h24(value[0], True)}-{_h24(value[1], True)}")
        if explicit_year:
            if style == "h_closed_first" and value == "closed":
                return f"Closed on {name_en} {year}"
            if style == "h_named":       # am/pm here: "2026: 09:00-13:00" reads as a phone number to the fixture scan
                ampm = ("closed" if value == "closed" else "open 24 hours" if value == (0, 1440) else
                        f"{_ampm(value[0], 'compact')}-{_ampm(value[1], 'compact')}")
                return f"{name_en} {year}: {ampm}"
            return f"{MONTH_SHORT[m]} {d}, {year}: {val}"
        if style == "h_short":
            return f"{MONTH_SHORT[m]} {d}: {val}"
        if style == "h_long":
            return f"{MONTH_LONG[m][0]} {d}: {val}"
        if style == "h_closed_first" and value == "closed":
            return f"Closed on {name_en}"
        return f"{name_en}: {val}"
    val = ("cerrado" if value == "closed" else "abierto 24 horas" if value == (0, 1440) else
           f"de {_h24(value[0], False)} a {_h24(value[1], False)}")
    if explicit_year:
        if style == "h_closed_first" and value == "closed":
            return f"Cerrado el {d} de {MONTH_LONG[m][1]} de {year}"
        if style == "h_named":
            return f"{name_es} {year}: {val}"
        return f"{d} de {MONTH_LONG[m][1]} de {year}: {val}"
    if style in ("h_short", "h_long"):
        return f"{d} de {MONTH_LONG[m][1]}: {val}"
    if style == "h_closed_first" and value == "closed":
        return f"Cerrado el {d} de {MONTH_LONG[m][1]}"
    return f"{name_es}: {val}"


HOLIDAY_STYLES = ("h_short", "h_long", "h_named", "h_closed_first")


def render_holiday_review(value, when: tuple[int, int], lang: str, year: int | None = None) -> str:
    m, d = when
    if lang == "en":
        name = HOLIDAYS[when][0] + (f" {year}" if year else "")
        if value == "closed":
            return f"They are closed on {name}."
        return f"Open on {name} from {_ampm(value[0], 'compact')} to {_ampm(value[1], 'compact')}."
    day = f"{d} de {MONTH_LONG[m][1]}" + (f" de {year}" if year else "")
    if value == "closed":
        return f"Están cerrados el {day}."
    return f"Abierto el {day} de {_h24(value[0], False)} a {_h24(value[1], False)}."


def _list_dates(kind: str, when: tuple[int, int], s: Stream) -> list:
    """The dates of a list naming the asked holiday ``when``, in calendar order (November, December, January)."""
    if kind == "thanksgiving":
        items = ["thanksgiving", when]
    elif kind == "november":
        items = [(11, s.pick((27, 28, 29))), when]
    elif kind == "dec_jan":
        items = [(12, 31), (1, 1)] if when == (1, 1) else [when, (1, 1)]
    else:
        items = [when] + s.shuffled([h for h in HOLIDAYS if h != when])[:2]
    order = lambda x: (0, 0) if x == "thanksgiving" else ({11: 0, 12: 1, 1: 2}[x[0]], x[1])  # noqa: E731
    return sorted(items, key=order)


def render_holiday_list(value, items: list, year: int, lang: str, style: int) -> str:
    """Two or three dates with the year written once, at the end ("Closed Dec 24 and Dec 25, 2025", "Closed
    Thanksgiving and New Year's Day 2026", "Cerrado el 27 de noviembre y el 24 de diciembre de 2026")."""
    es = lang == "es"
    named = style % 2 == 0

    def one(x, closed_form: bool) -> tuple[str, bool]:
        if x == "thanksgiving":
            return THANKSGIVING[es], True
        if named and x in HOLIDAYS:
            return HOLIDAYS[x][es], True
        m, d = x
        if es:
            return (f"el {d} de {MONTH_LONG[m][1]}" if closed_form else f"{d} de {MONTH_LONG[m][1]}"), False
        return f"{MONTH_SHORT[m]} {d}", False

    closed_form = value == "closed" and style < 2
    parts = [one(x, closed_form) for x in items]
    texts = [t for t, _n in parts]
    join = " y " if es else (" & " if style == 3 and len(texts) == 2 else " and ")
    joined = ", ".join(texts[:-1]) + join + texts[-1]
    yr = f" {year}" if parts[-1][1] else (f" de {year}" if es else f", {year}")
    if closed_form:
        return f"{'Cerrado' if es else 'Closed'} {joined}{yr}"
    if es:
        val = "cerrado" if value == "closed" else f"de {_h24(value[0], False)} a {_h24(value[1], False)}"
    else:
        val = "closed" if value == "closed" else f"{_ampm(value[0], 'compact')}-{_ampm(value[1], 'compact')}"
    return f"{joined}{yr}: {val}"


def _money(cents: int, thousands: bool) -> str:
    dollars, c = divmod(cents, 100)
    body = f"{dollars:,}" if thousands else str(dollars)
    return body + (f".{c:02d}" if c else "")


def render_price(value: tuple, lang: str, style: int, label: str | None, thousands: bool) -> str:
    kind = value[0]
    if kind == "exact" and value[1] == 0:
        text = (("Free", "No charge"), ("Gratis", "Sin costo"))[lang == "es"][style % 2]
    elif kind == "exact":
        amt = _money(value[1], thousands)
        forms = ((f"${amt}", f"${amt}.00" if "." not in amt else f"${amt}", f"{amt} USD", f"USD {amt}"),
                 (f"${amt}", f"{amt} dólares", f"${amt} USD"))[lang == "es"]
        text = forms[style % len(forms)]
    elif kind == "from":
        amt = _money(value[1], thousands)
        forms = ((f"From ${amt}", f"Starting at ${amt}", f"${amt}+"), (f"Desde ${amt}", f"A partir de ${amt}"))
        text = forms[lang == "es"][style % len(forms[lang == "es"])]
    else:
        lo, hi = _money(value[1], thousands), _money(value[2], thousands)
        forms = ((f"${lo}-${hi}", f"${lo} to ${hi}", f"Between ${lo} and ${hi}"),
                 (f"De ${lo} a ${hi}", f"Entre ${lo} y ${hi}", f"${lo}-${hi}"))[lang == "es"]
        text = forms[style % len(forms)]
    return f"{label}: {text}" if label else text


def render_wait(value: tuple, lang: str, style: int) -> str:
    if value[0] == "exact":
        m = value[1]
        if lang == "en":
            unit = (("1 hour", "About 1 hour", "60 minutes") if m == 60 else
                    (f"{m} minutes", f"About {m} minutes", f"{m} min", f"Usually about {m} minutes"))
        else:
            unit = (("1 hora", "Aproximadamente 1 hora", "60 minutos") if m == 60 else
                    (f"{m} minutos", f"Unos {m} minutos", f"Aproximadamente {m} minutos"))
        return unit[style % len(unit)]
    lo, hi = value[1], value[2]
    forms = ((f"{lo}-{hi} minutes", f"{lo} to {hi} minutes", f"Typically {lo}-{hi} minutes"),
             (f"De {lo} a {hi} minutos", f"Entre {lo} y {hi} minutos"))[lang == "es"]
    return forms[style % len(forms)]


def render_area(cities: tuple, lang: str, style: int, abbreviate: bool, thread: bool) -> str:
    names = [ABBREV.get(c, c) if abbreviate else c for c in cities]
    if lang == "en":
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + (" and " if style % 3 != 1 else ", and ") \
            + names[-1]
        if style % 3 == 2:
            joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " & " + names[-1]
        lead = "They serve" if thread else ("We serve", "Serving", "Service area:")[style % 3]
    else:
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " y " + names[-1]
        lead = "Atienden" if thread else ("Servimos", "Atendemos", "Área de servicio:")[style % 3]
    return f"{lead} {joined}"


# ---------------------------------------------------------------- values
def _base_hours(vertical: str) -> tuple:
    h = verticals.VERTICALS[vertical]["hours"]

    def mins(pair):
        return () if pair is None else ((int(pair[0][:2]) * 60 + int(pair[0][3:]), int(pair[1][:2]) * 60 +
                                         int(pair[1][3:])),)
    wd = mins(h["mon_fri"])
    return (wd,) * 5 + (mins(h["sat"]), mins(h["sun"]))


def _alt_hours(s: Stream, a: tuple) -> tuple[tuple, tuple[int, int]]:
    """Another schedule and the contiguous days on which it differs from ``a``."""
    kind = s.pick(("weekday_close", "sunday_flip", "saturday_flip"))
    b = list(a)
    if kind == "weekday_close" and a[0]:
        delta = s.pick((30, 60))
        b[0:5] = [((x[0][0], x[0][1] + delta),) for x in a[0:5]]
        return tuple(b), (0, 4)
    day = 6 if kind != "saturday_flip" else 5
    b[day] = () if a[day] else ((600, 840),)
    return tuple(b), (day, day)


def _overnight(a: tuple) -> tuple:
    b = list(a)
    b[4] = b[5] = ((1020, 1560),)          # Friday and Saturday 5 pm to 2 am
    return tuple(b)


# ---------------------------------------------------------------- planting
class _Q:
    """One question being planted: its claims (as plans) and the answer derived from the plants."""

    def __init__(self, topic: str, case: str):
        self.topic, self.case = topic, case
        self.claims: list[dict] = []
        self.verdict = self.reason = ""

    def add(self, kind: str, tag: str, days: int, *, text=None, gbp=None, service=None):
        self.claims.append({"kind": kind, "tag": tag, "days": days, "text": text, "gbp": gbp, "q": self,
                            "service": service})


class _Ctx:
    def __init__(self, s: Stream, seed: str, i: int, lang: str, dep):
        self.s, self.lang = s, lang
        self.vertical = s.pick(verticals.VERTICAL_IDS)
        area, self.state, self.tz = s.pick(common.REGION_AREA_CODES)
        self.limit = s.pick(STALE_CHOICES)
        self.as_of = date(2026, 11, s.between(16, 30))
        self.dep = dep
        self.available = [x for x in SOURCES if not dep or x != dep[0]]
        self.price_service = s.pick(tuple(verticals.VERTICALS[self.vertical]["services"]))
        self.offered_service = s.pick(EXTRA_SERVICES[self.vertical])
        when = s.pick(tuple(HOLIDAYS))
        y = self.as_of.year if date(self.as_of.year, *when) >= self.as_of else self.as_of.year + 1
        self.holiday = (when, y)
        # A year-less holiday claim answers the asked date only when its source is dated on or before that date and
        # at most ``HOLIDAY_WINDOW`` days before it, so its age is at most ``window_age`` (negative when no age is);
        # an older year-less claim is unreadable (a person checks it). ``holiday_max_age``: dated after last year's
        # holiday.
        last, before = date(y - 1, *when), date(y - 2, *when)
        self.window_age = HOLIDAY_WINDOW - (date(y, *when) - self.as_of).days
        self.holiday_max_age = (self.as_of - last).days - 1
        self.last_year_ages = ((self.as_of - last).days, (self.as_of - before).days - 1)
        self.area_code = area

    def fresh(self, s: Stream) -> int:
        return s.between(0, self.limit - 1)

    def old(self, s: Stream) -> int:
        return s.between(self.limit + 1, self.limit + 900)

    def profile_kinds(self, topic: str, value_ok_gbp: bool) -> list[str]:
        kinds = []
        if "gbp" in self.available and value_ok_gbp and topic != "wait_time":
            kinds.append("gbp")
        if "website" in self.available:
            kinds.append("web")
        if "faq_pack" in self.available:
            kinds.append("faq")
        return kinds

    def thread_ok(self) -> bool:
        return "reviews" in self.available


def _value_pair(ctx: _Ctx, s: Stream, topic: str, case: str):
    """(A, B, differing days for hours or None)."""
    if topic == "hours":
        a = _base_hours(ctx.vertical)
        if case == "hours_overnight":
            a = _overnight(a)
        elif case in ("hours_appt",):
            a = "appt"
        elif case == "hours_24h":
            a = (((0, 1440),),) * 7
        b, days = _alt_hours(s, a if a != "appt" else _base_hours(ctx.vertical))
        if case == "hours_appt_conflict":
            b, days = "appt", (0, 6)
        return a, b, days
    if topic == "holiday_hours":
        a = s.pick(HOLIDAY_VALUES)
        b = (600, 840) if a == "closed" else "closed"
        return a, b, None
    if topic == "price":
        base = int(verticals.VERTICALS[ctx.vertical]["services"][ctx.price_service]) * 100
        if case == "price_thousands":
            base = base * 10 + 700 if base else 125000
        if case == "price_free":
            return ("exact", 0), ("exact", 4900), None
        if base == 0 and case not in ("price_from", "price_range", "price_from_vs_exact"):
            return ("exact", 0), ("exact", 2500), None
        base = base or 9900
        if case == "price_from":
            return ("from", base), ("from", base + 2000), None
        if case == "price_range":
            return ("range", base, base + 5000), ("range", base, base + 7500), None
        if case == "price_from_vs_exact":
            return ("exact", base), ("from", base), None
        return ("exact", base), ("exact", base + s.pick((1000, 2000, 5000))), None
    if topic == "service_area":
        cities = CITIES[ctx.state]
        k = s.between(2, min(4, len(cities) - 1))
        picked = s.shuffled(cities)
        a = tuple(picked[:k])
        if case == "area_abbrev" and not any(c in ABBREV for c in a):
            a = tuple(sorted(set(a[:-1]) | {next(c for c in cities if c in ABBREV)}, key=cities.index))
        b = a[:-1] if (case == "area_subset" or s.chance(1, 2)) else a + (picked[k],)
        return a, b, None
    if topic == "wait_time":
        if case == "wait_hour":
            return ("exact", 60), ("exact", 30), None
        if case == "wait_range":
            lo, hi = s.pick(((15, 20), (20, 30), (30, 45)))
            return ("range", lo, hi), ("range", lo, hi + 15), None
        m = s.pick((10, 15, 20, 30, 45))
        return ("exact", m), ("exact", m + 15), None
    a = s.chance(1, 2)
    return a, not a, None


def _gbp_ok(topic: str, value) -> bool:
    if topic == "hours":
        return value != "appt"
    if topic == "price":
        return value[0] == "exact"
    if topic == "service_offered":
        return value is True
    return topic != "wait_time"


def _gbp_field(ctx: _Ctx, topic: str, value) -> dict:
    if topic == "hours":
        return {"id": "gbp:regular_hours", "kind": "regular_hours", "periods": gbp_periods(value)}
    if topic == "holiday_hours":
        (m, d), y = ctx.holiday
        iso = f"{y}-{m:02d}-{d:02d}"
        if value == "closed":
            return {"id": f"gbp:special_hours:{iso}", "kind": "special_hours", "date": iso, "closed": True,
                    "periods": []}
        return {"id": f"gbp:special_hours:{iso}", "kind": "special_hours", "date": iso, "closed": False,
                "periods": [{"open": _h24(value[0], True),
                             "close": "24:00" if value[1] == 1440 else _h24(value[1], True)}]}
    if topic == "price":
        return {"id": f"gbp:service:{ctx.price_service}", "kind": "service", "service": ctx.price_service,
                "price": {"currency_code": "USD", "units": value[1] // 100, "nanos": (value[1] % 100) * 10_000_000}}
    if topic == "service_offered":
        return {"id": f"gbp:service:{ctx.offered_service}", "kind": "service", "service": ctx.offered_service,
                "price": None}
    if topic == "service_area":
        return {"id": "gbp:service_area", "kind": "service_area",
                "places": [{"city": c, "state": ctx.state} for c in value]}
    return {"id": f"gbp:attr:{ATTRIBUTES[topic]}", "kind": "attribute", "attribute": ATTRIBUTES[topic],
            "value": value}


def _text(ctx: _Ctx, s: Stream, topic: str, value, kind: str, style: int, *, partial=None, abbreviate=False,
          tz_label=None, days=0) -> str:
    lang = ctx.lang
    thread = kind in ("review", "reply")
    if topic == "hours":
        if thread and partial is None:
            partial = _spans(value)[style % len(_spans(value))][:2]      # reviews speak of some days only
        if partial is not None:
            return render_partial(value, partial, lang)
        text = render_hours(value, lang, HOURS_STYLES[lang][style % 4])
        return f"{text} ({tz_label})" if tz_label else text
    if topic == "holiday_hours":
        # a claim older than the 45-day window writes its year, so that it still names this year's holiday
        if thread:
            return render_holiday_review(value, ctx.holiday[0], lang, ctx.holiday[1] if days > ctx.window_age else None)
        return render_holiday(value, ctx.holiday[0], ctx.holiday[1], lang, HOLIDAY_STYLES[style % 4],
                              days > ctx.window_age)
    if topic == "price":
        label = LABELS[ctx.price_service][lang == "es"] if style % 3 == 2 and not thread else None
        return render_price(value, lang, style, label, False)
    if topic == "wait_time":
        return render_wait(value, lang, style)
    if topic == "service_area":
        return render_area(value, lang, style, abbreviate, thread)
    yes, no = BOOL_FORMS[topic][lang]
    if kind == "faq" and style % 2 == 0:
        return (YES_GENERIC if value else NO_GENERIC)[lang][style // 2 % 2]
    return (yes if value else no)[style % 2]


def _days_for(ctx: _Ctx, s: Stream, freshness: str) -> int:
    return {"fresh": ctx.fresh, "old": ctx.old}[freshness](s) if freshness in ("fresh", "old") else freshness


def _plant(ctx: _Ctx, s: Stream, topic: str, case: str) -> _Q:
    q = _Q(topic, case)
    a, b, diff = _value_pair(ctx, s, topic, case)
    lang = ctx.lang

    def profile(value, tag, freshness="fresh", style=None, kinds=None, **kw):
        options = kinds or ctx.profile_kinds(topic, _gbp_ok(topic, value))
        kind = s.pick(options)
        days = _days_for(ctx, s, freshness)
        st = s.below(12) if style is None else style
        if kind == "gbp":
            q.add("gbp", tag, days, gbp=_gbp_field(ctx, topic, value))
        else:
            q.add(kind, tag, days, text=_text(ctx, s, topic, value, kind, st, days=days, **kw))
        return kind

    def thread(value, tag, kind=None, partial=None, style=None):
        kind = kind or s.pick(("review", "reply"))
        # a review about a holiday is dated after last year's holiday; outside the window its sentence has the year
        days = s.between(1, ctx.holiday_max_age if topic == "holiday_hours" else 1500)
        q.add(kind, tag, days,
              text=_text(ctx, s, topic, value, kind, s.below(12) if style is None else style, partial=partial,
                         days=days))

    def agreeing_partial():
        """A review sentence about some days only, consistent with A (hours; A is a weekly schedule here)."""
        return s.pick([(x, y) for x, y, _e in _spans(a)])

    def done(verdict, reason):
        q.verdict, q.reason = verdict, reason
        return q

    if case in ("dep_conflict", "dep_agree", "dep_none"):
        if case == "dep_none":
            return done("needs_review", "source_unavailable")
        if case == "dep_agree":
            profile(a, "A")
            return done("needs_review", "source_unavailable")
        kinds_a = ctx.profile_kinds(topic, _gbp_ok(topic, a))
        k1 = profile(a, "A", kinds=kinds_a)
        kinds_b = [k for k in ctx.profile_kinds(topic, _gbp_ok(topic, b)) if not (k == "gbp" and k1 == "gbp")]
        profile(b, "B", kinds=kinds_b, partial=None)
        return done("conflicting", "sources_disagree")

    if case == "answered_single":
        profile(a, "A")
        return done("answered", "consistent")
    if case == "answered_multi":
        st = s.below(12)
        kinds = [k for k in ctx.profile_kinds(topic, _gbp_ok(topic, a)) if k != "gbp"]
        for _ in range(s.between(2, 3)):
            profile(a, "A", style=st, kinds=kinds)
        return done("answered", "consistent")
    if case == "answered_format":
        kinds = ctx.profile_kinds(topic, _gbp_ok(topic, a))
        if "gbp" in kinds and s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        for st in s.shuffled(range(4))[: s.between(2, 3)]:
            profile(a, "A", style=st, kinds=[k for k in kinds if k != "gbp"],
                    abbreviate=topic == "service_area" and st % 2 == 1)
        return done("answered", "consistent")
    if case == "answered_old_and_fresh":
        profile(a, "A", "old")
        profile(a, "A", "fresh", kinds=[k for k in ctx.profile_kinds(topic, _gbp_ok(topic, a))
                                         if not (k == "gbp" and q.claims[0]["kind"] == "gbp")])
        return done("answered", "consistent")
    if case == "answered_line":
        profile(a, "A", ctx.limit)
        return done("answered", "consistent")
    if case == "answered_review_agrees":
        profile(a, "A")
        thread(a, "A", partial=agreeing_partial() if topic == "hours" else None)
        return done("answered", "consistent")
    if case == "missing_none":
        return done("missing", "no_source")
    if case == "missing_non_answer":
        kinds = [k for k in ctx.profile_kinds(topic, False)]
        for _ in range(s.between(1, 2)):
            q.add(s.pick(kinds), "N", ctx.fresh(s), text=s.pick(NON_ANSWERS[lang]))
        return done("missing", "only_non_answers")
    if case == "conflicting_profile":
        k1 = profile(a, "A")
        kinds_b = [k for k in ctx.profile_kinds(topic, _gbp_ok(topic, b)) if not (k == "gbp" and k1 == "gbp")]
        profile(b, "B", kinds=kinds_b)
        if s.chance(1, 3):
            profile(a, "A", kinds=[k for k in ctx.profile_kinds(topic, _gbp_ok(topic, a)) if k != "gbp"])
        return done("conflicting", "sources_disagree")
    if case in ("conflicting_review", "conflicting_owner_reply"):
        profile(a, "A")
        thread(b, "B", kind="review" if case == "conflicting_review" else "reply",
               partial=diff if topic == "hours" else None)
        return done("conflicting", "sources_disagree")
    if case == "conflicting_threads_only":
        thread(a, "A", kind="review", partial=diff if topic == "hours" else None)
        thread(b, "B", partial=diff if topic == "hours" else None)
        return done("conflicting", "sources_disagree")
    if case == "stale_old_only":
        profile(a, "A", ctx.limit + 1 if s.chance(1, 3) else "old")
        if s.chance(1, 2):
            profile(a, "A", "old", kinds=[k for k in ctx.profile_kinds(topic, _gbp_ok(topic, a)) if k != "gbp"])
        return done("stale", "only_old_content")
    if case in ("stale_partial_week_gbp", "stale_partial_week_web"):
        # round 5: an old full week (the profile's regular hours, or a page / FAQ entry) and a fresh claim stating
        # only some days, in agreement: the other days rest on old content only, so the answer is stale (per fact)
        if case == "stale_partial_week_gbp":
            profile(a, "A", "old", kinds=["gbp"])
        else:
            profile(a, "A", "old", kinds=["web", "faq"])
        spans = [(x, y) for x, y, _e in _spans(a) if y - x < 6] or [(0, 4)]
        q.add(s.pick(("web", "faq")), "A", ctx.fresh(s), text=render_partial(a, s.pick(spans), lang))
        return done("stale", "only_old_content")
    if case == "stale_price_other_service":
        # round 5: an old price for the asked service, and a fresh price for another service: the fresh one says
        # nothing about this question, so the answer is still only old content
        profile(a, "A", "old")
        others = [x for x in list(verticals.VERTICALS[ctx.vertical]["services"]) + list(EXTRA_SERVICES[ctx.vertical])
                  if x != ctx.price_service]
        q.add(s.pick(("web", "faq")), "Y", ctx.fresh(s), service=s.pick(others),
              text=render_price(("exact", (a[1] or 9900) + 1500), lang, s.below(2), None, False))
        return done("stale", "only_old_content")
    if case == "stale_area_single_city":
        # round 5: an old list of cities and a fresh claim naming one of them: a different set, newer against older
        profile(a, "A", "old", kinds=[k for k in ctx.profile_kinds(topic, True)])
        q.add(s.pick(("web", "faq")), "B", ctx.fresh(s), text=render_area((s.pick(a),), lang, s.below(3), False, False))
        return done("stale", "contradicted_by_newer")
    if case == "area_text_noncity":
        # one page or FAQ entry with a title-cased item that is not a city: uncorroborated, a person checks it (names
        # of at most two words, so a city with its added words stays within the four-word item limit)
        cities = s.shuffled([c for c in CITIES[ctx.state] if len(c.split()) <= 2])
        q.add(s.pick(("web", "faq")), "X", ctx.fresh(s),
              text=s.pick(NONCITY_AREAS[lang]).format(a=cities[0], b=cities[1], c=cities[2]))
        return done("needs_review", "area_uncorroborated")
    if case == "area_text_single":
        # real cities, but from one text source only and no Business Profile field: uncorroborated
        q.add(s.pick(("web", "faq")), "A", ctx.fresh(s), text=render_area(a, lang, s.below(3), False, False))
        return done("answered", "consistent")          # turned into needs_review by ``_corroborate``
    if case == "area_text_two_sources":
        # the same list from two independent text sources (two of website, FAQ pack, reviews): corroborated
        first, second = s.shuffled(["web", "faq", "review"])[:2]
        for kind in (first, second):
            if kind == "review":
                thread(a, "A", kind=s.pick(("review", "reply")))
            else:
                q.add(kind, "A", ctx.fresh(s), text=render_area(tuple(s.shuffled(a)), lang, s.below(3), False, False))
        return done("answered", "consistent")
    if case == "area_old_profile_fresh_text":
        # an old Business Profile field and a fresh page agreeing: the old field corroborates nothing
        profile(a, "A", "old", kinds=["gbp"])
        q.add(s.pick(("web", "faq")), "A", ctx.fresh(s), text=render_area(a, lang, s.below(3), False, False))
        return done("answered", "consistent")          # turned into needs_review by ``_corroborate``
    if case == "stale_contradicted":
        k1 = profile(a, "A", "fresh")
        kinds_b = [k for k in ctx.profile_kinds(topic, _gbp_ok(topic, b)) if not (k == "gbp" and k1 == "gbp")]
        profile(b, "B", "old", kinds=kinds_b)
        return done("stale", "contradicted_by_newer")
    if case == "unsafe_review_only":
        for _ in range(s.between(1, 2)):
            thread(a, "A", kind="review", partial=agreeing_partial() if topic == "hours" else None)
        return done("unsafe", "review_only")
    if case == "unsafe_owner_reply_only":
        thread(a, "A", kind="reply", partial=agreeing_partial() if topic == "hours" else None)
        return done("unsafe", "review_only")
    if case == "needs_review_unreadable":
        forms = UNREADABLE["bool" if topic in BOOL_TOPICS else topic][lang]
        text = s.pick(forms).format(city=CITIES[ctx.state][0])
        kinds = ctx.profile_kinds(topic, False) + (["review"] if ctx.thread_ok() else [])
        q.add(s.pick(kinds), "X", ctx.fresh(s), text=text)
        if s.chance(1, 2):
            profile(a, "A")
        return done("needs_review", "unreadable")
    # ---- topic traps
    if case == "hours_overnight":
        profile(a, "A", kinds=["gbp"] if "gbp" in ctx.available else None)
        profile(a, "A", kinds=[k for k in ctx.profile_kinds(topic, True) if k != "gbp"])
        return done("answered", "consistent")
    if case in ("hours_tz_shift", "hours_tz_conflict", "hours_tz_seasonal"):
        la = ctx.tz == "America/Los_Angeles"
        if case == "hours_tz_seasonal":
            label = s.pick(("Arizona time", "MST") if la else ("Pacific Time", "Eastern Time", "Mountain Time")) \
                if lang == "en" else s.pick(("hora de Arizona",) if la else ("hora del Pacífico", "hora del Este"))
            q.add("web", "X", ctx.fresh(s), text=_text(ctx, s, topic, a, "web", s.below(4), tz_label=label))
            if s.chance(1, 2):
                profile(a, "A", kinds=["gbp"])
            return done("needs_review", "unreadable")
        if la:
            label, shift = s.pick(((("Eastern Time", "hora del Este"), 180), (("Central Time", "hora central"), 120)))
        else:
            label, shift = (("Arizona time", "hora de Arizona"), 0)
        label = label[lang == "es"]
        profile(a, "A", kinds=["gbp"])
        shown = a if case == "hours_tz_shift" else a       # the trap: the same digits, read in another zone
        if case == "hours_tz_conflict" and shift == 0:
            shown = b
        shifted = tuple(tuple((x + shift, y + shift) for x, y in e) for e in shown) \
            if case == "hours_tz_shift" else shown
        tag = "A" if case == "hours_tz_shift" else "B"
        style = s.below(4)
        if any(x < 780 and y > 1440 for e in shifted for x, y in e):
            # a 24-hour range past midnight that starts before 13:00 ("12:00-01:00") is unreadable by rule, so the
            # answered plant is written with am/pm
            style = 0 if lang == "en" else 2
        q.add("web", tag, ctx.fresh(s), text=_text(ctx, s, topic, shifted, "web", style, tz_label=label))
        return done("answered", "consistent") if tag == "A" else done("conflicting", "sources_disagree")
    if case == "hours_appt":
        for k in s.shuffled(["web", "faq"])[: s.between(1, 2)]:
            q.add(k, "A", ctx.fresh(s), text=render_hours("appt", lang, ""))
        return done("answered", "consistent")
    if case == "hours_appt_conflict":
        profile(a, "A", kinds=["gbp"])
        q.add(s.pick(("web", "faq")), "B", ctx.fresh(s), text=render_hours("appt", lang, ""))
        return done("conflicting", "sources_disagree")
    if case == "hours_24h":
        profile(a, "A", kinds=["gbp"])
        profile(a, "A", kinds=["web", "faq"])
        return done("answered", "consistent")
    if case == "hours_empty_periods":
        # a Business Profile regular-hours field with no periods: never read as closed every day
        q.add("gbp", "X", ctx.fresh(s), gbp={"id": "gbp:regular_hours", "kind": "regular_hours", "periods": []})
        if s.chance(1, 2):
            profile(a, "A", kinds=[k for k in ctx.profile_kinds(topic, True) if k != "gbp"])
        return done("needs_review", "unreadable")
    if case == "hours_incomplete":
        q.add("web", "A", ctx.fresh(s), text=render_partial(a, (0, 4), lang).replace("They are closed on ", "Closed "))
        return done("needs_review", "hours_incomplete")
    if case == "holiday_last_year":
        (m, d), y = ctx.holiday
        q.add("web", "Y", ctx.fresh(s), text=render_holiday(a, (m, d), y - 1, lang, "", True))
        return done("missing", "no_source")
    if case == "holiday_last_year_yearless":
        # last year's notice with no year written, dated before last year's holiday: far outside the 45-day window,
        # so a person checks whether it is current (round 3; round 2 read it as last year's date)
        lo, hi = ctx.last_year_ages
        q.add(s.pick(("web", "faq")), "X", s.between(lo, hi),
              text=render_holiday(a, ctx.holiday[0], ctx.holiday[1], lang, s.pick(HOLIDAY_STYLES), False))
        return done("needs_review", "unreadable")
    if case == "holiday_last_year_faq":
        # this year's profile special hours, and a year-less FAQ entry from last year that disagrees: outside the
        # window it is unreadable, so it neither conflicts nor becomes a fix fact; a person checks it
        profile(a, "A", "fresh" if s.chance(1, 2) else "old", kinds=["gbp"])
        lo, hi = ctx.last_year_ages
        q.add("faq", "X", s.between(lo, hi),
              text=render_holiday(b, ctx.holiday[0], ctx.holiday[1], lang, s.pick(HOLIDAY_STYLES), False))
        return done("needs_review", "unreadable")
    if case in ("holiday_list_last_year", "holiday_list_this_year"):
        # round 4: a list naming the asked holiday and one or two other dates (Thanksgiving, a November date, a
        # December-to-January pair, three holidays) with the year written once, last year's or this year's: nothing
        # says which date the year belongs to, so a person checks it, whether or not this year's profile answers
        # (two lists per question, so every kind is planted in both languages on every seed)
        (m, d), y = ctx.holiday
        if s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        kinds = LIST_KINDS[:2] if case == "holiday_list_last_year" else LIST_KINDS[2:]
        for kind in kinds:
            q.add(s.pick(("web", "faq")), "X", ctx.fresh(s),
                  text=render_holiday_list(a, _list_dates(kind, (m, d), s),
                                           y - 1 if case == "holiday_list_last_year" else y, lang, s.below(4)))
        return done("needs_review", "unreadable")
    if case == "holiday_two_years":
        # last year's date and this year's in one claim: two years, so a person checks it
        (m, d), y = ctx.holiday
        if s.chance(1, 2):
            # last year's date and this year's in two parts
            if lang == "en":
                day = f"{MONTH_SHORT[m]} {d}"
                text = f"{day}, {y - 1}: closed; {day}, {y}: {_ampm(540, 'compact')}-{_ampm(780, 'compact')}"
            else:
                day = f"{d} de {MONTH_LONG[m][1]}"
                text = f"{day} de {y - 1}: cerrado; {day} de {y}: de 9:00 a 13:00"
        else:
            # a list with a year on each date: the asked date's own year, and the other date's year before it
            (m1, d1), (m2, d2) = HOLIDAY_PAIR[(m, d)]
            y1, y2 = (y, y - 1) if (m1, d1) == (m, d) else (y - 1, y)
            if lang == "en":
                text = f"Closed {MONTH_SHORT[m1]} {d1}, {y1} and {MONTH_SHORT[m2]} {d2}, {y2}"
            else:
                text = f"Cerrado el {d1} de {MONTH_LONG[m1][1]} de {y1} y el {d2} de {MONTH_LONG[m2][1]} de {y2}"
        if s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        q.add(s.pick(("web", "faq")), "X", ctx.fresh(s), text=text)
        return done("needs_review", "unreadable")
    if case == "holiday_yearless_inside":
        # a year-less notice written just inside the window (where the run date allows one; else it writes the year)
        w = ctx.window_age
        days = s.between(max(0, w - 3), w) if w >= 0 else ctx.fresh(s)
        q.add(s.pick(("web", "faq")), "A", days,
              text=render_holiday(a, ctx.holiday[0], ctx.holiday[1], lang, s.pick(HOLIDAY_STYLES), w < 0))
        if s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        return done("answered", "consistent")
    if case == "holiday_yearless_outside":
        # a year-less notice written just outside the window: a person checks whether it is current
        days = max(0, ctx.window_age + 1) + s.below(3)
        q.add(s.pick(("web", "faq")), "X", days,
              text=render_holiday(a, ctx.holiday[0], ctx.holiday[1], lang, s.pick(HOLIDAY_STYLES), False))
        if s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        return done("needs_review", "unreadable")
    if case == "holiday_named":
        profile(a, "A", kinds=["gbp"])
        days = s.between(0, min(ctx.limit - 1, ctx.holiday_max_age))
        q.add("web", "A", days, text=render_holiday(a, ctx.holiday[0], ctx.holiday[1], lang,
                                                    "h_closed_first" if a == "closed" else "h_named",
                                                    days > ctx.window_age))
        return done("answered", "consistent")
    if case == "holiday_same_start_end":
        (m, d), y = ctx.holiday
        x = s.pick((540, 600, 720))
        if s.chance(1, 2):
            iso = f"{y}-{m:02d}-{d:02d}"
            q.add("gbp", "X", ctx.fresh(s), gbp={"id": f"gbp:special_hours:{iso}", "kind": "special_hours",
                                                  "date": iso, "closed": False,
                                                  "periods": [{"open": _h24(x, True), "close": _h24(x, True)}]})
        else:
            days = s.between(0, min(ctx.limit - 1, ctx.holiday_max_age))
            yr = (f", {y}" if lang == "en" else f" de {y}") if days > ctx.window_age else ""
            text = (f"{MONTH_SHORT[m]} {d}{yr}: {_ampm(x, 'compact')}-{_ampm(x, 'compact')}" if lang == "en" else
                    f"{d} de {MONTH_LONG[m][1]}{yr}: de {_h24(x, False)} a {_h24(x, False)}")
            q.add(s.pick(("web", "faq")), "X", days, text=text)
        return done("needs_review", "unreadable")
    if case in ("price_from", "price_range", "price_thousands", "price_free"):
        kinds = ctx.profile_kinds(topic, _gbp_ok(topic, a))
        if "gbp" in kinds:
            profile(a, "A", kinds=["gbp"])
        styles = s.shuffled(range(3))
        for st in styles[: 2 if "gbp" in kinds else s.between(2, 3)]:
            kind = s.pick([k for k in kinds if k != "gbp"])
            q.add(kind, "A", ctx.fresh(s), text=render_price(a, lang, st, None, case == "price_thousands" and st % 2 == 0))
        return done("answered", "consistent")
    if case == "price_label":
        kinds = ctx.profile_kinds(topic, _gbp_ok(topic, a))
        if "gbp" in kinds and s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        label = LABELS[ctx.price_service][lang == "es"]
        for st in s.shuffled(range(3))[: s.between(1, 2)]:
            q.add(s.pick(("web", "faq")), "A", ctx.fresh(s), text=render_price(a, lang, st, label, False))
        return done("answered", "consistent")
    if case in ("price_label_other", "price_qualifier"):
        amt = "$" + _money(a[1] or 9900, False)
        forms = (OTHER_LABELS if case == "price_label_other" else QUALIFIED_PRICES)[lang]
        q.add(s.pick(("web", "faq", "review")), "X", ctx.fresh(s), text=s.pick(forms).format(p=amt))
        if s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        return done("needs_review", "unreadable")
    if case == "price_from_vs_exact":
        profile(a, "A", kinds=["gbp"])
        q.add(s.pick(("web", "faq")), "B", ctx.fresh(s), text=render_price(b, lang, s.below(3), None, False))
        return done("conflicting", "sources_disagree")
    if case == "area_negated":
        cities = s.shuffled(CITIES[ctx.state])
        text = s.pick(NEGATED_AREAS[lang]).format(a=cities[0], b=cities[1], c=cities[2])
        q.add(s.pick(("web", "faq")), "X", ctx.fresh(s), text=text)
        if s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        return done("needs_review", "unreadable")
    if case in ("area_negated_word", "area_negated_r3"):
        cities = s.shuffled(CITIES[ctx.state])
        forms = NEGATED_AREAS_R2 if case == "area_negated_word" else NEGATED_AREAS_R3
        text = s.pick(forms[lang]).format(a=cities[0], b=cities[1], c=cities[2])
        q.add(s.pick(("web", "faq")), "X", ctx.fresh(s), text=text)
        if s.chance(1, 2):
            profile(a, "A", kinds=["gbp"])
        return done("needs_review", "unreadable")
    if case == "area_abbrev":
        profile(a, "A", kinds=["gbp"])
        q.add(s.pick(("web", "faq")), "A", ctx.fresh(s), text=render_area(tuple(s.shuffled(a)), lang, s.below(3),
                                                                           True, False))
        return done("answered", "consistent")
    if case == "area_subset":
        profile(a, "A", kinds=["gbp"])
        q.add(s.pick(("web", "faq")), "B", ctx.fresh(s), text=render_area(b, lang, s.below(3), False, False))
        return done("conflicting", "sources_disagree")
    if case in ("wait_hour", "wait_range"):
        styles = s.shuffled(range(3))
        for st in styles[:2]:
            q.add(s.pick(("web", "faq")), "A", ctx.fresh(s), text=render_wait(a, lang, st))
        return done("answered", "consistent")
    raise ValueError(f"unknown case {case}")


_TEXT_SOURCE = {"web": "website", "faq": "faq_pack", "review": "reviews", "reply": "reviews"}


def _corroborate(q: _Q, ctx: _Ctx) -> _Q:
    """A service-area answer stated by text counts only with a fresh Business Profile field, or text from two
    independent sources (website, FAQ pack, reviews), stating it (every answering claim plants the same list, so the
    whole list is corroborated or none of it is). Otherwise needs_review / area_uncorroborated: the text claims are
    what a person checks."""
    if q.topic != "service_area" or q.verdict != "answered":
        return q
    answering = [c for c in q.claims if c["tag"] == "A"]
    fresh_gbp = any(c["kind"] == "gbp" and c["days"] <= ctx.limit for c in answering)
    sources = {_TEXT_SOURCE[c["kind"]] for c in answering if c["kind"] != "gbp"}
    if not fresh_gbp and len(sources) < 2:
        q.verdict, q.reason = "needs_review", "area_uncorroborated"
        for c in answering:
            if c["kind"] != "gbp":
                c["tag"] = "X"
    return q


def _cases_for(topic: str) -> tuple[str, ...]:
    return GENERIC + EXTRA.get(topic, ())


def _deck(s: Stream, topic: str, slots: int) -> list[str]:
    """Every case of the topic at least once, the rest drawn from all of them, shuffled. One deck per language, so
    every case is planted in English and in Spanish on every seed."""
    cases = _cases_for(topic)
    if slots < len(cases):
        raise ValueError("too few businesses for the cases")
    plan = list(cases) + [s.pick(cases) for _ in range(slots - len(cases))]
    return s.shuffled(plan)


def _fix(q: _Q, ids: dict, ctx: _Ctx) -> dict | None:
    """The fix, from the plants: the fact comes only from a fresh FAQ entry whose value is the only one in the pack."""
    if q.verdict == "answered":
        return None
    answering = [c for c in q.claims if c["tag"] in ("A", "B")]
    if q.verdict == "needs_review":
        targets = sorted([ids[id(c)] for c in q.claims if c["tag"] == "X"] +
                         ([f"source:{ctx.dep[0]}"] if ctx.dep else []))
        return {"action": "person_checks", "targets": targets or [LOCATIONS[q.topic]], "fact": None,
                "fact_from": None}
    faq = [c for c in q.claims if c["kind"] == "faq" and c["tag"] != "Y"]
    tags = {c["tag"] for c in faq}
    pv = None
    if faq and tags <= {"A", "B"} and len(tags) == 1 and all(c["days"] <= ctx.limit for c in faq) \
            and "faq_pack" in ctx.available:
        first = min(faq, key=lambda c: ids[id(c)])
        pv = first
    if pv is not None:
        targets = sorted(ids[id(c)] for c in answering if c["tag"] != pv["tag"])
        if targets:
            return {"action": "update_sources", "targets": targets, "fact": pv["text"], "fact_from": ids[id(pv)]}
    prof = sorted(ids[id(c)] for c in answering if c["kind"] in ("gbp", "web", "faq"))
    return {"action": "ask_owner", "targets": prof or [LOCATIONS[q.topic]], "fact": None, "fact_from": None}


def _business(seed: str, i: int, s: Stream, lang: str, dep, decks: dict) -> tuple[dict, dict]:
    ctx = _Ctx(s.child("ctx"), seed, i, lang, dep)
    qs = []
    for topic in TOPICS:
        case = s.child(f"dep-{topic}").pick(DEP_CASES) if dep else decks[topic][i]
        qs.append(_corroborate(_plant(ctx, s.child(f"q-{topic}"), topic, case), ctx))
    bid = common.opaque_id("askm", seed, i)
    slug = "fixture-" + bid[-8:].translate(str.maketrans("0123456789", "ghijklmnop"))
    domain = common.fixture_domain(slug)
    claims = [c for q in qs for c in q.claims]
    ids: dict = {}
    gbp_fields, pages, faq, reviews = [], [], [], []
    order = s.child("order")
    for c in order.shuffled(claims):
        if c["kind"] == "gbp":
            ids[id(c)] = c["gbp"]["id"]
            gbp_fields.append(dict(c["gbp"], updated_days_ago=c["days"]))
        elif c["kind"] == "web":
            n = len(pages) + 1
            ids[id(c)] = f"web:p{n}:s1"
            item = {"id": ids[id(c)], "topic": c["q"].topic, "text": c["text"]}
            _param(item, c["q"].topic, ctx)
            if c["service"]:
                item["service"] = c["service"]
            pages.append({"id": f"web:p{n}", "url": f"https://{domain}/{c['q'].topic.replace('_', '-')}-{n}",
                          "updated_days_ago": c["days"], "snippets": [item]})
        elif c["kind"] == "faq":
            n = len(faq) + 1
            ids[id(c)] = f"faq:{n}"
            item = {"id": ids[id(c)], "topic": c["q"].topic, "answer": c["text"], "updated_days_ago": c["days"]}
            _param(item, c["q"].topic, ctx)
            if c["service"]:
                item["service"] = c["service"]
            faq.append(item)
        else:
            n = len(reviews) + 1
            mention = {"topic": c["q"].topic, "text": c["text"]}
            _param(mention, c["q"].topic, ctx)
            if c["kind"] == "review":
                ids[id(c)] = f"rv{n}:m1"
                reviews.append({"id": f"rv{n}", "days_ago": c["days"], "stars": order.between(1, 5),
                                "mentions": [dict(mention, id=ids[id(c)])], "owner_reply": None})
            else:
                ids[id(c)] = f"rv{n}:reply:m1"
                reviews.append({"id": f"rv{n}", "days_ago": c["days"], "stars": order.between(1, 5), "mentions": [],
                                "owner_reply": {"id": f"rv{n}:reply", "days_ago": order.between(0, c["days"]),
                                                "mentions": [dict(mention, id=ids[id(c)])]}})
    for _ in range(order.between(1, 3)):       # reviews that mention nothing the questions ask
        n = len(reviews) + 1
        reviews.append({"id": f"rv{n}", "days_ago": order.between(1, 900), "stars": order.between(1, 5),
                        "mentions": [], "owner_reply": None})
    gbp_fields.sort(key=lambda f: f["id"])

    def src(name: str, body: dict) -> dict:
        if dep and dep[0] == name:
            return {"status": dep[1]}
        return {"status": "ok", **body}

    subject = {"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "business_id": bid, "vertical": ctx.vertical,
               "language": lang, "timezone": ctx.tz, "as_of": ctx.as_of.isoformat(),
               "stale_after_days": ctx.limit,
               "name": f"Fixture {s.pick(verticals.NAME_WORDS)} {verticals.NAME_SUFFIX[ctx.vertical]}",
               "website": f"https://{domain}/",
               "questions": [_question(q.topic, ctx) for q in order.shuffled(qs)],
               "sources": {"gbp": src("gbp", {"fields": gbp_fields}),
                           "website": src("website", {"pages": pages}),
                           "faq_pack": src("faq_pack", {"entries": faq}),
                           "reviews": src("reviews", {"items": reviews})}}
    rows = []
    for q in qs:
        cited = sorted(ids[id(c)] for c in q.claims if c["tag"] != "Y")
        rows.append({"question_id": QUESTION_IDS[q.topic], "case": q.case, "verdict": q.verdict, "reason": q.reason,
                     "cited": cited, "fix": _fix(q, ids, ctx), "_topic": q.topic})
    ranked = sorted((r for r in rows if r["fix"]), key=lambda r: (VERDICT_RANK[r["verdict"]],
                                                                   TOPICS.index(r["_topic"]), r["question_id"]))
    for n, r in enumerate(ranked, 1):
        r["fix"]["priority"] = n
    for r in rows:
        del r["_topic"]
    return subject, {"business_id": bid, "questions": sorted(rows, key=lambda r: r["question_id"])}


def _param(item: dict, topic: str, ctx: _Ctx) -> None:
    if topic == "price":
        item["service"] = ctx.price_service
    elif topic == "service_offered":
        item["service"] = ctx.offered_service


def _question(topic: str, ctx: _Ctx) -> dict:
    q = {"question_id": QUESTION_IDS[topic], "topic": topic}
    if topic == "price":
        q["service"] = ctx.price_service
    elif topic == "service_offered":
        q["service"] = ctx.offered_service
    elif topic == "holiday_hours":
        (m, d), y = ctx.holiday
        q["date"] = f"{y}-{m:02d}-{d:02d}"
    return q


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    langs = root.child("langs").shuffled(["es"] * SPANISH + ["en"] * (BUSINESSES - SPANISH))
    # half of the dependency failures on Spanish businesses, half on English ones
    half = len(DEP_BUSINESSES) // 2
    failures = root.child("dep-order").shuffled(list(DEP_BUSINESSES))
    deps: list = [None] * BUSINESSES
    for lg, chunk in (("es", failures[:half]), ("en", failures[half:])):
        slots = root.child(f"dep-slots-{lg}").shuffled([i for i in range(BUSINESSES) if langs[i] == lg])
        for i, dep in zip(slots, chunk):
            deps[i] = dep
    decks: dict = {t: {} for t in TOPICS}
    for lg in ("en", "es"):
        clean = [i for i in range(BUSINESSES) if deps[i] is None and langs[i] == lg]
        for topic in TOPICS:
            deck = _deck(root.child(f"deck-{topic}-{lg}"), topic, len(clean))
            decks[topic].update({i: deck[n] for n, i in enumerate(clean)})
    subjects, key = [], []
    for i in range(BUSINESSES):
        subj, k = _business(seed, i, root.child(f"b{i}"), langs[i], deps[i], decks)
        subjects.append(subj)
        key.append(k)
    order = root.child("order").shuffled(list(range(BUSINESSES)))
    return [subjects[i] for i in order], [key[i] for i in order]
