"""SEO-X3 schema pages: determinism, class counts, the oracle proving every key field, and the exam staying secret."""

from __future__ import annotations

import copy
import json
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import build, common, schema_pages, schema_pages_oracle

PAGES, KEY = schema_pages.generate("dev-a")
BY_ID = {p["page_id"]: p for p in PAGES}
FRESH = secrets.token_hex(16)


def _marks(k):
    return k["case"].split("markup:")[1].split("+")


def _cases(key):
    return Counter(k["case"].split("/")[1] for k in key)


class Shape(unittest.TestCase):
    def test_size_and_unique_ids(self):
        self.assertEqual(len(PAGES), schema_pages.PAGES)
        self.assertEqual(len({p["page_id"] for p in PAGES}), len(PAGES))
        self.assertGreaterEqual(len(PAGES), 300)          # spec bar: at least 300 fixture pages

    def test_same_seed_same_bytes_other_seed_other_pool(self):
        self.assertEqual(common.canonical_json(schema_pages.generate("dev-a")),
                         common.canonical_json((PAGES, KEY)))
        self.assertNotEqual(common.canonical_json(schema_pages.generate("dev-b")[1]), common.canonical_json(KEY))

    def test_every_generation_class_is_planted_on_every_dev_seed(self):
        want = set(schema_pages.GEN_COMMON) | {c for cs in schema_pages.GEN.values() for c in cs}
        for seed in ("dev-a", "dev-b", "dev-c"):
            counts = _cases(schema_pages.generate(seed)[1])
            self.assertEqual(set(counts), want, seed)
            self.assertTrue(all(n >= 3 for n in counts.values()), (seed, counts))

    def test_kind_counts(self):
        kinds = Counter(k["case"].split("/")[0] for k in KEY)
        self.assertEqual(kinds, dict(schema_pages.KIND_COUNTS))

    def test_every_refusal_reason_finding_code_and_verdict_appears(self):
        rows = [k for seed in ("dev-a", "dev-b", "dev-c") for k in schema_pages.generate(seed)[1]]
        reasons = {r["reason"] for k in rows for r in k["refusals"]}
        self.assertEqual(reasons, {"not_on_page", "case_differs", "missing_required", "self_serving_review",
                                   "fake_rating", "fake_review", "unsupported_type", "page_content_unavailable",
                                   "client_data_unavailable", "no_client_data", "unsafe_text",
                                   "invalid_client_value", "identity_unverifiable", "business_unverified",
                                   "ratings_generation_off", "rating_needs_person"})
        codes = {f["code"] for k in rows for v in k["validation"] for f in v["findings"]}
        self.assertEqual(codes, {"unparseable_json", "bad_context", "missing_required", "invalid_value",
                                 "self_serving_review", "not_on_page", "fake_rating", "unknown_type",
                                 "unknown_property", "page_content_unavailable", "script_breakout", "unsupported_shape",
                                 "business_unverified", "identity_unverifiable", "rating_needs_person"})
        self.assertEqual({v["verdict"] for k in rows for v in k["validation"]}, {"valid", "invalid", "needs_review"})
        marks = {m for k in rows for m in k["case"].split("markup:")[1].split("+")} - {"-"}
        want = {m for ms in schema_pages.MARKUP.values() for m in ms} | \
            {"bc_" + m for m in schema_pages.MARKUP_BREADCRUMB} | {"legal_name_org"} | \
            {"name_form_" + f for f in schema_pages.NAME_FORMS}
        self.assertEqual(marks, want)

    def test_no_schema_org_host_in_any_rendered_file(self):
        """The context is a placeholder: the fixture-safety scan admits only reserved hosts."""
        for name, text in build.render("dev-a").items():
            if name.startswith("seo_x3"):
                self.assertNotIn("schema.org", text.replace("schema.example.com", ""), name)

    def test_no_answer_in_the_page(self):
        text = "".join(common.canonical_json(p) for p in PAGES)
        for word in ("planted", "\"case\"", "refusals", "verdict", "fake_rating", "self_serving", "not_on_page"):
            self.assertNotIn(word, text, word)


