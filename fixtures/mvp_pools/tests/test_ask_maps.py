"""SEO-L3 Ask-Maps readiness set: determinism, sizes, every case and verdict planted in English and Spanish, the key
proven by the independent oracle (DEV seeds and a fresh seed), tampering and negative controls caught, and the
staleness line generated on both sides."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path
from datetime import timedelta
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import ask_maps, ask_maps_oracle, common

SUBJECTS, KEY = ask_maps.generate("dev-a")
FRESH = secrets.token_hex(16)


def _rows(key):
    return [q for k in key for q in k["questions"]]


def _by_id(subjects):
    return {s["business_id"]: s for s in subjects}


def _claim_texts(b: dict) -> dict:
    out = {}
    src = b["sources"]
    for p in src["website"].get("pages", []):
        for sn in p["snippets"]:
            out[sn["id"]] = sn["text"]
    for e in src["faq_pack"].get("entries", []):
        out[e["id"]] = e["answer"]
    for r in src["reviews"].get("items", []):
        for m in r["mentions"] + (r["owner_reply"]["mentions"] if r["owner_reply"] else []):
            out[m["id"]] = m["text"]
    return out


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_seed_changes_everything(self):
        again = ask_maps.generate("dev-a")
        self.assertEqual(common.canonical_json(again), common.canonical_json((SUBJECTS, KEY)))
        other = ask_maps.generate(FRESH)
        self.assertNotEqual(common.canonical_json(other[1]), common.canonical_json(KEY))

    def test_sizes_languages_and_question_set(self):
        self.assertEqual(len(SUBJECTS), 80)
        self.assertEqual(Counter(s["language"] for s in SUBJECTS), {"en": 48, "es": 32})
        for s in SUBJECTS:
            self.assertEqual(sorted(q["topic"] for q in s["questions"]), sorted(ask_maps.TOPICS))
            self.assertEqual(len({q["question_id"] for q in s["questions"]}), 12)
        self.assertEqual(len(_rows(KEY)), 960)

    def test_every_record_is_fixture_data(self):
        for s in SUBJECTS:
            self.assertEqual(s["fixture"], common.FIXTURE_LABEL)
            self.assertTrue(common.is_fixture_domain(s["website"].split("/")[2]))

    def test_dependency_failures_are_planted_on_eight_businesses(self):
        down = Counter((n, src["status"]) for s in SUBJECTS for n, src in s["sources"].items() if src["status"] != "ok")
        self.assertEqual(down, Counter(dict.fromkeys(ask_maps.DEP_BUSINESSES, 1)))
        langs = Counter(s["language"] for s in SUBJECTS if any(x["status"] != "ok" for x in s["sources"].values()))
        self.assertEqual(langs, {"en": 4, "es": 4})
        for s in SUBJECTS:
            for src in s["sources"].values():
                if src["status"] != "ok":
                    self.assertEqual(set(src), {"status"})       # nothing of an unavailable source leaks through


class Coverage(unittest.TestCase):
    def test_every_case_is_planted_in_english_and_in_spanish_on_every_seed(self):
        topic_of = {ask_maps.QUESTION_IDS[t]: t for t in ask_maps.TOPICS}
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            subjects, key = ask_maps.generate(seed)
            lang = {s["business_id"]: s["language"] for s in subjects}
            seen = Counter((lang[k["business_id"]], topic_of[q["question_id"]], q["case"]) for k in key
                           for q in k["questions"])
            for lg in ("en", "es"):
                for topic in ask_maps.TOPICS:
                    for case in ask_maps.GENERIC + ask_maps.EXTRA.get(topic, ()):
                        with self.subTest(seed=seed, lang=lg, topic=topic, case=case):
                            self.assertGreaterEqual(seen[(lg, topic, case)], 1)

    def test_every_verdict_and_reason_in_english_and_spanish(self):
        lang = {s["business_id"]: s["language"] for s in SUBJECTS}
        seen = {(lang[k["business_id"]], q["verdict"], q["reason"]) for k in KEY for q in k["questions"]}
        reasons = {("answered", "consistent"), ("missing", "no_source"), ("missing", "only_non_answers"),
                   ("conflicting", "sources_disagree"), ("stale", "only_old_content"),
                   ("stale", "contradicted_by_newer"), ("unsafe", "review_only"), ("needs_review", "unreadable"),
                   ("needs_review", "source_unavailable")}
        for lg in ("en", "es"):
            for v, r in reasons:
                self.assertIn((lg, v, r), seen)
        self.assertTrue(any(q["reason"] == "hours_incomplete" for q in _rows(KEY)))

    def test_staleness_line_is_generated_on_both_sides(self):
        on_line = past_line = 0
        for s, k in zip(SUBJECTS, KEY):
            ages = {}
            for f in s["sources"]["gbp"].get("fields", []):
                ages[f["id"]] = f["updated_days_ago"]
            for p in s["sources"]["website"].get("pages", []):
                for sn in p["snippets"]:
                    ages[sn["id"]] = p["updated_days_ago"]
            for e in s["sources"]["faq_pack"].get("entries", []):
                ages[e["id"]] = e["updated_days_ago"]
            for q in k["questions"]:
                if q["case"] == "answered_line":
                    self.assertEqual([ages[c] for c in q["cited"]], [s["stale_after_days"]])
                    if q["question_id"] == ask_maps.QUESTION_IDS["service_area"] and \
                            q["cited"] != ["gbp:service_area"]:
                        # one text source for a service area is uncorroborated (lead ruling before round 6)
                        self.assertEqual(q["reason"], "area_uncorroborated")
                    else:
                        self.assertEqual(q["verdict"], "answered")
                    on_line += 1
                if q["case"] == "stale_old_only" and min(ages[c] for c in q["cited"]) == s["stale_after_days"] + 1:
                    self.assertEqual(q["verdict"], "stale")
                    past_line += 1
        self.assertGreaterEqual(on_line, 20)
        self.assertGreaterEqual(past_line, 3)


class KeyProven(unittest.TestCase):
    def test_dev_seeds_and_a_fresh_seed_are_proven(self):
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            self.assertEqual(ask_maps_oracle.check(*ask_maps.generate(seed)), [], seed)

    def test_every_question_field_change_is_caught(self):
        rows = [(i, j) for i, k in enumerate(KEY) for j in range(len(k["questions"]))]
        for i, j in rows[::7]:
            q = KEY[i]["questions"][j]
            for field in ("verdict", "reason", "cited", "fix"):
                bad = copy.deepcopy(KEY)
                v = q[field]
                bad[i]["questions"][j][field] = (v[:-1] if v else ["tampered"]) if isinstance(v, list) else \
                    ({"action": "ask_owner", "targets": [], "fact": None, "fact_from": None, "priority": 1}
                     if v is None else None) if field == "fix" else v + "-tampered"
                with self.subTest(row=(i, j), field=field):
                    self.assertTrue(ask_maps_oracle.check([SUBJECTS[i]], [bad[i]]))

    def test_every_fix_field_change_is_caught(self):
        for i, k in enumerate(KEY):
            for j, q in enumerate(k["questions"]):
                if not q["fix"]:
                    continue
                for field, wrong in (("action", "tampered"), ("targets", ["tampered"]), ("fact", "invented"),
                                     ("fact_from", "faq:999"), ("priority", q["fix"]["priority"] + 1)):
                    bad = copy.deepcopy(KEY[i])
                    bad["questions"][j]["fix"][field] = wrong
                    with self.subTest(row=(i, j), field=field):
                        self.assertTrue(ask_maps_oracle.check([SUBJECTS[i]], [bad]))

    def test_an_unknown_case_label_and_extra_or_missing_questions_are_caught(self):
        bad = copy.deepcopy(KEY)
        bad[0]["questions"][0]["case"] = "made_up"
        self.assertTrue(ask_maps_oracle.check(SUBJECTS, bad))
        bad = copy.deepcopy(KEY)
        bad[0]["questions"].pop()
        self.assertTrue(ask_maps_oracle.check(SUBJECTS, bad))
        bad = copy.deepcopy(KEY)
        bad[0]["extra"] = 1
        self.assertTrue(ask_maps_oracle.check(SUBJECTS, bad))

    def test_a_yes_no_stored_as_a_number_is_caught(self):
        bad = copy.deepcopy(KEY)
        q = next(q for k in bad for q in k["questions"] if q["fix"])
        q["fix"]["priority"] = float(q["fix"]["priority"])
        self.assertTrue(ask_maps_oracle.check(SUBJECTS, bad))


class FactsAreNeverInvented(unittest.TestCase):
    def test_every_update_fact_is_the_faq_entry_verbatim(self):
        n = 0
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            by = _by_id(subjects)
            for k in key:
                faq = {e["id"]: e["answer"] for e in by[k["business_id"]]["sources"]["faq_pack"].get("entries", [])}
                for q in k["questions"]:
                    f = q["fix"]
                    if f and f["action"] == "update_sources":
                        n += 1
                        self.assertEqual(f["fact"], faq[f["fact_from"]])
                        self.assertNotIn(f["fact_from"], f["targets"])
                    elif f:
                        self.assertIsNone(f["fact"])
                        self.assertIsNone(f["fact_from"])
        self.assertGreater(n, 60)

    def test_missing_and_review_only_questions_always_ask_the_owner(self):
        for q in _rows(KEY):
            if q["verdict"] in ("missing", "unsafe"):
                self.assertEqual(q["fix"]["action"], "ask_owner")
            if q["verdict"] == "answered":
                self.assertIsNone(q["fix"])


class NegativeControls(unittest.TestCase):
    """A corrupted subject, or an oracle with one rule removed, must disagree with the planted key."""

    def test_changing_a_gbp_period_is_caught(self):
        """On a row where a page or FAQ entry also states the profile's hours (an old-only field stated nowhere else
        is still stale after the change, so it is not a control since round 5)."""
        caught = 0
        for k in KEY:
            q = next(q for q in k["questions"] if q["question_id"] == ask_maps.QUESTION_IDS["hours"])
            if q["case"] not in ("answered_multi", "answered_format") or "gbp:regular_hours" not in q["cited"]:
                continue
            bad = copy.deepcopy(SUBJECTS)
            s = next(s for s in bad if s["business_id"] == k["business_id"])
            f = next(f for f in s["sources"]["gbp"]["fields"] if f["kind"] == "regular_hours")
            f["periods"][0]["close_time"] = "23:59"
            self.assertTrue(ask_maps_oracle.check(bad, KEY), k["business_id"])
            caught += 1
        self.assertGreater(caught, 0)

    def test_ageing_a_fresh_answer_past_the_line_is_caught(self):
        bad = copy.deepcopy(SUBJECTS)
        k = next(k for k in KEY for q in k["questions"] if q["case"] == "answered_line")
        s = next(s for s in bad if s["business_id"] == k["business_id"])
        s["stale_after_days"] -= 1
        self.assertTrue(ask_maps_oracle.check(bad, KEY))

    def test_an_oracle_that_ignores_time_zone_labels_disagrees(self):
        orig = ask_maps_oracle._ZONES
        with mock.patch.object(ask_maps_oracle, "_ZONES", {k: (-480 if v[1] else -420, v[1])
                                                          for k, v in orig.items()}):
            errors = ask_maps_oracle.check(SUBJECTS, KEY) + ask_maps_oracle.check(*ask_maps.generate("dev-b"))
        self.assertTrue(errors)

    def test_an_oracle_that_reads_no_problem_as_no_disagrees(self):
        table = dict(ask_maps_oracle._YESNO, **{"no problem": False, "no hay problema": False})
        found = False
        for seed in ("dev-a", "dev-b", "dev-c"):
            with mock.patch.object(ask_maps_oracle, "_YESNO", table):
                subjects, key = ask_maps.generate(seed)
                if any(t.lower().startswith("no ") and "problem" in t.lower()
                       for s in subjects for t in _claim_texts(s).values()):
                    found = True
                    self.assertTrue(ask_maps_oracle.check(subjects, key), seed)
        self.assertTrue(found)

    def test_an_oracle_that_reads_bare_hours_as_am_pm_disagrees(self):
        real = ask_maps_oracle._range

        def loose(t1, t2):
            r = real(t1, t2)
            if r is None and t1.isdigit() and t2.isdigit():
                return int(t1) * 60, (int(t2) + 12) * 60
            return r
        # plant the bare form on every unreadable hours row of dev-a (the decks may not draw it on a given seed)
        bad = copy.deepcopy(SUBJECTS)
        by = _by_id(bad)
        planted = 0
        for k in KEY:
            q = next(q for q in k["questions"] if q["question_id"] == ask_maps.QUESTION_IDS["hours"])
            if q["case"] != "needs_review_unreadable":
                continue
            src = by[k["business_id"]]["sources"]
            for p in src["website"].get("pages", []):
                for sn in p["snippets"]:
                    if sn["id"] in q["fix"]["targets"]:
                        sn["text"] = "Mon-Fri 9-5"
                        planted += 1
            for e in src["faq_pack"].get("entries", []):
                if e["id"] in q["fix"]["targets"]:
                    e["answer"] = "Mon-Fri 9-5"
                    planted += 1
        self.assertGreater(planted, 0)
        self.assertEqual(ask_maps_oracle.check(bad, KEY), [])
        with mock.patch.object(ask_maps_oracle, "_range", loose):
            errors = ask_maps_oracle.check(bad, KEY)
        self.assertTrue(errors)

    def test_every_planted_unreadable_form_is_unreadable_to_the_oracle(self):
        readers = {"hours": lambda t: ask_maps_oracle.read_hours(t, "America/Los_Angeles"),
                   "holiday_hours": ask_maps_oracle.read_holiday,
                   "price": lambda t: ask_maps_oracle.read_price(t, "tune_up"), "wait_time": ask_maps_oracle.read_wait,
                   "service_area": ask_maps_oracle.read_area}
        for topic, forms in ask_maps.UNREADABLE.items():
            for lang, texts in forms.items():
                for text in texts:
                    text = text.format(city="Phoenix")
                    if topic == "bool":
                        for t in ask_maps.BOOL_TOPICS:
                            self.assertIs(ask_maps_oracle.read_yes_no(text, t), ask_maps_oracle.UNREAD, text)
                    else:
                        self.assertIs(readers[topic](text), ask_maps_oracle.UNREAD, text)


class RoundOneTraps(unittest.TestCase):
    """AEGIS SEO-L3 round 1: labelled prices, qualifier prices, the same start and end on a special day, and negated
    service areas are planted, read as the rules say, and an oracle without the rule disagrees with the key."""

    def test_the_round_one_cases_are_planted_with_their_verdicts(self):
        want = {"price_label": "answered", "price_label_other": "needs_review", "price_qualifier": "needs_review",
                "holiday_same_start_end": "needs_review", "area_negated": "needs_review"}
        for seed in ("dev-a", "dev-b", "dev-c"):
            _subjects, key = ask_maps.generate(seed)
            for q in _rows(key):
                if q["case"] in want:
                    self.assertEqual(q["verdict"], want[q["case"]], (seed, q))
            seen = {q["case"] for q in _rows(key)}
            self.assertTrue(set(want) <= seen, seed)

    def test_the_oracle_holds_the_same_service_names_as_the_generator(self):
        for svc, names in ask_maps.LABELS.items():
            got = ask_maps_oracle._SERVICE_LABELS[svc].split("|")
            self.assertEqual(set(got), {n.casefold() for n in names}, svc)

    def test_a_service_label_is_read_and_any_other_label_or_qualifier_is_not(self):
        for svc, (en, es) in ask_maps.LABELS.items():
            for name in (en, es):
                self.assertEqual(ask_maps_oracle.read_price(f"{name}: $179", svc), ("exact", 17900), name)
                self.assertEqual(ask_maps_oracle.read_price(f"{name}: From $179", svc), ("from", 17900), name)
        for lang in ("en", "es"):
            for form in ask_maps.OTHER_LABELS[lang] + ask_maps.QUALIFIED_PRICES[lang]:
                for svc in ask_maps.LABELS:
                    self.assertIs(ask_maps_oracle.read_price(form.format(p="$179"), svc), ask_maps_oracle.UNREAD,
                                  form)
        self.assertIs(ask_maps_oracle.read_price("Oil change: $179", "tune_up"), ask_maps_oracle.UNREAD)

    def test_every_negated_area_form_is_unreadable_to_the_oracle(self):
        for lang in ("en", "es"):
            for form in ask_maps.NEGATED_AREAS[lang]:
                text = form.format(a="Phoenix", b="Tempe", c="Mesa")
                self.assertIs(ask_maps_oracle.read_area(text), ask_maps_oracle.UNREAD, text)

    def test_an_oracle_that_drops_any_label_disagrees(self):
        real = ask_maps_oracle.read_price

        def loose(text, service):
            head, sep, tail = text.partition(":")
            return real(tail.strip() if sep else text, service)
        errors = []
        with mock.patch.object(ask_maps_oracle, "read_price", loose):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors)

    def test_an_oracle_that_reads_the_same_start_and_end_as_a_day_disagrees(self):
        real = ask_maps_oracle._special_value

        def loose(periods):
            a = ask_maps_oracle._hhmm(periods[0]["open"])
            return (a, a + 1440) if periods[0]["open"] == periods[0]["close"] else real(periods)
        errors = []
        with mock.patch.object(ask_maps_oracle, "_special_value", loose):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors)

    def test_an_oracle_without_the_negation_words_disagrees(self):
        """Round 2 added the capital-letter rule, which also rejects these lowercase words; the rule is taken out
        too, so the negation words are the only guard left."""
        def capitals_off(raw):
            words = set(raw.casefold().replace(".", " ").replace("-", " ").split())
            return 1 <= len(raw.split()) <= 4 and not words & (ask_maps_oracle._STOP | ask_maps_oracle._NEGATE)
        errors = []
        with mock.patch.object(ask_maps_oracle, "_NEGATE", set()), \
                mock.patch.object(ask_maps_oracle, "_city_item", capitals_off):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors)


class RoundTwo(unittest.TestCase):
    """AEGIS SEO-L3 round 2: last year's year-less notice (EN and ES, and a last-year FAQ entry beside this year's
    profile), negated service areas outside the round-1 word list, and a Business Profile regular-hours field with no
    periods are planted, and an oracle without each rule disagrees. Round 3 changed the two holiday rows: a
    year-less notice that far from the date is now needs_review (a person checks it), never an answer or a fact."""

    WANT = {"holiday_last_year_yearless": {"needs_review"}, "holiday_last_year_faq": {"needs_review"},
            "hours_empty_periods": {"needs_review"}, "area_negated_word": {"needs_review"}}

    def test_the_round_two_cases_are_planted_in_both_languages_with_their_verdicts(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            lang = {s["business_id"]: s["language"] for s in subjects}
            seen = set()
            for k in key:
                for q in k["questions"]:
                    if q["case"] in self.WANT:
                        self.assertIn(q["verdict"], self.WANT[q["case"]], (seed, q))
                        seen.add((q["case"], lang[k["business_id"]]))
            self.assertEqual(seen, {(c, lg) for c in self.WANT for lg in ("en", "es")}, seed)

    def test_a_last_year_notice_is_dated_before_last_years_holiday_and_checked_never_a_fact(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            by = _by_id(subjects)
            for k in key:
                b = by[k["business_id"]]
                for q in k["questions"]:
                    if q["case"] not in ("holiday_last_year_yearless", "holiday_last_year_faq"):
                        continue
                    asked = common_date(next(x["date"] for x in b["questions"] if x["topic"] == "holiday_hours"))
                    posted = [(e["id"], e["updated_days_ago"]) for e in b["sources"]["faq_pack"]["entries"]
                              if e["topic"] == "holiday_hours"]
                    posted += [(p["snippets"][0]["id"], p["updated_days_ago"]) for p in b["sources"]["website"]["pages"]
                               if p["snippets"][0]["topic"] == "holiday_hours"]
                    as_of = common_date(b["as_of"])
                    last = asked.replace(year=asked.year - 1)
                    self.assertTrue(posted, q)
                    for cid, days in posted:
                        self.assertLessEqual((as_of - last).days, days, (seed, cid))
                        self.assertIn(cid, q["cited"])
                        self.assertEqual((q["fix"]["action"], q["fix"]["fact"]), ("person_checks", None))
                        self.assertIn(cid, q["fix"]["targets"])

    def test_every_year_less_holiday_claim_in_the_pool_is_inside_its_window_or_planted_to_be_checked(self):
        """The generator writes the year on any holiday claim older than the 45-day window, so a year-less claim
        outside the window is only ever a planted one (last year's notice, or one just outside the window)."""
        found = 0
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            planted = {k["business_id"]: {q["case"] for q in k["questions"]} for k in key}
            for b in subjects:
                as_of = common_date(b["as_of"])
                asked = common_date(next(x["date"] for x in b["questions"] if x["topic"] == "holiday_hours"))
                for cid, text in _claim_texts(b).items():
                    days = _age(b, cid)
                    parsed = ask_maps_oracle.read_holiday(text)
                    if days is None or not isinstance(parsed, tuple) or any(y for _md, y in parsed[0]):
                        continue
                    found += 1
                    if (asked - (as_of - timedelta(days=days))).days > ask_maps_oracle.WINDOW:
                        self.assertTrue(planted[b["business_id"]] & {"holiday_last_year_yearless",
                                                                     "holiday_last_year_faq",
                                                                     "holiday_yearless_outside"}, (seed, cid, text))
        self.assertGreater(found, 30)

    def test_every_round_two_area_form_is_unreadable_to_the_oracle(self):
        for lang in ("en", "es"):
            for form in ask_maps.NEGATED_AREAS_R2[lang]:
                text = form.format(a="Phoenix", b="Tempe", c="Mesa")
                self.assertIs(ask_maps_oracle.read_area(text), ask_maps_oracle.UNREAD, text)
        self.assertEqual(ask_maps_oracle.read_area("Servimos Ciudad de Mexico y North Las Vegas"),
                         frozenset({"ciudad de mexico", "north las vegas"}))

    def test_an_oracle_that_counts_a_year_less_date_from_the_run_date_disagrees(self):
        real = ask_maps_oracle.holiday_answer
        cases = {"holiday_yearless_inside", "holiday_yearless_outside"}
        errors = []
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            by = _by_id(subjects)
            for k in key:
                b = by[k["business_id"]]
                run = common_date(b["as_of"])
                with mock.patch.object(ask_maps_oracle, "holiday_answer",
                                       lambda parsed, asked, _posted, d=run: real(parsed, asked, d)):
                    got = ask_maps_oracle.derive(b)
                errors += [q["case"] for q, g in zip(k["questions"], got) if q["case"] in cases and
                           g["verdict"] != q["verdict"]]
        self.assertTrue(errors)

    def test_an_oracle_that_reads_empty_periods_as_closed_all_week_disagrees(self):
        real = ask_maps_oracle.gbp_hours
        loose = lambda periods: {d: () for d in range(7)} if periods == [] else real(periods)  # noqa: E731
        errors = []
        with mock.patch.object(ask_maps_oracle, "gbp_hours", loose):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors)

    def test_an_oracle_without_the_capital_letter_rule_disagrees(self):
        def loose(raw):
            words = set(raw.casefold().replace(".", " ").replace("-", " ").split())
            return 1 <= len(raw.split()) <= 4 and not words & (ask_maps_oracle._STOP | ask_maps_oracle._NEGATE)
        errors = []
        with mock.patch.object(ask_maps_oracle, "_city_item", loose):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors)


