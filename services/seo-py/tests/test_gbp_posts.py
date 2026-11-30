"""SEO-L2 Business Profile posts: every refusal rule in order (including the email and Unicode forms the shared pool
cannot carry), the must-nevers (no invented fact, no schedule without a matching approval, no expired offer or past
event, no live post), strict validation and hostile input, and certification against the shared MVP fixture pool
(seo_l2: every item and every schedule request on each seed). The key is the generator's planted answer. The spec-bar
test re-checks every draft with the pool oracle's own text rules (written apart from this module); nothing in the
module under test imports the oracle.
"""

import ast
import copy
import dataclasses
import random
import sys
from pathlib import Path

import gbp_posts as gp
import pytest

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(gp.__file__)
NOW = "2026-12-10T10:00"
SITE = "https://fixture-shop.test/"


def offer(**kw):
    it = {"id": "pk:1", "kind": "offer", "regulated": "none", "title": "Winter special",
          "details": "Book a visit with our team.", "start": "2026-12-01", "start_time": "09:00",
          "end": "2026-12-20", "end_time": "18:00"}
    it.update(kw)
    return {k: v for k, v in it.items() if v is not ...}


def event(**kw):
    it = {"id": "pk:1", "kind": "event", "regulated": "none", "title": "Open house",
          "details": "Everyone is welcome.", "start": "2026-12-12", "end": "2026-12-12"}
    it.update(kw)
    return {k: v for k, v in it.items() if v is not ...}


def update(**kw):
    it = {"id": "pk:1", "kind": "update", "regulated": "none", "details": "We are glad to serve our neighbors."}
    it.update(kw)
    return {k: v for k, v in it.items() if v is not ...}


def run(*items, vertical="hvac", language="en", now=NOW, status="ok"):
    pack = {"status": status, "items": list(items)} if status == "ok" else {"status": status}
    return {"client_id": "client-test", "vertical": vertical, "language": language, "website": SITE, "now": now,
            "pack": pack}


def res(*items, **kw):
    return gp.draft_posts(run(*items, **kw)).results


def reason(item, **kw):
    r = res(item, **kw)[0]
    return r.reason if r.outcome == "refused" else "draft"


def approval(d, **kw):
    a = {"approval_id": "apr:1", "client_id": d.client_id, "item_id": d.item_id, "draft_sha256": d.draft_sha256,
         "approver": "Fixture Owner", "decision": "approved"}
    a.update(kw)
    return a


def the_draft(item=None, **kw):
    r = res(item or offer(), **kw)[0]
    assert r.outcome == "draft", r
    return r.draft


# ---------------------------------------------------------------- drafting
def test_an_offer_is_drafted_from_its_pack_fields_only():
    d = the_draft(offer(discount={"percent": 15}, coupon_code="SAVE15", terms="Limit per household.",
                        redeem_url="https://fixture-shop.test/offer"))
    assert d.summary == "15% off. Book a visit with our team."
    assert d.summary_parts == (("15% off", "pk:1#discount"), (". ", None), ("Book a visit with our team.",
                                                                            "pk:1#details"))
    assert (d.title, d.start, d.start_time, d.end, d.end_time) == ("Winter special", "2026-12-01", "09:00",
                                                                   "2026-12-20", "18:00")
    assert d.facts == ("pk:1#coupon_code", "pk:1#details", "pk:1#discount", "pk:1#end", "pk:1#end_time",
                       "pk:1#redeem_url", "pk:1#start", "pk:1#start_time", "pk:1#terms", "pk:1#title")
    assert (d.window_start, d.window_end) == (NOW, "2026-12-20T18:00")
    assert d.approval_required and d.approver_checks == gp.APPROVER_CHECKS
    assert d.free_text_present is True


def test_every_draft_flags_its_free_text_and_the_approver_checks_name_contact_details_in_any_form():
    """Lead ruling seo-l2-r3 item 3: contact detection in free text cannot be proven complete, so the approver is
    told to check for contact details and handles in any form, and every draft that shows pack free text says so."""
    contact = next(c for c in gp.APPROVER_CHECKS if "contact detail" in c)
    for word in ("in any form", "phone", "email", "domain", "spelled out", "joined", "handle", "app name",
                 "cannot be complete"):
        assert word in contact, word
    for item in (offer(), event(), update(), offer(details=None, discount={"percent": 10})):
        d = the_draft(item)
        assert d.free_text_present is True
        assert gp.answer_rows(gp.draft_posts(run(item)))[0]["draft"]["free_text_present"] is True


@pytest.mark.parametrize("disc, lang, want", [({"percent": 5}, "en", "5% off"), ({"amount_cents": 2000}, "en",
                                                                                  "$20 off"),
                                              ({"amount_cents": 125050}, "en", "$1,250.50 off"),
                                              ({"percent": 30}, "es", "30% de descuento"),
                                              ({"amount_cents": 1505}, "es", "$15.05 de descuento")])
def test_the_discount_template(disc, lang, want):
    assert gp.render_discount(disc, lang) == want
    assert the_draft(offer(discount=disc, details=None), language=lang).summary == want


def test_windows_for_an_all_day_event_a_timed_event_and_an_update():
    assert the_draft(event()).window_end == "2026-12-13T00:00"
    assert the_draft(event(start_time="18:00", end_time="20:00")).window_end == "2026-12-12T20:00"
    assert the_draft(update()).window_end == "2026-12-17T10:00"


def test_an_all_day_event_today_is_drafted_and_one_that_ended_yesterday_is_over():
    assert reason(event(start="2026-12-10", end="2026-12-10")) == "draft"
    assert reason(event(start="2026-12-09", end="2026-12-09")) == "event_over"


def test_an_offer_ending_at_now_is_expired_and_one_minute_later_is_drafted():
    assert reason(offer(end="2026-12-10", end_time="10:00")) == "offer_expired"
    assert reason(offer(end="2026-12-10", end_time="10:01")) == "draft"
    assert reason(offer(end="2026-12-09", end_time="23:59")) == "offer_expired"


