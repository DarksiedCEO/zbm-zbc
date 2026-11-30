"""SEO-L3 Ask-Maps readiness: the rules in order, the hours / price / area / wait / yes-no readers (including the dash and
Unicode forms the shared pool cannot carry), the must-nevers, strict validation and hostile input, and certification
against the shared MVP fixture pool (seo_l3, 960 questions per seed). The key is the generator's planted answer; this
test never imports the pool's oracle.
"""

import ast
import copy
import random
import sys
from pathlib import Path

import pytest

import ask_readiness as ar

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(ar.__file__)

GBP_9_5 = [{"open_day": d, "open_time": "09:00", "close_day": d, "close_time": "17:00"}
           for d in ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY")]


def biz(gbp=None, web=None, faq=None, reviews=None, questions=None, down=None, tz="America/Los_Angeles", limit=365,
        as_of="2026-11-20"):
    """One business with the given claims. web / faq: lists of (topic, text, days[, service]); reviews: list of
    (topic, text) or (topic, text, "reply")."""
    pages = [{"id": f"web:p{n}", "url": f"https://x.test/{n}", "updated_days_ago": w[2],
              "snippets": [dict({"id": f"web:p{n}:s1", "topic": w[0], "text": w[1]},
                                **({"service": w[3]} if len(w) > 3 else {}))]} for n, w in enumerate(web or [], 1)]
    entries = [dict({"id": f"faq:{n}", "topic": f[0], "answer": f[1], "updated_days_ago": f[2]},
                    **({"service": f[3]} if len(f) > 3 else {})) for n, f in enumerate(faq or [], 1)]
    items = []
    for n, r in enumerate(reviews or [], 1):
        m = {"id": f"rv{n}:m1", "topic": r[0], "text": r[1]}
        if len(r) > 2 and r[2] == "reply":
            items.append({"id": f"rv{n}", "days_ago": 3, "mentions": [],
                          "owner_reply": {"id": f"rv{n}:reply", "days_ago": 1, "mentions": [dict(m, id=f"rv{n}:r")]}})
        else:
            items.append({"id": f"rv{n}", "days_ago": 3, "mentions": [m], "owner_reply": None})
    src = {"gbp": {"status": "ok", "fields": gbp or []}, "website": {"status": "ok", "pages": pages},
           "faq_pack": {"status": "ok", "entries": entries}, "reviews": {"status": "ok", "items": items}}
    for name in down or ():
        src[name] = {"status": "unavailable"}
    return {"business_id": "askm-test", "timezone": tz, "as_of": as_of, "stale_after_days": limit,
            "questions": questions or [{"question_id": "q1", "topic": "hours"}], "sources": src}


def hours_field(periods=None, days=10):
    return {"id": "gbp:regular_hours", "kind": "regular_hours", "updated_days_ago": days,
            "periods": GBP_9_5 if periods is None else periods}


def one(b):
    return ar.assess(b).verdicts[0]


def verdict(b):
    v = one(b)
    return v.verdict, v.reason


# ---------------------------------------------------------------- rule order
def test_hours_that_leave_days_unstated_are_incomplete():
    assert verdict(biz(web=[("hours", "Mon-Fri 9am-5pm", 5)])) == ("needs_review", "hours_incomplete")
    assert verdict(biz(web=[("hours", "Mon-Fri 9am-5pm", 5)], reviews=[("hours", "They are closed on weekends.")])) \
        == ("needs_review", "hours_incomplete")          # a review does not complete the profile
    assert verdict(biz(web=[("hours", "Mon-Fri 9am-5pm; Sat-Sun closed", 5)])) == ("answered", "consistent")


def test_gbp_regular_hours_cover_every_day_by_definition():
    v = verdict(biz(gbp=[hours_field()], web=[("hours", "Weekdays 09:00-17:00", 2)]))
    assert v == ("answered", "consistent")      # GBP lists open periods; a day without one is closed


@pytest.mark.parametrize("days, want", [(365, ("answered", "consistent")), (366, ("stale", "only_old_content"))])
def test_the_staleness_line_is_strictly_older(days, want):
    b = biz(questions=[{"question_id": "q1", "topic": "parking"}],
            web=[("parking", "There is parking on site", days)])
    assert verdict(b) == want


def test_a_review_only_answer_is_unsafe_and_asks_the_owner():
    b = biz(questions=[{"question_id": "q1", "topic": "parking"}], reviews=[("parking", "Free parking is available")])
    v = one(b)
    assert (v.verdict, v.reason, v.fix.action, v.fix.targets) == ("unsafe", "review_only", "ask_owner",
                                                                  ("gbp:attributes",))


def test_an_owner_reply_alone_is_also_unsafe():
    b = biz(questions=[{"question_id": "q1", "topic": "parking"}],
            reviews=[("parking", "There is parking on site", "reply")])
    assert verdict(b) == ("unsafe", "review_only")


def test_missing_and_non_answers():
    q = [{"question_id": "q1", "topic": "wait_time"}]
    assert verdict(biz(questions=q)) == ("missing", "no_source")
    assert verdict(biz(questions=q, web=[("wait_time", "Call for details", 3)])) == ("missing", "only_non_answers")


def test_conflict_between_fresh_profile_sources():
    q = [{"question_id": "q1", "topic": "credit_cards"}]
    b = biz(questions=q, web=[("credit_cards", "Cash only", 3)], faq=[("credit_cards", "We accept credit cards", 4)])
    v = one(b)
    assert (v.verdict, v.fix.action, v.fix.targets, v.fix.fact, v.fix.fact_from) == \
        ("conflicting", "update_sources", ("web:p1:s1",), "We accept credit cards", "faq:1")


def test_a_review_that_contradicts_the_profile_is_a_conflict():
    b = biz(gbp=[hours_field(GBP_9_5 + [{"open_day": "SUNDAY", "open_time": "10:00", "close_day": "SUNDAY",
                                         "close_time": "14:00"}])],
            reviews=[("hours", "They are closed on Sundays.")])
    assert verdict(b) == ("conflicting", "sources_disagree")


def test_old_content_contradicted_by_newer_is_stale_and_fixed_from_a_fresh_faq():
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, web=[("parking", "There is no parking on site", 900)],
            faq=[("parking", "There is parking on site", 10)])
    v = one(b)
    assert (v.verdict, v.reason, v.fix.action, v.fix.targets, v.fix.fact) == \
        ("stale", "contradicted_by_newer", "update_sources", ("web:p1:s1",), "There is parking on site")


def test_old_against_old_is_a_conflict_not_stale():
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, web=[("parking", "There is no parking on site", 900)],
            faq=[("parking", "There is parking on site", 800)])
    assert verdict(b) == ("conflicting", "sources_disagree")


def test_a_review_disagreeing_with_old_content_is_a_conflict_not_stale():
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, web=[("parking", "There is no parking on site", 900)],
            reviews=[("parking", "There is parking on site")])
    assert verdict(b) == ("conflicting", "sources_disagree")


@pytest.mark.parametrize("name", ["gbp", "website", "faq_pack", "reviews"])
def test_a_source_down_fails_closed(name):
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, gbp=[{"id": "gbp:attr:p", "kind": "attribute", "attribute": "onsite_parking", "value": True,
                               "updated_days_ago": 3}], web=[("parking", "There is parking on site", 3)], down=[name])
    v = one(b)
    if name in ("gbp", "website"):
        assert v.verdict == "needs_review"
    else:
        assert (v.verdict, v.reason) == ("needs_review", "source_unavailable")
    assert f"source:{name}" in v.fix.targets and v.fix.action == "person_checks"


def test_a_proven_conflict_stands_when_a_source_is_down():
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, web=[("parking", "There is parking on site", 3), ("parking", "Street parking only", 4)],
            down=["reviews"])
    assert verdict(b) == ("conflicting", "sources_disagree")


def test_a_stale_contradiction_with_a_source_down_is_reported_as_a_conflict():
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, web=[("parking", "There is no parking on site", 900), ("parking", "Free parking is available",
                                                                               3)], down=["gbp"])
    assert verdict(b) == ("conflicting", "sources_disagree")


def test_a_source_down_with_no_claim_is_never_missing():
    assert verdict(biz(questions=[{"question_id": "q1", "topic": "parking"}], down=["website"])) == \
        ("needs_review", "source_unavailable")


# ---------------------------------------------------------------- the inverted default
UNREADABLE_HOURS = ["Mon-Fri 9-5", "Mon-Fri 9-17", "Mon-Fri 9:00-5:00", "Mon-Fri 9am-5pm PST", "Usually open mornings",
                    "Lun-Vie 9-5", "Mon-Fri 9am-5", "Mon-Fri 9:00-5pm", "Mon-Fri 9am-5pm; Mon 10am-2pm",
                    "Mon-Fri 9am-5pm (Eastern Time) (Pacific Time)", "Mon-Fri 13pm-5pm", "Mon-Mon 9am-5pm",
                    "Mon-Fri 9am-9am", "Mon-Fri 9am-5pm EST", "Normalmente abierto por las mañanas",
                    "Mоn-Fri 9am-5pm", "Mon-Fri 9am​-5pm", "Mon-Fri ٩am-5pm", "Mon-Fri 9am-5pm\udcff",
                    "Mon-Fri 9am-5pm   Sat closed", "Mon-Fri 9am-5pm *", ""]


@pytest.mark.parametrize("text", UNREADABLE_HOURS)
def test_an_hours_form_not_read_exactly_is_never_an_answer(text):
    b = biz(gbp=[hours_field()], web=[("hours", text, 3)])
    v = one(b)
    assert (v.verdict, v.reason) == ("needs_review", "unreadable")
    assert v.fix.targets == ("web:p1:s1",)


@pytest.mark.parametrize("text", ["No problem!", "No problem, there is plenty of parking", "Yes and no", "Not sure",
                                  "No hay problema", "Sí y no", "No estoy seguro", "Nope", "Yеs",
                                  "Yes​", "Maybe"])
def test_a_yes_no_form_not_read_exactly_is_never_an_answer(text):
    b = biz(questions=[{"question_id": "q1", "topic": "parking"}], web=[("parking", text, 3)])
    assert verdict(b) == ("needs_review", "unreadable")


@pytest.mark.parametrize("text", ["$1.790", "179", "$179/hr", "EUR 179", "1.790 pesos", "$179 por hora", "$12,50",
                                  "$200-$150", "Around $179", "$١٧٩", "€179"])
def test_a_price_form_not_read_exactly_is_never_an_answer(text):
    b = biz(questions=[{"question_id": "q1", "topic": "price", "service": "tune_up"}],
            web=[("price", text, 3, "tune_up")])
    assert verdict(b) == ("needs_review", "unreadable")


@pytest.mark.parametrize("text", ["We serve the whole valley", "Serving the greater Phoenix area", "Phoenix, Tempe",
                                  "Servimos toda el área", "Atendemos la zona metropolitana",
                                  "We serve Phoenix, Tempe and surrounding areas", "We serve 85281"])
def test_an_area_form_not_read_exactly_is_never_an_answer(text):
    b = biz(questions=[{"question_id": "q1", "topic": "service_area"}], web=[("service_area", text, 3)])
    assert verdict(b) == ("needs_review", "unreadable")


