"""SEO-C1 feed corpus: the planted key is proven by the independent oracle, every class is planted, and the
held-out exam stays secret."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import common, feed_products, feed_products_oracle  # noqa: E402

DEV = ("dev-a", "dev-b", "dev-c")
SUBJECTS, KEY = feed_products.generate("dev-a")
FRESH = secrets.token_hex(16)

SPEC_ERRORS = {
    # GTIN, including check digit and prefix rules
    "gtin_check_digit", "gtin_length", "gtin_not_numeric", "gtin_restricted_prefix", "gtin_coupon_prefix", "gtin_invalid",
    # price and currency format
    "price_missing", "price_amount_invalid", "price_currency_invalid", "price_mismatch", "sale_price_invalid",
    "sale_price_effective_date_invalid",
    # availability enum
    "availability_missing", "availability_invalid", "availability_date_missing", "availability_mismatch",
    # image link
    "image_link_missing", "image_link_invalid",
    # shipping
    "shipping_missing", "shipping_invalid",
    # required attributes: apparel by category, and by product type
    "color_missing", "size_missing", "gender_missing", "age_group_missing", "gender_invalid", "age_group_invalid",
    "item_group_id_missing", "condition_missing", "condition_invalid", "brand_missing", "identifier_missing",
    "identifier_exists_invalid", "id_missing", "id_too_long", "id_duplicate", "title_missing", "title_too_long",
    "description_missing", "description_too_long", "link_missing", "link_invalid",
    # reported by Merchant Center itself
    "mc_reported",
}


def _rows(key):
    return [p for k in key for p in k["products"]]


class Corpus(unittest.TestCase):
    def test_same_seed_same_pool_and_a_new_seed_a_new_one(self):
        self.assertEqual(feed_products.generate("dev-a"), (SUBJECTS, KEY))
        self.assertNotEqual(feed_products.generate("dev-b")[0], SUBJECTS)

    def test_at_least_500_products_per_seed(self):
        for seed in DEV:
            subjects, key = feed_products.generate(seed)
            self.assertGreaterEqual(sum(len(s["rows"]) for s in subjects), 500, seed)
            self.assertEqual([len(s["rows"]) for s in subjects], [len(k["products"]) for k in key])

    def test_every_class_is_planted_per_class_times(self):
        root = common.Stream(f"{feed_products.POOL_ID}|dev-a")
        slots = feed_products._assign(root, feed_products._store_slots(root, "dev-a"))
        counts = Counter(n for names in slots for n in names)
        self.assertEqual(set(counts), set(feed_products.CLASSES))
        self.assertTrue(all(c == feed_products.PER_CLASS for c in counts.values()), counts)

    def test_every_spec_error_class_appears_in_the_key(self):
        for seed in DEV:
            seen = Counter(c for p in _rows(feed_products.generate(seed)[1]) for c in p["errors"])
            self.assertEqual(SPEC_ERRORS - set(seen), set(), seed)

    def test_valid_controls_and_valid_but_unusual_cases_pass(self):
        rows = _rows(KEY)
        passing = [p for p in rows if p["verdict"] == "pass"]
        self.assertGreater(len(passing), 200)
        self.assertTrue(all(not p["errors"] and not p["reviews"] for p in passing))
        notices = Counter(n for p in passing for n in p["notices"])
        self.assertGreater(notices["sale_not_active"], 0)          # a sale in the past or future is not an error
        self.assertGreater(notices["mc_warning"], 0)

    def test_the_unusual_valid_shapes_are_really_in_the_feed(self):
        values = [r for s in SUBJECTS if s["catalog"]["status"] == "ok" for r in s["rows"]]
        lengths = Counter(len(r["gtin"]) for r in values if r.get("gtin", "").isdigit())
        self.assertTrue({8, 12, 13, 14} <= set(lengths), lengths)
        self.assertTrue(any(r.get("identifier_exists") == "no" and "gtin" not in r for r in values))
        groups = Counter(r["item_group_id"] for r in values if r.get("item_group_id"))
        self.assertTrue(any(n >= 2 for n in groups.values()))

    def test_dependency_failures_fail_closed(self):
        statuses = Counter(k["status"] for k in KEY)
        self.assertEqual(statuses, {"complete": 13, "feed_only": 5, "degraded": 6})
        for s, k in zip(SUBJECTS, KEY):
            if k["status"] == "degraded":
                self.assertTrue(k["reasons"])
                self.assertTrue(all(set(k["reasons"]) <= set(p["reviews"]) for p in k["products"]))
                self.assertTrue(all(p["verdict"] != "pass" for p in k["products"]))
        kinds = {(s["diagnostics"] or {}).get("status") for s in SUBJECTS} | {s["catalog"]["status"] for s in SUBJECTS}
        self.assertTrue({"unavailable", "timeout"} <= kinds)

    def test_no_answer_field_in_the_subject(self):
        text = "".join(common.canonical_json(s) for s in SUBJECTS)
        for word in ("verdict", "expected", "planted", "needs_review", "_missing\"", "class"):
            self.assertNotIn(word, text)


class Proof(unittest.TestCase):
    def test_dev_seeds_are_proven(self):
        for seed in DEV:
            self.assertEqual(feed_products_oracle.check(*feed_products.generate(seed)), [], seed)

    def test_random_seeds_are_proven(self):
        for seed in ("c1-x1", "c1-x2", "c1-x3", "c1-x4", FRESH):
            self.assertEqual(feed_products_oracle.check(*feed_products.generate(seed)), [], seed)

    def test_every_answer_field_change_is_caught(self):
        changed = 0
        for k in range(len(KEY)):
            for field in ("status", "reasons", "unmatched_diagnostics"):
                key = copy.deepcopy(KEY)
                key[k][field] = {"status": "pass", "reasons": ["x"], "unmatched_diagnostics": 7}[field]
                if common.differs(key[k][field], KEY[k][field]):
                    changed += 1
                    self.assertTrue(feed_products_oracle.check(SUBJECTS, key), (k, field))
        rows = [(k, n) for k in range(len(KEY)) for n in range(len(KEY[k]["products"]))]
        for k, n in rows[::7]:
            for field, value in (("verdict", "pass"), ("errors", ["price_mismatch"]), ("reviews", []),
                                 ("notices", ["sale_not_active"]), ("row", 999)):
                key = copy.deepcopy(KEY)
                if not common.differs(key[k]["products"][n][field], value):
                    continue
                key[k]["products"][n][field] = value
                self.assertTrue(feed_products_oracle.check(SUBJECTS, key), (k, n, field))
                changed += 1
        self.assertGreater(changed, 300)

    def test_extra_missing_and_number_typed_answers_are_caught(self):
        self.assertTrue(feed_products_oracle.check(SUBJECTS, KEY[1:]))
        self.assertTrue(feed_products_oracle.check(SUBJECTS, KEY + [dict(KEY[0], store_id="store-zz")]))
        key = copy.deepcopy(KEY)
        key[0]["unmatched_diagnostics"] = float(key[0]["unmatched_diagnostics"])
        self.assertTrue(feed_products_oracle.check(SUBJECTS, key))

    def test_corrupting_the_feed_is_caught(self):
        """Negative controls: change the subject so the data no longer supports the key."""
        def first(pred):
            for i, s in enumerate(SUBJECTS):
                for j, r in enumerate(s["rows"]):
                    if pred(s, r, KEY[i]["products"][j]):
                        return i, j
            raise AssertionError("no such row")
        cases = (
            (lambda s, r, p: p["verdict"] == "pass" and r.get("gtin", "").isdigit(),
             lambda r: r.update(gtin=r["gtin"][:-1] + str((int(r["gtin"][-1]) + 1) % 10))),
            (lambda s, r, p: p["verdict"] == "pass", lambda r: r.update(availability="available")),
            (lambda s, r, p: p["verdict"] == "pass", lambda r: r.update(price="19.99USD")),
            (lambda s, r, p: "price_mismatch" in p["errors"], lambda r: r.pop("price")),
            (lambda s, r, p: p["verdict"] == "pass" and s["target_country"] == "US"
             and str(r.get("google_product_category", "")).startswith("Apparel"), lambda r: r.pop("color")),
        )
        for pred, corrupt in cases:
            i, j = first(pred)
            subjects = copy.deepcopy(SUBJECTS)
            corrupt(subjects[i]["rows"][j])
            self.assertTrue(feed_products_oracle.check(subjects, KEY))

    def test_the_sale_window_is_judged_against_as_of(self):
        """Moving the clock past every active sale changes the key: time is an input, not a constant."""
        subjects = copy.deepcopy(SUBJECTS)
        for s in subjects:
            s["as_of"] = "2027-06-01T00:00:00Z"
        self.assertTrue(feed_products_oracle.check(subjects, KEY))


    def test_the_oracle_reads_an_overflowing_date_as_a_review(self):
        """AEGIS C1 round 3: a date that overflows in UTC is a review for its row, never a crash."""
        subjects = copy.deepcopy(SUBJECTS)
        store = next(s for s in subjects if s["catalog"]["status"] == "ok")
        rows = store["rows"]
        rows[0]["availability"], rows[0]["availability_date"] = "preorder", "9999-12-31T23:59:59-23:59"
        rows[1]["sale_price"], rows[1]["sale_price_effective_date"] = "1.00 USD", \
            "0001-01-01T00:00:00+23:59/2026-12-05T00:00:00Z"
        got = feed_products_oracle.derive(store)
        self.assertIn("availability_date_unverified", got["products"][0]["reviews"])
        self.assertIn("sale_window_unverified", got["products"][1]["reviews"])
        self.assertEqual(len(got["products"]), len(rows))


class Secrecy(unittest.TestCase):
    def test_a_fresh_seed_shares_no_ids_and_no_seed_text(self):
        subjects, key = feed_products.generate(FRESH)
        text = "".join(common.canonical_json(s) for s in subjects)
        self.assertNotIn(FRESH[:8], text)
        self.assertFalse({k["store_id"] for k in key} & {k["store_id"] for k in KEY})
        dev_ids = {r.get("id") for s in SUBJECTS for r in s["rows"]} - {""}
        self.assertFalse(dev_ids & {r.get("id") for s in subjects for r in s["rows"]})

    def test_position_does_not_give_the_answer(self):
        _s, fresh = feed_products.generate(FRESH)
        a, b = _rows(KEY), _rows(fresh)
        agree = sum(x["verdict"] == y["verdict"] for x, y in zip(a, b)) / min(len(a), len(b))
        self.assertLess(agree, 0.6)


if __name__ == "__main__":
    unittest.main()