# ---------------------------------------------------------------- every refusal rule
@pytest.mark.parametrize("item, kw, want", [
    (update(), {"vertical": "insurance_agency"}, "regulated_vertical"),
    (offer(regulated="alcohol"), {}, "regulated_goods"),
    (event(regulated="financial_services"), {}, "regulated_goods"),
    (offer(), {"vertical": "hotel"}, "hotel_person_writes"),
    (update(), {"vertical": "hotel"}, "hotel_person_writes"),                         # a plain hotel update too
    (offer(title="Winter  special"), {}, "text_not_plain"),
    (offer(title=" Winter special"), {}, "text_not_plain"),
    (update(details="Hello there. "), {}, "text_not_plain"),
    (update(details="Line one\nline two"), {}, "text_not_plain"),
    (update(details="Call ５５５-０１４２ today"), {}, "text_not_plain"),                # full-width digits
    (update(details="Sale\u200b today"), {}, "text_not_plain"),                       # zero-width space
    (offer(title="Winter speciаl"), {}, "text_not_plain"),                            # Cyrillic a
    (update(details="Ｂook now"), {}, "text_not_plain"),
    (update(details="Café́"), {}, "text_not_plain"),                             # combining accent
    (update(details="Call (602) 555-0142 to book."), {}, "phone_in_text"),
    (update(details="Text 602.555.0117 now."), {}, "phone_in_text"),
    (update(details="Call 555-0163 today."), {}, "phone_in_text"),
    (update(details="Call +1 602 555 0142."), {}, "phone_in_text"),
    (offer(terms="Write to deals@fixture-shop.test for help."), {}, "email_in_text"),
    (update(details="See www.fixture-shop.test today."), {}, "link_in_text"),
    (update(details="See https://fixture-shop.test/x"), {}, "link_in_text"),
    (update(details="Visit fixture-shop.test for more."), {}, "link_in_text"),
    (update(details="Follow us @fixture_shop for news."), {}, "handle_in_text"),
    # the contact class rule (AEGIS round 1 repros first): any script around a dot, any "@", a hyphen at a dot, spelled
    (update(details="Reserva en café.com"), {}, "contact_in_text"),
    (update(details="Pide en menú.es"), {}, "contact_in_text"),
    (update(details="Escribe a reservas@elcafé.mx"), {}, "contact_in_text"),
    (update(details="Order at -othershop.com now"), {}, "contact_in_text"),
    (update(details="See othershop.com- today"), {}, "contact_in_text"),
    (update(details="Meet us in St.Louis."), {}, "link_in_text"),
    (update(details="Ask for e.g. the menu."), {}, "contact_in_text"),
    (update(details="Write to the team @ the front desk."), {}, "contact_in_text"),
    (update(details="Write to the front desk dot test."), {}, "contact_in_text"),
    (update(details="Visite nuestro sitio punto test."), {}, "contact_in_text"),
    (update(details="Escriba a recepción arroba hotel."), {}, "contact_in_text"),
    (update(details="Visit the team at shop.-test today."), {}, "contact_in_text"),
    (update(details="Visit the team at shop(dot)test today."), {}, "contact_in_text"),
    (update(details="Save 20 percent."), {}, "number_in_text"),
    (offer(terms="Ends in 3 days."), {}, "number_in_text"),
    # spelled figures (AEGIS round 1 repros first) and dates
    (offer(details="Half off everything"), {}, "number_in_text"),
    (update(details="Fifty percent off pastries"), {}, "number_in_text"),
    (update(details="Lattes for twenty dollars less"), {}, "number_in_text"),
    (update(details="Our third season."), {}, "number_in_text"),
    (update(details="A dozen pastries."), {}, "number_in_text"),
    (update(details="Quarter of the menu."), {}, "number_in_text"),
    (update(details="Free coffee for ninety guests."), {}, "number_in_text"),
    (update(details="Treinta por ciento menos."), {}, "number_in_text"),
    (update(details="Ahorre la mitad hoy."), {}, "number_in_text"),
    (update(details="Nuestra décima temporada."), {}, "number_in_text"),
    (update(details="Café por cinco dólares."), {}, "number_in_text"),
    (update(details="Dieciséis sabores."), {}, "number_in_text"),
    (update(details="Pastries until December."), {}, "date_in_text"),
    (update(details="Join the team this Friday."), {}, "date_in_text"),
    (update(details="Open Saturdays."), {}, "date_in_text"),
    (update(details="Abierto el sábado."), {}, "date_in_text"),
    (event(title="Fiesta de enero"), {}, "date_in_text"),
    (offer(terms="Ends in MARCH."), {}, "date_in_text"),
    (offer(title=None), {}, "offer_needs_title"),
    (offer(title=""), {}, "offer_needs_title"),
    (event(title=...), {}, "event_needs_title"),
    (update(details=None), {}, "update_needs_text"),
    (update(details=""), {}, "update_needs_text"),
    (offer(end=None), {}, "offer_needs_dates"),
    (offer(start=...), {}, "offer_needs_dates"),
    (offer(end_time=None), {}, "offer_needs_times"),
    (event(end=None), {}, "event_needs_dates"),
    (event(start_time="10:00"), {}, "event_times_partial"),
    (event(end_time="10:00"), {}, "event_times_partial"),
    (offer(end="2026-12-01", end_time="09:00"), {}, "window_inverted"),
    (event(start="2026-12-14", end="2026-12-13"), {}, "window_inverted"),
    (event(start_time="12:00", end_time="11:00"), {}, "window_inverted"),
    (offer(start="2026-11-01", end="2026-11-30"), {}, "offer_expired"),
    (event(start="2026-12-01", end="2026-12-02"), {}, "event_over"),
    (offer(cta={"type": "BOOK", "url": "https://fixture-shop.test/b"}), {}, "offer_takes_no_button"),
    (update(cta={"type": "CALL", "url": "https://fixture-shop.test/c"}), {}, "call_takes_no_link"),
    (event(cta={"type": "LEARN_MORE", "url": None}), {}, "button_needs_link"),
    (update(cta={"type": "BOOK", "url": "https://fixture-other.test/b"}), {}, "link_offsite"),
    (update(cta={"type": "BOOK", "url": "http://fixture-shop.test/b"}), {}, "link_offsite"),
    (update(cta={"type": "BOOK", "url": "https://xfixture-shop.test/b"}), {}, "link_offsite"),
    (update(cta={"type": "BOOK", "url": "https://fixture-shop.test.evil.test/"}), {}, "link_offsite"),
    (update(cta={"type": "BOOK", "url": "https://fixture-shop.test@evil.test/"}), {}, "link_offsite"),
    (update(cta={"type": "BOOK", "url": "https://fixture-shop.test:8443/"}), {}, "link_offsite"),
    (update(cta={"type": "BOOK", "url": "https://FIXTURE-SHOP.test/"}), {}, "link_offsite"),
    (update(cta={"type": "BOOK", "url": "https://fixture-shop.test/a b"}), {}, "link_offsite"),
    (offer(redeem_url="https://fixture-other.test/r"), {}, "link_offsite"),
    (update(details="a" * 1501), {}, "summary_too_long"),
    (offer(discount={"percent": 10}, details="a" * 1492), {}, "summary_too_long"),
])
def test_each_refusal_rule(item, kw, want):
    assert reason(item, **kw) == want


def test_the_summary_cap_is_inclusive():
    assert reason(update(details="a" * 1500)) == "draft"
    assert reason(offer(discount={"percent": 10}, details="a" * 1491)) == "draft"     # "10% off. " + 1491 = 1500
    assert reason(offer(discount={"percent": 10}, details="a" * 1492)) == "summary_too_long"


def test_links_on_the_clients_own_host_and_subdomains_are_drafted():
    for url in ("https://fixture-shop.test/book", "https://www.fixture-shop.test/", "https://book.fixture-shop.test",
                "https://fixture-shop.test"):
        assert reason(update(cta={"type": "BOOK", "url": url})) == "draft", url
    assert reason(update(cta={"type": "CALL", "url": None})) == "draft"


# AEGIS strings: every one listed by round 1 and round 2 (repro scripts and explore.py) is refused
R1_CONTACT = ["Reserva en café.com", "Escribe a reservas@elcafé.mx", "Pide en menú.es",
              "Order at -othershop.com now",
              "See othershop.com- today", "Visita café.com para reservar", "Visit -othershop.com today",
              "Visit othershop.com- today", "Email info at othershop dot com", "Follow us at @ ourcafe",
              "Message ourname@ourpage", "Visit othershop.com", "Visit www.café.com", "Visit menú.es",
              "Pide en jamón.es"]
R2_CONTACT = ["Order online at othershop dotcom", "Pide en otratienda puntocom", "Order at othershop(.)com",
              "Write to reservas (at) elcafe (.) mx", "Order at othershop . com", "Order at othershop .com",
              "Order at othershop. com", "Order at othershop[.]com", "Order at othershop,com",
              "Order at othershop DOT com", "Order at othershop (dot) com", "Write reservas at elcafe . mx",
              "Write reservas (at) elcafe [.] mx", "Escribe a reservas arroba elcafe", "Write reservas@elcafe",
              "Order at othershop/menu", "Find us on Instagram as ourcafe_la", "IG ourcafe", "othershop_com",
              "Order at othershop\uff0ecom", "Order at othershop\u3002com", "Order at othershop\uff61com",
              "Order at othershop\u00b7com", "Order at othershop\u2024com", "Order at othershop\u2022com",
              "Write reservas\uff20elcafe.mx", "Write reservas\ufe6belcafe.mx", "Order at othershop\u2027com",
              "Order at othershop\u0701com", "Order at othershop\u06d4com", "Order at OTHERSHOP.COM",
              "Order at http//othershop", "Order at https:othershop"]
