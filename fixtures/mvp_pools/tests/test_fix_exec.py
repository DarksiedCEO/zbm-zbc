"""SEO-X1 fix-executor pool: determinism, class counts, the oracle proving the planted key (and noticing tampering),
and the decoded strings passing the shared fixture-safety scan."""

from __future__ import annotations

import copy
import re
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from poolgen import build, common, fix_exec, fix_exec_oracle   # noqa: E402
import test_pools                                               # noqa: E402   # its FixtureSafety scan is reused; its tests run there

SEED = "dev-a"
SUBJ, KEY = fix_exec.generate(SEED)
CLASSES = fix_exec.classes(SEED)
PLAIN_KEY = [fix_exec.decode_row(k) for k in KEY]

REFUSAL_CLASSES = {"approval_missing", "not_approved", "approval_wrong_store", "approval_mismatch", "approver_unnamed",
                   "approval_expired", "approval_reused", "diff_not_approved", "out_of_scope", "forbidden_resource",
                   "resource_not_found", "stale_base", "no_change", "conflicting_fixes", "redirect_chain",
                   "redirect_loop", "redirect_off_domain", "redirect_invalid", "jsonld_invalid", "robots_blocks_site",
                   "robots_blocks_wanted_crawler", "robots_unverifiable", "value_too_long",
                   "redirect_target_ambiguous", "redirect_duplicate", "robots_blocks_content",
                   "store_redirects_unreadable", "robots_rule_after_default_block", "robots_dangling_group",
                   "rollback_not_possible"}

# Dotted tokens in this set's decoded strings that are not hosts: the JSON-LD vocabulary IRI the spec requires, Liquid
# variables of Shopify's default robots template and of the JSON-LD Liquid case, and theme / sitemap file names.
# Everything else is scanned as is.
NOT_HOSTS = (re.compile(r"https?://schema\.org/?"), re.compile(r"\brobots\.default_groups\b"),
             re.compile(r"\bgroup\.(?:user_agent|rules|sitemap)\b"), re.compile(r"\bshop\.name\b"),
             re.compile(r"\b[a-z0-9_-]+(?:\.[a-z0-9_-]+)*\.(?:liquid|json|xml)\b"),
             re.compile(r"\{\{[^}]*\}\}"))          # a Liquid output tag (the JSON-LD Liquid case)


class Determinism(unittest.TestCase):
    def test_same_seed_same_bytes(self):
        self.assertEqual(fix_exec.generate(SEED), fix_exec.generate(SEED))

    def test_pinned(self):
        pins = build.load_seeds()["dev_seeds"]
        for seed in pins:
            self.assertEqual(build.digests(seed)["fix_exec_scenarios.jsonl"], pins[seed]["fix_exec_scenarios.jsonl"])
            self.assertEqual(build.digests(seed)["fix_exec_answers.jsonl"], pins[seed]["fix_exec_answers.jsonl"])

    def test_a_fresh_seed_shares_no_ids(self):
        fresh = secrets.token_hex(16)
        s2, _ = fix_exec.generate(fresh)
        self.assertFalse({s["scenario_id"] for s in SUBJ} & {s["scenario_id"] for s in s2})
        self.assertNotIn(fresh[:8], "".join(common.canonical_json(r) for r in s2))


