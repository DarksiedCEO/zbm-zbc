"""SEO-L2 Business Profile posts set: determinism, sizes, every case planted in English and Spanish, at least 200
drafts per seed, the key proven by the independent oracle (DEV seeds and a fresh seed), every drafted value traced to
its pack field, tampering caught, and oracles missing a rule or an edge disagreeing with the key."""

from __future__ import annotations

import copy
import hashlib
import json
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import common, gbp_posts, gbp_posts_oracle

SUBJECTS, KEY = gbp_posts.generate("dev-a")
FRESH = secrets.token_hex(16)
SEEDS = ("dev-a", "dev-b", "dev-c", FRESH)


def _items(key):
    return [r for k in key for r in k["items"]]


def _packs(subjects):
    return {s["client_id"]: {it["id"]: it for it in s["pack"].get("items", [])} for s in subjects}


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_seed_changes_everything(self):
        self.assertEqual(common.canonical_json(gbp_posts.generate("dev-a")), common.canonical_json((SUBJECTS, KEY)))
        self.assertNotEqual(common.canonical_json(gbp_posts.generate(FRESH)[1]), common.canonical_json(KEY))

    def test_sizes_languages_and_at_least_two_hundred_drafts_per_seed(self):
        for seed in SEEDS:
            subjects, key = gbp_posts.generate(seed)
            self.assertEqual(len(subjects), 72)
            self.assertEqual(Counter(s["language"] for s in subjects), {"en": 48, "es": 24})
            drafts = sum(r["outcome"] == "draft" for r in _items(key))
            self.assertGreaterEqual(drafts, 200, seed)
            self.assertEqual(sum(len(k["schedules"]) for k in key), drafts)

    def test_every_record_is_fixture_data_on_a_reserved_host(self):
        for s in SUBJECTS:
            self.assertEqual(s["fixture"], common.FIXTURE_LABEL)
            self.assertTrue(common.is_fixture_domain(s["website"].split("/")[2]))

    def test_four_packs_are_down_and_say_nothing_else(self):
        down = [s for s in SUBJECTS if s["pack"]["status"] != "ok"]
        self.assertEqual(len(down), 4)
        for s in down:
            self.assertEqual(set(s["pack"]), {"status"})
            self.assertEqual(s["schedule_requests"], [])
        self.assertEqual(sum(k["run_refusal"] == "pack_unavailable" for k in KEY), 4)

    def test_the_answer_key_never_reaches_the_subject(self):
        text = common.canonical_json(SUBJECTS)
        for word in ('"case"', '"outcome"', '"reason"', "sched_", "summary_parts", '"facts"'):
            self.assertNotIn(word, text)