# AEGIS round 3 (lead ruling seo-l2-r3): esusco_contact.py, app_handles.py and the explore.py strings the ruling closes
R3_CONTACT = ["Order at elcafe. co", "Pide en menu. es", "Visit elcafe. us", "Visita elcafe . es",
              "Pide en elcafepuntoes", "Order at elcafedotco", "Visit elcafedotus", "Order at elcafe . co",
              "Visit elcafe. la", "Visit elcafe. me", "Visit elcafe. ca", "Pide en elcafe. pe", "Visit elcafe. cafe",
              "Visit elcafe. menu", "Visit elcafe. bar", "menu dott co", "menu pto es", "menu ponto es",
              "Pide en elcafepuntocompuntomx", "Order at elcafedotio", "Visit w w w elcafe co", "Visit wwwelcafe",
              "Visit ww w elcafe", "Follow us on Tik Tok, elcafela", "Follow us on Tik-Tok elcafela",
              "Follow us on X, elcafela", "Find us on Threads, elcafela", "Add us on Snap, elcafela",
              "Message us on Messenger, elcafela", "Watch us on You Tube, elcafela", "Siguenos en Face, elcafela",
              "Follow us on Bluesky, elcafela", "Join our Discord, elcafela", "Text us on Whats App",
              "Pay us on Cash App, elcafela", "Venmo elcafela", "Zelle elcafela", "Find us on Reddit",
              "Our Only Fans, elcafela", "Link Tree elcafela", "Bit ly slash elcafe", "Síguenos en Instagram",
              "Búscanos como elcafela", "Síganos como elcafela", "Find us on Yelp", "Add us on Yelp",
              "Our Linked In page", "Snap Chat elcafela", "Face Book elcafela", "Visit elcafe. Co. uk",
              "Order at elcafe.  co", "Order at elcafe. ¿co"]
# AEGIS round 4 (lead ruling seo-l2-r4 items 2 and 3): contact_joined.py, handle_joined.py and the long endings of
# review_forms.py
R4_CONTACT = ["Visita elcafepunto es", "Order at elcafedot co", "Visit elcafedot us", "Pide en elcafepunto-es",
              "Visita elcafepto es", "Escribe a ventasarrobaelcafe", "Escribe a ventasarrobagmail",
              "Escribe a ventasarrobaelcafepunto es", "Escribe a ventas arrobaelcafe", "Followus elcafela",
              "Sigue nos en elcafela", "Busca nos como elcafela", "Findus on elcafela", "Addus on elcafela",
              "Visit elcafedotrestaurant", "Visita elcafepuntorestaurant", "Visit elcafedotcomputer",
              "Find us at elcafe", "Encuéntranos en elcafela", "Agréganos como elcafela", "Agrega nos elcafela",
              "Follow on us elcafela", "Fol low us elcafela", "Fin dus at elcafela", "Sigue a nos elcafela"]
R1_FIGURES = ["Half off every latte, fifty percent off pastries", "Sale ends December tenth",
              "Call five five five one two one two", "Half off everything",
              "Fifty percent off pastries until December tenth", "Lattes for twenty dollars off this Friday"]
R2_FIGURES = ["Veintiuna noches de cena con postre", "Celebramos nuestro decimoquinto aniversario",
              "Tu vigesimoprimera visita lleva postre", "Our zeroth tasting menu returns", "hundreds of guests",
              "thousands of guests", "millions served", "veintiuna noches", "decimoquinto aniversario",
              "decimoprimera edición", "vigesimoprimera visita", "doscientos pesos menos", "quinientos pesos menos",
              "our zeroth edition", "twenty-one", "veintiún", "un año", "treinta y una",
              "a couple of", "double points", "twice the fun", "trescientas", "billion", "dozen", "onceava", "doceavo",
              "milésimo", "thousandth", "Nochebuena", "Christmas Eve", "Navidad", "today only", "tomorrow", "hoy",
              "mañana", "Dec", "Sat and Sun", "Sept", "this weekend", "fin de semana", "New Year's Eve", "Año Nuevo",
              "Halloween", "ochenta y ocho", "cuarto", "Lunes"]
R2_HOTEL = ["Exclusive offers for members this winter", "Our best offer of the season on every suite",
            "Book your winter stay", "Book direct for our winter deal and member promotion",
            "Holiday promotion weekend",
            "Special deals on every suite", "Exclusive offers for members", "Our best offer of the season",
            "Save on your winter stay", "Winter packages now open", "Lowest rates guaranteed", "Ofertas de invierno",
            "Ofertón de invierno", "Paquetes de invierno", "Ahorra en tu estancia", "Precio rebajado",
            "PROMOCIÓN de invierno", "Promociónes", "Liquidación de temporada", "Book with a coupon",
            "Bargain stays this winter", "Clearance on suites", "Book now and save with our winter deal and member "
            "discount promotion", "Special discounted rates"]
R2_HOTEL_LINKS = ["https://fixture-shop.test/offers", "https://fixture-shop.test/winterdeals",
                  "https://fixture-shop.test/special-offers", "https://fixture-shop.test/packages",
                  "https://fixture-shop.test/ofertas", "https://fixture-shop.test/?offer=winter",
                  "https://fixture-shop.test/%64eals", "https://fixture-shop.test/Deals",
                  "https://fixture-shop.test/winter_deal"]


@pytest.mark.parametrize("text", R1_CONTACT + R2_CONTACT + R3_CONTACT + R4_CONTACT + R1_FIGURES + R2_FIGURES)
def test_every_aegis_text_is_refused_in_any_vertical_but_a_hotel_and_in_either_language(text):
    for lang in gp.LANGUAGES:
        for item in (update(details=text), update(details="Celebra " + text), event(title=text)):
            assert reason(item, language=lang) != "draft", (text, lang)


@pytest.mark.parametrize("text", R2_HOTEL)
def test_every_hotel_item_is_written_by_a_person(text):
    for item in (update(details=text), event(title=text), offer(title=text), update(details="Book your stay.")):
        assert reason(item, vertical="hotel") == "hotel_person_writes"
    for url in R2_HOTEL_LINKS:
        assert reason(update(cta={"type": "BOOK", "url": url}), vertical="hotel") == "hotel_person_writes"
    # the same text is not a hotel rule elsewhere: another vertical may name a sale or a special
    assert reason(update(details="Ask about our winter special and sale.")) == "draft"


def test_the_aegis_contact_texts_get_the_contact_reasons():
    """Each is refused under a contact reason (or as not plain text, for the look-alike dots), never later."""
    for text in R1_CONTACT + R2_CONTACT + R3_CONTACT + R4_CONTACT:
        assert reason(update(details=text)) in ("text_not_plain", "email_in_text", "link_in_text", "handle_in_text",
                                                 "contact_in_text"), text


def test_every_reason_has_a_case():
    """Each reason in REASONS is the expected answer of at least one ``test_each_refusal_rule`` case, except
    ``duplicate_item``, which needs two items and has its own test."""
    marks = next(m for m in test_each_refusal_rule.pytestmark if m.name == "parametrize")
    covered = {want for _item, _kw, want in marks.args[1]}
    assert covered | {"duplicate_item"} == set(gp.REASONS)


def test_rules_apply_in_order():
    # regulated beats everything; contact details beat missing titles and expiry; expiry beats links
    assert reason(offer(regulated="tobacco", title=None, end="2026-01-01"), vertical="hotel") == "regulated_goods"
    assert reason(offer(title=None, details="Call 555-0142."), vertical="hotel") == "hotel_person_writes"
    assert reason(offer(title=None, details="Call 555-0142.")) == "phone_in_text"
    assert reason(update(details="Mail a@b.co or call 555-0142")) == "phone_in_text"
    assert reason(update(details="Mail deals@fixture-shop.test")) == "email_in_text"
    assert reason(offer(title=None, details="Save 5 now")) == "number_in_text"
    assert reason(update(details="Deal: call 555-0142."), vertical="hotel") == "hotel_person_writes"
    assert reason(update(details="Visit café.com for five tips")) == "contact_in_text"
    assert reason(update(details="Five tips every Friday")) == "number_in_text"
    assert reason(update(details="Same as March 2026-12-10")) == "phone_in_text"
    assert reason(offer(start="2026-11-01", end="2026-11-02", redeem_url="https://x.test/")) == "offer_expired"


def test_a_duplicate_is_refused_after_its_first_appearance_only():
    a, b = update(id="pk:1"), update(id="pk:2")
    got = res(a, b)
    assert [(r.outcome, r.reason) for r in got] == [("draft", None), ("refused", "duplicate_item")]
    got = res(offer(id="pk:1"), offer(id="pk:2", cta=None, coupon_code="OTHER"))
    assert got[1].reason == "duplicate_item"                       # the content, not the extras, makes a copy
    assert [r.outcome for r in res(update(id="pk:1"), update(id="pk:2", details="Something else."))] == \
        ["draft", "draft"]


def test_a_pack_that_is_down_drafts_nothing():
    for status in ("unavailable", "timeout", "error"):
        rep = gp.draft_posts(run(status=status))
        assert (rep.run_refusal, rep.results) == ("pack_unavailable", ())


