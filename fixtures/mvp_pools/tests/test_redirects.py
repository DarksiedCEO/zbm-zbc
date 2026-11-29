"""SEO-X4 redirect / 404 / migration set: determinism, class coverage, the traps, and the oracle proving the key."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import common, redirects, redirects_oracle

SITES, KEY = redirects.generate("dev-a")
ROWS = [u for k in KEY for u in k["urls"]]
FRESH = secrets.token_hex(16)


def combos(key):
    return Counter((u["state"], u["action"], u["reason"]) for k in key for u in k["urls"])


class Shape(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(common.canonical_json(redirects.generate("dev-a")), common.canonical_json((SITES, KEY)))
        self.assertNotEqual(common.canonical_json(redirects.generate("dev-b")[1]), common.canonical_json(KEY))

    def test_fifty_maps_and_at_least_five_hundred_url_rows(self):
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            subjects, key = redirects.generate(seed)
            self.assertEqual(len(subjects), 50)
            self.assertGreaterEqual(sum(len(k["urls"]) for k in key), 500)
            for s, k in zip(subjects, key):
                self.assertEqual(len(s["old_urls"]), len(k["urls"]))
                self.assertTrue(10 <= len(s["old_urls"]) <= 16)

    def test_every_answer_class_is_present_on_every_seed(self):
        want = {("ok", "none", "ok"), ("ok_redirect", "none", "ok_redirect"), ("ok", "redirect", "migrate"),
                ("not_found", "redirect", "fix_404"), ("redirect_to_not_found", "redirect", "fix_broken_redirect"),
                ("chain", "redirect", "collapse_chain"), ("loop", "redirect", "break_loop"),
                ("loop", "person", "no_matching_page"), ("soft_404", "redirect", "fix_soft_404"),
                ("temporary_redirect", "redirect", "make_permanent"), ("soft_404", "person", "no_matching_page"),
                ("not_found", "person", "no_matching_page"), ("not_found", "person", "ambiguous_target"),
                ("not_found", "person", "no_content_key"), ("unverified", "person", "no_content_key"),
                ("not_found", "person", "target_not_live"), ("not_found", "person", "inventory_conflict"),
                ("soft_404", "person", "inventory_conflict"), ("soft_404", "person", "source_is_live_page"),
                ("unknown", "person", "crawl_unusable")}
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            got = combos(redirects.generate(seed)[1])
            self.assertEqual(set(got), want, seed)
            self.assertGreaterEqual(min(got.values()), 2, seed)

    def test_the_deck_plants_every_class_twice_on_any_seed(self):
        """Coverage is by construction, not by chance (a random seed used to miss a rare class about 1 time in 150)."""
        for i in range(40):
            got = combos(redirects.generate(f"coverage-{i}")[1])
            self.assertEqual(len(got), 20)
            self.assertGreaterEqual(min(got.values()), 2)

    def test_no_answer_field_in_the_subject(self):
        text = common.canonical_json(SITES)
        for word in ("state", "reason", "action", "hops", "planted", "fix_", "person"):
            self.assertNotIn(f'"{word}', text)

    def test_labelled_and_fictional(self):
        for s in SITES:
            self.assertEqual(s["fixture"], common.FIXTURE_LABEL)
            for e in s["old_urls"] + s["new_urls"] + s["crawl"]:
                self.assertTrue(common.is_fixture_domain(urlsplit(e["url"]).hostname))


class Traps(unittest.TestCase):
    def test_alias_forms_are_the_same_url_and_need_no_redirect(self):
        aliases = [u for u in ROWS if u["action"] == "none" and u["reason"] == "ok"
                   and redirects_oracle.norm(u["old_url"]) != u["old_url"]]
        forms = {"upper host": 0, "port": 0, "empty path": 0, "upper scheme": 0}
        for u in aliases:
            p = urlsplit(u["old_url"])
            forms["upper host"] += any(c.isupper() for c in p.netloc)
            forms["port"] += ":443" in p.netloc
            forms["empty path"] += p.path == ""
            forms["upper scheme"] += u["old_url"].startswith("HTTPS")
        self.assertTrue(all(forms.values()), forms)

    def test_case_and_slash_variants_are_other_urls(self):
        case = slash = 0
        for u in ROWS:
            if u["action"] == "redirect" and u["target"]:
                o, t = urlsplit(u["old_url"]), urlsplit(u["target"])
                if o.netloc == t.netloc and o.path != t.path:
                    case += o.path.lower() == t.path.lower()
                    slash += o.path.rstrip("/") == t.path.rstrip("/")
        self.assertGreater(case, 5)
        self.assertGreater(slash, 5)
        self.assertTrue(any(u["state"] == "ok_redirect" and urlsplit(u["old_url"]).path + "/"
                            == urlsplit(u["hops"][0]).path for u in ROWS))

    def test_query_urls_share_a_path_and_map_apart(self):
        shared = 0
        for s, k in zip(SITES, KEY):
            paths = Counter(urlsplit(e["url"]).path for e in s["old_urls"] if urlsplit(e["url"]).query)
            targets = {u["target"] for u in k["urls"] if urlsplit(u["old_url"]).query and u["target"]}
            if paths and max(paths.values()) > 1 and len(targets) > 1:
                shared += 1
        self.assertGreater(shared, 3)

    def test_home_is_never_a_target_for_another_topic(self):
        """The 'send everything home' trap: unmatched topics, existing redirects to home, and parents all go to a
        person; the only redirects to a home page come from a home URL."""
        homes = 0
        for s, k in zip(SITES, KEY):
            keys = {redirects_oracle.norm(e["url"]): e["key"] for e in s["new_urls"]}
            olds = {e["url"]: e["key"] for e in s["old_urls"]}
            for u in k["urls"]:
                if u["target"] and keys[redirects_oracle.norm(u["target"])] == "home":
                    homes += 1
                    self.assertEqual(olds[u["old_url"]], "home")
                if u["reason"] == "no_matching_page" and u["hops"]:
                    self.assertIn(keys.get(u["hops"][-1]), ("home", None) + tuple(
                        v for v in keys.values() if v.startswith("category/")))
        self.assertGreater(homes, 3)
        self.assertTrue(any(u["reason"] == "no_matching_page" and u["hops"] and u["hops"][-1].endswith(".test/")
                            for u in ROWS))

    def test_relative_locations_are_present(self):
        rel = [r for s in SITES for r in s["crawl"] if r["location"] and r["location"].startswith("/")]
        self.assertGreater(len(rel), 50)

    def test_dependency_failures_are_present(self):
        rows = [r for s in SITES for r in s["crawl"]]
        self.assertTrue(any(r["status"] is None for r in rows))
        self.assertTrue(any(r["status"] in (500, 502, 503, 429, 403) for r in rows))
        self.assertTrue(any(r["status"] == 301 and r["location"] is None for r in rows))
        crawled = {redirects_oracle.norm(r["url"]) for s in SITES for r in s["crawl"]}
        self.assertTrue(any(redirects_oracle.norm(e["url"]) not in crawled for s in SITES for e in s["old_urls"]))

    def test_every_planned_target_is_a_live_new_page_and_never_the_source(self):
        for s, k in zip(SITES, KEY):
            crawl = {redirects_oracle.norm(r["url"]): r for r in s["crawl"]}
            new = {redirects_oracle.norm(e["url"]) for e in s["new_urls"]}
            sources = {redirects_oracle.norm(u["old_url"]) for u in k["urls"] if u["action"] == "redirect"}
            for u in k["urls"]:
                if u["action"] == "redirect":
                    t = redirects_oracle.norm(u["target"])
                    self.assertIn(t, new)
                    self.assertEqual(crawl[t]["status"], 200)
                    self.assertNotIn(t, sources)


class OracleProvesTheKey(unittest.TestCase):
    def test_dev_and_fresh_seeds(self):
        for seed in ("dev-a", "dev-b", "dev-c", FRESH, "x4-1", "x4-2"):
            self.assertEqual(redirects_oracle.check(*redirects.generate(seed)), [], seed)

    def test_every_field_tamper_is_caught(self):
        for i, u in enumerate(KEY[0]["urls"]):
            for field, value in u.items():
                bad = copy.deepcopy(KEY)
                bad[0]["urls"][i][field] = (value + "x" if isinstance(value, str) else
                                            value[:-1] if value else ["x"] if isinstance(value, list) else "x")
                with self.subTest(row=i, field=field):
                    self.assertTrue(redirects_oracle.check(SITES, bad))

    def test_corrupted_subject_is_caught(self):
        def first(pred):
            for si, s in enumerate(SITES):
                for ri, r in enumerate(s["crawl"]):
                    if pred(r):
                        return si, ri
            raise AssertionError("no such row")
        ok_pages = {redirects_oracle.norm(u["old_url"]) for k in KEY for u in k["urls"] if u["state"] == "ok"}
        single = {redirects_oracle.norm(u["old_url"]) for k in KEY for u in k["urls"] if u["state"] == "ok_redirect"}
        for pred, change in ((lambda r: r["status"] == 404, {"status": 200}),
                             (lambda r: redirects_oracle.norm(r["url"]) in ok_pages, {"key": "item/other/thing"}),
                             (lambda r: redirects_oracle.norm(r["url"]) in single, {"status": 302}),
                             (lambda r: r["status"] is None, {"status": 503, "location": None})):
            si, ri = first(pred)
            bad = copy.deepcopy(SITES)
            bad[si]["crawl"][ri].update(change)
            if change == {"status": 503, "location": None}:
                self.assertEqual(redirects_oracle.check(bad, KEY), [])     # both are "unknown": the same answer
                continue
            with self.subTest(change=change):
                self.assertTrue(redirects_oracle.check(bad, KEY))

    def test_rows_added_or_dropped_are_caught(self):
        self.assertTrue(redirects_oracle.check(SITES, KEY[1:]))
        bad = copy.deepcopy(KEY)
        bad[0]["urls"] = bad[0]["urls"][1:]
        self.assertTrue(redirects_oracle.check(SITES, bad))


if __name__ == "__main__":
    unittest.main()