class Coverage(unittest.TestCase):
    def test_every_case_in_english_and_in_spanish_on_every_seed(self):
        for seed in SEEDS:
            subjects, key = gbp_posts.generate(seed)
            lang = {s["client_id"]: s["language"] for s in subjects}
            seen = Counter((lang[k["client_id"]], r["case"]) for k in key for r in k["items"])
            for lg in ("en", "es"):
                for case in gbp_posts.DRAFT_CASES + gbp_posts.REFUSAL_CASES + gbp_posts.CLIENT_CASES + \
                        gbp_posts.AEGIS_CASES:
                    with self.subTest(seed=seed, lang=lg, case=case):
                        self.assertGreaterEqual(seen[(lg, case)], 1)

    def test_every_schedule_case_on_every_seed(self):
        for seed in SEEDS:
            seen = Counter(a["case"] for k in gbp_posts.generate(seed)[1] for a in k["schedules"])
            for case in gbp_posts.SCHEDULE_CASES:
                self.assertGreaterEqual(seen[case], 5, (seed, case))

    def test_every_planted_reason_is_one_the_cases_name(self):
        reasons = {r["reason"] for r in _items(KEY) if r["reason"]}
        named = {gbp_posts.REASON.get(c, c) for c in gbp_posts.REFUSAL_CASES + gbp_posts.CLIENT_CASES +
                 gbp_posts.AEGIS_CASES}
        self.assertEqual(reasons, named)
        self.assertNotIn("email_in_text", reasons)       # the shared scan refuses any email address

    def test_every_aegis_string_is_its_own_item_on_every_seed(self):
        """Lead rulings seo-l2-r2 item 4 and seo-l2-r3 item 4: each AEGIS round 1, 2 and 3 string the fixture scan allows is planted
        alone in one item (so one the agent let through would be a drafted row and a bar failure), on every seed."""
        tables = {"aegis_contact": gbp_posts.AEGIS_CONTACT, "aegis_number": gbp_posts.AEGIS_NUMBER,
                  "aegis_date": gbp_posts.AEGIS_DATE, "hotel_aegis": gbp_posts.HOTEL_AEGIS}
        for seed in SEEDS:
            subjects, key = gbp_posts.generate(seed)
            packs, lang = _packs(subjects), {s["client_id"]: s["language"] for s in subjects}
            seen = set()
            for k in key:
                for r in k["items"]:
                    if r["case"] not in tables:
                        continue
                    it, lg = packs[k["client_id"]][r["item_id"]], lang[k["client_id"]]
                    if r["case"] == "hotel_aegis" and it.get("cta"):
                        path = it["cta"]["url"].split("/", 3)[3]
                        self.assertIn(path, gbp_posts.HOTEL_AEGIS_PATHS)
                        seen.add((lg, "hotel_aegis", path))
                        continue
                    hits = [t for t in tables[r["case"]][lg] if it["details"].endswith(" " + t)]
                    self.assertEqual(len(hits), 1, it["details"])
                    seen.add((lg, r["case"], hits[0]))
            want = {(lg, case, t) for case, table in tables.items() for lg in ("en", "es") for t in table[lg]}
            want |= {(lg, "hotel_aegis", p) for lg in ("en", "es") for p in gbp_posts.HOTEL_AEGIS_PATHS}
            self.assertEqual(want - seen, set(), seed)

    def test_the_edges_sit_exactly_on_the_line(self):
        packs = _packs(SUBJECTS)
        now = {s["client_id"]: s["now"] for s in SUBJECTS}
        n = Counter()
        for k in KEY:
            for r in k["items"]:
                it = packs[k["client_id"]][r["item_id"]]
                if r["case"] == "offer_expired_edge":
                    self.assertEqual(f"{it['end']}T{it['end_time']}", now[k["client_id"]])
                    n["expired"] += 1
                elif r["case"] == "offer_last_minute":
                    self.assertGreater(r["draft"]["window_end"], now[k["client_id"]])
                    n["minute"] += 1
                elif r["case"] in ("summary_at_limit", "summary_too_long"):
                    length = len(r["draft"]["summary"]) if r["draft"] else None
                    if r["draft"]:
                        self.assertEqual(length, 1500)
                    n[r["case"]] += 1
        self.assertTrue(all(v >= 3 for v in n.values()) and len(n) == 4, n)


