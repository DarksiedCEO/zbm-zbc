"""CI-3 briefing bundles: determinism, sizes, every planted kind on the DEV seeds and a fresh seed, the key proven by
the independent oracle, tampering caught, and negative controls (oracles missing one rule disagree with the key)."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import ci_brief, ci_brief_oracle, common

FRESH = secrets.token_hex(16)
SEEDS = ("dev-a", "dev-b", "dev-c", FRESH)
DATA = {s: ci_brief.generate(s) for s in SEEDS}
CODES = {"no_page", "no_link", "link_unusable", "proposal_unknown_change", "proposal_link_mismatch",
         "proposal_competitor_mismatch", "malformed", "proposal_conflict"}


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_seed_changes_everything(self):
        self.assertEqual(common.canonical_json(ci_brief.generate("dev-a")), common.canonical_json(DATA["dev-a"]))
        self.assertNotEqual(common.canonical_json(DATA[FRESH][1]), common.canonical_json(DATA["dev-a"][1]))

    def test_sizes_and_the_big_bundles_overflow_any_cap(self):
        for seed, (bundles, key) in DATA.items():
            self.assertEqual(len(bundles), ci_brief.BUNDLES + ci_brief.BIG, seed)
            big = [k for k in key if len(k["lines"]) >= 70]
            self.assertGreaterEqual(len(big), ci_brief.BIG, seed)        # 70+ lines, most of them 13-word price rises: > 450 words

    def test_every_record_is_fixture_shaped(self):
        for b in DATA["dev-a"][0]:
            self.assertEqual(b["fixture"], common.FIXTURE_LABEL)
            self.assertEqual(set(b), {"fixture", "pool", "bundle_id", "week_of", "reports", "pages", "proposals",
                                      "events", "lane"})
            for p in b["proposals"]:
                self.assertEqual(set(p), {"proposal_id", "change_id", "evidence_url", "competitor", "agent", "bar_id",
                                          "current_bar", "suggested_bar", "reason", "decision"})
            for r in b["reports"]:
                self.assertEqual(set(r), {"page_id", "version", "status", "changes", "reasons", "compared_to"})


class Planted(unittest.TestCase):
    def test_every_kind_on_every_seed(self):
        for seed, (bundles, key) in DATA.items():
            with self.subTest(seed=seed):
                self.assertEqual({u["class"] for k in key for u in k["urgent"]},
                                 {"price_cut", "lane_feature", "funding", "acquisition", "incomplete", "relisted",
                                  "new_plan", "listing"})
                self.assertEqual({d["code"] for k in key for d in k["dropped"]}, CODES)
                self.assertEqual({x["section"] for k in key for x in k["lines"]}, set(ci_brief.SECTIONS))
                dups = [d for k in key for d in k["duplicates"]]
                self.assertTrue(any(d.startswith("page-") for d in dups))
                self.assertTrue(any(d.startswith("prop-") for d in dups))
                merged = Counter(x["section"] for k in key for x in k["lines"] if len(x["source_ids"]) > 1)
                self.assertGreater(merged["urgent"], 0)                 # the same funding under two ids
                self.assertGreater(merged["changes"], 0)                # the same price rise on two pages
                counts = Counter()
                for k in key:
                    counts.update(k["counts"])
                self.assertTrue(all(counts[c] > 0 for c in ("baseline", "no_change", "refused", "no_gap")))
                reports = [r for b in bundles for r in b["reports"]]
                self.assertTrue(any(r["status"] == "needs_review" and r["changes"] for r in reports))
                self.assertTrue(any(r["status"] == "needs_review" and not r["changes"] for r in reports))
                pages = [p for b in bundles for p in b["pages"]]
                self.assertTrue(any('"' in (p["competitor"] or "") for p in pages))
                self.assertTrue(any(p["url"] and p["url"].startswith("ftp://") for p in pages))
                props = [p for b in bundles for p in b["proposals"]]
                self.assertTrue(any(p["agent"] is None and p["evidence_url"] for p in props))   # CI-2, no row
                self.assertTrue(any(p["evidence_url"] is None for p in props))                  # CI-2, no link
                self.assertTrue(all("/v" in p["change_id"] and "#" in p["change_id"] for p in props))
                review_held = [x for k in key for x in k["lines"] if x["section"] == "person_checks"
                               and any("/v" in i and "#" not in i for i in x["source_ids"])
                               and any(i.startswith("prop-") for i in x["source_ids"])]
                self.assertTrue(review_held)                            # a CI-2 record held with its review
                self.assertTrue(any(len(p["reason"]) > 500 for p in props))
                comps = [p["competitor"] for p in pages if isinstance(p["competitor"], str)]
                self.assertTrue(any(200 < len(c) <= 500 for c in comps) and any(len(c) > 500 for c in comps))
                self.assertTrue(any("/" in c or ".test" in c for c in comps))
                self.assertTrue(any(p["competitor"] is None for p in pages))
                self.assertTrue(any(p["decision"] not in ("propose", "no_gap", "andre_decides") for p in props))
                events = [e for b in bundles for e in b["events"]]
                self.assertTrue(any(e["kind"] not in ("funding", "acquired", "acquired_by") for e in events))
                unlinked = [u for k in key for u in k["unlinked_urgent"]]
                self.assertEqual({u["class"] for u in unlinked}, {"price_cut", "lane_feature", "funding"})
                urls = [p["url"] for p in pages if isinstance(p["url"], str)]
                self.assertTrue(any("#" in u for u in urls) and any(u.startswith("HTTPS://") for u in urls))
                self.assertTrue(any(u.endswith("?token=fixture") for u in urls))
                self.assertTrue(any(p["suggested_bar"] and '"' in p["suggested_bar"] for p in props))
                lanes = [x for b in bundles for x in b["lane"]["ours"]]
                self.assertTrue(any(x != x.lower() for x in lanes) and any(x == x.lower() for x in lanes))

    def test_multi_version_weeks_are_one_line_per_item(self):
        """Ruling ci-3-r3 item 1: an item changed in several versions is one line on its NET change; a price back
        where it started is never urgent; a cut a later review moves back is held and still urgent."""
        for seed, (bundles, key) in DATA.items():
            with self.subTest(seed=seed):
                def versions(ids):
                    return {i.split("#")[0] for i in ids if "#" in i}
                multi = [x for k in key for x in k["lines"] if len({v.rsplit("/v", 1)[0] for v in versions(x["source_ids"])}) == 1
                         and len(versions(x["source_ids"])) > 1]
                self.assertTrue(any(x["section"] == "urgent" for x in multi))
                self.assertTrue(any(x["section"] == "changes" for x in multi))
                rid_changes = {}
                for b in bundles:
                    for r in b["reports"]:
                        rid_changes[f"{r['page_id']}/v{r['version']}"] = r
                reverted = [x for x in multi if x["section"] == "changes" and all(
                    c["type"] == "price_change" for v in versions(x["source_ids"]) for c in rid_changes[v]["changes"])]
                self.assertTrue(reverted)
                for x in reverted:
                    cs = [rid_changes[v]["changes"][0] for v in sorted(versions(x["source_ids"]))]
                    self.assertGreaterEqual(cs[-1]["to"], cs[0]["from"])

    def test_held_urgent_and_review_cuts(self):
        """A price cut whose competitor holds a quote mark is urgent; a cut on a review is never an urgent LINE, and is
        alerted (numberless, by its change id) unless its plan's class is already alerted (ruling ci-3-r11 item 1)."""
        bundles, key = DATA["dev-a"]
        urgent_ids = {i for k in key for u in k["urgent"] for i in u["source_ids"]}
        line_ids = {i for k in key for x in k["lines"] if x["section"] == "urgent" for i in x["source_ids"]}
        review_cuts = 0
        for b in bundles:
            pages = {p["page_id"]: p for p in b["pages"]}
            for r in b["reports"]:
                rid = f"{r['page_id']}/v{r['version']}"
                if r["status"] == "needs_review":
                    self.assertNotIn(rid, urgent_ids)
                    self.assertFalse({f"{rid}#{n}" for n in range(len(r["changes"]))} & line_ids)
                    review_cuts += sum(f"{rid}#{n}" in urgent_ids for n, c in enumerate(r["changes"])
                                       if c["type"] == "price_change" and c["to"] < c["from"])
                elif r["status"] == "changed" and '"' in (pages.get(r["page_id"], {}).get("competitor") or ""):
                    self.assertIn(f"{rid}#0", urgent_ids)
        self.assertGreater(review_cuts, 0)