class Traps(unittest.TestCase):
    """The "not a fault" cases are present and the key treats them as correct."""

    def _rows(self, cond):
        # pages whose existing markup cannot be read get no stars at all (AEGIS X3 round 4); traps are read without them
        return [(p, k) for seed in ("dev-a", "dev-b", "dev-c") for p, k in zip(*schema_pages.generate(seed))
                if k["case"].split("/")[1] == cond and not set(_marks(k)) & schema_pages.UNREADABLE_MARKUP]

    def test_phone_in_another_format_is_written_as_the_page_shows_it(self):
        """AEGIS X3 round 1: the digits say it is the same number; the text written is the shown text."""
        rows = self._rows("phone_format_trap")
        self.assertTrue(rows)
        for page, k in rows:
            self.assertIn(k["blocks"][0]["telephone"], page["visible"]["text"])
            self.assertNotEqual(k["blocks"][0]["telephone"], page["client"]["business"]["telephone"])

    def test_a_phone_run_with_words_or_client_words_is_never_written(self):
        for cond, reason in (("phone_with_words", "not_on_page"), ("client_phone_words", "invalid_client_value")):
            rows = self._rows(cond)
            self.assertTrue(rows)
            for _page, k in rows:
                self.assertNotIn("telephone", k["blocks"][0])
                self.assertIn(reason, {r["reason"] for r in k["refusals"] if r["property"] == "telephone"})

    def test_round_1_validation_cases_are_planted(self):
        """Each AEGIS X3 round-1 High is planted in existing markup with its exact finding."""
        rows = [k for seed in ("dev-a", "dev-b", "dev-c") for k in schema_pages.generate(seed)[1]]
        found = {(f["code"], tuple(f["path"])) for k in rows for v in k["validation"] for f in v["findings"]}
        for want in (("not_on_page", ("itemReviewed", "name")), ("invalid_value", ("offers",)),
                     ("not_on_page", ("aggregateRating", "bestRating")), ("not_on_page", ("aggregateRating", "ratingCount")),
                     ("not_on_page", ("review", 0)), ("self_serving_review", ("aggregateRating", "itemReviewed")),
                     ("self_serving_review", ("aggregateRating",)), ("script_breakout", ()),
                     ("unknown_type", ("offers", "@type")), ("not_on_page", ("itemListElement",)),
                     ("unsupported_shape", ()), ("self_serving_review", ("itemReviewed",)),
                     ("fake_rating", ("aggregateRating",))):
            self.assertIn(want, found)
        cases = {k["case"] for k in rows}
        for mark in ("self_by_absolute_id", "self_in_graph", "rating_count_only_more_shown"):     # round 2
            self.assertTrue(any(mark in c for c in cases), mark)

    def test_round_5_ratings_flag_and_identity_cases(self):
        """Rating generation is off by default; a separate set is generated with it on (AEGIS X3 round 5)."""
        rows = [(p, k) for seed in ("dev-a", "dev-b", "dev-c") for p, k in zip(*schema_pages.generate(seed))]
        off = [(p, k) for p, k in rows if k["case"].startswith("product/") and not p["generate_ratings"]]
        self.assertTrue(off)
        for p, k in off:
            for b in k["blocks"]:
                self.assertFalse({"aggregateRating", "review"} & set(b))
            if k["blocks"] and p["client"]["product"]["rating"] is not None:
                self.assertIn(("aggregateRating", "ratings_generation_off"),
                              {(r["property"], r["reason"]) for r in k["refusals"]})
        self.assertTrue(any(p["generate_ratings"] and "aggregateRating" in b for p, k in rows for b in k["blocks"]))
        self.assertTrue(all(type(p["generate_ratings"]) is bool for p, k in rows))
        forms = {m for p, k in rows for m in _marks(k) if m.startswith("name_form_")}
        self.assertEqual(forms, {"name_form_" + f for f in schema_pages.NAME_FORMS})
        for cond, reasons in (("markup_name_form", {"self_serving_review", "identity_unverifiable"}),
                              ("product_name_variant_self", {"self_serving_review", "business_unverified"}),
                              ("product_name_variant_shared", {"business_unverified"}),
                              ("product_digit_word", {"business_unverified"})):          # round 6
            got = [k for p, k in rows if k["case"].split("/")[1] == cond]
            self.assertTrue(got, cond)
            for k in got:
                self.assertTrue({r["reason"] for r in k["refusals"] if r["property"] == "aggregateRating"} <= reasons)
                self.assertNotIn("aggregateRating", k["blocks"][0])
        found = {(m, f["code"]) for p, k in rows for m in _marks(k) for v in k["validation"] for f in v["findings"]}
        for m, code in (("untyped_business_node", "business_unverified"), ("empty_type_business_node",
                        "business_unverified"), ("alias_context_business_node", "identity_unverifiable")):
            self.assertIn((m, code), found)

    def test_round_4_cases_are_planted(self):
        """K1 (["Product", X]), K2 (an unreadable script), URL forms, the near-miss net, the business as author."""
        rows = [(p, k) for seed in ("dev-a", "dev-b", "dev-c") for p, k in zip(*schema_pages.generate(seed))]
        def finds(mark):
            return [{(f["code"], tuple(f["path"])) for v in k["validation"] for f in v["findings"]}
                    for p, k in rows if mark in k["case"]]
        for mark, want in (("rated_item_mixed_unknown", ("business_unverified", ("itemReviewed",))),
                           ("rated_item_mixed_business", ("self_serving_review", ("itemReviewed",))),
                           ("unreadable_plus_rated", ("identity_unverifiable", ("aggregateRating",))),
                           ("self_by_dot_segment", ("self_serving_review", ("itemReviewed",))),
                           ("self_by_pct_id", ("self_serving_review", ("itemReviewed",))),
                           ("self_by_trailing_dot_id", ("self_serving_review", ("itemReviewed",))),
                           ("self_by_idn_id", ("self_serving_review", ("itemReviewed",))),
                           ("self_by_near_id", ("business_unverified", ("itemReviewed",))),
                           ("business_authored_review", ("self_serving_review", ("review", 0, "author")))):
            got = finds(mark)
            self.assertTrue(got, mark)
            self.assertTrue(all(want in g for g in got), mark)
        unreadable = [k for p, k in rows if k["case"].startswith("product/") and p["generate_ratings"] and
                      set(_marks(k)) & schema_pages.UNREADABLE_MARKUP and k["blocks"]]
        self.assertTrue(unreadable)     # K2: generation writes no stars on these pages
        for k in unreadable:
            self.assertFalse({"aggregateRating", "review"} & set(k["blocks"][0]))
            self.assertIn("identity_unverifiable", {r["reason"] for r in k["refusals"]})
        own = [k for p, k in rows if k["case"].split("/")[1] == "review_by_business"]
        self.assertTrue(own)
        for k in own:                   # round 8: the business is on the page, so no review is written at all
            self.assertIn("rating_needs_person", {r["reason"] for r in k["refusals"] if r["property"] == "review"})
            self.assertFalse([b for b in k["blocks"] if "review" in b])

    def test_a_product_named_as_the_business_is_written_without_stars(self):
        """AEGIS X3 round 2: generation runs the same identity rule as validation."""
        rows = self._rows("product_named_as_business")
        self.assertTrue(rows)
        for page, k in rows:
            self.assertEqual(page["client"]["product"]["name"], page["client"]["business"]["name"])
            self.assertNotIn("aggregateRating", k["blocks"][0])
            self.assertNotIn("review", k["blocks"][0])
            self.assertEqual({r["property"] for r in k["refusals"] if r["reason"] == "self_serving_review"},
                             {"aggregateRating", "review"})

    def test_price_shown_without_trailing_zero_is_written_as_shown(self):
        """AEGIS X3 round 3: "49.9" on the page is written "49.9", not the client's "49.90"."""
        rows = self._rows("price_format_trap")
        self.assertTrue(rows)
        for page, k in rows:
            self.assertEqual(page["visible"]["prices"][0]["amount"], k["blocks"][0]["offers"]["price"])
            self.assertNotEqual(page["client"]["product"]["price"], k["blocks"][0]["offers"]["price"])

    def test_round_3_identity_cases_are_planted(self):
        rows = [(p, k) for seed in ("dev-a", "dev-b", "dev-c") for p, k in zip(*schema_pages.generate(seed))]
        legal = [(p, k) for p, k in rows if k["case"].split("/")[1] == "product_named_as_legal_name"]
        self.assertTrue(legal)
        for p, k in legal:              # c1: the legal name comes only from the page's existing markup
            self.assertNotEqual(p["client"]["product"]["name"], p["client"]["business"]["name"])
            self.assertIn(p["client"]["product"]["name"], p["existing_jsonld"][0])
            self.assertNotIn("aggregateRating", k["blocks"][0])
        variant = [k for p, k in rows if "self_by_variant_id" in k["case"]]
        self.assertTrue(variant)        # c2
        for k in variant:
            self.assertEqual(k["validation"][1]["findings"], [{"code": "self_serving_review", "path": ["itemReviewed"]}])
        brand = [k for p, k in rows if "self_under_brand" in k["case"]]
        self.assertTrue(brand)          # c3: the brand's rating goes to a person (round 8), the business's is invalid
        for k in brand:
            self.assertEqual([v["verdict"] for v in k["validation"][:2]], ["needs_review", "invalid"])
            self.assertEqual({f["code"] for f in k["validation"][0]["findings"]}, {"rating_needs_person"})

    def _no_business(self, cond):
        rows = [(p, k) for p, k in self._rows(cond) if "/biz:none/" in k["case"] and not _has_business(p)]
        self.assertTrue(rows, cond)     # round 8: stars are written only where no business is on the page
        return rows

    def test_consistent_reviews_and_product_reviews_are_not_refused(self):
        for page, k in self._no_business("all_reviews_consistent"):
            self.assertIn("aggregateRating", k["blocks"][0])
            self.assertIn("review", k["blocks"][0])
            self.assertEqual(len(page["visible"]["reviews"]), k["blocks"][0]["aggregateRating"]["reviewCount"])

    def test_a_shown_review_the_client_does_not_hold_is_never_written(self):
        for page, k in self._no_business("extra_visible_review"):
            self.assertEqual(len(k["blocks"][0]["review"]), len(page["visible"]["reviews"]) - 1)
            self.assertFalse(k["refusals"] and any(r["property"] == "review" for r in k["refusals"]))

    def test_double_spaces_are_formatting(self):
        for page, k in self._rows("space_trap"):
            self.assertTrue(k["blocks"])
            self.assertFalse([r for r in k["refusals"] if r["type"] != "BreadcrumbList"
                              and r["reason"] not in ("ratings_generation_off", "rating_needs_person")])

    def test_self_serving_reviews_are_shown_on_the_page_and_still_refused(self):
        rows = self._rows("self_serving")
        self.assertTrue(rows)
        for page, k in rows:
            self.assertTrue(page["visible"]["reviews"])
            self.assertNotIn("aggregateRating", k["blocks"][0])
            self.assertIn("self_serving_review", {r["reason"] for r in k["refusals"]})


