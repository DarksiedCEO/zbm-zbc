"""SEO-C2 feed-vs-page pairs: determinism, class counts, the oracle proving the planted key, tamper and held-out checks."""

from __future__ import annotations

import copy
import json
import secrets
import sys
import unittest
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import build, common, feed_page, feed_page_oracle

SUBJ, KEY = feed_page.generate("dev-a")
FRESH = secrets.token_hex(16)
CASE = {k["pair_id"]: k["case"] for k in KEY}
BY_ID = {s["pair_id"]: s for s in SUBJ}


def _tampered(value):
    if isinstance(value, str):
        return value + "-tampered"
    if isinstance(value, dict):
        return {**value, "tampered": True}
    return "tampered"


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_other_seed_other_pool(self):
        self.assertEqual(feed_page.generate("dev-a"), feed_page.generate("dev-a"))
        self.assertNotEqual(feed_page.generate("dev-a")[0], feed_page.generate("dev-b")[0])

    def test_class_counts(self):
        self.assertEqual(Counter(k["case"] for k in KEY), dict(feed_page.CASES))
        self.assertGreaterEqual(len(SUBJ), 300)
        self.assertEqual(set(feed_page.CASE_NAMES), feed_page_oracle.CASE_LABELS)

    def test_every_verdict_and_field_is_planted(self):
        seen = Counter((f, k["verdicts"][f]) for k in KEY for f in feed_page.FIELDS)
        for f in feed_page.FIELDS:
            for v in ("match", "mismatch", "needs_review"):
                self.assertGreater(seen[(f, v)], 0, (f, v))

    def test_registered_in_build(self):
        self.assertIn("seo_c2_feed_page_pairs.jsonl", build.render("dev-a"))
        self.assertIn("seo_c2_answers.jsonl", build.digests("dev-a"))

    def test_every_record_is_labelled_fixture_and_hosts_are_reserved(self):
        for s in SUBJ:
            self.assertEqual(s["fixture"], common.FIXTURE_LABEL)
            for url in [s["feed_item"]["image_link"], s["feed_item"]["link"]] + (
                    [s["page"]["url"]] if s["page"] else []):
                self.assertTrue(common.is_fixture_domain(url.split("/")[2]), url)

    def test_subject_rows_carry_no_answer_fields(self):
        text = json.dumps(SUBJ)
        for word in ('"case"', '"verdicts"', '"reasons"', '"matched_variant"', "needs_review", "mismatch"):
            self.assertNotIn(word, text)


