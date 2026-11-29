"""SEO-C3 AI crawler access corpus: determinism, class counts, the oracle agreeing with the planted key, and fixture
safety of the robots.txt bodies (which the shared scan cannot read, since they are base64)."""

from __future__ import annotations

import base64
import copy
import re
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import ai_crawlers, ai_crawlers_oracle, build, common

CONFIGS, KEY = ai_crawlers.generate("dev-a")
PLANTED_ODD = set(ai_crawlers.INVISIBLES) | set(ai_crawlers.SEPARATORS) | {"\udcff", "\ufeff", "\r"} | \
    {ch for _i, ch in ai_crawlers.LOOKALIKE.values()} | \
    {ch for row in ai_crawlers.MIXED_SPELLING for ch in "".join(row[:2]) if not ch.isascii()} | \
    {ch for form in ai_crawlers.STAR_FORMS for ch in form if not ch.isascii()} | set(ai_crawlers.LINE_SEPARATORS) | \
    {ch for key in ai_crawlers.LENIENT_KEYS for ch in key if not ch.isascii()} | \
    {ch for rules, _p, _o in ai_crawlers.ROBOTS_CC_CASES for ch in "".join(rules) if not ch.isascii()}


def body(cfg: dict) -> str:
    return base64.b64decode("".join(cfg["robots"]["body_b64_lines"])).decode("utf-8", "surrogateescape")