class Counts(unittest.TestCase):
    def test_size_and_every_class(self):
        self.assertGreaterEqual(len(SUBJ), 300)
        self.assertEqual(Counter(CLASSES), Counter(dict(fix_exec.CLASSES)))

    def test_every_fix_type_is_applied_somewhere(self):
        applied = Counter()
        plain = [fix_exec.decode_row(s) for s in SUBJ]
        for s, k in zip(plain, PLAIN_KEY):
            for f, r in zip(s["fixes"], k["fixes"]):
                if r["status"] == "applied":
                    applied[f["fix_type"]] += 1
        self.assertEqual(set(applied), set(fix_exec.FIX_TYPES))
        self.assertTrue(all(n >= 10 for n in applied.values()), applied)

    def test_every_refusal_class_and_status_is_in_the_key(self):
        reasons = Counter(r for k in PLAIN_KEY for f in k["fixes"] for r in f["reasons"])
        self.assertTrue(REFUSAL_CLASSES <= set(reasons), REFUSAL_CLASSES - set(reasons))
        self.assertIn("batch_write_failed", reasons)
        self.assertIn("rollback_not_saved", reasons)
        statuses = Counter(f["status"] for k in PLAIN_KEY for f in k["fixes"])
        self.assertEqual(set(statuses), {"applied", "refused", "not_applied", "already_applied"})
        self.assertEqual(set(Counter(k["outcome"] for k in PLAIN_KEY)), {"applied", "refused", "not_applied", "no_op"})

    def test_traps_apply_and_the_named_traps_are_present(self):
        for cls, k in zip(CLASSES, PLAIN_KEY):
            if cls in fix_exec.TRAPS:
                self.assertEqual(k["outcome"], "applied", cls)
            if cls == "redirect_chain_target":
                self.assertEqual(k["fixes"][0]["reasons"], ["redirect_chain"])
            if cls == "approval_wrong_store":
                self.assertEqual(k["fixes"][0]["reasons"], ["approval_wrong_store"])
            if cls in ("reused_prior", "reused_in_batch"):
                self.assertTrue(all(f["reasons"] == ["approval_reused"] for f in k["fixes"]))
        self.assertTrue({"whitespace_approved", "redirect_chain_target", "approval_wrong_store", "reused_prior",
                         "redirect_chain_canonical", "redirect_target_ambiguous", "redirect_duplicate",
                         "robots_blocks_content", "robots_pure_removal", "redirect_chain_stored_extras",
                         "redirect_store_unreadable", "robots_rule_after_block", "redirect_chain_stored_source",
                         "redirect_retarget_unsafe_original", "robots_dangling"} <= set(CLASSES))

    def test_stored_extras_and_unreadable_stored_targets_use_each_form(self):
        """AEGIS round 2: stored targets with '#', '?', userinfo, and 'https:/path'."""
        plain = [fix_exec.decode_row(s) for s in SUBJ]
        seen = set()
        for cls, s in zip(CLASSES, plain):
            if cls in ("redirect_chain_stored_extras", "redirect_store_unreadable"):
                for r in s["store"]["resources"]["redirect"].values():
                    tgt = r["target"]
                    seen |= {tag for tag, hit in (("frag", "#" in tgt), ("query", "?" in tgt), ("userinfo", "@" in tgt),
                                                  ("one-slash", tgt.startswith("https:/") and not tgt.startswith("https://")))
                             if hit}
        self.assertEqual(seen, {"frag", "query", "userinfo", "one-slash"})

    def test_hidden_chains_use_each_non_canonical_own_form(self):
        """AEGIS round 1: a stored redirect reaching this store over http://, an upper-case host or :443."""
        plain = [fix_exec.decode_row(s) for s in SUBJ]
        forms = set()
        for cls, s in zip(CLASSES, plain):
            if cls == "redirect_chain_canonical":
                dom = s["store"]["domain"]
                for r in s["store"]["resources"]["redirect"].values():
                    for form, tag in ((f"http://{dom}/", "http"), (f"https://{dom.upper()}/", "upper"),
                                      (f"https://{dom}:443/", "port")):
                        if r["target"].startswith(form):
                            forms.add(tag)
        self.assertEqual(forms, {"http", "upper", "port"})

    def test_dependency_failures_never_change_anything(self):
        for cls, k in zip(CLASSES, PLAIN_KEY):
            if cls in fix_exec.DEPENDENCY:
                self.assertEqual((k["outcome"], k["changed"]), ("not_applied", []))
                self.assertTrue(all(f["status"] == "not_applied" for f in k["fixes"]))

    def test_expiry_is_generated_on_the_line_and_one_second_before(self):
        self.assertIn("expired_at_boundary", CLASSES)
        self.assertIn("valid_before_boundary", CLASSES)
        plain = [fix_exec.decode_row(s) for s in SUBJ]
        for cls, s in zip(CLASSES, plain):
            if cls == "expired_at_boundary":
                self.assertEqual(s["fixes"][0]["approval"]["expires_at"], s["now"])