@pytest.mark.parametrize("text", ["Not long", "A few minutes", "Poco tiempo", "Unos minutos", "15", "1.5 hours",
                                  "20-15 minutes"])
def test_a_wait_form_not_read_exactly_is_never_an_answer(text):
    b = biz(questions=[{"question_id": "q1", "topic": "wait_time"}], web=[("wait_time", text, 3)])
    assert verdict(b) == ("needs_review", "unreadable")


@pytest.mark.parametrize("text", ["Closed the day before Christmas", "Holiday hours vary", "Horario especial en fiestas",
                                  "Cerrado el día antes de Navidad", "Dec 32: closed", "Feb 30: closed"])
def test_a_holiday_form_not_read_exactly_matches_the_holiday_question_and_is_unreadable(text):
    b = biz(questions=[{"question_id": "q1", "topic": "holiday_hours", "date": "2026-12-24"}],
            web=[("holiday_hours", text, 3)])
    v = one(b)
    assert (v.verdict, v.cited) == ("needs_review", ("web:p1:s1",))


# ---------------------------------------------------------------- AEGIS round 1: labels, qualifiers, equal times, areas
def _price(text, service="tune_up", gbp_cents=None):
    gbp = [] if gbp_cents is None else [{"id": "gbp:svc", "kind": "service", "updated_days_ago": 10,
                                         "service": service, "price": {"currency_code": "USD",
                                                                       "units": gbp_cents // 100,
                                                                       "nanos": gbp_cents % 100 * 10_000_000}}]
    return biz(questions=[{"question_id": "q1", "topic": "price", "service": service}], gbp=gbp,
               web=[("price", text, 3, service)])


def test_inquisitor_repro_a_label_never_drops_a_qualifier():
    """The round 1 repro (price_label.py), copied: "Starting at $179" against a $179 profile price is a from-price
    against an exact price; adding a colon after the qualifier must not turn it into an answer."""
    def v(text):
        return one(_price(text, "drain", 17900)).verdict
    plain, colon = v("Starting at $179"), v("Starting at: $179")
    upto_plain, upto_colon = v("Up to $179"), v("Up to: $179")
    unit_plain, unit_colon = v("$179/hr"), v("Per hour: $179")
    assert not (plain == "conflicting" and colon == "answered")          # the repro's CLAIM_FALSIFIED condition
    assert (plain, colon, upto_plain, upto_colon, unit_plain, unit_colon) == \
        ("conflicting", "needs_review", "needs_review", "needs_review", "needs_review", "needs_review")


@pytest.mark.parametrize("text, want", [
    ("Tune-up: $179", ("exact", 17900)), ("TUNE-UP:   $179.00", ("exact", 17900)),
    ("Afinación: $179", ("exact", 17900)),
    ("Tune-up: From $179", ("from", 17900)), ("Afinación: Desde $179", ("from", 17900)),
    ("Tune-up: $150-$200", ("range", 15000, 20000)), ("Tune-up: Free", ("exact", 0))])
def test_a_label_that_is_the_services_own_name_is_read(text, want):
    assert ar.read_price(text, "tune_up") == want
    assert verdict(_price(text, gbp_cents=want[1] if want[0] == "exact" else None)) == ("answered", "consistent")


@pytest.mark.parametrize("text", [
    "Starting at: $179", "Up to: $179", "Per hour: $179", "Plus parts: $179", "Desde: $179", "Call for pricing. Old "
    "rate: $179", "Old rate: $179", "Special offer: $179", "Precio anterior: $179", "Oil change: $179",
    "Tune-up special: $179", "Tune up: $179", "Tune-up: Up to $179", "Tune-up: $179: parts", "Tune-up (old): $179",
    ": $179", "Tune-up: Call for pricing"])
def test_a_label_that_is_not_the_services_own_name_is_unreadable(text):
    assert ar.read_price(text, "tune_up") is ar._UNREAD
    assert verdict(_price(text, gbp_cents=17900)) == ("needs_review", "unreadable")


def test_a_label_without_a_known_service_is_never_read():
    assert ar.read_price("Tune-up: $179") is ar._UNREAD
    assert ar.read_price("Tune-up: $179", "made_up_service") is ar._UNREAD
    assert ar.read_price("$179") == ("exact", 17900)


@pytest.mark.parametrize("text", [
    "Up to $179", "$179 plus parts", "Minimum $179", "Mínimo $179", "Minimo $179", "Hasta $179", "$179 más IVA",
    "$179 mas IVA", "Approx. $179", "Approximately $179", "Aprox. $179", "Around $179", "Alrededor de $179",
    "Varies: $179", "Depende: $179", "$179 per visit", "$179 per day", "$179 por hora", "Call for $179",
    "Llame: $179", "Old $179", "$179 anterior", "From $179 plus parts", "Desde $179 más IVA", "From from $179",
    "Starting at $179 per hour", "Desde $179 hasta $250 más IVA"])
def test_a_qualifier_anywhere_in_a_price_is_unreadable(text):
    assert ar.read_price(text, "tune_up") is ar._UNREAD
    assert verdict(_price(text, gbp_cents=17900)) == ("needs_review", "unreadable")


QUALIFIERS = ("starting at", "from", "desde", "a partir de", "up to", "hasta", "minimum", "mínimo", "per hour",
              "per hr", "per day", "per visit", "por hora", "plus", "más", "call for", "llame", "old", "anterior",
              "approx.", "aprox.", "around", "alrededor", "varies", "depende")
BASE_PRICES = ("$179", "Tune-up: $179", "$179 USD", "$150-$200", "Free", "Tune-up: From $179", "Desde $179",
               "Between $150 and $200")


def test_no_service_name_holds_a_qualifier_word():
    for names in ar.SERVICE_NAMES.values():
        for name in names:
            words = ar._norm(name).replace("-", " ").split()
            assert not any(q in words or " ".join(words).startswith(q + " ") for q in QUALIFIERS), name


@pytest.mark.parametrize("qualifier", QUALIFIERS)
def test_a_qualifier_added_anywhere_to_a_read_form_is_unreadable(qualifier):
    """Every form is read as a whole string, so a qualifier before, after or inside it is never dropped."""
    for base in BASE_PRICES:
        assert ar.read_price(base, "tune_up") not in (ar._UNREAD, ar._DECLINE), base
        label, sep, rest = base.rpartition(": ")
        variants = [f"{qualifier} {base}", f"{base} {qualifier}", f"{base} ({qualifier})", f"{qualifier}: {base}"]
        if sep:
            variants += [f"{label} {qualifier}: {rest}", f"{label}: {qualifier} {rest}"]
        for text in variants:
            if qualifier in ("starting at", "from", "desde", "a partir de") and \
                    text in (f"{qualifier} $179", f"{qualifier} $179 USD", f"Tune-up: {qualifier} $179"):
                assert ar.read_price(text, "tune_up") == ("from", 17900), text      # the from form itself
                continue
            assert ar.read_price(text, "tune_up") is ar._UNREAD, text


@pytest.mark.parametrize("text, want", [
    ("From $179", ("from", 17900)), ("Starting at $179", ("from", 17900)), ("Starts at $179", ("from", 17900)),
    ("Starting from $179", ("from", 17900)), ("Desde $179", ("from", 17900)), ("A partir de $179", ("from", 17900)),
    ("Desde $179 hasta $250", ("range", 17900, 25000)), ("$179 and up", ("from", 17900)),
    ("Call for pricing", ar._DECLINE), ("Depende", ar._DECLINE), ("Llame para cotizar", ar._DECLINE)])
def test_the_forms_read_exactly_keep_their_lead(text, want):
    assert ar.read_price(text, "tune_up") == want


@pytest.mark.parametrize("periods", [[{"open": "09:00", "close": "09:00"}], [{"open": "00:00", "close": "00:00"}],
                                     [{"open": "09:00", "close": "12:00"}, {"open": "14:00", "close": "14:00"}]])
def test_special_hours_with_the_same_open_and_close_are_unreadable(periods):
    """Mutant killed: checking equality after the next-day reading (the round 1 finding: 09:00-09:00 read as 24 h)."""
    q = [{"question_id": "q1", "topic": "holiday_hours", "date": "2026-12-24"}]
    sp = {"id": "gbp:special_hours:2026-12-24", "kind": "special_hours", "date": "2026-12-24", "closed": False,
          "periods": periods, "updated_days_ago": 3}
    v = one(biz(questions=q, gbp=[sp]))
    assert (v.verdict, v.reason, v.fix.targets) == ("needs_review", "unreadable", ("gbp:special_hours:2026-12-24",))


def test_special_hours_past_midnight_and_to_24_00_are_still_read():
    q = [{"question_id": "q1", "topic": "holiday_hours", "date": "2026-12-31"}]
    for periods, text in (([{"open": "18:00", "close": "02:00"}], "Dec 31: 6pm-2am"),
                          ([{"open": "09:00", "close": "24:00"}], "Dec 31: 9am-midnight")):
        sp = {"id": "gbp:sp", "kind": "special_hours", "date": "2026-12-31", "closed": False, "periods": periods,
              "updated_days_ago": 3}
        assert verdict(biz(questions=q, gbp=[sp], web=[("holiday_hours", text, 3)])) == ("answered", "consistent")


@pytest.mark.parametrize("close_day", ["MONDAY", "TUESDAY"])
def test_regular_hours_with_the_same_open_and_close_are_unreadable(close_day):
    """Every hours reader: the same time on the next day is not read as 24 hours either."""
    periods = GBP_9_5[1:] + [{"open_day": "MONDAY", "open_time": "09:00", "close_day": close_day,
                              "close_time": "09:00"}]
    v = one(biz(gbp=[hours_field(periods)]))
    assert (v.verdict, v.reason, v.fix.targets) == ("needs_review", "unreadable", ("gbp:regular_hours",))
    whole_day = [{"open_day": "TUESDAY", "open_time": "00:00", "close_day": "TUESDAY", "close_time": "24:00"}]
    assert ar._hours_periods(whole_day, "periods")[1] == ((0, 1440),)       # 00:00 to 24:00 is still a whole day


@pytest.mark.parametrize("text", ["Mon-Sun 9am-9am", "Daily 09:00-09:00", "Dec 24: 9am-9am", "24 de diciembre: de 9:00 "
                                  "a 9:00", "Mon-Sun 12am-12am"])
def test_text_hours_with_the_same_start_and_end_are_unreadable(text):
    topic = "holiday_hours" if "24" in text.split(":")[0] else "hours"
    q = [{"question_id": "q1", "topic": topic, **({"date": "2026-12-24"} if topic == "holiday_hours" else {})}]
    assert verdict(biz(questions=q, web=[(topic, text, 3)])) == ("needs_review", "unreadable")


@pytest.mark.parametrize("text", [
    "We serve Phoenix only", "We serve Phoenix but not Tempe", "We serve Phoenix and Tempe, but not Mesa",
    "We serve Phoenix, except Tempe", "Serving Phoenix and Tempe, excluding Mesa", "We serve only Phoenix",
    "We serve Phoenix, no Tempe", "We serve Phoenix and not Tempe", "Servimos solo Phoenix", "Servimos sólo Phoenix",
    "Servimos Phoenix y Tempe, pero no Mesa", "Servimos Phoenix, excepto Tempe", "Atendemos Phoenix menos Tempe",
    "We serve Phoenix-only", "We serve Phoenix and the lake towns up north",
    "Servimos Phoenix y los pueblos junto al lago"])