class RoundFour(unittest.TestCase):
    def test_gaps_relists_and_two_hold_reasons_on_every_seed(self):
        """Ruling ci-3-r4: a page with a version missing (one held line, alerted), a plan removed and listed again
        (held per plan, alerted), a cut on a plan later delisted (held per plan, alerted) and two held reasons in one
        version (two lines) are planted on every seed."""
        for seed, (bundles, key) in DATA.items():
            with self.subTest(seed=seed):
                gaps = [r for b in bundles for r in b["reports"] if r["status"] == "changed" and
                        r["compared_to"] not in {x["version"] for x in b["reports"] if x["page_id"] == r["page_id"]}]
                self.assertTrue(gaps)
                held_alerts = [u for k in key for u in k["urgent"] if not any(
                    u["source_ids"] == x["source_ids"] for x in k["lines"] if x["section"] == "urgent")]
                self.assertTrue(held_alerts)
                self.assertTrue(any(u["class"] == "incomplete" for u in held_alerts))
                for k in key:
                    for u in k["urgent"]:
                        if u in held_alerts and u["class"] == "incomplete":       # keyed by report ids
                            self.assertTrue(all("#" not in i for i in u["source_ids"]))
                        elif u in held_alerts and u["class"] in ("price_cut", "lane_feature", "new_plan", "relisted",
                                                                  "listing"):
                            # its plan's ids, every report's (ruling ci-3-r10): each on a line, or its review's line
                            seen = {i for x in k["lines"] for i in x["source_ids"]}
                            self.assertTrue(all(i in seen or i.split("#")[0] in seen for i in u["source_ids"]))
                two = [k for k in key if any(
                    a["section"] == b["section"] == "urgent" and a is not b and
                    {i.split("#")[0] for i in a["source_ids"]} == {i.split("#")[0] for i in b["source_ids"]}
                    for a in k["lines"] for b in k["lines"])]
                self.assertTrue(two)

    def test_a_parity_name_followed_by_a_path_or_a_dot_and_letter_keeps_its_shape(self):
        for text in ("Import from Smith.ai/pricing", "see Smith.ai.com", "Podium.com/x"):
            self.assertFalse(ci_brief_oracle.clean_text(text, (set(), set())), text)
        for text in ("Import from Smith.ai", "Smith.ai. Next", "Smith.ai, then Podium."):
            self.assertTrue(ci_brief_oracle.clean_text(text, (set(), set())), text)