class OracleProvesTheKey(unittest.TestCase):
    def test_dev_and_fresh_seeds(self):
        for seed in ("dev-a", "dev-b", "dev-c", secrets.token_hex(16)):
            self.assertEqual(fix_exec_oracle.check(*fix_exec.generate(seed)), [], seed)

    def _tampered(self, mutate):
        key = copy.deepcopy(KEY)
        mutate(key)
        return fix_exec_oracle.check(SUBJ, key)

    def test_every_kind_of_tamper_is_noticed(self):
        first_refused = next(i for i, k in enumerate(KEY) if k["outcome"] == "refused")
        first_applied = next(i for i, k in enumerate(KEY) if k["outcome"] == "applied")
        mutations = [
            lambda k: k[first_refused]["fixes"][0].update(status="applied"),
            lambda k: k[first_refused]["fixes"][0].update(reasons=[]),
            lambda k: k[first_refused]["fixes"][0]["reasons"].append("stale_base"),
            lambda k: k[first_applied].update(outcome="no_op"),
            lambda k: k[first_applied]["changed"].pop(),
            lambda k: k[first_refused]["changed"].append(["product", "x", "seo_title"]),
            lambda k: k.pop(),
            lambda k: k[first_applied]["fixes"][0].update(status=True),
        ]
        for m in mutations:
            self.assertTrue(self._tampered(m))

    def test_every_row_is_checked(self):
        """Flipping the outcome of each row in turn is noticed every time (no row is skipped)."""
        for i in range(0, len(KEY), 7):
            key = copy.deepcopy(KEY)
            key[i]["outcome"] = "rollback_failed"
            self.assertTrue(fix_exec_oracle.check(SUBJ, key), i)

    def test_a_corrupted_subject_is_noticed(self):
        subj = copy.deepcopy(SUBJ)
        i = next(i for i, c in enumerate(CLASSES) if c == "clean_redirect")
        f = subj[i]["fixes"][0]
        f["new_value"] = f["resource_id"]               # now a loop; the key still says applied
        self.assertTrue(fix_exec_oracle.check(subj, KEY))


class Codec(unittest.TestCase):
    def test_round_trip_and_bad_escapes(self):
        for text in ("a.b:c\\d\ne\tf", "", "\\\\.", "no escapes"):
            self.assertEqual(fix_exec.decode(fix_exec.encode(text)), text)
        for bad in ("\\x", "end\\"):
            with self.assertRaises(ValueError):
                fix_exec.decode(bad)

    def test_the_decoded_strings_pass_the_shared_scan(self):
        seen_schema = False
        for row in SUBJ + KEY:
            for key, value in test_pools.FixtureSafety._strings(fix_exec.decode_row(row)):
                if not isinstance(value, str) or key.startswith("#"):
                    continue
                text = value.replace("\n", " ").replace("\t", " ")
                for rx in NOT_HOSTS:
                    if rx.search(text):
                        seen_schema |= "schema.org" in text
                        text = rx.sub("X", text)
                bad = test_pools.FixtureSafety.offending(key, text)
                self.assertEqual(bad, [], f"{key}: {value[:120]!r}")
        self.assertTrue(seen_schema)

    def test_subjects_carry_no_answer_fields(self):
        for s in SUBJ:
            self.assertFalse({"outcome", "status", "reasons", "changed", "class"} & set(s))
            self.assertEqual(s["fixture"], common.FIXTURE_LABEL)


if __name__ == "__main__":
    unittest.main()


class RoundThree(unittest.TestCase):
    """AEGIS round 3: non-canonical stored sources, unreadable stored sources, and retargets whose rollback is unsafe."""

    def test_the_forms_are_generated(self):
        plain = [fix_exec.decode_row(s) for s in SUBJ]
        seen = set()
        for cls, s in zip(CLASSES, plain):
            sources = list(s["store"]["resources"]["redirect"])
            if cls == "redirect_chain_stored_source":
                seen |= {tag for tag, hit in (("double-slash", any("//" in x for x in sources)),
                                              ("case", any(x.startswith("/Products/") for x in sources)),
                                              ("percent", any("%" in x for x in sources))) if hit}
            if cls == "redirect_store_unreadable":
                seen |= {tag for tag, hit in (("source-query", any("?" in x for x in sources)),
                                              ("source-escape", any("%2F" in x for x in sources)),
                                              ("backslash", any("\\" in v["target"] for v in
                                                                s["store"]["resources"]["redirect"].values()))) if hit}
            if cls == "redirect_retarget_unsafe_original":
                targets = [v["target"] for v in s["store"]["resources"]["redirect"].values()]
                seen |= {tag for tag, hit in (("forbidden-original", any(x in ("/cart", "/en/checkout", "/account/login")
                                                                         for x in targets)),
                                              ("existing-chain", any(x in sources for x in targets))) if hit}
        self.assertEqual(seen, {"double-slash", "case", "percent", "source-query", "source-escape", "backslash",
                                "forbidden-original", "existing-chain"})