def test_a_negated_or_qualified_area_item_is_never_a_city(text):
    gbp = [{"id": "gbp:area", "kind": "service_area", "updated_days_ago": 10,
            "places": [{"city": "Phoenix", "state": "AZ"}]}]
    b = biz(questions=[{"question_id": "q1", "topic": "service_area"}], gbp=gbp, web=[("service_area", text, 3)])
    assert verdict(b) == ("needs_review", "unreadable")
    assert ar.read_area(text) is ar._UNREAD


def test_an_area_item_of_four_words_is_read_and_five_is_not():
    assert ar.read_area("We serve Phoenix and Rancho Palos Verdes Estates") == \
        frozenset({"phoenix", "rancho palos verdes estates"})
    assert ar.read_area("We serve Phoenix and Rancho Palos Verdes Estates West") is ar._UNREAD


@pytest.mark.parametrize("city", ["Phoenix only", "Not Tempe", "Mesa excepto Gilbert", "One Two Three Four Five"])
def test_a_negated_profile_place_is_never_a_city(city):
    gbp = [{"id": "gbp:area", "kind": "service_area", "updated_days_ago": 10,
            "places": [{"city": "Phoenix", "state": "AZ"}, {"city": city, "state": "AZ"}]}]
    assert verdict(biz(questions=[{"question_id": "q1", "topic": "service_area"}], gbp=gbp)) == \
        ("needs_review", "unreadable")


def test_an_unreadable_claim_keeps_old_against_new_a_conflict():
    """Mutant killed: dropping ``not unread`` from the superseded rule. Old profile against fresh profile is stale only
    when no claim on the question is unreadable; an unreadable claim could be the one that disagrees."""
    q = [{"question_id": "q1", "topic": "parking"}]
    web = [("parking", "There is no parking on site", 900)]
    faq = [("parking", "There is parking on site", 10)]
    assert verdict(biz(questions=q, web=web, faq=faq)) == ("stale", "contradicted_by_newer")
    b = biz(questions=q, web=web + [("parking", "No problem!", 5)], faq=faq)
    v = one(b)
    assert (v.verdict, v.reason) == ("conflicting", "sources_disagree")
    assert v.cited == ("faq:1", "web:p1:s1", "web:p2:s1")



# ---------------------------------------------------------------- AEGIS round 2: holidays, capitals, periods
def _hq(date="2026-12-24"):
    return [{"question_id": "q1", "topic": "holiday_hours", "date": date}]


def _special(date="2026-12-24", closed=False, periods=None, days=2):
    return {"id": f"gbp:special_hours:{date}", "kind": "special_hours", "updated_days_ago": days, "date": date,
            "closed": closed, "periods": [{"open": "09:00", "close": "14:00"}] if periods is None else periods}


def test_inquisitor_repro_r2_last_years_year_less_notice_answers_nothing():
    """holiday_stale.py (round 2), copied; its checks hold under round 3. A year-less notice posted before last
    year's holiday is far outside the 45-day window, so it never answers this year's date: a person checks it."""
    from datetime import date as _d, timedelta

    cases = [("2026-11-20", "Dec 24: 9am-2pm", 345), ("2026-12-20", "Christmas Eve: closed", 362),
             ("2026-11-20", "24 de diciembre: de 9:00 a 14:00", 345), ("2026-11-20", "Nochebuena: cerrado", 340)]
    answered = 0
    for as_of, text, days in cases:
        assert _d.fromisoformat(as_of) - timedelta(days=days) < _d(2025, 12, 24)
        v = one(biz(as_of=as_of, questions=_hq(), web=[("holiday_hours", text, days)]))
        answered += v.verdict == "answered"
        assert (v.verdict, v.reason, v.cited) == ("needs_review", "unreadable", ("web:p1:s1",)), text
    assert answered == 0
    ctrl = one(biz(as_of="2026-11-20", questions=_hq(), web=[("holiday_hours", "Dec 24, 2025: 9am-2pm", 345)]))
    assert ctrl.verdict == "missing"
    f = one(biz(as_of="2026-11-20", questions=_hq(), gbp=[_special()], faq=[("holiday_hours", "Dec 24: closed", 345)]))
    assert (f.verdict, f.fix.action, f.fix.targets, f.fix.fact) == ("needs_review", "person_checks", ("faq:1",), None)


@pytest.mark.parametrize("text", ["Dec 24: closed", "December 24: 9am-2pm", "Closed on Christmas Eve",
                                  "Christmas Eve: closed", "24 de diciembre: cerrado", "Cerrado el 24 de diciembre",
                                  "Nochebuena: cerrado", "24 dic: de 9:00 a 14:00"])
def test_a_year_less_notice_answers_only_inside_45_days_before_the_date(text):
    """Round 3: a year-less claim answers the asked date only when its source is dated on or before that date and at
    most 45 days before it; otherwise a person checks whether the notice is current. Mutants killed: the window
    widened to 46 days, the "not after" check dropped, a claim outside the window treated as saying nothing."""
    # asked 2026-12-24; as_of 2026-12-24 so that age d means posted d days before the asked date
    for days, want in ((0, "answered"), (1, "answered"), (44, "answered"), (45, "answered"), (46, "needs_review"),
                       (200, "needs_review"), (330, "needs_review"), (331, "needs_review"), (700, "needs_review")):
        v = one(biz(questions=_hq(), as_of="2026-12-24", limit=3650, web=[("holiday_hours", text, days)]))
        assert (v.verdict, v.cited) == (want, ("web:p1:s1",)), (text, days)
        if want == "needs_review":
            assert v.reason == "unreadable" and v.fix.action == "person_checks", (text, days)
    # posted after the asked date (the run date is later): never an answer
    v = one(biz(questions=_hq(), as_of="2026-12-26", web=[("holiday_hours", text, 1)]))
    assert (v.verdict, v.reason) == ("needs_review", "unreadable"), text
    v = one(biz(questions=_hq(), as_of="2026-12-26", web=[("holiday_hours", text, 2)]))
    assert v.verdict == "answered", text


def test_a_year_less_notice_counts_from_the_review_and_the_owner_reply_too():
    q = _hq()       # as_of 2026-11-20, asked 2026-12-24 (34 days later): ages 0 to 11 are inside the window
    b = biz(questions=q, reviews=[("holiday_hours", "Closed on Christmas Eve")])
    b["sources"]["reviews"]["items"][0]["days_ago"] = 12
    assert verdict(b) == ("needs_review", "unreadable")
    b["sources"]["reviews"]["items"][0]["days_ago"] = 11
    assert verdict(b) == ("unsafe", "review_only")
    r = biz(questions=q, reviews=[("holiday_hours", "Closed on Christmas Eve", "reply")])
    r["sources"]["reviews"]["items"][0]["owner_reply"]["days_ago"] = 340
    assert verdict(r) == ("needs_review", "unreadable")
    r["sources"]["reviews"]["items"][0]["owner_reply"]["days_ago"] = 5
    assert verdict(r) == ("unsafe", "review_only")


def test_thanksgiving_counts_from_the_source_date_not_the_run_date():
    tg = [{"question_id": "q1", "topic": "holiday_hours", "date": "2026-11-26"}]
    # run on Nov 29, page from Nov 24: two days before this year's Thanksgiving
    assert verdict(biz(questions=tg, as_of="2026-11-29", web=[("holiday_hours", "Closed on Thanksgiving", 5)])) == \
        ("answered", "consistent")
    # next year's Thanksgiving is a year away from the page: a person checks it
    nxt = [{"question_id": "q1", "topic": "holiday_hours", "date": "2027-11-25"}]
    assert verdict(biz(questions=nxt, as_of="2026-11-29", web=[("holiday_hours", "Closed on Thanksgiving", 5)])) == \
        ("needs_review", "unreadable")
    # a Thanksgiving notice says nothing about Christmas Eve
    assert verdict(biz(questions=_hq(), web=[("holiday_hours", "Closed on Thanksgiving", 300)])) == \
        ("missing", "no_source")


def test_the_holiday_reader_with_and_without_a_source_date():
    """Every claim the input shape admits carries an age, so ``assess`` always passes a source date; the reader
    itself refuses a year-less date without one."""
    from datetime import date as _d
    tz, xe = "America/Los_Angeles", _d(2026, 12, 24)
    assert ar.read_holiday("Dec 24: closed", tz, None, xe) is ar._UNREAD
    assert ar.read_holiday("Nochebuena: cerrado", tz, None, xe) is ar._UNREAD
    assert ar.read_holiday("Dec 24, 2026: closed", tz, None, xe) == "closed"
    assert ar.read_holiday("Dec 24, 2025: closed", tz, None, xe) is None
    assert ar.read_holiday("Dec 25: closed", tz, None, xe) is None
    assert ar.read_holiday("Dec 24: closed", tz, _d(2026, 11, 9), xe) == "closed"         # 45 days before
    assert ar.read_holiday("Dec 24: closed", tz, _d(2026, 11, 8), xe) is ar._UNREAD       # 46 days before
    assert ar.read_holiday("Dec 24: closed", tz, _d(2025, 12, 25), xe) is ar._UNREAD
    assert ar.read_holiday("Dec 24: 9am-1pm", tz, _d(2026, 12, 1), xe) == ((540, 780),)
    assert ar.HOLIDAY_WINDOW_DAYS == 45


def test_a_last_year_faq_entry_never_becomes_a_fix_fact():
    q = _hq()
    # a year-less FAQ entry from last year beside this year's profile entry: a person checks it; no fact from it
    v = one(biz(questions=q, limit=180, gbp=[_special(days=400)], faq=[("holiday_hours", "Dec 24: closed", 345)]))
    assert (v.verdict, v.reason, v.cited) == ("needs_review", "unreadable", ("faq:1", "gbp:special_hours:2026-12-24"))
    assert (v.fix.action, v.fix.targets, v.fix.fact, v.fix.fact_from) == ("person_checks", ("faq:1",), None, None)
    # last year's FAQ entry with its year: says nothing about this year, so it is neither cited nor the fact
    v = one(biz(questions=q, gbp=[_special()], web=[("holiday_hours", "Dec 24: closed", 10)],
                faq=[("holiday_hours", "Dec 24, 2025: closed", 345)]))
    assert (v.verdict, v.fix.action, v.fix.fact) == ("conflicting", "ask_owner", None)
    assert "faq:1" not in v.cited and "faq:1" not in v.fix.targets
    # the same FAQ entry posted inside this year's window is a fact
    v = one(biz(questions=q, gbp=[_special()], web=[("holiday_hours", "Dec 24: closed", 10)],
                faq=[("holiday_hours", "Dec 24: closed", 11)]))
    assert (v.verdict, v.fix.action, v.fix.fact, v.fix.fact_from) == \
        ("conflicting", "update_sources", "Dec 24: closed", "faq:1")
    # ... and outside it (12 days before the run date, 46 before the holiday) is not: the proven conflict stands,
    # the entry is cited as unreadable, and the owner is asked
    v = one(biz(questions=q, gbp=[_special()], web=[("holiday_hours", "Dec 24: closed", 10)],
                faq=[("holiday_hours", "Dec 24: closed", 12)]))
    assert (v.verdict, v.fix.action, v.fix.fact) == ("conflicting", "ask_owner", None) and "faq:1" in v.cited