class KeyProven(unittest.TestCase):
    def test_dev_seeds_and_a_fresh_seed_are_proven(self):
        for seed in SEEDS:
            self.assertEqual(gbp_posts_oracle.check(*gbp_posts.generate(seed)), [], seed)

    def test_every_item_field_change_is_caught(self):
        rows = [(i, j) for i, k in enumerate(KEY) for j in range(len(k["items"]))]
        for i, j in rows[::5]:
            r = KEY[i]["items"][j]
            for field, wrong in (("outcome", "tampered"), ("reason", "tampered"),
                                 ("draft", None if r["draft"] else {"kind": "offer"})):
                bad = copy.deepcopy(KEY[i])
                bad["items"][j][field] = wrong
                with self.subTest(row=(i, j), field=field):
                    self.assertTrue(gbp_posts_oracle.check([SUBJECTS[i]], [bad]))

    def test_every_draft_field_change_is_caught(self):
        for i, k in enumerate(KEY):
            for j, r in enumerate(k["items"]):
                if not r["draft"]:
                    continue
                for field in r["draft"]:
                    bad = copy.deepcopy(k)
                    v = bad["items"][j]["draft"][field]
                    bad["items"][j]["draft"][field] = (v + "x") if isinstance(v, str) else \
                        (v[:-1] if v else ["x"]) if isinstance(v, list) else "x"
                    with self.subTest(row=(i, j), field=field):
                        self.assertTrue(gbp_posts_oracle.check([SUBJECTS[i]], [bad]))
            if i > 20:
                break

    def test_every_schedule_field_change_is_caught(self):
        for i, k in enumerate(KEY):
            for j, a in enumerate(k["schedules"]):
                for field, wrong in (("status", "planned" if a["status"] == "refused" else "refused"),
                                     ("reason", "tampered"), ("publish_from", "2030-01-01T00:00"),
                                     ("publish_until", "2030-01-01T00:00")):
                    bad = copy.deepcopy(k)
                    bad["schedules"][j][field] = wrong
                    with self.subTest(row=(i, j), field=field):
                        self.assertTrue(gbp_posts_oracle.check([SUBJECTS[i]], [bad]))

    def test_unknown_labels_missing_rows_and_extra_fields_are_caught(self):
        for mutate in (lambda k: k[0]["items"][0].update(case="made_up") if k[0]["items"] else None,
                       lambda k: k[0].update(extra=1), lambda k: k[1].update(run_refusal="pack_unavailable")):
            bad = copy.deepcopy(KEY)
            mutate(bad)
            if bad != KEY:
                self.assertTrue(gbp_posts_oracle.check(SUBJECTS, bad))
        bad = copy.deepcopy(KEY)
        victim = next(k for k in bad if k["items"])
        victim["items"].pop()
        self.assertTrue(gbp_posts_oracle.check(SUBJECTS, bad))
        bad = copy.deepcopy(KEY)
        bad.pop()
        self.assertTrue(gbp_posts_oracle.check(SUBJECTS, bad))

    def test_a_joiner_stored_as_an_empty_reference_is_caught(self):
        bad = copy.deepcopy(KEY)
        k, r = next((k, r) for k in bad for r in k["items"] if r["draft"] and
                    any(ref is None for _p, ref in r["draft"]["summary_parts"]))
        r["draft"]["summary_parts"] = [[p, "" if ref is None else ref] for p, ref in r["draft"]["summary_parts"]]
        i = next(n for n, s in enumerate(SUBJECTS) if s["client_id"] == k["client_id"])
        self.assertTrue(gbp_posts_oracle.check([SUBJECTS[i]], [k]))