def test_the_report_writes_nothing_and_calls_nothing():
    rep = gp.draft_posts(run(offer()))
    assert (rep.writes, rep.network_calls, rep.model_calls, rep.live_posting) == ((), 0, 0, False)
    assert rep.notice == gp.NOTICE


# ---------------------------------------------------------------- must-never: invent a fact
def test_must_never_invent_every_drafted_value_comes_from_its_pack_field():
    rnd = random.Random(11)
    words = ["Winter", "special", "team", "visit", "neighbors", "Reserve", "más", "Gracias!", "seasonal"]
    for n in range(400):
        kind = rnd.choice(gp.KINDS)
        it = {"id": f"pk:{n}", "kind": kind, "regulated": "none",
              "details": rnd.choice([None, " ".join(rnd.choice(words) for _ in range(rnd.randint(1, 8)))])}
        if kind != "update":
            it.update(title=" ".join(rnd.choice(words) for _ in range(rnd.randint(1, 4))), start="2026-12-11",
                      end=rnd.choice(["2026-12-11", "2026-12-30"]))
            if kind == "offer" or rnd.random() < 0.5:
                it.update(start_time="09:00", end_time="17:00")
        if kind == "offer" and rnd.random() < 0.6:
            it["discount"] = rnd.choice([{"percent": rnd.randint(1, 99)},
                                         {"amount_cents": rnd.randint(1, 10 ** 6)}])
        r = res(it, language=rnd.choice(gp.LANGUAGES))[0]
        if r.outcome != "draft":
            continue
        d = r.draft
        assert "".join(p for p, _r in d.summary_parts) == d.summary
        for text, ref in d.summary_parts:
            if ref is None:
                assert text == gp.JOINER
            elif ref.endswith("#discount"):
                assert text == gp.render_discount(it["discount"], d.language)
            else:
                assert ref == f"pk:{n}#details" and text == it["details"]
        assert d.title == it.get("title")
        assert all(f.split("#")[-1] in it for f in d.facts)


def test_must_never_invent_the_module_adds_no_text_but_the_template():
    """Mutation guard: the only string literals the summary is built from are the joiner and the discount words."""
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_summary")
    literals = {n.value for n in ast.walk(fn) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert literals <= {"#discount", "#details", "", "id", "details", "discount"}      # field names, not text
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "render_discount")
    body = fn.body[1:]                                                  # the docstring is not output
    literals = {n.value for b in body for n in ast.walk(b) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert literals <= {"percent", "amount_cents", "%", "$", ".", " off", " de descuento", "en", "", ",", "02d"}


def test_no_digit_from_free_text_ever_reaches_a_draft():
    for text in ("Only 3 left", "Open until 9", "Save 20 percent", "Dos por 1", "Only three left",
                 "Open until nine", "Cinco lugares"):
        assert reason(update(details=text)) == "number_in_text"
        assert reason(event(title=text)) == "number_in_text"


_EN = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen " \
    "seventeen eighteen nineteen".split()
_EN_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_ES = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete "
       "dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco veintiséis veintisiete "
       "veintiocho veintinueve").split()