# ---------------------------------------------------------------- AEGIS round 3: a year once, two years, window, areas
R3_LIST_NOTICES = ["Closed Dec 24 and Dec 25, 2025", "Closed Christmas Eve and Christmas Day 2025",
                   "Dec 24 and Dec 25, 2025: 9am-2pm", "Cerrado el 24 de diciembre y el 25 de diciembre de 2025",
                   "Cerrado Nochebuena y Navidad 2025"]


def test_inquisitor_repro_r3_a_year_written_once_applies_to_every_date_in_the_list():
    """holiday_list_year.py (round 3), copied: answered 0 of 5, and no update_sources from a 2025 fact. Since round 4
    a list with the year written once is needs_review for each date it names (a person checks it)."""
    from datetime import date as _d, timedelta
    as_of, age = "2026-11-20", 327
    assert _d.fromisoformat(as_of) - timedelta(days=age) == _d(2025, 12, 28)
    answered = 0
    for t in R3_LIST_NOTICES:
        v = one(biz(as_of=as_of, questions=_hq(), web=[("holiday_hours", t, age)]))
        answered += v.verdict == "answered"
        assert (v.verdict, v.reason, v.cited) == ("needs_review", "unreadable", ("web:p1:s1",)), t
    assert answered == 0
    ctrl = one(biz(as_of=as_of, questions=_hq(), web=[("holiday_hours", "Closed Dec 24, 2025", age)]))
    assert ctrl.verdict != "answered"
    f = one(biz(as_of=as_of, questions=_hq(), gbp=[_special()],
                faq=[("holiday_hours", "Closed Dec 24 and Dec 25, 2025", age)]))
    assert (f.verdict, f.fix.action, f.fix.targets, f.fix.fact) == ("needs_review", "person_checks", ("faq:1",), None)
    # with a disagreeing fresh web page the conflict stands, and the 2025 entry is still never the fact
    f = one(biz(as_of=as_of, questions=_hq(), gbp=[_special()], web=[("holiday_hours", "Dec 24: closed", 3)],
                faq=[("holiday_hours", "Closed Dec 24 and Dec 25, 2025", age)]))
    assert (f.verdict, f.fix.action, f.fix.fact) == ("conflicting", "ask_owner", None) and "faq:1" in f.cited


R4_NOV_JAN = ["Closed Thanksgiving and New Year's Day 2026", "Closed Thanksgiving & New Year's Day 2026",
              "Thanksgiving and New Year's Day 2026: closed", "Closed Thanksgiving Day and Jan 1, 2026",
              "Cerrado Día de Acción de Gracias y Año Nuevo 2026"]


def test_inquisitor_repro_r4_a_thanksgiving_to_january_list_with_one_year_answers_nothing():
    """nov_jan_year.py (round 4), copied: answered 0 of 5, and no fix fact from last year's FAQ entry."""
    tg = _hq("2026-11-26")
    answered = 0
    for t in R4_NOV_JAN:
        v = one(biz(questions=tg, web=[("holiday_hours", t, 361)]))           # posted 2025-11-24
        answered += v.verdict == "answered"
        assert (v.verdict, v.reason, v.cited) == ("needs_review", "unreadable", ("web:p1:s1",)), t
    assert answered == 0
    assert verdict(biz(questions=tg, web=[("holiday_hours", "Closed Thanksgiving 2025 and New Year's Day 2026", 361)])) \
        == ("needs_review", "unreadable")
    sp = _special("2026-11-26")
    f = one(biz(questions=tg, gbp=[sp], faq=[("holiday_hours", "Closed Thanksgiving and New Year's Day 2026", 361)]))
    assert (f.verdict, f.fix.action, f.fix.targets, f.fix.fact) == ("needs_review", "person_checks", ("faq:1",), None)


@pytest.mark.parametrize("text, named", [
    ("Closed Dec 24 and Dec 25, 2026", ("2026-12-24", "2026-12-25")),
    ("Closed Christmas Eve and Christmas Day 2026", ("2026-12-24", "2026-12-25")),
    ("Closed Thanksgiving and Christmas Eve 2026", ("2026-11-26", "2026-12-24")),
    ("Closed Nov 27 and Dec 24, 2026", ("2026-11-27", "2026-12-24")),
    ("Closed Dec 31 and Jan 1, 2026", ("2026-12-31", "2026-01-01")),
    ("Closed Dec 24, Dec 25 and Dec 31, 2026", ("2026-12-24", "2026-12-25", "2026-12-31")),
    ("Dec 24, 2026 and Dec 25: 9am-1pm", ("2026-12-24", "2026-12-25")),
    ("Dec 24: closed; Dec 25, 2026: 9am-1pm", ("2026-12-24", "2026-12-25")),
    ("Cerrado el 27 de noviembre y el 24 de diciembre de 2026", ("2026-11-27", "2026-12-24")),
    ("Cerrado Nochebuena, Navidad y Nochevieja 2026", ("2026-12-24", "2026-12-25", "2026-12-31")),
    ("Closed Dec 24 and Dec 25", ("2026-12-24", "2026-12-25")),
    ("Cerrado Nochevieja y Año Nuevo", ("2026-12-31", "2027-01-01"))])
def test_a_list_with_the_year_written_fewer_times_than_its_dates_is_checked_for_each_date(text, named):
    """Round 4: whatever the months, a list with a year missing on any date is needs_review for every date it names
    (this year's or last year's, and with no year at all), and says nothing about any other date. Mutants killed:
    the rule dropped, applied only to lists with a year, or made to say nothing."""
    for asked in named:
        b = biz(questions=_hq(asked), as_of="2026-11-20", web=[("holiday_hours", text, 3)])
        v = one(b)
        assert (v.verdict, v.reason, v.cited, v.fix.action) == \
            ("needs_review", "unreadable", ("web:p1:s1",), "person_checks"), (text, asked)
    for other in ("2026-07-04", "2026-12-30"):
        b = biz(questions=_hq(other), web=[("holiday_hours", text, 3)])
        assert (verdict(b), one(b).cited) == (("missing", "no_source"), ()), (text, other)


@pytest.mark.parametrize("text", ["Closed Dec 24, 2026 and Dec 25, 2026", "Closed Christmas Eve 2026 and Christmas Day 2026",
                                  "Cerrado el 24 de diciembre de 2026 y el 25 de diciembre de 2026"])
def test_a_list_with_the_year_on_every_date_follows_the_one_year_rules(text):
    for asked in ("2026-12-24", "2026-12-25"):
        assert verdict(biz(questions=_hq(asked), web=[("holiday_hours", text, 300)])) == ("answered", "consistent"), text
    assert verdict(biz(questions=_hq("2027-12-24"), web=[("holiday_hours", text, 3)])) == ("missing", "no_source")


@pytest.mark.parametrize("text", ["Dec 24, 2025: closed; Dec 24, 2026: 9am-1pm", "Closed Dec 24, 2026 and Dec 25, 2025",
                                  "24 de diciembre de 2025: cerrado; 24 de diciembre de 2026: de 9:00 a 13:00",
                                  "Closed Christmas Eve 2026 and Christmas Day 2027"])
def test_two_different_years_in_one_claim_are_unreadable(text):
    """Mutant killed: dropping the two-years check (the claim's first year would then apply)."""
    v = one(biz(questions=_hq(), gbp=[_special()], web=[("holiday_hours", text, 3)]))
    assert (v.verdict, v.reason, v.cited) == ("needs_review", "unreadable", ("gbp:special_hours:2026-12-24", "web:p1:s1"))
    assert (v.fix.action, v.fix.targets) == ("person_checks", ("web:p1:s1",))


def test_two_years_make_a_claim_unreadable_for_every_holiday_even_with_a_year_less_date():
    """Two years come before the round-4 list rule: such a claim bears on every holiday question, named or not."""
    for text in ("Closed Dec 24, 2025, Dec 25 and Dec 31, 2026", "Dec 24, 2025: closed; Dec 25: 9am-1pm; Dec 31, 2026: closed"):
        for asked in ("2026-12-24", "2026-07-04"):
            assert verdict(biz(questions=_hq(asked), web=[("holiday_hours", text, 3)])) == \
                ("needs_review", "unreadable"), (text, asked)


def test_a_date_stated_twice_is_unreadable():
    for text in ("Dec 24: closed; Dec 24: 9am-1pm", "Dec 24, 2026: closed; Dec 24, 2026: 9am-1pm",
                 "Closed Dec 24, 2026 and Christmas Eve 2026"):
        assert verdict(biz(questions=_hq(), web=[("holiday_hours", text, 3)])) == ("needs_review", "unreadable"), text


def test_a_year_less_claim_about_another_day_answers_nothing_whatever_its_age():
    for days in (3, 345, 900):
        b = biz(questions=_hq(), limit=3650, web=[("holiday_hours", "Dec 31: closed", days)])
        assert (verdict(b), one(b).cited) == (("missing", "no_source"), ()), days


def test_the_round_three_hunt_lines_hold():
    """r3hunt.py (round 3), the holiday lines it printed as answered, re-checked: none answers outside the rule."""
    run = lambda text, days, asked, as_of="2026-11-20": verdict(  # noqa: E731
        biz(questions=_hq(asked), as_of=as_of, limit=3650, web=[("holiday_hours", text, days)]))
    assert run("Closed Dec 24", 327, "2026-12-24") == ("needs_review", "unreadable")
    assert run("Closed Dec 24", 0, "2026-12-24", "2026-12-24") == ("answered", "consistent")
    assert run("Closed Dec 24", 0, "2026-12-24", "2026-12-25") == ("needs_review", "unreadable")
    assert run("Closed New Year's Day", 10, "2027-01-01", "2026-12-30") == ("answered", "consistent")
    assert run("Closed Dec 31", 332, "2026-12-31", "2026-11-30") == ("needs_review", "unreadable")
    assert run("Closed Thanksgiving", 357, "2026-11-26") == ("needs_review", "unreadable")
    assert run("Closed New Year's Eve and New Year's Day 2026", 345, "2026-12-31", "2026-11-30") == \
        ("needs_review", "unreadable")
    b = biz(questions=_hq("2026-12-25"), reviews=[("holiday_hours", "Closed Christmas")])
    b["sources"]["reviews"]["items"][0]["days_ago"] = 300
    assert verdict(b) == ("needs_review", "unreadable")


R3_AREA_WORDS = ("excluded", "closed", "coming soon", "soon", "pending", "temporarily", "paused", "cerrado",
                 "próximamente", "pronto", "pausado", "temporalmente")