class Proven(unittest.TestCase):
    def test_key_is_proven_on_every_seed(self):
        for seed, (bundles, key) in DATA.items():
            self.assertEqual(ci_brief_oracle.check(bundles, key), [], seed)

    def test_tampering_is_caught(self):
        bundles, key = DATA["dev-a"]
        i = next(n for n, k in enumerate(key) if k["urgent"] and k["dropped"] and len(k["lines"]) > 1)
        edits = [lambda k: k["urgent"].pop(), lambda k: k["dropped"].pop(), lambda k: k["lines"].reverse(),
                 lambda k: k["lines"][0].update(section="changes" if k["lines"][0]["section"] != "changes" else "urgent"),
                 lambda k: k["urgent"][0].update(**{"class": "funding" if k["urgent"][0]["class"] != "funding"
                                                    else "price_cut"}),
                 lambda k: k["counts"].update(refused=k["counts"]["refused"] + 1),
                 lambda k: k["duplicates"].append("prop-0000000000000000"), lambda k: k.pop("counts")]
        j = next(n for n, k in enumerate(key) if k["unlinked_urgent"])
        edits += [lambda k: k["unlinked_urgent"].pop(), lambda k: k["unlinked_urgent"].append(
            {"class": "price_cut", "source_id": "evt-0000000000000000"})]
        for n, edit in enumerate(edits):
            bad = copy.deepcopy(key)
            edit(bad[j if n >= len(edits) - 2 else i])
            with self.subTest(edit=n):
                self.assertTrue(ci_brief_oracle.check(bundles, bad))
        self.assertTrue(ci_brief_oracle.check(bundles, key[:-1]))