class OracleProvesTheKey(unittest.TestCase):
    def test_dev_and_random_seeds(self):
        for seed in ("dev-a", "dev-b", "dev-c", FRESH, *[f"proof-{n}" for n in range(12)]):
            self.assertEqual(schema_pages_oracle.check(*schema_pages.generate(seed)), [], seed)

    def test_every_field_change_is_caught(self):
        seen = set()
        for i, row in enumerate(KEY):
            for field in row:
                if field == "case" or (field, bool(row[field])) in seen:
                    continue
                seen.add((field, bool(row[field])))
                bad = copy.deepcopy(KEY)
                v = row[field]
                bad[i][field] = v + "-x" if isinstance(v, str) else (v[:-1] if v else [{"tampered": True}])
                with self.subTest(row=i, field=field):
                    self.assertTrue(schema_pages_oracle.check(PAGES, bad))
        self.assertEqual({f for f, _ in seen}, {"page_id", "blocks", "refusals", "validation"})

    def test_inner_changes_are_caught_row_by_row(self):
        """Every block property, refusal and finding is re-derived, not just counted (each row on its own page)."""
        def caught(i, change):
            bad = copy.deepcopy(KEY[i])
            change(bad)
            return bool(schema_pages_oracle.check([PAGES[i]], [bad]))
        for i, row in enumerate(KEY):
            self.assertFalse(caught(i, lambda r: None), i)
            for b, block in enumerate(row["blocks"]):
                for prop in block:
                    if prop != "@type":
                        self.assertTrue(caught(i, lambda r: r["blocks"][b].pop(prop)), (i, prop))
            for n, ref in enumerate(row["refusals"]):
                other = "not_on_page" if ref["reason"] != "not_on_page" else "case_differs"
                self.assertTrue(caught(i, lambda r: r["refusals"][n].update(reason=other)), (i, n))
                self.assertTrue(caught(i, lambda r: r["refusals"][n].update(ref=7)), (i, n))
            for v, val in enumerate(row["validation"]):
                other = "valid" if val["verdict"] != "valid" else "invalid"
                self.assertTrue(caught(i, lambda r: r["validation"][v].update(verdict=other)), (i, v))
                if val["findings"]:
                    self.assertTrue(caught(i, lambda r: r["validation"][v]["findings"][0]["path"].append("x")), i)
                    self.assertTrue(caught(i, lambda r: r["validation"][v]["findings"].pop()), i)

    def test_a_number_for_a_string_is_caught(self):
        """Type-strict: "4.6" and 4.6 are different answers."""
        i = next(i for i, k in enumerate(KEY) if k["blocks"] and k["blocks"][0].get("aggregateRating"))
        bad = copy.deepcopy(KEY)
        ar = bad[i]["blocks"][0]["aggregateRating"]
        ar["ratingValue"] = float(ar["ratingValue"])
        self.assertTrue(schema_pages_oracle.check(PAGES, bad))

    def test_extra_and_missing_rows_are_caught(self):
        self.assertTrue(schema_pages_oracle.check(PAGES, KEY + [copy.deepcopy(KEY[0])]))
        self.assertTrue(schema_pages_oracle.check(PAGES, KEY[1:]))

    def test_corrupting_the_page_is_caught(self):
        """Negative controls: the oracle reads the subject, so a changed page no longer fits its key."""
        def first(pred):
            return next(i for i, (p, k) in enumerate(zip(PAGES, KEY)) if pred(p, k))
        controls = []
        i = first(lambda p, k: k["blocks"] and p["visible"] and p["visible"]["text"])
        controls.append((i, lambda p: p["visible"]["text"].clear()))
        i = first(lambda p, k: p["existing_jsonld"])
        controls.append((i, lambda p: p["existing_jsonld"].__setitem__(0, p["existing_jsonld"][0][:-1])))
        i = first(lambda p, k: k["blocks"] and "aggregateRating" in k["blocks"][0])
        controls.append((i, lambda p: p["client"]["product"]["rating"].__setitem__("source", "editorial")))
        for i, corrupt in controls:
            bad = copy.deepcopy(PAGES)
            corrupt(bad[i])
            self.assertTrue(schema_pages_oracle.check(bad, KEY), i)