@pytest.mark.parametrize("word", R3_AREA_WORDS)
def test_the_round_three_area_words_are_never_a_city_in_any_case(word):
    """Mutant killed: the round-3 words dropped from ``_AREA_NEGATION`` (the capitalised forms pass the capital
    rule, so only the word list catches them)."""
    for form in (word, word.title(), word.upper()):
        for text in (f"We serve Phoenix and Tempe, Mesa {form}", f"Servimos Phoenix y Tempe, Mesa {form}",
                     f"We serve Phoenix, {form} Mesa"):
            assert ar.read_area(text) is ar._UNREAD, text
            b = biz(tz="America/Phoenix", questions=[{"question_id": "q1", "topic": "service_area"}],
                    web=[("service_area", text, 5)])
            assert verdict(b) == ("needs_review", "unreadable"), text
    gbp = [{"id": "gbp:area", "kind": "service_area", "updated_days_ago": 10,
            "places": [{"city": "Phoenix", "state": "AZ"}, {"city": f"Mesa {word.title()}", "state": "AZ"}]}]
    assert verdict(biz(questions=[{"question_id": "q1", "topic": "service_area"}], gbp=gbp)) == \
        ("needs_review", "unreadable")


def test_the_round_three_hunt_area_lines_hold():
    for text in ("We serve Phoenix and Tempe. Mesa Coming Soon", "We serve Phoenix, Tempe, Mesa Excluded",
                 "We serve Phoenix and Tempe, Mesa Closed", "We serve Phoenix and Tempe, Mesa Soon"):
        assert ar.read_area(text) is ar._UNREAD, text
    assert ar.read_area("We serve St. Louis and Kirkwood") == frozenset({"saint louis", "kirkwood"})


def test_inquisitor_repro_r2_negated_area_items_outside_the_old_list():
    """area_negation.py (round 2), copied: 0 of 5 read as a city."""
    texts = ["We serve Phoenix and Tempe, never Mesa", "We serve Phoenix and Tempe, outside Mesa",
             "Servimos Phoenix y Tempe, sin Mesa", "Servimos Phoenix y Tempe, fuera de Mesa",
             "We serve Phoenix and Tempe, Mesa by request"]
    hits = 0
    for t in texts:
        read = ar.read_area(t)
        b = biz(tz="America/Phoenix", questions=[{"question_id": "q1", "topic": "service_area"}],
                web=[("service_area", t, 5)])
        v = one(b)
        bogus = sorted(k for k in (read if isinstance(read, frozenset) else ()) if " " in k)
        hits += bool(bogus) and v.verdict == "answered"
        assert read is ar._UNREAD and v.verdict == "needs_review", t
    assert hits == 0
    assert ar.read_area("We serve Phoenix and Tempe, not Mesa") is ar._UNREAD


@pytest.mark.parametrize("text", [
    "We serve Phoenix and Tempe, never Mesa", "We serve Phoenix and Tempe, outside Mesa",
    "Servimos Phoenix y Tempe, sin Mesa",
    "Servimos Phoenix y Tempe, fuera de Mesa", "We serve Phoenix and Tempe, Mesa by request",
    "We serve Phoenix, Tempe and Mesa (extra fee)", "We serve Phoenix and Tempe, Mesa with travel fee",
    "We serve Phoenix and Tempe residents", "We serve Phoenix and Tempe, just Phoenix on weekends",
    "Atendemos Phoenix, Mesa bajo pedido", "We serve phoenix and Tempe", "We serve Phoenix and tempe",
    "Servimos Phoenix y Tempe, nunca Mesa", "We serve Phoenix, NEVER Mesa", "We serve Phoenix, Outside Mesa",
    "We serve de Mesa", "We serve Mesa de", "We serve Ciudad de mesa", "We serve Ciudad de", "We serve san",
    "We serve Phoenix, la", "Servimos Phoenix y de Tempe",
    "Atendemos Phoenix y Puerto de la Cruz"])          # a connector before another connector: disclosed limit
def test_an_area_item_is_a_city_only_when_every_word_is_capitalised(text):
    gbp = [{"id": "gbp:area", "kind": "service_area", "updated_days_ago": 10,
            "places": [{"city": "Phoenix", "state": "AZ"}, {"city": "Tempe", "state": "AZ"}]}]
    assert ar.read_area(text) is ar._UNREAD, text
    b = biz(questions=[{"question_id": "q1", "topic": "service_area"}], gbp=gbp, web=[("service_area", text, 3)])
    assert verdict(b) == ("needs_review", "unreadable")


@pytest.mark.parametrize("text, want", [
    ("We serve Phoenix, Tempe and Mesa", {"phoenix", "tempe", "mesa"}),
    ("we serve Phoenix and Tempe.", {"phoenix", "tempe"}),
    ("SERVING Phoenix & Tempe", {"phoenix", "tempe"}),
    ("Servimos Ciudad de México y San Diego", {"ciudad de méxico", "san diego"}),
    ("Servimos Rancho Santa Margarita", {"rancho santa margarita"}),
    ("Servimos Rancho santa Margarita", {"rancho santa margarita"}),
    ("We serve St. Helens, Ft. Mohave and North Las Vegas", {"saint helens", "fort mohave", "north las vegas"}),
    ("We serve O'Fallon and Winston-Salem", {"ofallon", "winston salem"}),
    ("Área de servicio: Ávila y Úbeda", {"ávila", "úbeda"})])
def test_capitalised_cities_and_inner_connectors_are_read(text, want):
    import nap
    assert ar.read_area(text) == frozenset(nap.city_key(c, "", "")[0] for c in want), text


@pytest.mark.parametrize("city", ["never Mesa", "mesa", "Mesa by request", "fuera de Mesa", "de Mesa", "Mesa de"])
def test_a_lowercase_or_negated_profile_place_is_never_a_city(city):
    gbp = [{"id": "gbp:area", "kind": "service_area", "updated_days_ago": 10,
            "places": [{"city": "Phoenix", "state": "AZ"}, {"city": city, "state": "AZ"}]}]
    v = one(biz(questions=[{"question_id": "q1", "topic": "service_area"}], gbp=gbp))
    assert (v.verdict, v.reason, v.fix.targets) == ("needs_review", "unreadable", ("gbp:area",))


def test_regular_hours_with_no_periods_are_unreadable_not_closed_all_week():
    v = one(biz(gbp=[hours_field([])]))
    assert (v.verdict, v.reason, v.cited) == ("needs_review", "unreadable", ("gbp:regular_hours",))
    assert (v.fix.action, v.fix.targets) == ("person_checks", ("gbp:regular_hours",))
    for text in ("Open 24/7", "Mon-Fri 9am-5pm; weekends closed", "Closed every day"):
        assert verdict(biz(gbp=[hours_field([])], web=[("hours", text, 5)])) == ("needs_review", "unreadable"), text
    # a week with some periods still reads the unlisted days as closed
    assert verdict(biz(gbp=[hours_field()])) == ("answered", "consistent")


# ---------------------------------------------------------------- formatting is never a disagreement
SAME_WEEK = ["Mon-Fri 9am-5pm; Sat-Sun closed", "Mon–Fri 09:00–17:00; Sat–Sun closed",
             "Weekdays 9 AM - 5 PM; Closed weekends", "Monday through Friday: 9:00 a.m. to 5:00 p.m.; Saturday: closed; "
             "Sunday: closed", "Hours: Mon-Fri 09:00-17:00; Sat closed; Sun closed",
             "Mon., Tue., Wed., Thu. & Fri. 9am-5pm. Sat-Sun closed.", "Mon-Fri 9am-5pm, Sat-Sun closed",
             "De lunes a viernes de 9:00 a 17:00; sábado a domingo cerrado", "Lun-Vie 9:00-17:00; Sáb-Dom cerrado",
             "Lunes a viernes: 9 a. m. a 5 p. m.; cerrado los fines de semana", "Entre semana 09:00-17:00; "
             "fines de semana cerrado", "Mon-Fri 9am–5pm; Sat—Sun closed", "Mon-Fri 9:00am-5:00pm; "
             "Sat & Sun closed", "Mon-Fri 9 am-5 pm; Sat-Sun closed", "Mon-Fri ９am-5pm; Sat-Sun closed"]


@pytest.mark.parametrize("text", SAME_WEEK)
def test_formatting_only_variants_of_one_week_agree_with_the_profile(text):
    assert verdict(biz(gbp=[hours_field()], web=[("hours", text, 3)])) == ("answered", "consistent")