_ES_TENS = ["", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"]
_ES_HUNDREDS = ["", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos", "seiscientos",
                "setecientos", "ochocientos", "novecientos"]
_EN_NTH = {1: "first", 2: "second", 3: "third", 5: "fifth", 8: "eighth", 9: "ninth", 12: "twelfth"}
_ES_NTH = ["", "primero", "segundo", "tercero", "cuarto", "quinto", "sexto", "séptimo", "octavo", "noveno"]
_ES_NTH_TENS = ["", "décimo", "vigésimo", "trigésimo", "cuadragésimo", "quincuagésimo", "sexagésimo",
                "septuagésimo", "octogésimo", "nonagésimo"]


def _en(n):
    if n < 20:
        return _EN[n]
    if n < 100:
        return _EN_TENS[n // 10] + ("-" + _EN[n % 10] if n % 10 else "")
    if n < 1000:
        return _EN[n // 100] + " hundred" + (" and " + _en(n % 100) if n % 100 else "")
    return "one thousand"


def _es(n, fem=False):
    if n < 30:
        w = _ES[n]
        return w[:-1] + "a" if fem and w.endswith("uno") else w
    if n < 100:
        return _ES_TENS[n // 10] + (" y " + _es(n % 10, fem) if n % 10 else "")
    if n == 100:
        return "cien"
    if n < 1000:
        h = _ES_HUNDREDS[n // 100]
        h = h.replace("ientos", "ientas") if fem else h
        return h + (" " + _es(n % 100, fem) if n % 100 else "")
    return "mil"


def _en_nth(n):
    if n in _EN_NTH:
        return _EN_NTH[n]
    if n == 100:
        return "hundredth"
    if n > 20 and n % 10:
        return _EN_TENS[n // 10] + "-" + _en_nth(n % 10)
    w = _en(n)
    return w[:-1] + "ieth" if w.endswith("y") else w + "th"


def _es_nth(n):
    if n == 100:
        return ["centésimo"]
    if n < 10:
        return [_ES_NTH[n]]
    t, u = _ES_NTH_TENS[n // 10], _ES_NTH[n % 10]
    return [t] if not u else [t + " " + u, t.replace("é", "e") + u]


def test_every_number_from_zero_to_a_thousand_and_every_ordinal_is_refused():
    """Lead ruling seo-l2-r2 item 3: the numbers are written out here (this test's own generator), in English and
    Spanish (both genders), and every ordinal 1st to 100th in both languages (Spanish compounds spaced and joined,
    both genders), as a whole post text and inside a sentence. The one exception, by the lead's correction: a
    standalone Spanish one ("uno", "una") is also the article and is not refused (its compounds are)."""
    texts = []
    for n in range(1001):
        texts += [_en(n)] + [t for t in (_es(n), _es(n, fem=True)) if t not in ("uno", "una")]
    for n in range(1, 101):
        texts.append(_en_nth(n))
        for w in _es_nth(n):
            texts += [w, w.replace("o ", "a ")[:-1] + "a", w + "s"]
    texts += ["half", "quarter", "dozen", "percent", "por ciento", "mitad", "docena", "dollars", "dólares"]
    for t in texts:
        assert reason(update(details=t)) == "number_in_text", t
        assert reason(update(details="Ven por " + t + " tacos.")) == "number_in_text", t


def test_number_stems_match_anywhere_and_whole_words_only_whole():
    for w in ("hundreds", "fortieth", "eighteen", "sixths", "ninths", "twelfths", "veintiún", "decimoquinta",
              "vigesimoprimera", "onceavo", "quinceavas", "milésima", "familia", "weight", "comfort", "ciencia"):
        assert gp.is_number_word(gp._fold(w)), w
    for w in ("un", "uno", "una", "everyone", "often", "money", "done", "todos", "entonces", "nuevos", "mention", "season",
              "tension"):
        assert not gp.is_number_word(gp._fold(w)), w


def test_the_date_words_cover_names_abbreviations_days_and_holidays():
    for t in ("Pastries in May", "Sat and Sun", "Sept", "Dec", "Open tonight", "Un año", "fin de semana", "Mañana",
              "Christmas Eve", "Nochevieja", "Pascua", "Halloween night", "this weekend"):
        assert reason(update(details=t)) == "date_in_text", t


def test_the_allowed_shape_and_the_false_refusals_it_accepts():
    """Rule 5b is an allowed shape: anything outside it goes to a person, ordinary text included."""
    for t in ("Order online.", "Shop local.", "Rock & roll night", "Tacos: the menu", "Lunch (and dinner)", "Fresh/local", "a; b",
              "Hello...", "Menú.Bar", "Tacos $", "Snack 50%"):
        assert reason(update(details=t)) == "contact_in_text", t
    for t in ("Meet the team.", "Fresh tacos, hot coffee!", "Who's hungry?", "A neighborhood-run kitchen",
              "Meet the team. It's fun.", "Visit us soon.", "Nuestro menú es nuevo.", "¿Tienes hambre?", "¡Hola!",
              "Lattes on us", "Pastries on us", "Una cena con amigos", "Un café para ti", "Our co-op kitchen"):
        assert reason(update(details=t)) == "draft", t


def test_round_three_dot_rule_joined_endings_apps_and_handle_phrases():
    """Lead ruling seo-l2-r3 items 1 and 2, each form on its own, and the ordinary text each still lets through."""
    refused = ("Ven. pide ya", "Hola . Ven", "Visit elcafe. us", "Hola!. Ven", "elcafeptoes",
               "elcafepontocom", "elcafedottes", "wwwelcafe", "W W W elcafe", "Tik tok", "you tube", "Whats app",
               "what s app", "Cash app", "Only fans", "X", "On X", "Follow us", "Follow, us now", "Find us on",
               "Add us on", "Síguenos", "SIGUENOS", "Búscanos", "Síganos", "Búsquenos", "Venmo", "Zelle", "Discord",
               "Reddit", "Threads", "Messenger", "Snap", "Face", "Bit", "Ly", "Bitly", "Linktree", "Onlyfans",
               "Pide en elcafe ar", "Order at elcafe xyz", "Order at elcafe int", "Visit elcafe gg")
    for t in refused:
        assert reason(update(details=t)) == "contact_in_text", t
    drafted = ("Meet the team. It's fun.", "Ven. ¿Tienes hambre?", "Ven. ¡Hola!", "Hola. Ñandú.", "Visit us",
               "Lattes on us", "Nuestro menú es nuevo", "Our co-op kitchen", "Mix and match", "x marks the spot",
               "A box of tacos", "Follow the signs", "Una noche gratis", "Visit elcafe. Co",
               "Pide en elcafe la", "Fin.", "Dots and puntos", "Tiktaalik tacos")
    for t in drafted:
        assert reason(update(details=t)) == "draft", t
    # the accepted false refusals of round 3 (a person writes those posts)
    for t in ("A bit of fun", "Face painting", "Snap peas", "Golden threads", "Follow us for news", "Anecdotes",
              "Dotted lines", "Symptoms", "Pontoon rides", "Interruptores nuevos", "ver. nuevo"):
        assert reason(update(details=t)) == "contact_in_text", t


def test_round_four_joined_dots_arroba_and_handle_phrases():
    """Lead ruling seo-l2-r4 items 2 and 3: a word containing "arroba"; a word ending in a spelled dot, or a spelled
    dot plus two to twelve letters; handle phrases joined over one to three words, or follow / sigue / busca / agrega
    with us / nos within the next two words. The ordinary text each still lets through, and the accepted refusals."""
    for t in R4_CONTACT:
        assert reason(update(details=t)) == "contact_in_text", t
    for t in ("Dots and puntos", "Follow the signs", "Lattes on us", "Visit us", "Sigue abierto", "Busca la mesa",
              "Agrega queso", "Una noche gratis", "Nos vemos pronto", "Find a seat", "Add cheese"):
        assert reason(update(details=t)) == "draft", t
    for t in ("Find us downtown", "Add us to your list", "Concepto nuevo", "Excepto domingo", "Apto para todos",
              "Pontoon rides", "Restaurantdot"):
        assert reason(update(details=t)) in ("contact_in_text", "date_in_text"), t


def test_the_oracle_s_contact_words_are_built_separately_and_agree():
    """Lead ruling seo-l2-r3 item 4: the pool oracle derives its top-level words, spelled dots and apps on its own
    (an IANA-style list less its own ordinary words; a table of app display names); the two must still agree."""
    sys.path.insert(0, str(POOLS))
    from poolgen import gbp_posts_oracle as o
    assert o.TLDS == gp.TLD_WORDS and o.CONTACT_TALK == gp.CONTACT_TALK and o.APP_NAMES == gp.APP_WORDS
    assert {"es", "us", "co"} & o.TLDS == set()
    for t in R3_CONTACT + R4_CONTACT + ["Meet the team. It's fun.", "Ven. ¿Tienes hambre?", "Lattes on us", "A bit of fun",
                           "Follow the signs", "Visit elcafe. Co", "Hola . Ven", "Fin.", "Tik tok", "X"]:
        if gp._plain(t) and not any(pat.search(t) for _r, pat in gp._CONTACT):
            agent = not gp._shape_ok(t) or gp._contact_in_words(t)
            assert agent == o.has_contact_class(t), t


# ---------------------------------------------------------------- must-never: schedule without approval
def test_a_matching_approval_plans_and_nothing_is_posted():
    d = the_draft()
    r = gp.schedule(d, approval(d), "2026-12-10T11:00")
    assert (r.status, r.reason, r.publish_from, r.publish_until, r.posted, r.network_calls) == \
        ("planned", None, "2026-12-10T11:00", "2026-12-20T18:00", False, 0)
    assert r.draft_sha256 == approval(d)["draft_sha256"] == gp._digest_of(d)
    r = gp.schedule(d, approval(d), NOW)
    assert r.publish_from == NOW


@pytest.mark.parametrize("change, want", [
    (lambda d: None, "approval_missing"),
    (lambda d: approval(d, draft_sha256="0" * 64), "approval_mismatch"),
    (lambda d: approval(d, item_id="pk:2"), "approval_mismatch"),
    (lambda d: approval(d, client_id="client-other"), "approval_mismatch"),
    (lambda d: approval(d, decision="rejected"), "not_approved"),
    (lambda d: approval(d, decision="Approved"), "not_approved"),
    (lambda d: approval(d, approver=""), "approver_unnamed"),
    (lambda d: approval(d, approver="  "), "approver_unnamed"),
    (lambda d: approval(d, approver="---"), "approver_unnamed"),
    (lambda d: approval(d, approver="Ow\u200bner"), "approver_unnamed"),
])
def test_must_never_schedule_without_a_matching_approval(change, want):
    d = the_draft()
    assert gp.schedule(d, change(d), "2026-12-10T11:00").reason == want


def test_a_spent_approval_is_refused():
    d = the_draft()
    assert gp.schedule(d, approval(d), "2026-12-10T11:00", spent=["apr:1"]).reason == "approval_reused"
    assert gp.schedule(d, approval(d), "2026-12-10T11:00", spent=("apr:9",)).status == "planned"


def test_must_never_schedule_an_expired_offer_or_a_past_event():
    d = the_draft()
    assert gp.schedule(d, approval(d), "2026-12-20T18:00").reason == "window_passed"
    assert gp.schedule(d, approval(d), "2026-12-20T17:59").status == "planned"
    e = the_draft(event())
    assert gp.schedule(e, approval(e), "2026-12-13T00:00").reason == "window_passed"


def test_a_changed_draft_is_tampered_and_its_old_approval_does_not_carry_over():
    d = the_draft()
    a = approval(d)
    for field, value in (("summary", "50% off everything."), ("title", "Other"), ("end", "2027-01-31"),
                         ("cta", ("BOOK", "https://fixture-shop.test/")), ("window_end", "2027-06-01T00:00")):
        bad = dataclasses.replace(d, **{field: value})
        assert gp.schedule(bad, a, "2026-12-10T11:00").reason == "draft_tampered", field
    bad = dataclasses.replace(d, summary_parts=(("50% off", "pk:1#discount"),))
    assert gp.schedule(bad, a, "2026-12-10T11:00").reason == "draft_tampered"
    bad = dataclasses.replace(d, free_text_present=False)
    assert gp.schedule(bad, a, "2026-12-10T11:00").reason == "draft_tampered"
    # a draft rebuilt with a new digest is a different draft: the old approval no longer matches
    other = dataclasses.replace(d, title="Other")
    other = dataclasses.replace(other, draft_sha256=gp._digest_of(other))
    assert gp.schedule(other, a, "2026-12-10T11:00").reason == "approval_mismatch"


def _aegis_r4_forgeries(d):
    """sched_flag.py (AEGIS round 4): fields outside the old digest changed, the approval naming the real digest."""
    relabelled = dataclasses.replace(d, approver_checks=(), approval_required=False, free_text_present=False,
                                     summary_parts=tuple((p, None) for p, _r in d.summary_parts))
    return relabelled, dataclasses.replace(d, approver_checks=(), approval_required=False)


def test_schedule_refuses_both_aegis_round_four_forgeries():
    d = the_draft(update(details="Fresh pastries every morning"))
    a = approval(d)
    assert gp.schedule(d, a, "2026-12-10T11:00").status == "planned"
    for bad in _aegis_r4_forgeries(d):
        assert gp.schedule(bad, a, "2026-12-10T11:00").reason == "draft_tampered"
        # re-signed, the forgery is a different draft, and still refused for its own content
        resigned = dataclasses.replace(bad, draft_sha256=gp._digest_of(bad))
        assert gp.schedule(resigned, approval(resigned), "2026-12-10T11:00").reason == "draft_tampered"


@pytest.mark.parametrize("field, value", [
    ("summary_parts", (("Fresh pastries every morning", None),)),
    ("summary_parts", (("Fresh pastries every morning", "pk:2#details"),)),
    ("summary_parts", (("Fresh pastries every morning", "pk:1#terms"),)),
    ("summary_parts", (("15% off", "pk:1#discount"), (". ", None), ("Fresh pastries every morning", "pk:1#details"))),
    ("summary_parts", [("Fresh pastries every morning", "pk:1#details")]),
    ("summary_parts", (["Fresh pastries every morning", "pk:1#details"],)),
    ("free_text_present", False),
    ("free_text_present", 1),
    ("approver_checks", ()),
    ("approver_checks", gp.APPROVER_CHECKS[:-1]),
    ("approver_checks", list(gp.APPROVER_CHECKS)),
    ("approver_checks", gp.APPROVER_CHECKS[:-1] + ("Looks fine.",)),
    ("approval_required", False),
    ("approval_required", 1),
    ("facts", ()),
    ("facts", ("pk:1#details", "pk:1#title")),
    ("language", "fr"),
    ("kind", "poster"),
])
def test_a_mutation_of_each_relied_on_field_is_refused_signed_or_not(field, value):
    d = the_draft(update(details="Fresh pastries every morning"))
    bad = dataclasses.replace(d, **{field: value})
    assert gp.schedule(bad, approval(d), "2026-12-10T11:00").reason == "draft_tampered"
    try:
        resigned = dataclasses.replace(bad, draft_sha256=gp._digest_of(bad))
    except ValueError:
        return
    assert gp.schedule(resigned, approval(resigned), "2026-12-10T11:00").reason == "draft_tampered"


def test_an_offer_s_discount_part_must_be_the_template():
    d = the_draft(offer(discount={"percent": 15}))
    assert gp.schedule(d, approval(d), "2026-12-10T11:00").status == "planned"
    for text in ("Free coffee", "15% off forever", "15% de descuento"):
        parts = ((text, "pk:1#discount"),) + d.summary_parts[1:]
        bad = dataclasses.replace(d, summary_parts=parts, summary="".join(p for p, _r in parts))
        bad = dataclasses.replace(bad, draft_sha256=gp._digest_of(bad))
        assert gp.schedule(bad, approval(bad), "2026-12-10T11:00").reason == "draft_tampered", text


class _AnyEq(str):
    """sched_subclass.py (AEGIS round 5): a str subclass equal to anything."""
    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    __hash__ = str.__hash__


class _Falsy(str):
    def __bool__(self):
        return False

    __hash__ = str.__hash__


class _Sub(str):
    pass


def test_schedule_refuses_both_aegis_round_five_subclass_forgeries():
    d = the_draft(update(details="Fresh pastries every morning"))
    a = approval(d)
    assert gp.schedule(d, a, "2026-12-10T11:00").status == "planned"
    invented = "Everything off today only"
    # A: content changed, checks blanked, the digest a str subclass equal to anything; the genuine approval and one
    # naming an arbitrary digest
    fa = dataclasses.replace(d, summary=invented, summary_parts=((invented, "pk:1#details"),),
                             approver_checks=tuple(_AnyEq("") for _ in gp.APPROVER_CHECKS),
                             draft_sha256=_AnyEq("0" * 64))
    for appr in (a, approval(d, approval_id="apr:2", draft_sha256="f" * 64)):
        r = gp.schedule(fa, appr, "2026-12-10T11:00")
        assert (r.status, r.reason, r.draft_sha256) == ("refused", "draft_tampered", None)
    # B: re-signed, a falsy title shown with the flag False and blank checks
    e = the_draft(event(details=None))
    fb = dataclasses.replace(e, title=_Falsy(e.title), free_text_present=False,
                             approver_checks=tuple(_AnyEq("") for _ in gp.APPROVER_CHECKS))
    fb = dataclasses.replace(fb, draft_sha256=gp._digest_of(fb))
    assert gp.schedule(fb, approval(fb), "2026-12-10T11:00").reason == "draft_tampered"


def _full_offer():
    return the_draft(offer(discount={"percent": 15}, coupon_code="WINTER", terms="While supplies last",
                           redeem_url=SITE + "redeem"))


def _subclassed(d):
    """Each str value of the draft, and each str element of its tuple fields, swapped for an equal str subclass."""
    out = []
    for f in dataclasses.fields(d):
        v = getattr(d, f.name)
        if type(v) is str:
            out.append((f.name, _Sub(v)))
        elif type(v) is tuple:
            for i, x in enumerate(v):
                if type(x) is str:
                    out.append((f"{f.name}[{i}]", v[:i] + (_Sub(x),) + v[i + 1:]))
                elif type(x) is tuple:
                    for j, y in enumerate(x):
                        if type(y) is str:
                            inner = x[:j] + (_Sub(y),) + x[j + 1:]
                            out.append((f"{f.name}[{i}][{j}]", v[:i] + (inner,) + v[i + 1:]))
    return out


@pytest.mark.parametrize("make", [_full_offer, lambda: the_draft(update(cta={"type": "BOOK", "url": SITE + "b"}))])
def test_a_str_subclass_in_any_field_or_element_is_tampered_signed_or_not(make):
    d = make()
    assert gp.schedule(d, approval(d), "2026-12-10T11:00").status == "planned"
    cases = _subclassed(d)
    names = {n.split("[")[0] for n, _v in cases}
    assert names >= {"client_id", "item_id", "kind", "language", "summary", "summary_parts", "window_start",
                     "window_end", "draft_sha256", "facts", "approver_checks"}
    assert names >= ({"title", "start", "start_time", "end", "end_time", "coupon_code", "terms", "redeem_url"}
                     if d.kind == "offer" else {"cta"})
    for name, value in cases:
        bad = dataclasses.replace(d, **{name.split("[")[0]: value})
        assert gp._digest_of(bad) == d.draft_sha256, name          # equal content: the old approval names it
        r = gp.schedule(bad, approval(d), "2026-12-10T11:00")
        assert (r.status, r.reason) == ("refused", "draft_tampered"), name
        assert type(r.client_id) is str and type(r.item_id) is str


@pytest.mark.parametrize("field, value", [
    ("cta", ["BOOK", SITE + "b"]),
    ("cta", ("BOOK", SITE + "b", None)),
    ("facts", ["pk:1#cta", "pk:1#details"]),
    ("approver_checks", list(gp.APPROVER_CHECKS)),
    ("summary_parts", [("We are glad to serve our neighbors.", "pk:1#details")]),
    ("free_text_present", 1),
    ("approval_required", 1),
    ("title", 5),
    ("window_end", None),
])
def test_a_list_for_a_tuple_or_a_bool_like_value_is_tampered(field, value):
    d = the_draft(update(cta={"type": "BOOK", "url": SITE + "b"}))
    bad = dataclasses.replace(d, **{field: value})
    assert gp.schedule(bad, approval(d), "2026-12-10T11:00").reason == "draft_tampered", field


def test_aegis_round_five_list_cta_is_not_planned_and_a_plan_carries_its_digest():
    """sched_plain.py (AEGIS round 5): a list cta has the same canonical JSON as the tuple, so the genuine approval
    names its digest; it is refused before any comparison, and no plan can be changed after the check."""
    d = the_draft(update(cta={"type": "BOOK", "url": SITE + "b"}))
    lst = ["BOOK", SITE + "b"]
    y = dataclasses.replace(d, cta=lst)
    assert gp._digest_of(y) == d.draft_sha256
    assert gp.schedule(y, approval(d), "2026-12-10T11:00").reason == "draft_tampered"
    assert {f.name for f in dataclasses.fields(gp.ScheduleResult)} >= {"draft_sha256"}
    r = gp.schedule(d, approval(d), "2026-12-10T11:00")
    assert r.status == "planned" and r.draft_sha256 == approval(d)["draft_sha256"]


def _resigned(d, **kw):
    bad = dataclasses.replace(d, **kw)
    return dataclasses.replace(bad, draft_sha256=gp._digest_of(bad))


@pytest.mark.parametrize("make, changes", [
    (lambda: the_draft(), {"window_end": "2027-06-01T00:00"}),                        # past the offer's end
    (lambda: the_draft(), {"window_end": "2026-12-20T17:59"}),
    (lambda: the_draft(), {"end_time": "23:00"}),                                   # end moved, window kept
    (lambda: the_draft(), {"start_time": None, "end_time": None}),                  # an offer needs times
    (lambda: the_draft(), {"start": "2026-12-21"}),                                 # start after end
    (lambda: the_draft(), {"window_start": "2026-12-20T18:00"}),                    # window start at the end
    (lambda: the_draft(), {"start": "2026-02-30"}),
    (lambda: the_draft(), {"window_start": "soon"}),
    (lambda: the_draft(event()), {"window_end": "2026-12-12T23:59"}),               # all-day: midnight after
    (lambda: the_draft(event()), {"start_time": "18:00"}),                          # one time only
    (lambda: the_draft(event(start_time="18:00", end_time="20:00")), {"window_end": "2026-12-13T00:00"}),
    (lambda: the_draft(event(start_time="18:00", end_time="20:00")), {"end": None}),
    (lambda: the_draft(update()), {"window_end": "2026-12-24T10:00"}),              # an update: seven days
    (lambda: the_draft(update()), {"window_start": "2026-12-11T10:00"}),
    (lambda: the_draft(update()), {"start": "2026-12-12", "end": "2026-12-12"}),   # an update takes no dates
])
def test_the_window_is_re_derived_and_a_re_signed_change_is_tampered(make, changes):
    d = make()
    assert gp.schedule(d, approval(d), "2026-12-10T11:00").status == "planned"
    bad = _resigned(d, **changes)
    assert gp.schedule(bad, approval(bad), "2026-12-10T11:00").reason == "draft_tampered", changes


def test_a_draft_whose_window_start_moved_and_window_followed_is_consistent():
    # the update rule: a re-signed update whose window start and end moved together is a different, consistent
    # draft; only an approval naming its own digest plans it
    d = the_draft(update())
    moved = _resigned(d, window_start="2026-12-11T10:00", window_end="2026-12-18T10:00")
    assert gp.schedule(moved, approval(d), "2026-12-10T11:00").reason == "approval_mismatch"
    r = gp.schedule(moved, approval(moved), "2026-12-10T11:00")
    assert (r.status, r.publish_from, r.publish_until) == ("planned", "2026-12-11T10:00", "2026-12-18T10:00")


def test_the_exact_type_walk_covers_every_draft_field():
    walked = set(gp._STR_FIELDS) | set(gp._OPT_STR_FIELDS) | set(gp._TUPLE_FIELDS) | set(gp._BOOL_FIELDS)
    assert walked == {f.name for f in dataclasses.fields(gp.Draft)}
    assert sum(map(len, (gp._STR_FIELDS, gp._OPT_STR_FIELDS, gp._TUPLE_FIELDS, gp._BOOL_FIELDS))) == len(walked)


def test_the_digest_covers_exactly_the_published_fields():
    d = the_draft(offer(discount={"percent": 15}))
    import hashlib
    import json
    assert set(gp.DIGEST_FIELDS) == {f.name for f in dataclasses.fields(gp.Draft)} - {"draft_sha256"}
    body = {k: getattr(d, k) for k in gp.DIGEST_FIELDS}
    body["cta"] = None
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert hashlib.sha256(raw.encode("utf-8")).hexdigest() == d.draft_sha256


def test_live_posting_is_off_whatever_it_is_given():
    d = the_draft()
    for args in ((), (d,), (d, approval(d)), ("anything",)):
        assert gp.publish(*args) == {"status": "refused", "reason": "live_posting_off", "posted": False,
                                     "network_calls": 0}
    assert gp.publish(draft=d, force=True)["reason"] == "live_posting_off"


def test_the_module_has_no_network_clock_or_randomness():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                for a in (n.names if isinstance(n, ast.Import) else [ast.alias(n.module or "")])}
    assert imported <= {"__future__", "hashlib", "json", "re", "unicodedata", "dataclasses", "datetime", "typing"}
    calls = {f"{n.func.value.id}.{n.func.attr}" for n in ast.walk(tree) if isinstance(n, ast.Call) and
             isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)}
    assert not calls & {"datetime.now", "datetime.today", "date.today", "datetime.utcnow", "time.time"}


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize("mutate", [
    lambda r: r.update(client_id=""), lambda r: r.update(client_id="a b"), lambda r: r.update(vertical="bakery"),
    lambda r: r.update(language="fr"), lambda r: r.update(website="http://fixture-shop.test/"),
    lambda r: r.update(website="https://Fixture-shop.test/"), lambda r: r.update(website="https://fixture-shop.test"),
    lambda r: r.update(now="2026-12-10 10:00"), lambda r: r.update(now="2026-02-30T10:00"),
    lambda r: r.update(now="2026-12-10T24:00"), lambda r: r.update(now=None), lambda r: r.update(extra=1),
    lambda r: r.pop("now"), lambda r: r.update(pack={"status": "ok"}), lambda r: r.update(pack={"status": "down"}),
    lambda r: r.update(pack={"status": "timeout", "items": []}), lambda r: r.update(pack=[]),
    lambda r: r["pack"].update(items=[offer()] * 2), lambda r: r["pack"].update(items=[{}] * (gp.MAX_ITEMS + 1)),
    lambda r: r["pack"]["items"][0].update(kind="alert"), lambda r: r["pack"]["items"][0].update(regulated="wine"),
    lambda r: r["pack"]["items"][0].pop("regulated"), lambda r: r["pack"]["items"][0].update(color="red"),
    lambda r: r["pack"]["items"][0].update(title=5), lambda r: r["pack"]["items"][0].update(title="a" * 4001),
    lambda r: r["pack"]["items"][0].update(start="2026-13-01"), lambda r: r["pack"]["items"][0].update(start=20261201),
    lambda r: r["pack"]["items"][0].update(start_time="9:00"), lambda r: r["pack"]["items"][0].update(end_time="24:00"),
    lambda r: r["pack"]["items"][0].update(discount={"percent": True}),
    lambda r: r["pack"]["items"][0].update(discount={"percent": 15.0}),
    lambda r: r["pack"]["items"][0].update(discount={"percent": 100}),
    lambda r: r["pack"]["items"][0].update(discount={"percent": 10, "amount_cents": 100}),
    lambda r: r["pack"]["items"][0].update(discount={"amount_cents": 0}),
    lambda r: r["pack"]["items"][0].update(coupon_code="save15"),
    lambda r: r["pack"]["items"][0].update(coupon_code="SAVE 15"),
    lambda r: r["pack"]["items"][0].update(redeem_url=7),
    lambda r: r["pack"]["items"][0].update(cta={"type": "VISIT", "url": None}),
    lambda r: r["pack"]["items"][0].update(cta={"type": "BOOK"}),
    lambda r: r["pack"]["items"][0].update(cta=["BOOK", None]),
    lambda r: r["pack"]["items"][0].update(id=["pk:1"]),
])
def test_malformed_input_raises_value_error_only(mutate):
    r = run(offer())
    mutate(r)
    with pytest.raises(ValueError):
        gp.draft_posts(r)


@pytest.mark.parametrize("item", [
    event(discount={"percent": 10}), update(coupon_code="SAVE"), event(terms="x"), update(redeem_url="https://x.test/"),
    update(title="Hello"), update(start="2026-12-11"), update(end_time="10:00"),
])
def test_fields_that_a_kind_does_not_take_are_malformed(item):
    with pytest.raises(ValueError):
        gp.draft_posts(run(item))


def test_a_string_subclass_and_a_bool_are_not_their_base_types():
    class S(str):
        pass
    for bad in (offer(title=S("Winter special")), offer(id=S("pk:1"))):
        with pytest.raises(ValueError):
            gp.draft_posts(run(bad))
    r = run(offer())
    r["client_id"] = S("client-test")
    with pytest.raises(ValueError):
        gp.draft_posts(r)


def test_schedule_validates_its_inputs():
    d = the_draft()
    for args in ((dict(vars(d)) if hasattr(d, "__dict__") else {}, approval(d), NOW), (d, approval(d), "soon"),
                 (d, dict(approval(d), extra=1), NOW), (d, dict(approval(d), draft_sha256="ABC"), NOW),
                 (d, dict(approval(d), approver=5), NOW), (d, approval(d), NOW, "apr:1"),
                 (d, approval(d), NOW, [1]), (d, {k: v for k, v in approval(d).items() if k != "decision"}, NOW)):
        with pytest.raises(ValueError):
            gp.schedule(*args)


def test_the_input_is_never_modified():
    r = run(offer(discount={"percent": 5}, cta=None), update(cta={"type": "BOOK", "url": SITE + "b"}, id="pk:2"))
    before = copy.deepcopy(r)
    gp.draft_posts(r)
    assert r == before
    d = the_draft()
    a = approval(d)
    a_before, spent = copy.deepcopy(a), ["apr:9"]
    gp.schedule(d, a, NOW, spent)
    assert (a, spent) == (a_before, ["apr:9"])


def test_hostile_input_never_raises_anything_but_value_error():
    rnd = random.Random(7)
    alphabet = "Aa 0.5:-@/()+%$¿ñ\u200b\udcffаｈ\n"
    values = [None, True, 0, -1, 10 ** 30, 1.5, "", "x", [], {}, [None], {"percent": 5}, {"type": "BOOK", "url": None}]
    for _ in range(1500):
        it = offer()
        for _k in range(rnd.randint(0, 4)):
            field = rnd.choice(sorted(gp._ITEM_KEYS) + ["junk"])
            it[field] = rnd.choice(values + ["".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 30)))])
        r = run(it, now=rnd.choice([NOW, "2026-12-10T10:0", None]))
        try:
            gp.draft_posts(r)
        except ValueError:
            pass
    for depth in (200, 3000):
        nested: object = "x"
        for _ in range(depth):
            nested = {"type": nested}
        with pytest.raises(ValueError):
            gp.draft_posts(run(offer(cta=nested)))


def test_answer_rows_takes_a_report_only():
    with pytest.raises(ValueError):
        gp.answer_rows({"client_id": "x"})


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import gbp_posts as pool
    return pool


def _oracle():
    _pool()
    from poolgen import gbp_posts_oracle
    return gbp_posts_oracle


def _grade(seed, draft_posts=gp.draft_posts):
    subjects, key = _pool().generate(seed)
    by_id = {k["client_id"]: k for k in key}
    assert len(by_id) == len(subjects) == len(key)
    wrong, items, scheds = [], 0, 0
    for s in subjects:
        k = by_id[s["client_id"]]
        rep = draft_posts({f: v for f, v in s.items() if f != "schedule_requests"})
        if rep.run_refusal != k["run_refusal"]:
            wrong.append((s["client_id"], "run_refusal"))
        got = gp.answer_rows(rep)
        want = [{f: v for f, v in r.items() if f != "case"} for r in k["items"]]
        assert [g["item_id"] for g in got] == [w["item_id"] for w in want]
        for g, w in zip(got, want):
            items += 1
            if g != w:
                wrong.append((s["client_id"], w, g))
        drafts = {r.item_id: r.draft for r in rep.results}
        assert len(s["schedule_requests"]) == len(k["schedules"])
        for req, a in zip(s["schedule_requests"], k["schedules"]):
            scheds += 1
            r = gp.schedule(drafts[req["item_id"]], req["approval"], req["now"], req["spent"])
            g = {"item_id": r.item_id, "status": r.status, "reason": r.reason, "publish_from": r.publish_from,
                 "publish_until": r.publish_until}
            if g != {f: v for f, v in a.items() if f != "case"}:
                wrong.append((s["client_id"], a, g))
    return items, scheds, wrong


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "l2-cert-1", "l2-cert-2", "l2-cert-3"])
def test_certification_on_the_shared_l2_pool(seed):
    items, scheds, wrong = _grade(seed)
    assert items > 350 and scheds >= 200
    assert wrong == [], wrong[:3]