def _has_business(p) -> bool:
    """AEGIS X3 round 8: the client has a business, or the page's scripts carry or may hide one."""
    return (p["client"] is not None and p["client"]["business"] is not None) or \
        schema_pages._business_in(p["existing_jsonld"])


class Round8(unittest.TestCase):
    """AEGIS X3 round 8 (lead ruling): with a business on the page, no rating or review is valid or written."""

    ROWS = [(p, k) for seed in ("dev-a", "dev-b", "dev-c") for p, k in zip(*schema_pages.generate(seed))]

    def test_no_stars_are_written_on_a_business_page(self):
        on = [(p, k) for p, k in self.ROWS if p["generate_ratings"] and _has_business(p)]
        self.assertTrue(on)
        for p, k in on:
            self.assertFalse([b for b in k["blocks"] if {"aggregateRating", "review"} & set(b)], k["case"])
        self.assertTrue(any(r["reason"] == "rating_needs_person" for p, k in on for r in k["refusals"]))

    def test_stars_are_written_on_some_pages_without_a_business(self):
        none = [(p, k) for p, k in self.ROWS if p["generate_ratings"] and not _has_business(p)]
        self.assertTrue(none)
        self.assertTrue(all(p["client"] is None or p["client"]["business"] is None for p, k in none))
        self.assertTrue([k for p, k in none if any("aggregateRating" in b for b in k["blocks"])])

    def test_no_rating_markup_is_valid_on_a_business_page(self):
        seen = 0
        for p, k in self.ROWS:
            if not _has_business(p):
                continue
            for v in k["validation"]:
                doc = schema_pages._strict_json(p["existing_jsonld"][v["index"]])
                if doc is not None and schema_pages._star_paths(doc):
                    seen += 1
                    self.assertNotEqual(v["verdict"], "valid", k["case"])
                    if v["verdict"] == "needs_review":
                        self.assertIn("rating_needs_person", {f["code"] for f in v["findings"]}, k["case"])
        self.assertGreater(seen, 50)

    def test_rating_markup_is_still_valid_without_a_business(self):
        valid = [k for p, k in self.ROWS if not _has_business(p) for v in k["validation"]
                 if v["verdict"] == "valid" and schema_pages._star_paths(
                     json.loads(schema_pages_oracle.expand(p["existing_jsonld"][v["index"]])))]
        self.assertTrue(valid)


class HeldOutSecrecy(unittest.TestCase):
    def test_fresh_ids_share_nothing_with_the_dev_key(self):
        pages, key = schema_pages.generate(FRESH)
        self.assertFalse({k["page_id"] for k in key} & {k["page_id"] for k in KEY})
        text = "".join(common.canonical_json(p) for p in pages)
        self.assertNotIn(FRESH[:8], text)

    def test_position_does_not_give_the_class(self):
        _, key = schema_pages.generate(FRESH)
        same = sum(a["case"] == b["case"] for a, b in zip(KEY, key))
        self.assertLess(same / len(KEY), 0.2)

    def test_page_ids_are_opaque(self):
        import re
        self.assertTrue(all(re.fullmatch(r"page-[0-9a-f]{16}", p["page_id"]) for p in PAGES))

    def test_every_script_is_json_once_the_context_is_filled_in(self):
        for k in KEY:
            for v, text in zip(k["validation"], BY_ID[k["page_id"]]["existing_jsonld"]):
                if v["findings"][:1] != [{"code": "unparseable_json", "path": []}]:
                    json.loads(schema_pages_oracle.expand(text))


if __name__ == "__main__":
    unittest.main()