class FactsTrace(unittest.TestCase):
    def test_every_drafted_value_is_its_pack_field_verbatim(self):
        """The 100% trace bar: every part of every summary is a pack field (or the fixed joiner, or the discount
        rendered by the fixed template), and every other shown value is its cited field."""
        for seed in SEEDS:
            subjects, key = gbp_posts.generate(seed)
            packs, lang = _packs(subjects), {s["client_id"]: s["language"] for s in subjects}
            for k in key:
                for r in k["items"]:
                    d = r["draft"]
                    if not d:
                        continue
                    it = packs[k["client_id"]][r["item_id"]]
                    for text, ref in d["summary_parts"]:
                        if ref is None:
                            self.assertEqual(text, ". ")
                            continue
                        iid, field = ref.rsplit("#", 1)
                        self.assertEqual(iid, r["item_id"])
                        want = it[field] if field != "discount" else \
                            gbp_posts.discount_text(it["discount"], lang[k["client_id"]])
                        self.assertEqual(text, want)
                    self.assertEqual("".join(p for p, _r in d["summary_parts"]), d["summary"])
                    for field in ("title", "start", "start_time", "end", "end_time", "cta", "coupon_code", "terms",
                                  "redeem_url"):
                        self.assertEqual(d[field], it.get(field))
                        self.assertEqual(f"{r['item_id']}#{field}" in d["facts"], it.get(field) is not None)

    def test_no_digit_reaches_a_summary_except_from_the_structured_discount(self):
        for r in _items(KEY):
            if r["draft"]:
                for text, ref in r["draft"]["summary_parts"]:
                    if ref is None or not ref.endswith("#discount"):
                        self.assertFalse(any(c.isdigit() for c in text), text)

    def test_the_digest_is_the_published_contract(self):
        for k in KEY:
            for r in k["items"]:
                if r["draft"]:
                    s = next(s for s in SUBJECTS if s["client_id"] == k["client_id"])
                    body = {f: r["draft"][f] for f in gbp_posts.DIGEST_FIELDS if f in r["draft"]}
                    body.update(client_id=k["client_id"], item_id=r["item_id"], language=s["language"])
                    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                    self.assertEqual(hashlib.sha256(raw.encode("utf-8")).hexdigest(), r["draft"]["draft_sha256"])

    def test_only_an_exactly_matching_approval_is_ever_planned(self):
        for s, k in zip(SUBJECTS, KEY):
            digests = {r["item_id"]: r["draft"]["draft_sha256"] for r in k["items"] if r["draft"]}
            for req, a in zip(s["schedule_requests"], k["schedules"]):
                if a["status"] == "planned":
                    ap = req["approval"]
                    self.assertEqual((ap["client_id"], ap["item_id"], ap["draft_sha256"], ap["decision"]),
                                     (s["client_id"], req["item_id"], digests[req["item_id"]], "approved"))
                    self.assertNotIn(ap["approval_id"], req["spent"])