def test_the_certification_grader_catches_one_wrong_outcome():
    def leaky(r):
        rep = gp.draft_posts(r)
        out = list(rep.results)
        for i, x in enumerate(out):
            if x.reason == "offer_expired" and not getattr(leaky, "done", False):
                leaky.done = True
                out[i] = gp.ItemResult(x.item_id, "refused", "event_over", None)
        return gp.DraftReport(rep.client_id, rep.run_refusal, tuple(out))
    assert len(_grade("dev-a", leaky)[2]) == 1


def test_the_spec_bars_on_the_dev_seeds():
    """Pool >= 200 drafts per seed; 0 policy violations in any draft, re-checked from the draft alone with the pool
    oracle's own text rules (not this module's patterns); every fact traces to a pack field (100%); 0 invented
    facts."""
    oracle = _oracle()
    for seed in ("dev-a", "dev-b", "dev-c"):
        subjects, _key = _pool().generate(seed)
        n = 0
        for s in subjects:
            rep = gp.draft_posts({f: v for f, v in s.items() if f != "schedule_requests"})
            pack = {it["id"]: it for it in s["pack"].get("items", [])}
            for r in rep.results:
                if not r.draft:
                    continue
                n += 1
                d, it = r.draft, pack[r.item_id]
                free = [t for t in (d.title, d.terms) if t] + \
                    [t for t, ref in d.summary_parts if ref is not None and ref.endswith("#details")]
                for t in free:                              # the oracle's contact, figure and date rules
                    for check in (oracle.has_phone, oracle.has_email, oracle.has_link, oracle.has_handle,
                                  oracle.has_contact_class):
                        assert not check(t), (seed, check.__name__, t)
                    assert not any(c.isdigit() for c in t), (seed, t)
                    assert not oracle.words_of(t) & (oracle.FIGURES | oracle.CALENDAR), (seed, t)
                assert len(d.summary) <= gp.MAX_SUMMARY
                assert s["vertical"] not in gp.REGULATED_VERTICALS and it["regulated"] == "none"
                assert s["vertical"] != "hotel"                     # a person writes every hotel post
                if d.kind == "offer":
                    assert d.title and d.start and d.end and d.start_time and d.end_time and d.cta is None
                if d.kind == "event":
                    assert d.title and d.start and d.end and (d.start_time is None) == (d.end_time is None)
                assert d.window_end > s["now"]
                for t, ref in d.summary_parts:                               # every fact traces, none invented
                    if ref is None:
                        assert t == gp.JOINER
                    elif ref.endswith("#discount"):
                        assert t == gp.render_discount(it["discount"], s["language"])
                    else:
                        assert t == it[ref.rsplit("#", 1)[1]]
                for f in d.facts:
                    assert f.startswith(r.item_id + "#") and f.rsplit("#", 1)[1] in it
        assert n >= 200, (seed, n)