class Corpus(unittest.TestCase):
    def test_rcc10_a_disallow_ending_in_index_html_derives_nothing(self):
        """AEGIS C3 round 10: the oracle's index rule applies to allows only (the same cases as the gate's test)."""
        cases = (("Allow: /shop", "Disallow: /%73hop/", "Disallow: /shop/index.html"),
                 ("Allow: /shop", "Disallow: /%73hop/", "Disallow: /shop/index.htm?x"),
                 ("Allow: /s", "Disallow: /%73hop/", "Disallow: /*/index.html"))
        for rules in cases:
            pairs = [(r.startswith("Allow"), r.split(":", 1)[1].strip()) for r in rules]
            self.assertFalse(ai_crawlers_oracle.robots_cc_blocks(pairs, "/shop/"), rules)
            for name in ai_crawlers.CRAWLERS:
                text = f"User-agent: {name}\n" + "\n".join(rules) + "\n"
                cfg = {"paths": ["/shop/"], "robots": {"status": 200, "redirects": 0, "body_b64_lines": [
                    base64.b64encode(text.encode("utf-8")).decode("ascii")]}}
                reasons, blocked = ai_crawlers_oracle.robots_reasons(cfg, name)
                self.assertEqual((reasons, blocked), ({"reader_disagreement"}, set()), (rules, name))

    def test_the_vendored_fold_is_byte_identical_to_seo_py(self):
        """The oracle reads user-agent letters with the gate's own fold (AEGIS C3 round 3); a drifted copy would let
        the two disagree, so the bytes are pinned to services/seo-py/src/lookalikes.py."""
        here = Path(__file__).resolve().parents[1] / "poolgen" / "lookalikes.py"
        seo = Path(__file__).resolve().parents[3] / "services" / "seo-py" / "src" / "lookalikes.py"
        self.assertEqual(here.read_bytes(), seo.read_bytes())


    def test_same_seed_same_bytes_and_seeds_differ(self):
        a = build.render("dev-a")
        self.assertEqual(a["seo_c3_crawler_configs.jsonl"], build.render("dev-a")["seo_c3_crawler_configs.jsonl"])
        self.assertNotEqual(a["seo_c3_answers.jsonl"], build.render("dev-b")["seo_c3_answers.jsonl"])

    def test_size_and_every_crawler(self):
        self.assertEqual(len(CONFIGS), 220)
        self.assertEqual(len({c["config_id"] for c in CONFIGS}), 220)
        for cfg, k in zip(CONFIGS, KEY):
            self.assertEqual(list(cfg["crawlers"]), list(ai_crawlers.CRAWLERS))
            self.assertEqual(set(k["crawlers"]), set(ai_crawlers.CRAWLERS))
            self.assertEqual(set(cfg["crawlers"]["Google-Extended"]), {"want"})     # sends no requests

    def test_class_counts(self):
        verdicts = Counter(a["verdict"] for k in KEY for a in k["crawlers"].values())
        self.assertEqual(sum(verdicts.values()), 1100)
        for v in ("reachable", "blocked", "review"):
            self.assertGreater(verdicts[v], 100, verdicts)
        findings = Counter(a["finding"] for k in KEY for a in k["crawlers"].values())
        self.assertEqual(set(findings), {"ok", "blocked_but_wanted", "reachable_but_unwanted", "person_checks"})
        reasons = Counter(r for k in KEY for a in k["crawlers"].values() for r in a["reasons"])
        self.assertEqual(set(reasons), {
            "robots_disallowed", "robots_unreachable", "robots_not_fetched", "robots_rate_limited",
            "robots_redirect_unresolved", "robots_over_limits", "robots_suspect_rule", "robots_ambiguous_user_agent",
            "path_ambiguous_encoding", "cdn_blocks", "waf_blocks", "bot_fight_blocks", "probe_denied",
            "spoofed_probe_denied", "probe_conflict", "probe_inconclusive", "baseline_not_ok",
            "baseline_not_fetched", "probe_not_fetched", "edge_not_reported", "specificity_ambiguous",
            "line_separator", "reader_disagreement", "long_line"})
        self.assertGreaterEqual(min(reasons.values()), 5, reasons)

    def test_every_scenario_is_scheduled_exactly(self):
        for label, table in (("robots-plan", ai_crawlers.ROBOTS_SCENARIOS), ("http-plan", ai_crawlers.HTTP_SCENARIOS)):
            plan = ai_crawlers._schedule(common.Stream(f"{ai_crawlers.POOL_ID}|dev-a").child(label), table)
            want = Counter(dict(table))
            want["base"] = ai_crawlers.CONFIGS - sum(n for _s, n in table)
            self.assertEqual(Counter(plan), want)

    def test_key_is_proven_on_dev_and_fresh_seeds(self):
        for seed in ("dev-a", "dev-b", "dev-c", secrets.token_hex(16)):
            with self.subTest(seed=seed[:6]):
                self.assertEqual(ai_crawlers_oracle.check(*ai_crawlers.generate(seed)), [])

    def test_the_oracle_notices_a_corrupted_subject(self):
        """Negative controls: change what the crawler would see and the planted key no longer holds."""
        def first(pred):
            return next(i for i, (c, k) in enumerate(zip(CONFIGS, KEY)) if pred(c, k))
        cases = []
        i = first(lambda c, k: k["crawlers"]["ClaudeBot"]["verdict"] == "reachable" and c["robots"]
                  and c["robots"]["status"] == 200)
        bad = copy.deepcopy(CONFIGS)
        bad[i]["robots"]["body_b64_lines"] = [base64.b64encode(b"User-agent: ClaudeBot\nDisallow: /\n").decode()]
        cases.append(bad)
        bad = copy.deepcopy(CONFIGS)
        bad[i]["crawlers"]["ClaudeBot"]["edge"] = [{"layer": "waf", "rule_id": "x", "action": "block"}]
        cases.append(bad)
        bad = copy.deepcopy(CONFIGS)
        bad[i]["robots"] = None
        cases.append(bad)
        j = first(lambda c, k: "waf_blocks" in k["crawlers"]["OAI-SearchBot"]["reasons"] or
                  "waf_blocks" in k["crawlers"]["ClaudeBot"]["reasons"])
        bad = copy.deepcopy(CONFIGS)
        for c in bad[j]["crawlers"].values():
            if c.get("probe"):
                c["probe"]["status"] = 200
        cases.append(bad)
        for n, bad in enumerate(cases):
            with self.subTest(case=n):
                self.assertTrue(ai_crawlers_oracle.check(bad, KEY))

    def test_the_wave1_gaps_are_planted(self):
        """Classes where a reader that follows Wave 1's parser alone would answer wrong are present."""
        text = " ".join(body(c) for c in CONFIGS if c["robots"])
        for marker in ("Crawl-delay: 10", "\ufeff", "%2F", "%7E", "/*a*b*c*d", "User-agent: /tools"):
            self.assertIn(marker, text, marker)
        self.assertTrue(any(sep in text for sep in ai_crawlers.SEPARATORS))
        self.assertTrue(any("\r" in body(c) for c in CONFIGS if c["robots"]))

    def test_subject_carries_no_answer_words(self):
        text = "".join(common.canonical_json(c) for c in CONFIGS).lower()
        for word in ("verdict", "finding", "reasons", "blocked_paths", "scenario", "planted", "expected"):
            self.assertNotIn(word, text, word)

    def test_robots_bodies_are_fixture_safe(self):
        """Decoded bodies: every host after a scheme is reserved; no IP, email or long digit run; the only characters
        outside printable ASCII, tab and LF are the ones the generator plants on purpose."""
        for cfg in CONFIGS:
            self.assertEqual(cfg["fixture"], common.FIXTURE_LABEL)
            self.assertTrue(common.is_fixture_domain(cfg["site"].split("/")[2]))
            if not cfg["robots"]:
                continue
            text = body(cfg)
            for host in re.findall(r"[a-z]+://([^/\s]+)", text, re.IGNORECASE):
                self.assertTrue(common.is_fixture_domain(host), host)
            self.assertFalse(re.search(r"\d{7,}|\d+\.\d+\.\d+\.\d+|@", text), cfg["config_id"])
            odd = {ch for ch in text if not (" " <= ch <= "~" or ch in "\t\n")}
            self.assertLessEqual(odd, PLANTED_ODD, (cfg["config_id"], odd))


if __name__ == "__main__":
    unittest.main()