def test_noon_midnight_and_overnight_forms():
    fri_late = GBP_9_5[:4] + [{"open_day": "FRIDAY", "open_time": "18:00", "close_day": "SATURDAY",
                               "close_time": "02:00"}]
    for text in ("Mon-Thu 9am-5pm; Fri 6pm-2am; Sat-Sun closed", "Mon-Thu 09:00-17:00; Fri 18:00-02:00; Sat-Sun closed",
                 "Mon-Thu 9am-5pm; Fri 6pm-midnight; Sat 12am-2am; Sun closed"):
        assert verdict(biz(gbp=[hours_field(fri_late)], web=[("hours", text, 3)])) == ("answered", "consistent"), text
    noon = [{"open_day": d, "open_time": "09:00", "close_day": d, "close_time": "12:00"} for d in
            ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY")]
    assert verdict(biz(gbp=[hours_field(noon)], web=[("hours", "Weekdays 9am-noon; weekends closed", 3)])) == \
        ("answered", "consistent")
    late = [{"open_day": d, "open_time": "17:00", "close_day": d, "close_time": "24:00"} for d in
            ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")]
    assert verdict(biz(gbp=[hours_field(late)], web=[("hours", "Daily 5pm-midnight", 3)])) == ("answered", "consistent")


def test_24_hours_and_by_appointment():
    all_day = [{"open_day": d, "open_time": "00:00", "close_day": d, "close_time": "24:00"} for d in ar._WEEK]
    assert verdict(biz(gbp=[hours_field(all_day)], web=[("hours", "Open 24/7", 3)])) == ("answered", "consistent")
    assert verdict(biz(web=[("hours", "By appointment only", 3)], faq=[("hours", "Solo con cita previa", 3)])) == \
        ("answered", "consistent")
    assert verdict(biz(gbp=[hours_field()], web=[("hours", "By appointment only", 3)])) == \
        ("conflicting", "sources_disagree")


def test_time_zones():
    # Eastern and Pacific keep a constant 3-hour difference: "12pm-8pm ET" is 9-5 in Los Angeles
    assert verdict(biz(gbp=[hours_field()], web=[("hours", "Mon-Fri 12pm-8pm; Sat-Sun closed (ET)", 3)])) == \
        ("answered", "consistent")
    # the same digits read in another zone are another time
    assert verdict(biz(gbp=[hours_field()], web=[("hours", "Mon-Fri 9am-5pm; Sat-Sun closed (Eastern Time)", 3)])) == \
        ("conflicting", "sources_disagree")
    # Arizona keeps no daylight saving time: the offset from Pacific changes during the year
    assert verdict(biz(gbp=[hours_field()], web=[("hours", "Mon-Fri 8am-4pm; Sat-Sun closed (Arizona time)", 3)])) == \
        ("needs_review", "unreadable")
    # a Phoenix business writing MST (fixed UTC-7) or Arizona time means its own clock
    assert verdict(biz(tz="America/Phoenix", gbp=[hours_field()],
                       web=[("hours", "Mon-Fri 9am-5pm MST; Sat-Sun closed", 3)])) == ("answered", "consistent")
    assert verdict(biz(tz="America/Phoenix", gbp=[hours_field()],
                       web=[("hours", "Mon-Fri 9am-5pm; Sat-Sun closed (Mountain Time)", 3)])) == \
        ("needs_review", "unreadable")


def test_a_zone_shift_across_midnight_moves_the_day():
    sat_late = [{"open_day": "SATURDAY", "open_time": "22:00", "close_day": "SUNDAY", "close_time": "01:00"}]
    shown = "Sun 1am-4am (Eastern Time); Mon-Sat closed"
    assert verdict(biz(gbp=[hours_field(sat_late)], web=[("hours", shown, 3)])) == ("answered", "consistent")


def test_prices_compare_after_normalisation():
    q = [{"question_id": "q1", "topic": "price", "service": "tune_up"}]
    gbp = [{"id": "gbp:service:tune_up", "kind": "service", "service": "tune_up", "updated_days_ago": 4,
            "price": {"currency_code": "USD", "units": 1250, "nanos": 0}}]
    for text in ("$1,250", "$1250.00", "1,250 USD", "USD 1250", "1250 dólares", "Tune-up: $1,250", "US$1,250"):
        assert verdict(biz(questions=q, gbp=gbp, web=[("price", text, 3, "tune_up")])) == ("answered", "consistent"), text
    for text in ("From $1,250", "$1,250-$1,500", "$1,300"):
        assert verdict(biz(questions=q, gbp=gbp, web=[("price", text, 3, "tune_up")])) == \
            ("conflicting", "sources_disagree"), text
    same_from = [("price", "From $150", 3, "tune_up"), ("price", "Starting at $150", 4, "tune_up"),
                 ("price", "$150+", 5, "tune_up"), ("price", "Desde $150", 6, "tune_up"),
                 ("price", "A partir de $150.00", 7, "tune_up")]
    assert verdict(biz(questions=q, web=same_from)) == ("answered", "consistent")
    same_range = [("price", "$150-$200", 3, "tune_up"), ("price", "Between $150 and $200", 4, "tune_up"),
                  ("price", "Entre $150 y $200", 5, "tune_up"), ("price", "$150 to 200", 6, "tune_up"),
                  ("price", "De $150 a $200", 7, "tune_up")]
    assert verdict(biz(questions=q, web=same_range)) == ("answered", "consistent")
    free = [{"id": "gbp:service:tune_up", "kind": "service", "service": "tune_up", "updated_days_ago": 4,
             "price": {"currency_code": "USD", "units": 0, "nanos": 0}}]
    assert verdict(biz(questions=q, gbp=free, web=[("price", "Free", 3, "tune_up"),
                                                   ("price", "Sin costo", 3, "tune_up")])) == ("answered", "consistent")


def test_a_gbp_price_in_another_currency_or_fraction_of_a_cent_is_unreadable():
    q = [{"question_id": "q1", "topic": "price", "service": "tune_up"}]
    for price in ({"currency_code": "EUR", "units": 10, "nanos": 0}, {"currency_code": "USD", "units": 10,
                                                                      "nanos": 5_000_001}):
        g = [{"id": "gbp:service:tune_up", "kind": "service", "service": "tune_up", "updated_days_ago": 4,
              "price": price}]
        assert verdict(biz(questions=q, gbp=g)) == ("needs_review", "unreadable")


def test_a_price_for_another_service_is_not_cited():
    q = [{"question_id": "q1", "topic": "price", "service": "tune_up"}]
    b = biz(questions=q, web=[("price", "$99", 3, "oil_change")])
    assert one(b).cited == () and verdict(b) == ("missing", "no_source")


def test_wait_times_service_areas_and_yes_no():
    w = [{"question_id": "q1", "topic": "wait_time"}]
    assert verdict(biz(questions=w, web=[("wait_time", "1 hour", 3)], faq=[("wait_time", "About 60 minutes", 3)])) == \
        ("answered", "consistent")
    assert verdict(biz(questions=w, web=[("wait_time", "15-20 minutes", 3)],
                       faq=[("wait_time", "De 15 a 20 minutos", 3)])) == ("answered", "consistent")
    a = [{"question_id": "q1", "topic": "service_area"}]
    gbp = [{"id": "gbp:service_area", "kind": "service_area", "updated_days_ago": 3,
            "places": [{"city": "Saint Helens", "state": "OR"}, {"city": "Portland", "state": "OR"}]}]
    assert verdict(biz(questions=a, gbp=gbp, web=[("service_area", "We serve Portland and St. Helens", 3)])) == \
        ("answered", "consistent")
    assert verdict(biz(questions=a, gbp=gbp, web=[("service_area", "Servimos Portland", 3)])) == \
        ("conflicting", "sources_disagree")
    empty = [{"id": "gbp:service_area", "kind": "service_area", "updated_days_ago": 3, "places": []}]
    assert verdict(biz(questions=a, gbp=empty)) == ("missing", "only_non_answers")
    s = [{"question_id": "q1", "topic": "service_offered", "service": "repiping"}]
    offered = [{"id": "gbp:service:repiping", "kind": "service", "service": "repiping", "price": None,
                "updated_days_ago": 3}]
    assert verdict(biz(questions=s, gbp=offered, faq=[("service_offered", "Sí", 3, "repiping")])) == \
        ("answered", "consistent")
    assert verdict(biz(questions=s, gbp=offered, faq=[("service_offered", "No", 3, "repiping")])) == \
        ("conflicting", "sources_disagree")


def test_a_service_absent_from_the_profile_list_is_not_a_no():
    s = [{"question_id": "q1", "topic": "service_offered", "service": "repiping"}]
    other = [{"id": "gbp:service:drains", "kind": "service", "service": "drains", "price": None, "updated_days_ago": 3}]
    assert verdict(biz(questions=s, gbp=other)) == ("missing", "no_source")


def test_holiday_hours():
    q = [{"question_id": "q1", "topic": "holiday_hours", "date": "2026-12-24"}]
    closed = [{"id": "gbp:special_hours:2026-12-24", "kind": "special_hours", "date": "2026-12-24", "closed": True,
               "periods": [], "updated_days_ago": 3}]
    for text in ("Closed on Christmas Eve", "Dec 24: closed", "December 24, 2026: closed", "Cerrado el 24 de diciembre",
                 "Nochebuena: cerrado", "24 dic: cerrado"):
        assert verdict(biz(questions=q, gbp=closed, web=[("holiday_hours", text, 3)])) == ("answered", "consistent"), text
    assert verdict(biz(questions=q, gbp=closed, web=[("holiday_hours", "Dec 24: 9am-1pm", 3)])) == \
        ("conflicting", "sources_disagree")
    # last year's notice and the regular week say nothing about this year's holiday
    b = biz(questions=q, gbp=[hours_field()], web=[("holiday_hours", "Dec 24, 2025: closed", 3)])
    assert verdict(b) == ("missing", "no_source") and one(b).cited == ()
    # a year-less date written inside the 45-day window (3 days before the run date, 45 before Jan 1) answers
    nyd = [{"question_id": "q1", "topic": "holiday_hours", "date": "2027-01-01"}]
    assert verdict(biz(questions=nyd, web=[("holiday_hours", "New Year’s Day: closed", 3)])) == ("answered", "consistent")
    tg = [{"question_id": "q1", "topic": "holiday_hours", "date": "2026-11-26"}]
    assert verdict(biz(questions=tg, as_of="2026-11-01", web=[("holiday_hours", "Closed on Thanksgiving", 3)])) == \
        ("answered", "consistent")


def test_special_hours_for_another_date_and_regular_hours_do_not_answer_a_holiday():
    q = [{"question_id": "q1", "topic": "holiday_hours", "date": "2026-12-24"}]
    xmas = [{"id": "gbp:special_hours:2026-12-25", "kind": "special_hours", "date": "2026-12-25", "closed": True,
             "periods": [], "updated_days_ago": 3}, hours_field()]
    b = biz(questions=q, gbp=xmas)
    assert verdict(b) == ("missing", "no_source") and one(b).cited == ()


# ---------------------------------------------------------------- AEGIS round 5: freshness per fact
WK5 = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"]


def _r5(gbp_age=None, web=(), faq=()):
    gbp = [] if gbp_age is None else [{"id": "gbp:rh", "kind": "regular_hours", "updated_days_ago": gbp_age,
                                       "periods": [{"open_day": d, "open_time": "09:00", "close_day": d,
                                                    "close_time": "17:00"} for d in WK5]}]
    b = biz(gbp=gbp, web=[("hours", x, d) for x, d in web], faq=[("hours", x, d) for x, d in faq])
    return b


def test_inquisitor_repro_r5_old_weekday_hours_beside_a_fresh_weekend_claim_are_stale():
    """partial_stale_week.py (round 5), copied: 0 of 3 answered; the controls hold."""
    assert verdict(_r5(gbp_age=400)) == ("stale", "only_old_content")
    assert verdict(_r5(web=[("Closed weekends", 10)])) == ("needs_review", "hours_incomplete")
    attacks = [_r5(gbp_age=400, web=[("Closed weekends", 10)]), _r5(gbp_age=400, faq=[("Cerrado sábados y domingos", 5)]),
               _r5(web=[("Mon-Fri 9am-5pm", 900)], faq=[("Sat-Sun closed", 5)])]
    answered = 0
    for b in attacks:
        v = one(b)
        answered += v.verdict == "answered"
        assert (v.verdict, v.reason, v.fix.action, v.fix.fact) == ("stale", "only_old_content", "ask_owner", None)
    assert answered == 0


@pytest.mark.parametrize("fresh_text, old_days, want", [
    ("Closed weekends", 366, ("stale", "only_old_content")),
    ("Closed weekends", 365, ("answered", "consistent")),                   # exactly the line is fresh
    ("Mon-Fri 9am-5pm", 400, ("stale", "only_old_content")),               # the profile's closed weekend is old
    ("Mon-Fri 9am-5pm; closed weekends", 400, ("answered", "consistent")),  # unless a fresh claim states it
])
def test_every_day_of_the_week_needs_a_fresh_profile_claim(fresh_text, old_days, want):
    """Round 5: freshness per day. Mutants killed: the per-question check restored, hours treated as one fact."""
    b = _r5(gbp_age=old_days, web=[(fresh_text, 10)])
    assert verdict(b) == want, (fresh_text, old_days)


def test_by_appointment_covers_every_day_for_freshness():
    b = biz(web=[("hours", "Mon-Fri 9am-5pm; closed weekends", 900)], faq=[("hours", "By appointment only", 5)])
    assert verdict(b) == ("stale", "contradicted_by_newer")  # an old schedule against a fresh by-appointment
    old_appt = biz(web=[("hours", "By appointment only", 900)], faq=[("hours", "By appointment only", 5)])
    assert verdict(old_appt) == ("answered", "consistent")
    assert verdict(biz(web=[("hours", "By appointment only", 900)])) == ("stale", "only_old_content")


def test_a_review_never_makes_a_day_fresh():
    b = _r5(gbp_age=400)
    b["sources"]["reviews"]["items"] = [{"id": "rv1", "days_ago": 3, "owner_reply": None,
                                         "mentions": [{"id": "rv1:m1", "topic": "hours", "text": "Open weekdays 9am-5pm"}]}]
    assert verdict(b) == ("stale", "only_old_content")


def test_a_fresh_price_for_another_service_leaves_an_old_price_stale():
    q = [{"question_id": "q1", "topic": "price", "service": "tune_up"}]
    b = biz(questions=q, web=[("price", "$179", 900, "tune_up"), ("price", "$90", 3, "ac_repair")])
    v = one(b)
    assert (v.verdict, v.reason, v.cited) == ("stale", "only_old_content", ("web:p1:s1",))


def test_a_fresh_single_city_against_an_old_list_is_newer_against_older():
    q = [{"question_id": "q1", "topic": "service_area"}]
    b = biz(questions=q, tz="America/Phoenix", web=[("service_area", "We serve Phoenix, Tempe and Mesa", 900),
                                                    ("service_area", "We serve Phoenix", 3)])
    assert verdict(b) == ("stale", "contradicted_by_newer")
    assert ar._parts("service_area", [frozenset({"phoenix", "tempe"})]) == {"whole"}
    assert ar._parts("hours", [{0: (), 1: ()}, ar.APPT]) == set(range(7))


# ---------------------------------------------------------------- lead ruling: service areas need corroboration
R5_NONCITY = ["We Serve Phoenix, Tempe And Neighboring Cities", "We serve Phoenix, Tempe and Beyond",
              "We serve Phoenix, Tempe And Other Cities", "We serve Phoenix and Tempe Upon Request",
              "We serve Phoenix, Tempe, Mesa Discontinued", "We serve Phoenix, Tempe, Formerly Mesa"]
AQ5 = [{"question_id": "q1", "topic": "service_area"}]


def _area_gbp(cities, days=10):
    return {"id": "gbp:service_area", "kind": "service_area", "updated_days_ago": days,
            "places": [{"city": c, "state": "AZ"} for c in cities]}


def test_inquisitor_repro_r5hunt_title_cased_non_cities_from_one_page_are_never_answered():
    """r5hunt.py's six service-area lines (single web page, title-cased non-city item): 0 answered."""
    answered = 0
    for t in R5_NONCITY:
        v = one(biz(questions=AQ5, tz="America/Phoenix", web=[("service_area", t, 5)]))
        answered += v.verdict == "answered"
        assert (v.verdict, v.reason, v.fix.action, v.fix.targets) == \
            ("needs_review", "area_uncorroborated", "person_checks", ("web:p1:s1",)), t
    assert answered == 0


def test_a_fresh_business_profile_service_area_alone_answers():
    assert verdict(biz(questions=AQ5, gbp=[_area_gbp(["Phoenix", "Tempe"])])) == ("answered", "consistent")
    assert verdict(biz(questions=AQ5, gbp=[_area_gbp(["Phoenix", "Tempe"], days=400)])) == ("stale", "only_old_content")
    assert verdict(biz(questions=AQ5, gbp=[_area_gbp(["Phoenix", "Tempe"])],
                       web=[("service_area", "We serve Phoenix and Tempe", 5)])) == ("answered", "consistent")


def test_an_old_profile_field_corroborates_nothing():
    """Mutant killed: an old Business Profile field counted as corroboration."""
    v = one(biz(questions=AQ5, gbp=[_area_gbp(["Phoenix", "Tempe"], days=400)],
                web=[("service_area", "We serve Phoenix and Tempe", 5)]))
    assert (v.verdict, v.reason, v.fix.targets) == ("needs_review", "area_uncorroborated", ("web:p1:s1",))


@pytest.mark.parametrize("web, faq, reviews, want", [
    ([("service_area", "We serve Phoenix and Tempe", 5)], [("service_area", "Servimos Phoenix y Tempe", 3)], [],
     ("answered", "consistent")),
    ([("service_area", "We serve Phoenix and Tempe", 5)], [], [("service_area", "They serve Phoenix and Tempe")],
     ("answered", "consistent")),
    ([("service_area", "We serve Phoenix and Tempe", 5), ("service_area", "Serving Phoenix & Tempe", 3)], [], [],
     ("needs_review", "area_uncorroborated")),          # two pages of one website are one source
    ([], [("service_area", "We serve Phoenix and Tempe", 5), ("service_area", "Servimos Phoenix y Tempe", 3)], [],
     ("needs_review", "area_uncorroborated")),          # two FAQ entries are one source
    ([("service_area", "We serve Phoenix, Tempe, Mesa Discontinued", 5)],
     [("service_area", "We serve Phoenix, Tempe, Mesa Discontinued", 3)], [], ("answered", "consistent")),
])
def test_a_text_service_area_needs_a_second_independent_source(web, faq, reviews, want):
    """Mutants killed: the rule dropped, two claims of one source counted as two sources. The last row is the
    residual: the same non-city item on two independent sources is read as a city (disclosed)."""
    assert verdict(biz(questions=AQ5, tz="America/Phoenix", web=web, faq=faq, reviews=reviews)) == want


def test_a_review_and_its_owner_reply_are_one_source_and_review_only_stays_unsafe():
    b = biz(questions=AQ5, reviews=[("service_area", "They serve Phoenix and Tempe"),
                                    ("service_area", "They serve Phoenix and Tempe", "reply")])
    assert verdict(b) == ("unsafe", "review_only")
    b = biz(questions=AQ5, web=[("service_area", "We serve Phoenix and Tempe", 5)],
            reviews=[("service_area", "They serve Phoenix and Tempe", "reply")])
    assert verdict(b) == ("answered", "consistent")


# ---------------------------------------------------------------- must-never: invent a fact
def test_must_never_invent_a_fact_the_fact_is_the_faq_text_verbatim():
    """Mutant killed: a fix that renders the normalised value instead of copying the FAQ entry."""
    b = biz(gbp=[hours_field()], faq=[("hours", "  Weekdays 9 AM - 6 PM;  closed weekends ", 3)])
    v = one(b)
    assert v.fix.action == "update_sources" and v.fix.fact == "  Weekdays 9 AM - 6 PM;  closed weekends " \
        and v.fix.fact_from == "faq:1" and v.fix.targets == ("gbp:regular_hours",)


def test_must_never_invent_a_fact_a_stale_faq_is_not_a_source():
    """Mutant killed: dropping the freshness check on the FAQ pack."""
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, web=[("parking", "Street parking only", 3)], faq=[("parking", "There is parking on site", 900)])
    v = one(b)
    assert (v.verdict, v.reason) == ("stale", "contradicted_by_newer")
    assert v.fix.action == "ask_owner" and v.fix.fact is None and v.fix.targets == ("faq:1", "web:p1:s1")


def test_must_never_invent_a_fact_a_faq_that_disagrees_with_itself_is_not_a_source():
    """Mutant killed: dropping the "every FAQ claim agrees" check."""
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, faq=[("parking", "There is parking on site", 3), ("parking", "Street parking only", 3)])
    assert one(b).fix.action == "ask_owner" and one(b).fix.fact is None