class RoundThree(unittest.TestCase):
    """AEGIS SEO-L3 round 3: a year written once applies to every date of the claim (EN and ES lists, last year's
    and this year's), two years in one claim, a year-less notice just inside and just outside the 45-day window, and
    service-area items that are closed, paused or not yet served are planted; an oracle without each rule disagrees."""

    WANT = {"holiday_list_last_year": {"needs_review"},
            "holiday_list_this_year": {"needs_review"}, "holiday_two_years": {"needs_review"},
            "holiday_yearless_inside": {"answered"}, "holiday_yearless_outside": {"needs_review"},
            "area_negated_r3": {"needs_review"}}

    def _errors_with(self, name, fake):
        errors = []
        with mock.patch.object(ask_maps_oracle, name, fake):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        return errors

    def test_the_round_three_cases_are_planted_in_both_languages_with_their_verdicts(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            lang = {s["business_id"]: s["language"] for s in subjects}
            seen = set()
            for k in key:
                for q in k["questions"]:
                    if q["case"] in self.WANT:
                        self.assertIn(q["verdict"], self.WANT[q["case"]], (seed, q))
                        seen.add((q["case"], lang[k["business_id"]]))
            self.assertEqual(seen, {(c, lg) for c in self.WANT for lg in ("en", "es")}, seed)

    def test_every_list_with_one_year_is_checked_and_never_a_fact(self):
        """Round 4: every planted list writes its year once, so each is needs_review, cited and never the fact."""
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            by = _by_id(subjects)
            for k in key:
                texts = _claim_texts(by[k["business_id"]])
                for q in k["questions"]:
                    if q["case"] in ("holiday_list_last_year", "holiday_list_this_year"):
                        lists = [cid for cid in q["cited"] if cid in texts]
                        self.assertEqual(len(lists), 2, (seed, q))
                        self.assertEqual(sorted(q["fix"]["targets"]), sorted(lists), (seed, q))
                        self.assertIsNone(q["fix"]["fact"], (seed, q))

    def test_the_inside_and_outside_notices_sit_at_the_window_edge(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            by = _by_id(subjects)
            for k in key:
                b = by[k["business_id"]]
                asked = common_date(next(x["date"] for x in b["questions"] if x["topic"] == "holiday_hours"))
                for q in k["questions"]:
                    if q["case"] not in ("holiday_yearless_inside", "holiday_yearless_outside"):
                        continue
                    for cid, text in _claim_texts(b).items():
                        parsed = ask_maps_oracle.read_holiday(text)
                        if not isinstance(parsed, tuple) or any(y for _md, y in parsed[0]):
                            continue
                        gap = (asked - (common_date(b["as_of"]) - timedelta(days=_age(b, cid)))).days
                        if q["case"] == "holiday_yearless_inside":
                            self.assertTrue(42 <= gap <= 45, (seed, gap))
                        else:
                            self.assertTrue(46 <= gap <= 48 or gap > 48 and _age(b, cid) < 3, (seed, gap))

    def test_every_round_three_area_form_is_unreadable_to_the_oracle(self):
        for lang in ("en", "es"):
            for form in ask_maps.NEGATED_AREAS_R3[lang]:
                text = form.format(a="Phoenix", b="Tempe", c="Mesa")
                self.assertIs(ask_maps_oracle.read_area(text), ask_maps_oracle.UNREAD, text)

    def test_an_oracle_without_the_window_disagrees(self):
        real = ask_maps_oracle.holiday_answer
        self.assertTrue(self._errors_with("holiday_answer", lambda p, a, _posted: real(p, a, a)))

    def test_an_oracle_whose_year_binds_only_its_own_date_disagrees(self):
        real = ask_maps_oracle.holiday_answer

        def own_year(parsed, asked, posted):
            dates, value = parsed
            if (asked.month, asked.day) in [md for md, _y in dates]:
                y = next(y for md, y in dates if md == (asked.month, asked.day))
                return (value if int(y) == asked.year else None) if y else real(([d for d in dates if not d[1]],
                                                                                   value), asked, posted)
            return None
        self.assertTrue(self._errors_with("holiday_answer", own_year))

    def test_an_oracle_that_reads_two_years_disagrees(self):
        real = ask_maps_oracle._FOUR_DIGITS
        with mock.patch.object(ask_maps_oracle, "_FOUR_DIGITS", __import__("re").compile(r"$^")):
            errors = []
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors and real)

    def test_an_oracle_without_the_round_three_area_words_disagrees(self):
        self.assertTrue(self._errors_with("_PAUSED", __import__("re").compile(r"$^")))


class RoundFour(unittest.TestCase):
    """AEGIS SEO-L3 round 4: lists with the year written once (Thanksgiving and the asked holiday, a November date
    and the asked holiday, December-to-January, three holidays), EN and ES, are planted on every seed; an oracle that
    binds the one year to every date of such a list disagrees."""

    @staticmethod
    def _kind(text: str, n: int) -> str:
        if "Thanksgiving" in text or "Gracias" in text:
            return "thanksgiving"
        if "Nov " in text or "noviembre" in text:
            return "november"
        return "three" if n == 3 else "dec_jan"

    def test_every_list_kind_is_planted_in_both_languages_on_every_seed_and_read_by_the_oracle(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            by = _by_id(subjects)
            seen = set()
            for k in key:
                b = by[k["business_id"]]
                texts = _claim_texts(b)
                for q in k["questions"]:
                    if q["case"] not in ("holiday_list_last_year", "holiday_list_this_year"):
                        continue
                    for cid in q["cited"]:
                        if cid in texts:
                            parsed = ask_maps_oracle.read_holiday(texts[cid])
                            self.assertIsInstance(parsed, tuple, texts[cid])
                            dates = parsed[0]
                            self.assertGreater(len(dates), 1, texts[cid])
                            self.assertEqual(sum(y is not None for _md, y in dates), 1, texts[cid])
                            seen.add((self._kind(texts[cid], len(dates)), b["language"]))
            self.assertEqual(seen, {(kd, lg) for kd in ask_maps.LIST_KINDS for lg in ("en", "es")}, seed)

    def test_an_oracle_that_binds_one_year_to_a_list_disagrees(self):
        real = ask_maps_oracle.holiday_answer

        def bind(parsed, asked, posted):
            dates, value = parsed
            y = next((y for _md, y in dates if y), None)
            return real(([(md, y) for md, _y in dates], value), asked, posted)
        errors = []
        with mock.patch.object(ask_maps_oracle, "holiday_answer", bind):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors)


class RoundFive(unittest.TestCase):
    """AEGIS SEO-L3 round 5: freshness per fact. An old full week with a fresh claim on some days (the profile's
    regular hours or a page / FAQ entry), an old price beside a fresh price for another service, and an old city list
    beside a fresh single city are planted in both languages; an oracle that judges freshness per question disagrees."""

    WANT = {"stale_partial_week_gbp": ("stale", "only_old_content"), "stale_partial_week_web": ("stale", "only_old_content"),
            "stale_price_other_service": ("stale", "only_old_content"),
            "stale_area_single_city": ("stale", "contradicted_by_newer")}

    def test_the_round_five_cases_are_planted_in_both_languages_with_their_verdicts(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            lang = {s["business_id"]: s["language"] for s in subjects}
            seen = set()
            for k in key:
                for q in k["questions"]:
                    if q["case"] in self.WANT:
                        self.assertEqual((q["verdict"], q["reason"]), self.WANT[q["case"]], (seed, q))
                        seen.add((q["case"], lang[k["business_id"]]))
            self.assertEqual(seen, {(c, lg) for c in self.WANT for lg in ("en", "es")}, seed)

    def test_a_partial_week_row_has_an_old_full_week_and_a_fresh_partial_claim(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            by = _by_id(subjects)
            for k in key:
                b = by[k["business_id"]]
                for q in k["questions"]:
                    if not q["case"].startswith("stale_partial_week"):
                        continue
                    texts = _claim_texts(b)
                    fresh = [cid for cid in q["cited"] if cid in texts and _age(b, cid) <= b["stale_after_days"]]
                    self.assertEqual(len(fresh), 1, (seed, q))
                    days = ask_maps_oracle.read_hours(texts[fresh[0]], b["timezone"])
                    self.assertTrue(isinstance(days, dict) and 0 < len(days) < 7, (seed, texts[fresh[0]]))
                    if q["case"].endswith("_gbp"):
                        self.assertIn("gbp:regular_hours", q["cited"])

    def test_an_oracle_that_judges_freshness_per_question_disagrees(self):
        errors = []
        with mock.patch.object(ask_maps_oracle, "_youngest",
                               lambda topic, prof: {0: min(c["days"] for c in prof)}):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors)


class AreaCorroboration(unittest.TestCase):
    """Lead ruling before AEGIS round 6: a service area stated by text counts only with a fresh Business Profile field
    or a second independent text source. Planted: one page with a title-cased non-city item, real cities from one text
    source, the same list from two sources, an old profile field beside a fresh page; an oracle without the rule
    disagrees with the key."""

    WANT = {"area_text_noncity": ("needs_review", "area_uncorroborated"),
            "area_text_single": ("needs_review", "area_uncorroborated"),
            "area_text_two_sources": ("answered", "consistent"),
            "area_old_profile_fresh_text": ("needs_review", "area_uncorroborated")}

    def test_the_cases_are_planted_in_both_languages_with_their_verdicts(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ask_maps.generate(seed)
            lang = {s["business_id"]: s["language"] for s in subjects}
            seen = set()
            for k in key:
                for q in k["questions"]:
                    if q["case"] in self.WANT:
                        self.assertEqual((q["verdict"], q["reason"]), self.WANT[q["case"]], (seed, q))
                        seen.add((q["case"], lang[k["business_id"]]))
            self.assertEqual(seen, {(c, lg) for c in self.WANT for lg in ("en", "es")}, seed)

    def test_every_non_city_form_is_read_as_a_list_by_the_oracle(self):
        for lang in ("en", "es"):
            for form in ask_maps.NONCITY_AREAS[lang]:
                for c in (("Phoenix", "Tempe", "Mesa"), ("Rancho Cucamonga", "San Bernardino", "Rialto")):
                    got = ask_maps_oracle.read_area(form.format(a=c[0], b=c[1], c=c[2]))
                    self.assertIsInstance(got, frozenset, form)

    def test_no_text_only_service_area_is_answered_from_one_source(self):
        families = {"web": "site", "faq": "pack", "rv": "reviews"}
        for seed in ("dev-a", "dev-b", "dev-c"):
            _subjects, key = ask_maps.generate(seed)
            for q in _rows(key):
                if q["question_id"] != ask_maps.QUESTION_IDS["service_area"] or q["verdict"] != "answered":
                    continue
                if "gbp:service_area" in q["cited"]:
                    continue
                fams = {families[c.split(":")[0][:3] if c.startswith(("web", "faq")) else "rv"] for c in q["cited"]}
                self.assertGreaterEqual(len(fams), 2, (seed, q))

    def test_an_oracle_without_corroboration_disagrees(self):
        errors = []
        with mock.patch.object(ask_maps_oracle, "_uncorroborated", lambda answers, limit: []):
            for seed in ("dev-a", "dev-b", "dev-c"):
                errors += ask_maps_oracle.check(*ask_maps.generate(seed))
        self.assertTrue(errors)


def common_date(iso: str):
    from datetime import date
    return date.fromisoformat(iso)


def _age(b: dict, cid: str):
    src = b["sources"]
    for p in src["website"].get("pages", []):
        if p["snippets"][0]["id"] == cid:
            return p["updated_days_ago"]
    for e in src["faq_pack"].get("entries", []):
        if e["id"] == cid:
            return e["updated_days_ago"]
    return None


if __name__ == "__main__":
    unittest.main()