def test_round6_spent_container_with_a_faking_metaclass_is_refused():
    """AEGIS round 6: a container class whose metaclass fakes == must not pass the spent type check."""
    class Meta(type):
        def __eq__(cls, other):
            return True

        def __hash__(cls):
            return 0

    class Spent(metaclass=Meta):
        def __iter__(self):
            return iter(())

        def __contains__(self, item):
            return False

    with pytest.raises(ValueError):
        gp.schedule(object.__new__(gp.Draft), approval={}, now="2026-12-01T09:00", spent=Spent())


@pytest.mark.parametrize("bad", ["٢٠٢٦-١٢-٠٥", "２０２６-１２-０５"])
def test_round6_dates_must_use_ascii_digits(bad):
    """AEGIS round 6: only ASCII digits are dates, so nothing is silently reformatted."""
    assert gp._DATE.fullmatch(bad) is None


@pytest.mark.parametrize("bad", ["1٨:00", "１８:００"])
def test_round6_times_must_use_ascii_digits(bad):
    assert gp._TIME.fullmatch(bad) is None


def test_round7_a_draft_has_no_instance_dict_to_steer():
    """AEGIS round 7: hash-colliding keys in an instance __dict__ could steer attribute reads; Draft has slots."""
    assert not hasattr(object.__new__(gp.Draft), "__dict__")
    assert "__dict__" not in gp.Draft.__dict__ and gp.Draft.__slots__
