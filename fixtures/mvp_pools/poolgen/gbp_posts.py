"""Business Profile posts set for SEO-L2: 72 fictional clients per seed, each with a news-and-offers pack (offers,
events, updates) and one schedule request per drafted item; 24 of the clients write in Spanish.

Each client is what a real run would hand the agent, and nothing more: its vertical, language, website, the run time
``now`` (the business's local wall-clock time; time is an input), the pack as the client supplied it (or a pack
source that is unavailable or timed out), and the schedule requests (an approval record or none, the time of the
request, and the approval ids already spent).

Ground truth is PLANTED. Every pack item is built from a clean base of its kind and then given one planted case: a
draft control (offers with a percentage or amount discount, coupon, terms and a redeem link; an offer already running
or ending in one minute; all-day, timed, multi-day and same-day events; updates with and without a button; a summary of
exactly 1500 characters) or one refusal (each of the agent's refusal reasons, with edges: an offer ending exactly at
``now``, an all-day event that ended at midnight, a link on a look-alike host, a summary one character over). The
generator writes the outcome, the reason and the whole draft (summary parts, facts, schedule window, digest) from the
way it built the item, never by reading text. ``gbp_posts_oracle.py`` re-derives every answer from the subject data
alone and must agree row for row.

Fixture-safety shaping: only printable ASCII and the Spanish letters are generated; phone numbers are in the fiction
range 555-0100..0199; every host is under ``.test`` (the contact-class case writes one with a Spanish letter before the
dot); no email address or "@" after a word is generated (the shared scan refuses any), so the ``email_in_text`` rule,
the "@" of the contact class and the Unicode forms (NFKC changes, invisibles) are covered by the agent's unit tests.
No clean text holds a digit, a number word or stem, a date word, a contact word, or a character or dot outside the
allowed shape. Every item of a hotel client is refused (``hotel_person_writes``): an offer, a deal in the text or the
button link, a plain update or event, or one of the AEGIS hotel strings. The ``aegis_*`` cases plant the AEGIS round
1 to 4 adversarial strings that the fixture scan allows (no domain-shaped token, no "@"); the others are in
the agent's unit tests. Every draft row carries ``free_text_present`` (a title, details or terms is shown), the
published ``approver_checks`` and ``approval_required`` (True); the digest covers every draft field but itself.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta

from . import common, verticals
from .common import Stream

POOL_ID = "seo-l2-gbp-posts"
CLIENTS = 72
SPANISH = 24
UPDATE_WINDOW_DAYS = 7
MAX_SUMMARY = 1500
REGULATED = ("alcohol", "gambling", "tobacco", "guns", "health_and_medical_devices", "regulated_pharmaceuticals",
             "adult_services", "financial_services")
BUTTONS = ("BOOK", "ORDER", "SHOP", "LEARN_MORE", "SIGN_UP")

DRAFT_CASES = ("offer_percent", "offer_amount", "offer_plain", "offer_extras", "offer_ongoing", "offer_last_minute",
               "offer_discount_only", "offer_redeem_subdomain", "event_timed", "event_all_day", "event_today",
               "event_button", "event_multi_day", "update_plain", "update_button", "update_call",
               "summary_at_limit", "update_subdomain_link")
REFUSAL_CASES = ("regulated_goods", "text_not_plain", "phone_in_text", "link_in_text", "handle_in_text",
                 "number_in_text", "contact_spelled", "contact_class", "number_word_in_text", "date_in_text",
                 "offer_needs_title", "event_needs_title", "update_needs_text", "offer_needs_dates",
                 "offer_needs_times", "event_needs_dates", "event_times_partial", "window_inverted", "offer_expired",
                 "offer_expired_edge", "event_over", "event_over_edge", "offer_takes_no_button",
                 "call_takes_no_link", "button_needs_link", "link_offsite", "link_lookalike", "link_not_https",
                 "summary_too_long", "duplicate_item")
AEGIS_CASES = ("aegis_contact", "aegis_number", "aegis_date")       # every listed string, one item each, every seed
CLIENT_CASES = ("regulated_vertical", "hotel_offer", "hotel_deal", "hotel_plain", "hotel_aegis")
REASON = {"contact_spelled": "contact_in_text", "contact_class": "contact_in_text",
          "number_word_in_text": "number_in_text", "aegis_contact": "contact_in_text",
          "aegis_number": "number_in_text", "aegis_date": "date_in_text",
          "offer_expired_edge": "offer_expired", "event_over_edge": "event_over", "link_lookalike": "link_offsite",
          "link_not_https": "link_offsite", "regulated_vertical": "regulated_vertical",
          "hotel_offer": "hotel_person_writes", "hotel_deal": "hotel_person_writes",
          "hotel_plain": "hotel_person_writes", "hotel_aegis": "hotel_person_writes"}
SCHEDULE_CASES = ("sched_approved", "sched_missing", "sched_reused", "sched_wrong_digest", "sched_other_item",
                  "sched_rejected", "sched_unnamed", "sched_window_passed", "sched_window_after")
SCHEDULE_REASON = {"sched_approved": None, "sched_missing": "approval_missing", "sched_reused": "approval_reused",
                   "sched_wrong_digest": "approval_mismatch", "sched_other_item": "approval_mismatch",
                   "sched_rejected": "not_approved", "sched_unnamed": "approver_unnamed",
                   "sched_window_passed": "window_passed", "sched_window_after": "window_passed"}
HOTEL_CASES = ("hotel_offer", "hotel_deal", "hotel_plain", "hotel_plain")

TITLES = {
    "offer": {"en": ("Fall tune-up special", "New client welcome offer", "Off-peak savings", "Winter care package",
                     "Refer a friend reward", "Early booking bonus", "Loyalty thank-you deal",
                     "Seasonal check-up offer", "Midweek special", "Welcome visit offer"),
              "es": ("Especial de temporada", "Oferta de bienvenida", "Ahorro de temporada baja", "Paquete de invierno",
                     "Premio por recomendar", "Bono por reservar temprano", "Oferta de lealtad",
                     "Revisión de temporada", "Especial para vecinos", "Oferta para nuevos clientes")},
    "event": {"en": ("Open house", "Community safety night", "Customer appreciation day", "Neighborhood workshop",
                     "Questions and answers night", "Meet the team", "Holiday open house", "Charity drive",
                     "Ribbon cutting", "Neighborhood cleanup"),
              "es": ("Puertas abiertas", "Noche de seguridad", "Día de los clientes", "Taller comunitario",
                     "Noche de preguntas", "Conozca al equipo", "Puertas abiertas navideñas", "Colecta benéfica",
                     "Inauguración", "Limpieza del vecindario")},
}
DETAILS = {
    "en": ("Book a visit with our team and mention this post.", "Our team is ready to help you this season.",
           "Stop by and say hello to the whole crew.", "Ask our front desk for the details when you visit.",
           "We are glad to serve our neighbors.", "Bring a friend and enjoy the visit together.",
           "Our staff will walk you through every step.", "Reserve your spot ahead or stop by in person.",
           "Thank you for choosing a local business.", "We look forward to seeing you soon.",
           "Light refreshments will be served.", "Everyone in the neighborhood is welcome."),
    "es": ("Reserve su visita con nuestro equipo y mencione esta publicación.",
           "Nuestro equipo está listo para ayudarle esta temporada.", "Pase a saludar a todo el equipo.",
           "Pregunte los detalles en recepción cuando nos visite.", "Nos alegra servir a nuestros vecinos.",
           "Traiga a un amigo y disfruten la visita juntos.", "Nuestro personal le explicará cada paso.",
           "Reserve su lugar en línea o visítenos en persona.", "Gracias por elegir un negocio local.",
           "Esperamos verle muy pronto.", "Habrá bocadillos ligeros.", "Le damos la bienvenida a todos."),
}
TERMS = {"en": ("Valid for new customers only.", "Limit per household.", "Cannot be combined with other offers.",
                "Not valid on prior purchases."),
         "es": ("Válido solo para clientes nuevos.", "Límite por hogar.", "No se combina con otras ofertas.",
                "No válido en compras anteriores.")}
COUPONS = ("FALLSAVE", "WELCOME", "WINTER", "THANKS", "SAVE15", "NEIGHBOR")
AMOUNTS = (1000, 1500, 2000, 2500, 5000, 12550, 125000)
NUMBER_TEXTS = {"en": ("Save 20 percent this week.", "Open until 9 tonight.", "Only 3 spots left."),
                "es": ("Ahorre 20 por ciento esta semana.", "Abierto hasta las 9.", "Solo quedan 3 lugares.")}
PHONE_TEXTS = {"en": ("Call {p} to book.", "Text {p} for details."),
               "es": ("Llame al {p} para reservar.", "Escriba al {p} para más detalles.")}
LINK_TEXTS = {"en": ("Details at www.{h}", "See https://{h}/offers for more.", "Visit {h} for details."),
              "es": ("Detalles en www.{h}", "Vea https://{h}/ofertas para más.", "Visite {h} para más detalles.")}
SPELLED_TEXTS = {"en": ("Visit {n} dot test for details.", "Write to frontdesk at {n} dot test."),
                 "es": ("Visite {n} punto test.", "Escriba a recepción arroba {n} punto test.")}
CLASS_TEXTS = {"en": ("See {h}- today.", "Order at {u} now."), "es": ("Vea {h}- hoy.", "Pida en {u} ahora.")}
NUMBER_WORD_TEXTS = {"en": ("Half off for members.", "Bring two friends.", "Our third season is here."),
                     "es": ("Traiga dos amigos.", "Mitad de precio para socios.", "Nuestra tercera temporada.")}
DATE_TEXTS = {"en": ("Open every Saturday.", "Join the fun this Friday.", "See you in January."),
              "es": ("Abierto cada sábado.", "Le esperamos este viernes.", "Nos vemos en enero.")}
HOTEL_DEAL_TEXTS = {"en": ("Ask about our winter deal.", "Members get a special rate.",
                           "Holiday promotion for guests."),
                    "es": ("Pregunte por nuestra promoción de invierno.", "Tarifa especial para socios.",
                           "Oferta para huéspedes.")}
AEGIS_CONTACT = {
    "en": ("Order online at othershop dotcom", "Order at othershop(.)com", "Order at othershop . com",
           "Order at othershop .com", "Order at othershop. com", "Order at othershop[.]com", "Order at othershop,com",
           "Order at othershop DOT com", "Order at othershop (dot) com", "Write reservas at elcafe . mx",
           "Write reservas (at) elcafe [.] mx", "Order at othershop/menu", "Find us on Instagram as ourcafe_la",
           "IG ourcafe", "othershop_com", "Order at http//othershop", "Order at https:othershop",
           "Email info at othershop dot com", "Write to reservas (at) elcafe (.) mx",
           # AEGIS round 3 (lead ruling seo-l2-r3): dot-space, joined endings, spelled dots, www, apps, handle phrases
           "Order at elcafe. co", "Pide en menu. es", "Visit elcafe. us", "Visita elcafe . es", "Order at elcafe . co",
           "Visit elcafe. la", "Visit elcafe. cafe", "Pide en elcafepuntoes", "Order at elcafedotco",
           "Visit elcafedotus", "Order at elcafedotio", "Pide en elcafepuntocompuntomx", "Menu dott co",
           "Menu pto es", "Menu ponto es", "Visit w w w elcafe co", "Visit wwwelcafe",
           "Follow us on Tik Tok, elcafela", "Follow us on Tik-Tok elcafela", "Follow us on X, elcafela",
           "Find us on Threads, elcafela", "Add us on Snap, elcafela", "Message us on Messenger, elcafela",
           "Watch us on You Tube, elcafela", "Siguenos en Face, elcafela", "Join our Discord, elcafela",
           "Pay us on Cash App, elcafela", "Follow us on Bluesky, elcafela",
           # AEGIS round 4 (lead ruling seo-l2-r4): spelled dots at a word's end, arroba inside a word, long joined
           # endings, joined and split handle phrases
           "Order at elcafedot co", "Visit elcafedot us", "Visit elcafedotrestaurant", "Visit elcafedotcomputer",
           "Followus elcafela", "Findus on elcafela", "Addus on elcafela", "Find us at elcafe",
           "Follow on us elcafela"),
    "es": ("Pide en otratienda puntocom", "Escribe a reservas arroba elcafe", "Pide en otratienda punto com",
           "Escribe a reservas en elcafe . mx", "Pide en otratienda(.)es", "Pide en otratienda/menu",
           "Pide en menu. es", "Visita elcafe . es", "Visita elcafe. co", "Pide en elcafepuntoes",
           "Pide en elcafepuntocompuntomx", "Menu pto es", "Siguenos en Face, elcafela",
           "Búscanos en Tik Tok, elcafela", "Síguenos en You Tube, elcafela", "Escríbenos por Whats App, elcafela",
           # AEGIS round 4 (lead ruling seo-l2-r4)
           "Visita elcafepunto es", "Pide en elcafepunto-es", "Visita elcafepto es", "Escribe a ventasarrobaelcafe",
           "Escribe a ventasarrobagmail", "Escribe a ventasarrobaelcafepunto es", "Escribe a ventas arrobaelcafe",
           "Visita elcafepuntorestaurant", "Sigue nos en elcafela", "Busca nos como elcafela",
           "Encuéntranos en elcafela", "Agréganos como elcafela", "Agrega nos elcafela")}
AEGIS_NUMBER = {
    "en": ("Our zeroth tasting menu returns", "Hundreds of guests", "Thousands of guests", "Millions served",
           "Twenty-one tastings", "A couple of new dishes", "Double points", "Twice the fun", "A billion thanks",
           "A dozen pastries", "A thousandth guest", "Call five five five one two one two",
           "Half off every latte, fifty percent off pastries", "Lattes for twenty dollars less"),
    "es": ("Veintiuna noches de cena con postre", "Celebramos nuestro decimoquinto aniversario",
           "Tu vigesimoprimera visita lleva postre", "Decimoprimera edición", "Doscientos pesos menos",
           "Quinientos pesos menos", "Veintiún sabores", "Treinta y una noches", "Trescientas plazas",
           "Onceava edición", "Doceavo aniversario", "Milésimo cliente", "Ochenta y ocho sabores",
           "Cuarto aniversario")}
AEGIS_DATE = {
    "en": ("Christmas Eve dinner", "Today only", "Open tomorrow", "Dec tastings", "Sat and Sun", "Sept menu",
           "This weekend", "New Year's Eve", "Halloween night"),
    "es": ("Cena de Nochebuena", "Navidad en casa", "Abierto hoy", "Le esperamos mañana", "Fin de semana de tapas",
           "Año Nuevo", "Lunes de tapas", "Un año con ustedes")}
HOTEL_AEGIS = {
    "en": ("Exclusive offers for members this winter", "Our best offer of the season on every suite",
           "Save on your winter stay", "Winter packages now open", "Lowest rates guaranteed",
           "Bargain stays this winter", "Clearance on suites", "Book with a coupon"),
    "es": ("Ofertas de invierno", "Ofertón de invierno", "Paquetes de invierno", "Ahorra en tu estancia",
           "Precio rebajado", "PROMOCIÓN de invierno", "Liquidación de temporada")}
HOTEL_AEGIS_PATHS = ("offers", "winterdeals", "packages", "?offer=winter", "%64eals")
HANDLE_TEXTS = {"en": "Follow us @{u} for news.", "es": "Síganos en @{u} para novedades."}
APPROVERS = ("Fixture Owner", "Fixture Manager", "Fixture Partner")
UNNAMED = ("", " ", "---", "?")


# ---------------------------------------------------------------- the published digest contract
DIGEST_FIELDS = ("client_id", "item_id", "kind", "language", "title", "summary", "summary_parts", "start",
                 "start_time", "end", "end_time", "cta", "coupon_code", "terms", "redeem_url", "window_start",
                 "window_end", "facts", "free_text_present", "approver_checks", "approval_required")
# The published approver checks (lead ruling seo-l2-r4 item 1: the digest covers them, so the contract holds the text).
APPROVER_CHECKS = (
    "The text contains nothing offensive, sexually explicit, violent or otherwise prohibited by Google's content "
    "policies.",
    "Every claim in the details is true and current.",
    "The item's regulated-goods declaration is right.",
    "The text holds no contact detail in any form: no phone number, email address, web address or domain (also "
    "spelled out, split by spaces or dots, or joined into one word, such as \"elcafe punto es\" or \"elcafedotco\"), "
    "and no social or messaging handle or app name, however written. This module's contact checks cannot be "
    "complete.",
    "The text holds no price, count or date in any form; those come only from the structured fields.")


def digest(client_id: str, language: str, item_id: str, d: dict) -> str:
    body = {"client_id": client_id, "item_id": item_id, "language": language,
            **{k: d[k] for k in DIGEST_FIELDS if k not in ("client_id", "item_id", "language")}}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def discount_text(disc: dict, lang: str) -> str:
    if "percent" in disc:
        amount = f"{disc['percent']}%"
    else:
        c = disc["amount_cents"]
        amount = "$" + f"{c // 100:,}" + (f".{c % 100:02d}" if c % 100 else "")
    return amount + {"en": " off", "es": " de descuento"}[lang]


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M")


class _Client:
    def __init__(self, s: Stream, seed: str, i: int, lang: str, vertical: str):
        self.s, self.lang, self.vertical = s, lang, vertical
        self.cid = common.opaque_id("client", seed, POOL_ID, i)
        self.host = "fixture-" + self.cid[-8:].translate(str.maketrans("0123456789", "ghijklmnop")) + ".test"
        day = datetime.fromisoformat("2026-12-01T00:00") + timedelta(days=s.between(0, 89))  # local wall time
        self.now = day.replace(hour=s.between(6, 20), minute=s.between(0, 59))
        self.titles = {k: s.child(f"titles-{k}").shuffled(TITLES[k][lang]) for k in TITLES}
        self.details = s.child("details").shuffled(DETAILS[lang])
        self.area = s.pick(common.REGION_AREA_CODES)[0]

    def title(self, kind: str) -> str:
        return self.titles[kind].pop()

    def detail(self) -> str:
        return self.details.pop()

    def url(self, path: str) -> str:
        return f"https://{self.host}/{path}"


def _blank(kind: str) -> dict:
    return {"kind": kind, "regulated": "none", "title": None, "details": None, "start": None, "start_time": None,
            "end": None, "end_time": None, "discount": None, "coupon_code": None, "terms": None,
            "redeem_url": None, "cta": None}


def _base(c: _Client, s: Stream, kind: str) -> dict:
    it = _blank(kind)
    today = c.now.date()
    if kind == "offer":
        start = today + timedelta(days=s.between(0, 10))
        it.update(title=c.title("offer"), details=c.detail(), start=start.isoformat(), start_time="09:00",
                  end=(start + timedelta(days=s.between(7, 30))).isoformat(), end_time=s.pick(("18:00", "21:00")))
    elif kind == "event":
        start = today + timedelta(days=s.between(1, 20))
        it.update(title=c.title("event"), details=c.detail(), start=start.isoformat(), end=start.isoformat())
        if s.chance(1, 2):
            it.update(start_time="10:00", end_time=s.pick(("12:00", "14:00", "16:30")))
    else:
        it.update(details=c.detail())
    return it


def _long_text(c: _Client, n: int) -> str:
    """Exactly ``n`` characters of plain text that starts with a sentence no other item of the client uses."""
    words = c.detail() + " " + " ".join(DETAILS[c.lang] * 6)
    cut = words[:n]
    if words[n:n + 1].isalpha():                     # a cut word ("es" of "esta") could be a refused word
        cut = cut.rstrip("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZáéíóúñüÁÉÍÓÚÑÜ")
    cut = cut.rstrip(" .")                           # no trailing space, and no "soon.!": a dot needs a space after
    return cut + "!" * (n - len(cut))


KIND = {**{c: "offer" for c in DRAFT_CASES + REFUSAL_CASES if c.startswith("offer")},
        **{c: "event" for c in DRAFT_CASES + REFUSAL_CASES if c.startswith("event")},
        **{c: "update" for c in DRAFT_CASES + REFUSAL_CASES if c.startswith("update")},
        "summary_at_limit": "update", "link_not_https": "offer", "hotel_offer": "offer"}
KIND_CHOICES = {"hotel_deal": ("event", "update"), "hotel_plain": ("event", "update"),
                "hotel_aegis": ("event", "update"), "window_inverted": ("offer", "event"),
                "call_takes_no_link": ("event", "update"),
                "button_needs_link": ("event", "update"), "link_offsite": ("event", "update"),
                "link_lookalike": ("event", "update")}


def _plant(c: _Client, s: Stream, case: str, text: str | None = None) -> dict:
    """An item for ``case``: a clean base of the right kind, then one change. Only ``hotel_offer`` plants an offer
    for a hotel; the other hotel cases are events or updates."""
    choices = KIND_CHOICES.get(case, ("offer", "event", "update"))
    kind = KIND.get(case) or s.pick([k for k in choices if not (c.vertical == "hotel" and k == "offer")])
    if case == "summary_too_long":
        kind = s.pick(("offer", "update"))
    it = _base(c, s, kind)
    today, now = c.now.date(), c.now
    if case == "offer_percent":
        it["discount"] = {"percent": s.between(5, 50)}
    elif case == "offer_amount":
        it["discount"] = {"amount_cents": s.pick(AMOUNTS)}
    elif case == "offer_extras":
        it.update(coupon_code=s.pick(COUPONS), terms=s.pick(TERMS[c.lang]), redeem_url=c.url("offer"),
                  discount={"percent": s.between(5, 50)})
    elif case == "offer_ongoing":
        it.update(start=(today - timedelta(days=s.between(1, 5))).isoformat())
    elif case == "offer_last_minute":
        end = now + timedelta(minutes=1)
        it.update(start=(today - timedelta(days=2)).isoformat(), end=end.date().isoformat(),
                  end_time=end.strftime("%H:%M"))
    elif case == "offer_discount_only":
        it.update(details=None, discount={"amount_cents": s.pick(AMOUNTS)})
    elif case == "offer_redeem_subdomain":
        it["redeem_url"] = f"https://book.{c.host}/offer"
    elif case == "event_timed":
        start = today + timedelta(days=s.between(1, 20))
        it.update(start=start.isoformat(), end=start.isoformat(), start_time="18:00", end_time="20:00")
    elif case == "event_all_day":
        it.update(start_time=None, end_time=None)
    elif case == "event_today":
        it.update(start=today.isoformat(), end=today.isoformat(), start_time=None, end_time=None)
    elif case == "event_button":
        it["cta"] = {"type": s.pick(BUTTONS), "url": c.url("events")}
    elif case == "event_multi_day":
        start = today + timedelta(days=s.between(1, 20))
        it.update(start=start.isoformat(), end=(start + timedelta(days=2)).isoformat(), start_time=None,
                  end_time=None)
    elif case == "update_button":
        it["cta"] = {"type": s.pick(BUTTONS), "url": c.url("book")}
    elif case == "update_call":
        it["cta"] = {"type": "CALL", "url": None}
    elif case == "summary_at_limit":
        it["details"] = _long_text(c, MAX_SUMMARY)
    elif case == "update_subdomain_link":
        it["cta"] = {"type": "LEARN_MORE", "url": f"https://www.{c.host}/news"}
    elif case == "regulated_goods":
        it["regulated"] = s.pick(REGULATED)
    elif case == "text_not_plain":
        field = "title" if it["title"] else "details"
        v = it[field]
        it[field] = s.pick((v.replace(" ", "  ", 1) if " " in v else " " + v, " " + v, v + " "))
    elif case == "phone_in_text":
        line = common.fixture_phone(c.area, s.between(0, 99))
        p = s.pick((f"({line[2:5]}) {line[5:8]}-{line[8:]}", f"{line[2:5]}-{line[5:8]}-{line[8:]}",
                    f"{line[2:5]}.{line[5:8]}.{line[8:]}", f"{line[5:8]}-{line[8:]}"))
        it["details"] = it["details"] + " " + s.pick(PHONE_TEXTS[c.lang]).format(p=p)
    elif case == "link_in_text":
        it["details"] = it["details"] + " " + s.pick(LINK_TEXTS[c.lang]).format(h=c.host)
    elif case == "handle_in_text":
        it["details"] = it["details"] + " " + HANDLE_TEXTS[c.lang].format(u="fixture_" + c.host[8:16])
    elif case == "contact_spelled":
        it["details"] = it["details"] + " " + s.pick(SPELLED_TEXTS[c.lang]).format(n=c.host[:-len(".test")])
    elif case == "contact_class":
        unicode_host = c.host[:-len(".test")] + "ñ.test"       # a Spanish letter before the dot: no ASCII link
        it["details"] = it["details"] + " " + s.pick(CLASS_TEXTS[c.lang]).format(h=c.host, u=unicode_host)
    elif case == "number_word_in_text":
        it["details"] = it["details"] + " " + s.pick(NUMBER_WORD_TEXTS[c.lang])
    elif case == "date_in_text":
        it["details"] = it["details"] + " " + s.pick(DATE_TEXTS[c.lang])
    elif case in AEGIS_CASES:
        it["details"] = it["details"] + " " + text
    elif case == "hotel_aegis":
        if text in HOTEL_AEGIS_PATHS:
            it["cta"] = {"type": "LEARN_MORE", "url": c.url(text)}
        else:
            it["details"] = it["details"] + " " + text
    elif case == "hotel_deal":
        if s.chance(1, 3):
            it["cta"] = {"type": "LEARN_MORE", "url": c.url(s.pick(("deals", "promociones")))}
        else:
            it["details"] = it["details"] + " " + s.pick(HOTEL_DEAL_TEXTS[c.lang])
    elif case == "number_in_text":
        field = s.pick(("details", "terms")) if kind == "offer" else "details"
        it[field] = (it[field] + " " if it[field] else "") + s.pick(NUMBER_TEXTS[c.lang])
    elif case == "offer_needs_title" or case == "event_needs_title":
        it["title"] = s.pick((None, ""))
    elif case == "update_needs_text":
        it["details"] = s.pick((None, ""))
    elif case in ("offer_needs_dates", "event_needs_dates"):
        it[s.pick(("start", "end"))] = None
    elif case == "offer_needs_times":
        it[s.pick(("start_time", "end_time"))] = None
    elif case == "event_times_partial":
        it.update(start_time="10:00", end_time=None) if s.chance(1, 2) else it.update(start_time=None,
                                                                                      end_time="12:00")
    elif case == "window_inverted":
        if kind == "offer" or (kind == "event" and it["start_time"]):
            it.update(end=it["start"], start_time="15:00", end_time=s.pick(("09:00", "15:00")))
        elif kind == "event":
            start = datetime.fromisoformat(it["start"]).date()
            it["end"] = (start - timedelta(days=s.between(1, 3))).isoformat()
        else:
            raise AssertionError("an update has no window")
    elif case == "offer_expired":
        end = today - timedelta(days=s.between(1, 10))
        it.update(start=(end - timedelta(days=7)).isoformat(), end=end.isoformat())
    elif case == "offer_expired_edge":
        it.update(start=(today - timedelta(days=7)).isoformat(), end=today.isoformat(),
                  end_time=now.strftime("%H:%M"))
    elif case == "event_over":
        start = today - timedelta(days=s.between(2, 9))
        it.update(start=start.isoformat(), end=start.isoformat())
    elif case == "event_over_edge":
        yesterday = today - timedelta(days=1)
        it.update(start=yesterday.isoformat(), end=yesterday.isoformat(), start_time=None, end_time=None)
    elif case == "offer_takes_no_button":
        it["cta"] = {"type": s.pick(BUTTONS), "url": c.url("book")}
    elif case == "call_takes_no_link":
        it["cta"] = {"type": "CALL", "url": c.url("call")}
    elif case == "button_needs_link":
        it["cta"] = {"type": s.pick(BUTTONS), "url": None}
    elif case == "link_offsite":
        it["cta"] = {"type": s.pick(BUTTONS), "url": "https://fixture-elsewhere.test/deal"}
    elif case == "link_lookalike":
        it["cta"] = {"type": s.pick(BUTTONS),
                     "url": s.pick((f"https://{c.host}.fixture-evil.test/", f"https://x{c.host}/book"))}
    elif case == "link_not_https":
        it["redeem_url"] = f"http://{c.host}/offer"
    elif case == "summary_too_long":
        if kind == "update":
            it["details"] = _long_text(c, MAX_SUMMARY + s.pick((1, 40)))
        else:
            it["discount"] = {"percent": s.between(10, 50)}
            it["details"] = _long_text(c, MAX_SUMMARY + 1 - len(discount_text(it["discount"], c.lang) + ". "))
    elif case in ("offer_plain", "update_plain", "regulated_vertical", "hotel_offer", "hotel_plain"):
        pass
    elif case != "duplicate_item":
        raise AssertionError(case)
    return it


def _draft(c: _Client, item_id: str, it: dict) -> dict:
    parts = []
    if it["discount"] is not None:
        parts.append([discount_text(it["discount"], c.lang), item_id + "#discount"])
    if it["details"]:
        if parts:
            parts.append([". ", None])
        parts.append([it["details"], item_id + "#details"])
    if it["kind"] == "update":
        end = c.now + timedelta(days=UPDATE_WINDOW_DAYS)
    elif it["start_time"] is None:
        end = datetime.fromisoformat(it["end"]) + timedelta(days=1)
    else:
        end = datetime.fromisoformat(f"{it['end']}T{it['end_time']}")
    d = {"kind": it["kind"], "title": it["title"], "summary": "".join(p for p, _r in parts), "summary_parts": parts,
         "start": it["start"], "start_time": it["start_time"], "end": it["end"], "end_time": it["end_time"],
         "cta": it["cta"], "coupon_code": it["coupon_code"], "terms": it["terms"], "redeem_url": it["redeem_url"],
         "window_start": _stamp(c.now), "window_end": _stamp(end)}
    shown = ("title", "start", "start_time", "end", "end_time", "cta", "coupon_code", "terms", "redeem_url")
    d["facts"] = sorted({r for _p, r in parts if r} | {f"{item_id}#{f}" for f in shown if it[f] is not None})
    d["free_text_present"] = bool(it["title"] or it["details"] or it["terms"])
    d["approver_checks"] = list(APPROVER_CHECKS)
    d["approval_required"] = True
    d["draft_sha256"] = digest(c.cid, c.lang, item_id, d)
    return d


def _schedule(c: _Client, s: Stream, item_id: str, d: dict, others: list, n: int, case: str) -> tuple[dict, dict]:
    end = datetime.fromisoformat(d["window_end"])
    room = int((end - c.now).total_seconds() // 60) - 1
    at = c.now + timedelta(minutes=min(s.between(0, 600), room))
    approval = {"approval_id": f"apr:{n}", "client_id": c.cid, "item_id": item_id, "draft_sha256": d["draft_sha256"],
                "approver": s.pick(APPROVERS), "decision": "approved"}
    spent = [f"apr:{n + 100}"] if s.chance(1, 2) else []
    if case == "sched_missing":
        approval = None
    elif case == "sched_reused":
        spent = sorted(spent + [approval["approval_id"]])
    elif case == "sched_wrong_digest":
        approval["draft_sha256"] = hashlib.sha256((d["draft_sha256"] + "|other").encode("ascii")).hexdigest()
    elif case == "sched_other_item":
        approval["item_id"] = s.pick(others)
    elif case == "sched_rejected":
        approval["decision"] = "rejected"
    elif case == "sched_unnamed":
        approval["approver"] = s.pick(UNNAMED)
    elif case == "sched_window_passed":
        at = end
    elif case == "sched_window_after":
        at = end + timedelta(minutes=s.between(1, 5000))
    planned = case == "sched_approved"
    request = {"item_id": item_id, "now": _stamp(at), "approval": approval, "spent": spent}
    answer = {"item_id": item_id, "case": case, "status": "planned" if planned else "refused",
              "reason": SCHEDULE_REASON[case], "publish_from": _stamp(max(at, c.now)) if planned else None,
              "publish_until": d["window_end"] if planned else None}
    return request, answer


def _client(seed: str, i: int, s: Stream, lang: str, role: str, deck: list, sdeck: list) -> tuple[dict, dict]:
    vertical = {"insurance": "insurance_agency", "hotel": "hotel"}.get(role) or \
        s.pick([v for v in verticals.VERTICAL_IDS if v != "insurance_agency"])
    c = _Client(s.child("ctx"), seed, i, lang, vertical)
    if role == "insurance":
        deck = [("regulated_vertical", None)] * 4
    elif role == "down":
        deck = []
    cases = [case for case, _t in deck]
    planted = []
    for n, (case, text) in enumerate(deck):
        if case == "duplicate_item":
            continue
        planted.append((case, _plant(c, s.child(f"item-{n}"), case, text)))
    order = s.child("order").shuffled(planted)
    if "duplicate_item" in cases:
        originals = [k for k, (case, _it) in enumerate(order) if case in DRAFT_CASES]
        k = s.pick(originals)
        at = s.between(k + 1, len(order))
        order.insert(at, ("duplicate_item", dict(order[k][1])))
    items, rows = [], []
    for n, (case, it) in enumerate(order, 1):
        iid = f"pk:{n}"
        items.append({"id": iid, **{k: v for k, v in it.items() if v is not None or k in ("kind", "regulated")}})
        draft = _draft(c, iid, it) if case in DRAFT_CASES else None
        rows.append({"item_id": iid, "case": case, "outcome": "draft" if draft else "refused",
                     "reason": None if draft else REASON.get(case, case), "draft": draft})
    requests, answers = [], []
    ids = [r["item_id"] for r in rows]
    for n, r in enumerate(rows, 1):
        if r["draft"]:
            case = sdeck.pop() if sdeck else s.child(f"sched-{n}").pick(SCHEDULE_CASES)
            req, ans = _schedule(c, s.child(f"sched-{n}"), r["item_id"], r["draft"],
                                 [x for x in ids if x != r["item_id"]], n, case)
            requests.append(req)
            answers.append(ans)
    pack = {"status": "ok", "items": items} if role != "down" else {"status": s.pick(("unavailable", "timeout"))}
    subject = {"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "client_id": c.cid, "vertical": vertical,
               "language": lang, "website": f"https://{c.host}/", "now": _stamp(c.now),
               "name": f"Fixture {s.pick(verticals.NAME_WORDS)} " +
                       (verticals.NAME_SUFFIX.get(vertical) or "Inn"),
               "pack": pack, "schedule_requests": requests}
    key = {"client_id": c.cid, "run_refusal": "pack_unavailable" if role == "down" else None, "items": rows,
           "schedules": answers}
    return subject, key


ROLES = (("down", 4, 2), ("insurance", 4, 1), ("hotel", 6, 2))      # (role, clients, of them Spanish)


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    roles: list = []
    for role, n, es in ROLES:
        roles += [(role, "es")] * es + [(role, "en")] * (n - es)
    rest = CLIENTS - len(roles)
    es_rest = SPANISH - sum(es for _r, _n, es in ROLES)
    roles += [("normal", "es")] * es_rest + [("normal", "en")] * (rest - es_rest)
    roles = root.child("roles").shuffled(roles)
    decks: dict = {}
    for lg in ("en", "es"):
        idx = [i for i, (r, lang) in enumerate(roles) if r == "normal" and lang == lg]
        drafts = _cycle(root.child(f"drafts-{lg}"), DRAFT_CASES, 4 * len(idx))
        refusals = _cycle(root.child(f"refusals-{lg}"), REFUSAL_CASES, 2 * len(idx))
        strings = [(case, t) for case, table in zip(AEGIS_CASES, (AEGIS_CONTACT, AEGIS_NUMBER, AEGIS_DATE))
                   for t in table[lg]]
        per = max(2, -(-len(strings) // len(idx)))           # at least two per client, a slot for every string
        aegis = _cycle(root.child(f"aegis-{lg}"), tuple(strings), per * len(idx))
        assert len(strings) <= len(aegis), "every AEGIS string needs a slot"
        for n, i in enumerate(idx):
            decks[i] = [(case, None) for case in drafts[4 * n:4 * n + 4] + refusals[2 * n:2 * n + 2]] + \
                aegis[per * n:per * n + per]
        hotels = [i for i, (r, lang) in enumerate(roles) if r == "hotel" and lang == lg]
        texts = [("hotel_aegis", t) for t in HOTEL_AEGIS[lg] + HOTEL_AEGIS_PATHS]
        per = -(-len(texts) // len(hotels))
        hotel_aegis = _cycle(root.child(f"hotel-aegis-{lg}"), tuple(texts), per * len(hotels))
        for n, i in enumerate(hotels):
            decks[i] = [(case, None) for case in HOTEL_CASES] + hotel_aegis[per * n:per * n + per]
    sdeck = _cycle(root.child("schedules"), SCHEDULE_CASES, 4 * CLIENTS)
    subjects, key = [], []
    for i, (role, lang) in enumerate(roles):
        subj, k = _client(seed, i, root.child(f"c{i}"), lang, role, decks.get(i, []), sdeck)
        subjects.append(subj)
        key.append(k)
    order = root.child("order").shuffled(list(range(CLIENTS)))
    return [subjects[i] for i in order], [key[i] for i in order]


def _cycle(s: Stream, cases: tuple, n: int) -> list:
    out: list = []
    while len(out) < n:
        out += s.shuffled(list(cases))
    return out[:n]
