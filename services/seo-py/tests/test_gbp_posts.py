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
    (offer(), {"vertical": "hotel"}, "hotel_offer"),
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
    (update(details="Write to us @ the front desk."), {}, "contact_in_text"),
    (update(details="Write to us at front desk dot test."), {}, "contact_in_text"),
    (update(details="Visite nuestro sitio punto test."), {}, "contact_in_text"),
    (update(details="Escriba a recepción arroba hotel."), {}, "contact_in_text"),
    (update(details="Visit us at shop.-test today."), {}, "contact_in_text"),
    (update(details="Visit us at shop(dot)test today."), {}, "contact_in_text"),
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
    (update(details="Join us this Friday."), {}, "date_in_text"),
    (update(details="Open Saturdays."), {}, "date_in_text"),
    (update(details="Abierto el sábado."), {}, "date_in_text"),
    (event(title="Fiesta de enero"), {}, "date_in_text"),
    (offer(terms="Ends in MARCH."), {}, "date_in_text"),
    # a hotel: any post naming a deal (AEGIS round 1 repros first), in its text or its button link
    (update(details="Book direct for our winter deal and member promotion"), {"vertical": "hotel"}, "hotel_deal"),
    (event(title="Holiday promotion weekend", details="Special deals on every suite"), {"vertical": "hotel"},
     "hotel_deal"),
    (update(details="Ask about our discounted rate."), {"vertical": "hotel"}, "hotel_deal"),
    (update(details="Pregunte por la oferta de invierno."), {"vertical": "hotel"}, "hotel_deal"),
    (update(details="Tarifa especial y cupón."), {"vertical": "hotel"}, "hotel_deal"),
    (update(details="Gran rebaja."), {"vertical": "hotel"}, "hotel_deal"),
    (update(details="Dos por ciento."), {"vertical": "hotel"}, "hotel_deal"),
    (update(details="Take some time off with us."), {"vertical": "hotel"}, "hotel_deal"),
    (update(cta={"type": "LEARN_MORE", "url": "https://fixture-shop.test/deals"}), {"vertical": "hotel"},
     "hotel_deal"),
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


def test_a_hotel_may_post_events_and_updates():
    assert reason(event(), vertical="hotel") == "draft"
    assert reason(update(), vertical="hotel") == "draft"
    assert reason(update(cta={"type": "BOOK", "url": "https://fixture-shop.test/rooms"}), vertical="hotel") == "draft"
    # the deal words are a hotel rule only: another vertical may name a sale or a special
    assert reason(update(details="Ask about our winter special and sale.")) == "draft"


def test_every_reason_has_a_case():
    """Each reason in REASONS is the expected answer of at least one ``test_each_refusal_rule`` case, except
    ``duplicate_item``, which needs two items and has its own test."""
    marks = next(m for m in test_each_refusal_rule.pytestmark if m.name == "parametrize")
    covered = {want for _item, _kw, want in marks.args[1]}
    assert covered | {"duplicate_item"} == set(gp.REASONS)


def test_rules_apply_in_order():
    # regulated beats everything; contact details beat missing titles and expiry; expiry beats links
    assert reason(offer(regulated="tobacco", title=None, end="2026-01-01"), vertical="hotel") == "regulated_goods"
    assert reason(offer(title=None, details="Call 555-0142."), vertical="hotel") == "hotel_offer"
    assert reason(offer(title=None, details="Call 555-0142.")) == "phone_in_text"
    assert reason(update(details="Mail a@b.co or call 555-0142")) == "phone_in_text"
    assert reason(update(details="Mail deals@fixture-shop.test")) == "email_in_text"
    assert reason(offer(title=None, details="Save 5 now")) == "number_in_text"
    assert reason(update(details="Deal: call 555-0142."), vertical="hotel") == "hotel_deal"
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
    words = ["Winter", "special", "team", "visit", "neighbors", "Reserve", "hoy", "más", "¡Gracias!"]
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


def test_the_word_lists_cover_zero_to_a_hundred():
    """Every cardinal and ordinal word from zero to a hundred, English and Spanish, as single words: compounds
    ("twenty-one", "treinta y uno", "vigésimo primero") are refused by their parts."""
    for w in ("zero", "eleven", "nineteen", "ninety", "hundred", "first", "twelfth", "ninetieth", "hundredth",
              "cero", "quince", "dieciséis", "veintidós", "veintiún", "cien", "primero", "primera", "tercer",
              "undécimo", "vigésimas", "centésimo", "mitad", "docena", "dólares"):
        assert gp._fold(w) in gp.FIGURE_WORDS, w
    for w in ("un", "una", "everyone", "often", "tension"):
        assert gp._fold(w) not in gp.FIGURE_WORDS, w


# ---------------------------------------------------------------- must-never: schedule without approval
def test_a_matching_approval_plans_and_nothing_is_posted():
    d = the_draft()
    r = gp.schedule(d, approval(d), "2026-12-10T11:00")
    assert (r.status, r.reason, r.publish_from, r.publish_until, r.posted, r.network_calls) == \
        ("planned", None, "2026-12-10T11:00", "2026-12-20T18:00", False, 0)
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
    # a draft rebuilt with a new digest is a different draft: the old approval no longer matches
    other = dataclasses.replace(d, title="Other")
    other = dataclasses.replace(other, draft_sha256=gp._digest_of(other))
    assert gp.schedule(other, a, "2026-12-10T11:00").reason == "approval_mismatch"


def test_the_digest_covers_exactly_the_published_fields():
    d = the_draft(offer(discount={"percent": 15}))
    import hashlib
    import json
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
                if s["vertical"] == "hotel":                # the oracle's hotel deal rule, on the draft's own text
                    shown = free + ([d.cta[1]] if d.cta and d.cta[1] else [])
                    assert not any(oracle.words_of(t) & oracle.DEALS for t in shown), (seed, shown)
                assert len(d.summary) <= gp.MAX_SUMMARY
                assert s["vertical"] not in gp.REGULATED_VERTICALS and it["regulated"] == "none"
                assert not (s["vertical"] == "hotel" and d.kind == "offer")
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