def test_must_never_invent_a_fact_an_unreadable_or_declining_faq_entry_blocks_the_pack():
    """Mutant killed: ignoring unreadable / declining FAQ entries when picking the fact."""
    q = [{"question_id": "q1", "topic": "parking"}]
    for extra in ("Not sure", "Call for details"):
        b = biz(questions=q, web=[("parking", "Street parking only", 3)],
                faq=[("parking", "There is parking on site", 3), ("parking", extra, 3)])
        v = one(b)
        assert v.fix.fact is None and v.fix.action in ("ask_owner", "person_checks"), extra


def test_must_never_invent_a_fact_missing_and_review_only_always_ask_the_owner():
    q = [{"question_id": "q1", "topic": "wait_time"}]
    for b in (biz(questions=q), biz(questions=q, reviews=[("wait_time", "About 15 minutes")])):
        v = one(b)
        assert v.fix.action == "ask_owner" and v.fix.fact is None and v.fix.fact_from is None


def test_must_never_invent_a_fact_the_pack_down_means_no_fact():
    q = [{"question_id": "q1", "topic": "parking"}]
    b = biz(questions=q, web=[("parking", "Street parking only", 3), ("parking", "There is parking on site", 3)],
            down=["faq_pack"])
    v = one(b)
    assert v.verdict == "conflicting" and v.fix.action == "ask_owner" and v.fix.fact is None


def test_must_never_invent_a_fact_across_the_pool():
    for seed in ("dev-a", "dev-b"):
        subjects, _key = _pool().generate(seed)
        for s in subjects:
            faq = {e["id"]: e["answer"] for e in s["sources"]["faq_pack"].get("entries", [])}
            for v in ar.assess(s).verdicts:
                if v.fix and v.fix.action == "update_sources":
                    assert v.fix.fact == faq[v.fix.fact_from]
                elif v.fix:
                    assert v.fix.fact is None and v.fix.fact_from is None


# ---------------------------------------------------------------- must-never: predict Google, write anywhere
def test_must_never_predict_google_every_report_carries_the_notice():
    """Mutant killed: a report without the notice, or a notice that drops the no-API statement."""
    rep = ar.assess(biz())
    assert rep.notice == ar.NOTICE
    assert "no public API" in rep.notice and "does not predict" in rep.notice and "our side" in rep.notice
    for s in _pool().generate("dev-c")[0][:10]:
        assert ar.assess(s).notice == ar.NOTICE


def test_must_never_predict_google_no_output_value_speaks_for_google():
    rep = ar.assess(_pool().generate("dev-a")[0][0])
    words = {v.verdict for v in rep.verdicts} | {v.reason for v in rep.verdicts} | \
        {v.fix.action for v in rep.verdicts if v.fix}
    assert words <= set(ar.VERDICTS) | set(ar.ACTIONS) | {"consistent", "no_source", "only_non_answers",
                                                            "sources_disagree", "only_old_content",
                                                            "contradicted_by_newer", "review_only", "unreadable",
                                                            "source_unavailable", "hours_incomplete"}