class NegativeControls(unittest.TestCase):
    """An oracle missing one rule must disagree with the key, so the key really depends on that rule."""

    def _disagrees(self, target, replacement):
        with mock.patch.object(ci_brief_oracle, target, replacement):
            return any(ci_brief_oracle.check(*DATA[s]) for s in ("dev-a", "dev-b", "dev-c"))

    def test_no_case_folding_of_the_lane(self):
        self.assertTrue(self._disagrees("fold", lambda x: x))

    def test_every_link_usable(self):
        self.assertTrue(self._disagrees("usable", lambda u: isinstance(u, str)))

    def test_ci1s_stricter_link_rule(self):
        """A rule that refuses what CI-2 accepts (a fragment, an upper-case scheme) disagrees with the key."""
        real = ci_brief_oracle.usable
        self.assertTrue(self._disagrees("usable", lambda u: real(u) and "#" not in u and u.startswith(("http:", "https:"))))

    def test_no_plan_or_text_shape_rule(self):
        for rule, plain in (("clean_plan", ci_brief_oracle.clean), ("clean_text", lambda t, _h: ci_brief_oracle.clean(t))):
            with self.subTest(rule=rule):
                self.assertTrue(self._disagrees(rule, plain))

    def test_every_name_printable(self):
        self.assertTrue(self._disagrees("clean", lambda t: True))

    def test_no_domain_or_long_name_rule(self):
        self.assertTrue(self._disagrees("clean_name", ci_brief_oracle.clean_chars))

    def test_no_net_rule(self):
        """Every change its own item (no netting over versions, no folding into a delisted plan) disagrees."""
        real = ci_brief_oracle.item_of
        self.assertTrue(self._disagrees("item_of", lambda c: None if real(c) is None else (*real(c), id(c))))

    def test_no_chain_completeness_rule(self):
        """Ruling ci-3-r4 item 1: an oracle that nets items across a gap in the chain disagrees with the key."""
        self.assertTrue(self._disagrees("chain_complete", lambda rs: True))

    def test_no_plan_hold_rule(self):
        """Ruling ci-3-r4 item 1: an oracle that nets the items of a delisted or relisted plan disagrees."""
        self.assertTrue(self._disagrees("plan_held", lambda moves, has_items: None))

    def test_held_reasons_merged(self):
        """Ruling ci-3-r4 item 2: an oracle that merges a review hold and a disagreement hold disagrees."""
        self.assertTrue(self._disagrees("hold_reason", lambda under_review: "held"))

    def test_no_hole_rule(self):
        """Ruling ci-3-r5 item 3: an oracle that ignores reports dropped as malformed disagrees with the key."""
        self.assertTrue(self._disagrees("holes", lambda ids, page_of: {}))

    def test_first_and_last_shipped_entry_rule(self):
        """Ruling ci-3-r5 item 2: the round-4 rule (first and last entries both "Shipped:") disagrees with the key."""
        real = ci_brief_oracle.settle

        def old(it, ch, ours, known):
            if it[0] == "feat" and it[1] is None and ch[0]["type"] != ch[-1]["type"]:
                return "changes", None, [it[2]], (ch[0]["type"], ch[-1]["type"])
            return real(it, ch, ours, known)
        self.assertTrue(self._disagrees("settle", old))

    def test_no_relist_alert(self):
        """Ruling ci-3-r6 item 1: an oracle that does not alert a relisted plan disagrees with the key."""
        self.assertTrue(self._disagrees("relisted", lambda moves: False))

    def test_case_sensitive_feature_items(self):
        """Ruling ci-3-r6 item 3: an oracle that keys features by their exact text disagrees with the key."""
        real = ci_brief_oracle.item_of
        self.assertTrue(self._disagrees("item_of", lambda c: ("feat", c.get("plan"), c["feature"])
                                        if c["type"] in ("new_feature", "removed_feature") else real(c)))

    def test_no_new_plan_alert(self):
        """Ruling ci-3-r7 item 1: an oracle that does not alert a plan listed now and not at the start disagrees."""
        self.assertTrue(self._disagrees("now_listed_not_at_start", lambda moves: False))

    def test_last_change_decides_a_plan_feature(self):
        """Ruling ci-3-r7 item 2: an oracle that reads a feature's state from its last change disagrees."""
        def old(changes, ours, known):          # round 6: the folded item's changes must alternate one by one
            state = changes[0]["type"] != "new_feature"
            for c in changes:
                if (c["type"] == "new_feature") == state:
                    return None
                state = not state
            return "changes", None, sorted({c["feature"] for c in changes}), ("old", changes[-1]["feature"])
        self.assertTrue(self._disagrees("plan_feature", old))

    def test_every_record_well_formed(self):
        for rule in ("report_ok", "proposal_ok", "event_ok"):
            with self.subTest(rule=rule):
                self.assertTrue(self._disagrees(rule, lambda r: True))


if __name__ == "__main__":
    unittest.main()