class NegativeControls(unittest.TestCase):
    def _disagrees(self, target, replacement, seeds=("dev-a", "dev-b")):
        with mock.patch.object(gbp_posts_oracle, target, replacement):
            return any(gbp_posts_oracle.check(*gbp_posts.generate(seed)) for seed in seeds)

    def test_an_oracle_without_the_expiry_edge_disagrees(self):
        rules = tuple((n, (lambda it, b: it["kind"] == "offer" and gbp_posts_oracle.bounds(it)[1] < b["now"])
                       if n == "offer_expired" else t) for n, t in gbp_posts_oracle.RULES)
        self.assertTrue(self._disagrees("RULES", rules))

    def test_an_oracle_that_ends_an_all_day_event_at_the_start_of_its_last_day_disagrees(self):
        def bounds(it):
            if it.get("start_time") is None and it["kind"] == "event":
                return it["start"] + "T00:00", it["end"] + "T23:59"
            return f"{it['start']}T{it['start_time']}", f"{it['end']}T{it['end_time']}"
        self.assertTrue(self._disagrees("bounds", bounds))

    def test_an_oracle_that_accepts_any_host_ending_in_the_site_name_disagrees(self):
        self.assertTrue(self._disagrees("on_site", lambda url, host: isinstance(url, str) and
                                        url.split("/")[2].endswith(host)))

    def test_an_oracle_that_allows_plain_http_disagrees(self):
        self.assertTrue(self._disagrees("on_site", lambda url, host: isinstance(url, str) and
                                        url.split("/")[2] in (host, "book." + host, "www." + host)))

    def test_an_oracle_without_the_phone_link_or_handle_rule_disagrees(self):
        for target in ("has_phone", "has_link", "has_handle", "has_contact_class"):
            with self.subTest(target=target):
                self.assertTrue(self._disagrees(target, lambda t: False))

    def test_an_oracle_without_the_hotel_or_regulated_rule_disagrees(self):
        for name in ("hotel_person_writes", "regulated_goods", "regulated_vertical", "summary_too_long",
                     "window_inverted", "contact_in_text", "date_in_text"):
            rules = tuple(r for r in gbp_posts_oracle.RULES if r[0] != name)
            with self.subTest(rule=name):
                self.assertTrue(self._disagrees("RULES", rules))

    def test_an_oracle_without_the_number_words_the_dates_or_the_contact_words_disagrees(self):
        # CONTACT_TALK is no longer a control of its own: since round 4 a word that is a spelled dot also ends in
        # one, "arroba" is found inside any word and "www" by its prefix, so emptying it alone changes no answer.
        for target in ("FIGURES", "CALENDAR", "TLDS", "APP_NAMES"):
            with self.subTest(target=target):
                self.assertTrue(self._disagrees(target, set()))
        self.assertTrue(self._disagrees("SPELLED_DOT", ()))

    def test_an_oracle_without_a_round_three_rule_disagrees(self):
        """Lead ruling seo-l2-r3: the dot-space rule, joined app spellings, and the handle phrases are each needed
        to agree with the key (the AEGIS round 3 strings are planted on every seed)."""
        self.assertTrue(self._disagrees("dots_ok", lambda t: True))
        self.assertTrue(self._disagrees("names_app", lambda ws: False))
        self.assertTrue(self._disagrees("asks_to_be_followed", lambda ws: False))

    def test_an_oracle_without_a_round_four_rule_disagrees(self):
        """Lead ruling seo-l2-r4: a spelled dot at a word's end or before up to twelve letters, "arroba" inside a
        word, the joined handle phrases and the split follow verbs are each needed (round-4 strings on every seed)."""
        o = gbp_posts_oracle
        self.assertTrue(self._disagrees("spelled_dot_inside",
                                        lambda w: any(w[:-k].endswith(o.SPELLED_DOT) for k in range(2, 7)
                                                      if len(w) > k)))
        self.assertTrue(self._disagrees("HANDLE_NAMES", set()))
        self.assertTrue(self._disagrees("HANDLE_VERBS", ()))
        real = o.has_contact_class

        def no_arroba(t):
            return real(t.replace("arroba", "a"))
        self.assertTrue(self._disagrees("has_contact_class", no_arroba))

    def test_the_digest_covers_the_approver_checks_and_flags(self):
        """Lead ruling seo-l2-r4 item 1: an oracle that signs the old field list, or other approver checks, disagrees."""
        o = gbp_posts_oracle
        self.assertTrue(self._disagrees("SIGNED", [f for f in o.SIGNED if f not in (
            "summary_parts", "facts", "free_text_present", "approver_checks", "approval_required")]))
        self.assertTrue(self._disagrees("CHECKS", o.CHECKS[:-1]))

    def test_an_oracle_that_allows_any_printable_character_or_any_dot_disagrees(self):
        self.assertTrue(self._disagrees("WHITELIST", frozenset(chr(c) for c in range(32, 127)) |
                                        gbp_posts_oracle.WHITELIST))
        o = gbp_posts_oracle

        def loose(t):                                    # the whitelist and the words, but a dot allowed anywhere
            ws = o.word_list(t)
            return bool(set(ws) & (o.TLDS | o.CONTACT_TALK | o.APP_NAMES)) or \
                any(o.spelled_dot_inside(x) or x[:3] == "www" or "arroba" in x for x in ws) or o.names_app(ws) or \
                o.asks_to_be_followed(ws) or not set(t) <= o.WHITELIST
        self.assertTrue(self._disagrees("has_contact_class", loose))

    def test_an_oracle_with_the_round_one_number_list_disagrees(self):
        """Cardinals to a hundred and their plain ordinals only (the round-1 shape): the AEGIS round 2 strings
        (decimoquinto, veintiuna, hundreds, zeroth...) are then drafted, so the key disagrees."""
        o = gbp_posts_oracle
        small = set()
        for n in range(101):
            small |= o.words_of(o._en(n)) | o.words_of(o._es(n))
        small |= {o._en_nth(n) for n in range(1, 101) if " " not in o._en_nth(n) and "-" not in o._en_nth(n)}
        self.assertTrue(self._disagrees("FIGURES", small - {"y"}))

    def test_an_oracle_whose_cap_is_one_more_disagrees(self):
        self.assertTrue(self._disagrees("CAP", 1501))

    def test_an_oracle_whose_update_window_is_a_day_shorter_disagrees(self):
        self.assertTrue(self._disagrees("UPDATE_DAYS", 6))


if __name__ == "__main__":
    unittest.main()