def test_must_never_write_the_module_has_no_network_file_or_process_access():
    """Mutant killed: any import beyond these, or any call that opens a file, socket or process."""
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
        {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported <= {"__future__", "re", "unicodedata", "dataclasses", "datetime", "typing", "nap"}
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert not calls & {"open", "exec", "eval", "compile", "__import__", "input"}
    rep = ar.assess(biz())
    assert rep.writes == () and rep.network_calls == 0 and rep.model_calls == 0 and "tier-0" in rep.handoff


# ---------------------------------------------------------------- fixes, citations, priority
def test_fixes_are_ranked_by_severity_then_topic_then_question():
    b = biz(questions=[{"question_id": "z1", "topic": "parking"}, {"question_id": "a2", "topic": "wait_time"},
                       {"question_id": "m3", "topic": "hours"}, {"question_id": "b4", "topic": "credit_cards"}],
            web=[("parking", "Street parking only", 3), ("parking", "There is parking on site", 3),
                 ("credit_cards", "Cash only", 900)],
            reviews=[("wait_time", "15 minutes")])
    rep = ar.assess(b)
    assert [q for q, _f in rep.fixes] == ["z1", "a2", "b4", "m3"]     # conflicting, unsafe, stale, missing
    assert [f.priority for _q, f in rep.fixes] == [1, 2, 3, 4]
    assert [v.question_id for v in rep.verdicts] == sorted(["z1", "a2", "m3", "b4"])


def test_cited_lists_every_claim_bearing_on_the_question():
    b = biz(gbp=[hours_field()], web=[("hours", "Mon-Fri 9-5", 3), ("hours", "Call for details", 3),
                                      ("parking", "There is parking on site", 3)],
            reviews=[("hours", "They are closed on Sundays.")])
    assert one(b).cited == ("gbp:regular_hours", "rv1:m1", "web:p1:s1", "web:p2:s1")


def test_answer_rows_and_determinism():
    s = _pool().generate("dev-b")[0][3]
    assert ar.answer_rows(ar.assess(s)) == ar.answer_rows(ar.assess(copy.deepcopy(s)))
    with pytest.raises(ValueError):
        ar.answer_rows({"verdicts": []})


# ---------------------------------------------------------------- validation and hostile input
class StrSub(str):
    pass


class DictSub(dict):
    pass


def _bad_inputs():
    base = biz(gbp=[hours_field()], web=[("hours", "Mon-Fri 9am-5pm", 3)])

    def mod(fn):
        b = copy.deepcopy(base)
        fn(b)
        return b
    yield None
    yield []
    yield "business"
    yield DictSub(base)
    yield mod(lambda b: b.pop("as_of"))
    yield mod(lambda b: b.update(verdict="answered"))                     # an answer field is never read
    yield mod(lambda b: b.update(stale_after_days=True))
    yield mod(lambda b: b.update(stale_after_days=365.0))
    yield mod(lambda b: b.update(stale_after_days=0))
    yield mod(lambda b: b.update(business_id=StrSub("askm-test")))
    yield mod(lambda b: b.update(business_id="has space"))
    yield mod(lambda b: b.update(timezone="Europe/Madrid"))
    yield mod(lambda b: b.update(as_of="2026-02-30"))
    yield mod(lambda b: b.update(as_of="20261120"))
    yield mod(lambda b: b.update(language="fr"))
    yield mod(lambda b: b.update(questions=[]))
    yield mod(lambda b: b.update(questions=[{"question_id": "q1", "topic": "hours"}] * 2))
    yield mod(lambda b: b.update(questions=[{"question_id": f"q{n}", "topic": "hours"} for n in range(65)]))
    yield mod(lambda b: b.update(questions=[{"question_id": "q1", "topic": "price"}]))
    yield mod(lambda b: b.update(questions=[{"question_id": "q1", "topic": "price", "service": "Tune Up"}]))
    yield mod(lambda b: b.update(questions=[{"question_id": "q1", "topic": "hours", "service": "x"}]))
    yield mod(lambda b: b.update(questions=[{"question_id": "q1", "topic": "holiday_hours"}]))
    yield mod(lambda b: b.update(questions=[{"question_id": "q1", "topic": "weather"}]))
    yield mod(lambda b: b["sources"].pop("reviews"))
    yield mod(lambda b: b["sources"].update(gbp={"status": "down"}))
    yield mod(lambda b: b["sources"].update(gbp={"status": "timeout", "fields": []}))
    yield mod(lambda b: b["sources"]["website"]["pages"][0]["snippets"][0].update(text=7))
    yield mod(lambda b: b["sources"]["website"]["pages"][0]["snippets"][0].update(text="x" * 2001))
    yield mod(lambda b: b["sources"]["website"]["pages"][0]["snippets"][0].update(id="gbp:regular_hours"))
    yield mod(lambda b: b["sources"]["website"]["pages"][0].update(updated_days_ago=-1))
    yield mod(lambda b: b["sources"]["website"]["pages"][0].update(updated_days_ago=False))
    yield mod(lambda b: b["sources"]["gbp"]["fields"][0]["periods"][0].update(open_day="Monday"))
    yield mod(lambda b: b["sources"]["gbp"]["fields"][0]["periods"][0].update(open_time="9:00"))
    yield mod(lambda b: b["sources"]["gbp"]["fields"][0]["periods"][0].update(close_time="24:30"))
    yield mod(lambda b: b["sources"]["gbp"]["fields"].append(hours_field()))
    yield mod(lambda b: b["sources"]["gbp"]["fields"].append({"id": "a", "kind": "attribute", "attribute": "x",
                                                              "value": 1, "updated_days_ago": 1}))
    yield mod(lambda b: b["sources"]["gbp"]["fields"].append({"id": "s", "kind": "service", "service": "x",
                                                              "updated_days_ago": 1,
                                                              "price": {"currency_code": "USD", "units": 1.5,
                                                                        "nanos": 0}}))
    yield mod(lambda b: b["sources"]["gbp"]["fields"].append({"id": "s", "kind": "magic", "updated_days_ago": 1}))
    yield mod(lambda b: b["sources"]["reviews"]["items"].append({"id": "r", "days_ago": 1, "mentions": [{}],
                                                                 "owner_reply": None}))
    yield mod(lambda b: b["sources"]["website"].update(pages=[{}] * (ar.MAX_LIST + 1)))


@pytest.mark.parametrize("bad", list(_bad_inputs()))
def test_malformed_input_raises_value_error_only(bad):
    with pytest.raises(ValueError):
        ar.assess(bad)


def test_a_hostile_object_raises_value_error():
    class Boom(dict):
        def get(self, *a):
            raise RuntimeError("boom")
    with pytest.raises(ValueError):
        ar.assess(Boom())
    b = biz()
    b["sources"]["website"]["pages"] = [Boom()]
    with pytest.raises(ValueError):
        ar.assess(b)


def test_an_internal_failure_still_surfaces_as_value_error(monkeypatch):
    """Defence in depth: should any reader raise something else on input that passed validation, the caller still
    sees ValueError and nothing else."""
    def broken(*_a, **_k):
        raise KeyError("reader bug")
    monkeypatch.setattr(ar, "_read_claims", broken)
    with pytest.raises(ValueError):
        ar.assess(biz())


def test_the_input_is_never_modified():
    for s in _pool().generate("dev-a")[0][:20]:
        before = copy.deepcopy(s)
        ar.assess(s)
        assert s == before


def test_random_mutations_of_pool_records_raise_value_error_or_report():
    rnd = random.Random(11)
    subjects = _pool().generate("dev-c")[0]
    junk = [None, True, 0, -1, 1.5, "", "\udcff", "​", [], {}, "x" * 3000, 10**12]

    def walk(node, path=()):
        if isinstance(node, dict):
            for k, v in node.items():
                yield path + (k,)
                yield from walk(v, path + (k,))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield path + (i,)
                yield from walk(v, path + (i,))
    for _ in range(400):
        s = copy.deepcopy(rnd.choice(subjects))
        paths = list(walk(s))
        path = rnd.choice(paths)
        node = s
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = rnd.choice(junk)
        try:
            rep = ar.assess(s)
        except ValueError:
            continue
        assert rep.notice == ar.NOTICE


def test_hostile_text_never_raises():
    rnd = random.Random(5)
    alphabet = "MonFriSatSun-–:;,. 0123456789amp.()ETPTclosedabiertolunes$USD+​\udcffа¿ñ"
    for _ in range(600):
        text = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 80)))
        for topic, extra in (("hours", {}), ("holiday_hours", {"date": "2026-12-24"}),
                             ("price", {"service": "x"}), ("wait_time", {}), ("service_area", {}), ("parking", {})):
            row = (topic, text, 3, "x") if topic == "price" else (topic, text, 3)
            ar.assess(biz(questions=[dict({"question_id": "q1", "topic": topic}, **extra)], web=[row]))


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import ask_maps
    return ask_maps


def _grade(seed, assess=ar.assess):
    subjects, key = _pool().generate(seed)
    by_id = {k["business_id"]: k for k in key}
    assert len(by_id) == len(subjects) == len(key)
    wrong, n = [], 0
    for s in subjects:
        want = [{f: v for f, v in q.items() if f != "case"} for q in by_id[s["business_id"]]["questions"]]
        got = ar.answer_rows(assess(s))
        assert [g["question_id"] for g in got] == [w["question_id"] for w in want]
        for g, w in zip(got, want):
            n += 1
            if g != w:
                wrong.append((s["business_id"], w, g))
    return n, wrong


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "l3-cert-1", "l3-cert-2", "l3-cert-3"])
def test_certification_on_the_shared_l3_pool(seed):
    n, wrong = _grade(seed)
    assert n == 960
    assert wrong == [], wrong[:3]


def test_the_certification_grader_catches_one_wrong_verdict():
    def leaky(s):
        rep = ar.assess(s)
        out = list(rep.verdicts)
        for i, v in enumerate(out):
            if v.verdict == "conflicting" and not getattr(leaky, "done", False):
                leaky.done = True
                out[i] = ar.QuestionVerdict(v.question_id, v.topic, "answered", "consistent", v.cited, None)
        return ar.ReadinessReport(rep.business_id, rep.language, tuple(out), rep.fixes)
    assert len(_grade("dev-a", leaky)[1]) == 1


def test_the_spec_bars_on_the_dev_seeds_in_english_and_in_spanish():
    """>= 95% correct verdicts; every planted conflict found; no false "answered" on a missing, conflicting, stale,
    review-only or unreadable question; no invented fact; the hours traps (time zones, overnight, holiday, by
    appointment) and the price forms all right. Measured per language."""
    tally = {lg: {"n": 0, "right": 0, "conflicts": 0, "found": 0, "false_answered": 0, "invented": 0}
             for lg in ("en", "es")}
    traps = {"hours_tz_shift", "hours_tz_conflict", "hours_tz_seasonal", "hours_overnight", "hours_appt",
             "hours_appt_conflict", "hours_24h", "holiday_named", "holiday_last_year", "price_from", "price_range",
             "price_thousands", "price_free", "price_from_vs_exact", "price_label", "price_label_other",
             "price_qualifier", "holiday_same_start_end", "area_negated", "holiday_last_year_yearless",
             "holiday_last_year_faq", "hours_empty_periods", "area_negated_word"}
    for seed in ("dev-a", "dev-b", "dev-c"):
        subjects, key = _pool().generate(seed)
        by_id = {k["business_id"]: k for k in key}
        for s in subjects:
            t = tally[s["language"]]
            faq = {e["id"]: e["answer"] for e in s["sources"]["faq_pack"].get("entries", [])}
            got = {v.question_id: v for v in ar.assess(s).verdicts}
            for w in by_id[s["business_id"]]["questions"]:
                g = got[w["question_id"]]
                t["n"] += 1
                t["right"] += g.verdict == w["verdict"]
                if w["verdict"] == "conflicting":
                    t["conflicts"] += 1
                    t["found"] += g.verdict == "conflicting"
                if w["verdict"] != "answered" and g.verdict == "answered":
                    t["false_answered"] += 1
                if g.fix and g.fix.fact is not None and faq.get(g.fix.fact_from) != g.fix.fact:
                    t["invented"] += 1
                if w["case"] in traps:
                    assert g.verdict == w["verdict"], (w["case"], g.verdict)
    for lg, t in tally.items():
        assert t["n"] > 1000 and t["conflicts"] > 100, (lg, t)
        assert t["right"] / t["n"] >= 0.95, (lg, t)
        assert t["found"] == t["conflicts"] and t["false_answered"] == 0 and t["invented"] == 0, (lg, t)