class Proven(unittest.TestCase):
    def test_dev_seeds_are_proven(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            self.assertEqual(feed_page_oracle.check(*feed_page.generate(seed)), [], seed)

    def test_fresh_seeds_are_proven(self):
        for seed in (FRESH, "c2-fresh-1", "c2-fresh-2"):
            self.assertEqual(feed_page_oracle.check(*feed_page.generate(seed)), [], seed)

    def test_every_field_change_is_caught(self):
        seen = set()
        for i, row in enumerate(KEY):
            for field, value in row.items():
                if field == "case":
                    continue
                parts = value.items() if isinstance(value, dict) else [(None, value)]
                for sub, v in parts:
                    tag = (field, sub, row["verdicts"][sub] if field == "verdicts" else type(v).__name__)
                    if tag in seen:
                        continue
                    seen.add(tag)
                    bad = copy.deepcopy(KEY)
                    if sub is None:
                        bad[i][field] = _tampered(v)
                    else:
                        bad[i][field][sub] = _tampered(v)
                    with self.subTest(row=i, field=field, sub=sub):
                        self.assertTrue(feed_page_oracle.check(SUBJ, bad))

    def test_a_verdict_swapped_for_another_valid_verdict_is_caught(self):
        for i, row in enumerate(KEY):
            for f in feed_page.FIELDS:
                for other in ("match", "mismatch", "needs_review"):
                    if other != row["verdicts"][f]:
                        bad = copy.deepcopy(KEY)
                        bad[i]["verdicts"][f] = other
                        self.assertTrue(feed_page_oracle.check(SUBJ, bad))
            if i > 40:
                break

    def test_a_matched_variant_moved_to_the_first_variant_is_caught(self):
        """Matching by position (the default, first variant) disagrees with the key on every variant pair."""
        n = 0
        for i, row in enumerate(KEY):
            page = BY_ID[row["pair_id"]]["page"]
            if row["matched_variant"] is not None:
                n += 1
                self.assertNotEqual(page["variants"][0]["variant_id"], row["matched_variant"])
                bad = copy.deepcopy(KEY)
                bad[i]["matched_variant"] = page["variants"][0]["variant_id"]
                self.assertTrue(feed_page_oracle.check(SUBJ, bad))
        self.assertGreaterEqual(n, 60)

    def test_unknown_label_extra_and_missing_rows_are_caught(self):
        bad = copy.deepcopy(KEY)
        bad[0]["case"] = "made_up"
        self.assertTrue(feed_page_oracle.check(SUBJ, bad))
        self.assertTrue(feed_page_oracle.check(SUBJ, KEY + [copy.deepcopy(KEY[0])]))
        self.assertTrue(feed_page_oracle.check(SUBJ, KEY[1:]))

    def test_negative_controls_corrupting_the_subject_are_caught(self):
        def first(case):
            return next(i for i, s in enumerate(SUBJ) if CASE[s["pair_id"]] == case)
        corruptions = [
            ("clean", lambda s: s["page"].update(title="Something Else Entirely")),
            ("clean", lambda s: s["page"].update(truncated=True)),
            ("stock_oos", lambda s: s["feed_item"].update(availability="out_of_stock")),
            ("price_grouped", lambda s: s["feed_item"].update(price="9" + s["feed_item"]["price"])),
            ("sale_ended", lambda s: s["feed_item"].update(sale_price_effective_date=None)),
            ("image_size_param", lambda s: s["page"].update(image_url=s["page"]["image_url"].replace("/img/", "/x/"))),
        ]
        for case, corrupt in corruptions:
            subj = copy.deepcopy(SUBJ)
            corrupt(subj[first(case)])
            with self.subTest(case=case):
                self.assertTrue(feed_page_oracle.check(subj, KEY))


class Traps(unittest.TestCase):
    def test_sale_window_lines_are_generated_exactly(self):
        """Start == checked_at (on), end == checked_at (off) and an end written with a UTC offset all occur."""
        starts = ends = offset_ends = 0
        for s in SUBJ:
            w = s["feed_item"]["sale_price_effective_date"]
            if w:
                a, b = (feed_page_oracle._instant(x) for x in w.split("/"))
                t = feed_page_oracle._instant(s["checked_at"])
                starts += a == t
                ends += b == t
                offset_ends += b.utcoffset().total_seconds() != 0
        self.assertGreaterEqual(starts, 5)
        self.assertGreaterEqual(ends, 5)
        self.assertGreater(offset_ends, 0)

    def test_the_default_variant_never_agrees_on_price(self):
        """So a checker that reads the page-level buy box (the first variant) fails the variant controls."""
        for k in KEY:
            if k["case"] in ("variant_by_sku", "variant_by_id"):
                page = BY_ID[k["pair_id"]]["page"]
                self.assertNotEqual(page["price_texts"],
                                    next(v for v in page["variants"] if v["variant_id"] == k["matched_variant"])
                                    ["price_texts"])

    def test_formatting_traps_are_present(self):
        texts = [t for s in SUBJ if s["page"] for t in s["page"]["price_texts"]]
        self.assertTrue(any(t.startswith("$") and "," in t for t in texts))
        self.assertTrue(any(t.endswith(" EUR") and "," in t for t in texts))
        self.assertTrue(any(t.startswith(("US$", "CA$", "A$")) for t in texts))
        self.assertTrue(any(f.startswith("Only ") for s in SUBJ if s["page"]
                            for f in [s["page"]["availability_text"] or ""]))

    def test_tax_inclusive_includes_prices_that_differ(self):
        rows = [BY_ID[k["pair_id"]] for k in KEY if k["case"] == "tax_inclusive"]
        self.assertTrue(rows and all(r["page"]["tax_display"] == "included" for r in rows))

    def test_dependency_failures_are_present(self):
        self.assertEqual(sum(s["page"] is None for s in SUBJ), dict(feed_page.CASES)["page_missing"])
        self.assertGreaterEqual(sum(bool(s["page"] and s["page"]["truncated"]) for s in SUBJ), 10)
        broken = 0
        for s in SUBJ:
            for b in (s["page"] or {}).get("structured_data", []):
                try:
                    json.loads(b["text"]) if b["format"] == "json-ld" else None
                except ValueError:
                    broken += 1
        self.assertGreaterEqual(broken, dict(feed_page.CASES)["ld_broken"])

    def test_both_json_ld_paths_are_exercised(self):
        """AEGIS round 2: the pool carries no @context, so check it still reads the canonical shape on most JSON-LD
        rows (and cross-checks offers there) while the non-canonical forms are planted too."""
        canonical = other = 0
        for s in SUBJ:
            docs = [json.loads(b["text"]) for b in (s["page"] or {}).get("structured_data", [])
                    if b["format"] == "json-ld" and not (s["page"]["truncated"] or CASE[s["pair_id"]] == "ld_broken")]
            if docs:
                if feed_page_oracle._canonical(docs) is None:
                    other += 1
                else:
                    canonical += 1
        self.assertGreaterEqual(canonical, 300)
        self.assertGreaterEqual(other, 30)
        for case in ("ld_id_ref", "ld_prefixed_key", "ld_graph_wrap", "ld_untyped_offer", "ld_iri_type",
                     "ld_extra_nodes", "image_query_repeated"):
            self.assertIn(case, CASE.values())

    def test_sku_less_offers_are_planted_in_each_shape(self):
        """AEGIS round 3: one sku-less offer (read), sku-less beside a matching sku (ambiguous), two sku-less."""
        seen = Counter()
        for s in SUBJ:
            case = CASE[s["pair_id"]]
            if case in ("ld_skuless_single", "ld_skuless_plus_match", "ld_two_skuless"):
                offers = json.loads(s["page"]["structured_data"][0]["text"])["offers"]
                offers = offers if isinstance(offers, list) else [offers]
                skus = sorted(o.get("sku", "") for o in offers)
                want = {"ld_skuless_single": ["", ], "ld_skuless_plus_match": ["", s["feed_item"]["id"]],
                        "ld_two_skuless": ["", ""]}[case]
                self.assertEqual(skus, want)
                seen[case] += 1
        self.assertEqual(set(seen), {"ld_skuless_single", "ld_skuless_plus_match", "ld_two_skuless"})

    def test_held_out_ids_share_nothing_with_dev(self):
        dev = {k["pair_id"] for k in KEY}
        fresh = {k["pair_id"] for k in feed_page.generate(FRESH)[1]}
        self.assertFalse(dev & fresh)
        a, b = KEY, feed_page.generate(FRESH)[1]
        self.assertLess(sum(x["case"] == y["case"] for x, y in zip(a, b)) / len(a), 0.5)

    def test_times_are_aware_iso(self):
        for s in SUBJ:
            self.assertIsInstance(feed_page_oracle._instant(s["checked_at"]), datetime)


if __name__ == "__main__":
    unittest.main()
