"""RR-P4 recurrence timelines: determinism, class counts, every trap present, and the key proven by the oracle."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import common, recurrence, recurrence_oracle

SEEDS = ("dev-a", "dev-b", "dev-c")
FRESH = secrets.token_hex(16)
SUBJECTS, KEY = recurrence.generate("dev-a")


def _t(text):
    return datetime.strptime(text, recurrence.ISO).replace(tzinfo=timezone.utc)


def _tampered(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, str):
        return value + "-tampered"
    if isinstance(value, list):
        return value[:-1] if value else ["tampered"]
    return "tampered"           # None and anything else


class Determinism(unittest.TestCase):
    def test_same_seed_same_pool(self):
        self.assertEqual(recurrence.generate("dev-a"), recurrence.generate("dev-a"))

    def test_different_seed_different_pool(self):
        self.assertNotEqual(recurrence.generate("dev-a"), recurrence.generate("dev-b"))

    def test_fresh_seed_shares_no_ids_with_the_dev_key(self):
        def ids(subjects):
            return ({t["timeline_id"] for t in subjects} | {f["fix_id"] for t in subjects for f in t["fixes"]}
                    | {f["business_id"] for t in subjects for f in t["fixes"]})
        self.assertFalse(ids(SUBJECTS) & ids(recurrence.generate(FRESH)[0]))


class Counts(unittest.TestCase):
    def test_at_least_100_timelines_and_every_scenario(self):
        for seed in SEEDS:
            subjects, key = recurrence.generate(seed)
            self.assertGreaterEqual(len(subjects), 100)
            per = Counter(v["scenario"] for k in key for v in k["planted"].values())
            self.assertEqual(set(per), set(recurrence.SCENARIOS), seed)
            self.assertGreaterEqual(min(per.values()), 10, (seed, per))

    def test_every_outcome_and_reason_is_present(self):
        for seed in SEEDS:
            reasons, kinds = Counter(), Counter()
            for k in recurrence.generate(seed)[1]:
                for rep in k["runs"]:
                    reasons.update(u["reason"] for u in rep["unchecked"])
                    for f in ("still_fixed", "recurred", "pending", "not_yet_due", "superseded", "newly_found",
                              "unscanned", "needs_review"):
                        kinds[f] += len(rep[f])
                    kinds["skipped"] += not rep["ran"]
                    kinds["known_fix"] += sum(f["known_fix_id"] is not None for f in rep["newly_found"])
            self.assertEqual(set(reasons), {"run_skipped", "no_consent", "detector_unavailable", "missing_data",
                                            "rate_limited", "fetch_failed", "not_fully_rendered",
                                            "unknown_order_status", "no_evidence", "masked_by_earlier_fault",
                                            "empty_read", "not_measured", "evidence_after_run", "form_missing",
                                            "detector_flagged"}, seed)
            self.assertTrue(all(kinds[f] > 0 for f in ("still_fixed", "recurred", "pending", "not_yet_due",
                                                       "superseded", "newly_found", "unscanned", "skipped",
                                                       "known_fix")), (seed, kinds))


class Traps(unittest.TestCase):
    """The traps the RR-P4 brief names, each planted and answered the right way in the key."""

    def _each(self, scenario):
        for k in KEY:
            for fid, lab in k["planted"].items():
                if lab["scenario"] == scenario:
                    yield k, fid, lab

    def test_every_planted_recurrence_is_flagged_at_the_next_run(self):
        flagged = in_skip = 0
        for seed in SEEDS:
            for k in recurrence.generate(seed)[1]:
                for fid, lab in k["planted"].items():
                    if "onset_slot" not in lab:
                        continue
                    runs, m = k["runs"], lab["onset_slot"]
                    nxt = next((j for j in range(m, len(runs)) if runs[j]["ran"]), None)
                    if nxt is None:
                        continue            # skipped last month: no later run exists (the slot is unchecked)
                    self.assertIn(fid, [r["fix_id"] for r in runs[nxt]["recurred"]], (seed, fid))
                    flagged += 1
                    in_skip += not runs[m]["ran"]
        self.assertGreater(flagged, 250)
        self.assertGreater(in_skip, 20)         # recurrence during a skipped month, caught by the next run

    def _status(self, rep, fid):
        if fid in rep["still_fixed"]:
            return "still_fixed"
        for name in ("recurred", "pending"):
            if fid in [x["fix_id"] for x in rep[name]]:
                return name
        return next((u["reason"] for u in rep["unchecked"] if u["fix_id"] == fid),
                    "superseded" if fid in rep["superseded"] else None)

    def test_aegis_r1_cart_traps(self):
        """Rate-limited month then the carried leak, a late-synced cart, a fix verified long before the first run:
        each is flagged (the onset is the first run that can read it, so the generic next-run check covers them);
        here: each is planted often enough, and the failed read itself is unchecked, never still fixed."""
        per = Counter()
        for seed in SEEDS:
            for k in recurrence.generate(seed)[1]:
                for fid, lab in k["planted"].items():
                    if lab["scenario"] in ("ac_rate_limited", "ac_late_sync", "ac_verified_early") \
                            and "onset_slot" in lab:
                        m = lab["onset_slot"]
                        if lab["scenario"] == "ac_rate_limited":
                            self.assertEqual(self._status(k["runs"][m - 1], fid), "rate_limited")
                        if k["runs"][m]["ran"]:
                            self.assertEqual(self._status(k["runs"][m], fid), "recurred", (seed, lab))
                            per[lab["scenario"]] += 1
        self.assertTrue(all(per[s] >= 10 for s in ("ac_rate_limited", "ac_late_sync", "ac_verified_early")), per)

    def test_pending_cart_is_not_alerted_then_judged(self):
        per = Counter()
        for seed in SEEDS:
            for k in recurrence.generate(seed)[1]:
                for fid, lab in k["planted"].items():
                    if lab["scenario"] != "ac_pending":
                        continue
                    m, fate = lab["pending_slot"], lab["fate"]
                    here = self._status(k["runs"][m], fid)
                    nxt = next(j for j in range(m + 1, len(k["runs"])) if k["runs"][j]["ran"])
                    then = self._status(k["runs"][nxt], fid)
                    if fate == "boundary":
                        self.assertEqual(here, "recurred")
                    else:
                        self.assertEqual((here, then), ("pending", "still_fixed" if fate == "recovers" else "recurred"))
                    per[fate] += 1
        self.assertTrue(all(per[f] >= 3 for f in ("recovers", "leaks", "boundary")), per)

    def test_zero_value_recovered_cart_and_odd_status(self):
        for k, fid, lab in self._each("ac_zero_recovered"):
            self.assertEqual(self._status(k["runs"][lab["zero_slot"]], fid), "no_evidence")
        for k, fid, lab in self._each("ac_odd_status"):
            self.assertEqual(self._status(k["runs"][lab["odd_slot"]], fid), "unknown_order_status")

    def test_refix_supersedes_the_recurred_fix(self):
        hits = 0
        for k, fid, lab in [x for sc in recurrence.REFIX for x in self._each(sc)]:
            if "supersedes" in lab:
                old = lab["supersedes"]
                first = next(j for j, r in enumerate(k["runs"]) if old in r["superseded"])
                self.assertTrue(any(self._status(r, old) == "recurred" for r in k["runs"][:first]))
                self.assertTrue(all(old in r["superseded"] for r in k["runs"][first:]))
                hits += 1
        self.assertGreater(hits, 5)

    # ------------------------------------------------------------ AEGIS round 2
    def test_unknown_status_then_known_is_unchecked_then_a_recurrence(self):
        hits = 0
        for seed in SEEDS:
            for k in recurrence.generate(seed)[1]:
                for fid, lab in k["planted"].items():
                    if lab["scenario"] == "ac_unknown_then_known":
                        self.assertEqual(self._status(k["runs"][lab["unknown_slot"]], fid), "unknown_order_status")
                        self.assertEqual(self._status(k["runs"][lab["onset_slot"]], fid), "recurred")
                        hits += 1
        self.assertGreaterEqual(hits, 30)

    def test_one_order_id_on_two_platforms_is_two_orders(self):
        by = {t["timeline_id"]: t for t in SUBJECTS}
        twins = noise = 0
        for k in KEY:
            for r in by[k["timeline_id"]]["runs"]:
                for e in r["data"]:
                    ids = Counter(o["order_id"] for o in e["payload"].get("orders", []))
                    noise += sum(n > 1 for n in ids.values())
            for fid, lab in k["planted"].items():
                if lab["scenario"] == "ac_twin_platform":
                    rep = k["runs"][lab["onset_slot"]]
                    if rep["ran"]:
                        (hit,) = [x for x in rep["recurred"] if x["fix_id"] == fid]
                        self.assertTrue(all(e.startswith(recurrence.TWIN_PLATFORM + ":") for e in hit["evidence"]))
                        twins += 1
        self.assertGreaterEqual(twins, 8)
        self.assertGreater(noise, twins)            # twin ids also appear outside the scenario (completed orders)

    def test_refix_under_another_class_of_the_family_alerts_once(self):
        hits = 0
        for k, fid, lab in self._each("refix_family"):
            if "supersedes" not in lab:
                continue
            old = lab["supersedes"]
            for r in k["runs"]:
                self.assertLessEqual(sum(x["fix_id"] in (old, fid) for x in r["recurred"]), 1)
                self.assertFalse(old in r["superseded"] and old in [u["fix_id"] for u in r["unchecked"]])
            self.assertTrue(any(old in r["superseded"] for r in k["runs"]))
            hits += 1
        self.assertGreater(hits, 5)

    def test_oracle_on_aegis_r2_crafted_inputs(self):
        """The round 2 repro timeline (unknown status, then exactly abandoned_cart unrecovered past the grace), one id
        on two platforms, and two live unrecurred fixes in one family."""
        def order(oid, placed, rec, status="abandoned_cart", platform="shopify"):
            return {"order_id": oid, "customer_id": "cus-" + oid, "placed_at": placed, "status": status,
                    "source_platform": platform, "recovery_attempted": rec,
                    "line_items": [{"sku": "sku-a", "unit_price_usd": "20.00", "quantity": 1}]}
        shop = "svc-bbbbbbbbbbbbbbbb"
        slots = ["2026-02-01T09:00:00Z", "2026-03-01T09:00:00Z", "2026-04-01T09:00:00Z"]
        cart = {"fix_id": "fix-cart", "business_id": shop, "detector": recurrence.AC, "key": recurrence.AC_KEY,
                "verified_at": "2026-01-02T00:00:00Z"}

        def tl(*orders_per_run, fixes=(cart,)):
            return {"client_id": "client-0123456789abcdef", "consents": [], "fixes": list(fixes),
                    "schedule": {"first_run": slots[0], "as_of": "2026-04-15T00:00:00Z"},
                    "runs": [{"slot": slots[i], "run_at": slots[i], "data": [
                        {"business_id": shop, "detector": recurrence.AC, "payload": {"orders": list(o)}}]}
                        for i, o in enumerate(orders_per_run)]}
        for unk in ("pending", "Abandoned_Cart"):
            reps = recurrence_oracle.derive(tl(
                [order("ok1", "2026-01-20T00:00:00Z", True), order("leak", "2026-01-25T00:00:00Z", False, unk)],
                [order("leak", "2026-01-25T00:00:00Z", False), order("ok2", "2026-02-11T00:00:00Z", True)],
                [order("leak", "2026-01-25T00:00:00Z", False), order("ok3", "2026-03-11T00:00:00Z", True)]))
            self.assertEqual(reps[0]["unchecked"], [{"fix_id": "fix-cart", "reason": "unknown_order_status"}])
            self.assertEqual(reps[1]["recurred"], [{"fix_id": "fix-cart", "evidence": ["shopify:leak"]}])
            self.assertEqual(reps[2]["still_fixed"], ["fix-cart"])
        two = recurrence_oracle.derive(tl([order("same", "2026-01-20T00:00:00Z", True),
                                           order("same", "2026-01-21T00:00:00Z", False, platform="amazon")]))
        self.assertEqual(two[0]["recurred"], [{"fix_id": "fix-cart", "evidence": ["amazon:same"]}])
        tap = {"business_id": shop, "detector": recurrence.S3, "verified_at": "2026-01-02T00:00:00Z"}
        with self.assertRaises(ValueError):
            recurrence_oracle.derive(tl([], fixes=[dict(tap, fix_id="fix-a", key="tel_missing"),
                                                   dict(tap, fix_id="fix-b", key="tel_broken")]))

    # ------------------------------------------------------------ AEGIS round 3
    def test_masked_rr_s1_fix_is_unchecked_with_needs_review(self):
        hits = 0
        for seed in SEEDS:
            for k in recurrence.generate(seed)[1]:
                for fid, lab in k["planted"].items():
                    if lab["scenario"] == "s1_masked":
                        rep = k["runs"][lab["masked_slot"]]
                        self.assertEqual(self._status(rep, fid), "masked_by_earlier_fault")
                        self.assertEqual([n["fix_id"] for n in rep["needs_review"]], [fid])
                        self.assertNotIn(fid, rep["still_fixed"])
                        hits += 1
        self.assertGreaterEqual(hits, 30)

    def test_masked_form_with_the_raw_reply_fault_is_a_recurrence(self):
        hits = 0
        for seed in SEEDS:
            subjects, key = recurrence.generate(seed)
            by = {t["timeline_id"]: t for t in subjects}
            for k in key:
                for fid, lab in k["planted"].items():
                    if lab["scenario"] != "s1_masked_raw":
                        continue
                    for j in range(lab["onset_slot"], len(k["runs"])):
                        if k["runs"][j]["ran"]:
                            self.assertEqual(self._status(k["runs"][j], fid), "recurred")
                            classes = {f["key"] for f in k["runs"][j]["newly_found"] if f["detector"] == "RR-S1"}
                            self.assertTrue(classes & {"form_mail_to_spam", "form_wrong_inbox"})
                            hits += 1
                self.assertTrue(by[k["timeline_id"]])
        self.assertGreaterEqual(hits, 30)

    def test_empty_review_read_is_empty_read(self):
        hits = 0
        for k, fid, lab in self._each("s5_empty_read"):
            if k["runs"][lab["empty_slot"]]["ran"]:
                self.assertEqual(self._status(k["runs"][lab["empty_slot"]], fid), "empty_read")
                hits += 1
        self.assertGreaterEqual(hits, 8)

    def test_oracle_on_aegis_r3_crafted_inputs(self):
        """The round 3 repro's five cases, derived by the oracle: 0 still fixed; recurred or masked with review."""
        import hashlib
        bid, now = "svc-aaaaaaaaaaaaaaaa", 1769936400 - 5 * 86400
        tag = "zbmt-" + hashlib.sha256(f"{bid}|contact|1".encode()).hexdigest()[:12]
        cases = [("form_never_replied", {"delivery": "spam_folder"}, "recurred"),
                 ("form_never_replied", {"delivery": "unmonitored_inbox"}, "recurred"),
                 ("form_never_replied", {"js_error": True, "http_status": None, "delivery": None}, "masked"),
                 ("form_slow_reply", {"delivery": "spam_folder",
                                      "replies": [{"at": now + 5 + 36000, "channel": "email", "human": True}]},
                  "recurred"),
                 ("form_slow_reply", {"captcha": "loop", "http_status": None, "delivery": None}, "masked")]
        for key, obs, want in cases:
            o = {"test_id": tag, "submitted_at": now + 5, "steps_completed": 1, "js_error": False,
                 "captcha": "passed", "http_status": 200, "delivery": "inbox", "replies": [],
                 "watch_ended_at": now + 5 + 96 * 3600, **obs}
            business = {"business_id": bid, "website": {"domain": "acme-fixture.test", "forms": [
                {"form_id": "contact", "page": "/contact", "builder": "wix", "steps": 1, "honeypot_field": False,
                 "fields": ["name", "phone", "email", "message"]}]},
                "consent": {"form_test": True, "window_local": ["09:00", "17:00"], "max_tests_per_type": 3,
                            "recorded_at": now - 10}, "lead_log": []}
            tl = {"client_id": "client-0123456789abcdef", "fixes": [
                {"fix_id": "fix-form", "business_id": bid, "detector": "RR-S1", "key": key,
                 "verified_at": "2026-01-02T00:00:00Z", "forms": ["contact"]}],
                "consents": [{"business_id": bid, "detector": "RR-S1", "granted_at": "2026-01-01T00:00:00Z",
                              "revoked_at": None}],
                "schedule": {"first_run": "2026-02-01T09:00:00Z", "as_of": "2026-02-15T00:00:00Z"},
                "runs": [{"slot": "2026-02-01T09:00:00Z", "run_at": "2026-02-01T09:00:00Z", "data": [
                    {"business_id": bid, "detector": "RR-S1", "payload": {"form_test": {
                        "business": business, "now": now, "local_time": "10:00", "tests_already_sent": 0,
                        "observations": [o]}}}]}]}
            rep = recurrence_oracle.derive(tl)[0]
            self.assertNotIn("fix-form", rep["still_fixed"])
            if want == "recurred":
                self.assertEqual(rep["recurred"], [{"fix_id": "fix-form", "evidence": ["contact"]}], obs)
            else:
                self.assertEqual(rep["needs_review"], [{"fix_id": "fix-form", "reason": "masked_by_earlier_fault",
                                                        "evidence": ["contact"]}], obs)

    def test_oracle_reads_an_empty_review_list(self):
        found, unmeasured, empty = recurrence_oracle._reviews_read([])
        self.assertTrue(empty and "review_burst" in unmeasured and found == {"review_recency_gap"})
        stale = [{"review_id": "r", "days_ago": 731, "stars": 5, "owner_reply_after_days": 1}]
        self.assertTrue(recurrence_oracle._reviews_read(stale)[2])
        edge = [{"review_id": "r", "days_ago": 730, "stars": 5, "owner_reply_after_days": 1}]
        self.assertFalse(recurrence_oracle._reviews_read(edge)[2])

    # ------------------------------------------------------------ AEGIS round 4 follow-up
    def test_round4_edges_are_unchecked_with_their_reason(self):
        want = {"s1_late_evidence": {"evidence_after_run"}, "s1_form_missing": {"form_missing"},
                "s1_needs_person": {"not_measured"}, "s5_flagged": {"detector_flagged"}, "s4_unread": {"not_measured"}}
        per = Counter()
        for seed in SEEDS:
            for k in recurrence.generate(seed)[1]:
                for fid, lab in k["planted"].items():
                    if lab["scenario"] in want:
                        rep = k["runs"][lab["edge_slot"]]
                        self.assertIn(self._status(rep, fid), want[lab["scenario"]], (seed, lab))
                        self.assertNotIn(fid, rep["still_fixed"])
                        per[lab["scenario"]] += 1
        self.assertTrue(all(per[sc] >= 25 for sc in want), per)

    def test_rr_s4_slice_holds_and_recurs(self):
        held = back = 0
        for k, fid, lab in [x for sc in ("s4_holds", "s4_back") for x in self._each(sc)]:
            for j, rep in enumerate(k["runs"]):
                if not rep["ran"] or fid in rep["not_yet_due"]:
                    continue
                if lab["scenario"] == "s4_holds":
                    self.assertEqual(self._status(rep, fid), "still_fixed")
                    held += 1
                elif j >= lab["onset_slot"]:
                    self.assertEqual(self._status(rep, fid), "recurred")
                    back += 1
        self.assertGreater(held, 20)
        self.assertGreater(back, 10)

    def test_oracle_on_round4_crafted_inputs(self):
        """The reviewer's three edges through the oracle: a flagged RR-S5 read, an RR-S1 reply after run_at, and a
        recurred form missing from the next crawl (and a first run where the fix's form is not crawled)."""
        reviews = [{"review_id": f"r{i}", "days_ago": 5 + 20 * i, "stars": 5,
                    "owner_reply_after_days": 400 if i < 3 else None} for i in range(10)]
        found, why, empty = recurrence_oracle._reviews_read(reviews)
        self.assertNotIn("review_low_reply_rate", found)
        self.assertEqual(why["review_low_reply_rate"], "detector_flagged")
        import hashlib
        bid = "svc-aaaaaaaaaaaaaaaa"

        def test(now, forms, obs):
            out = []
            for n, f in enumerate(sorted(forms), 1):
                t0 = now + 5
                o = {"test_id": "zbmt-" + hashlib.sha256(f"{bid}|{f}|{n}".encode()).hexdigest()[:12],
                     "submitted_at": t0, "steps_completed": 1, "js_error": False, "captcha": "passed",
                     "http_status": 200, "delivery": "inbox", "replies": [], "watch_ended_at": t0 + 96 * 3600}
                o.update(obs(f, t0))
                out.append(o)
            return {"business": {"business_id": bid, "website": {"domain": "acme-fixture.test", "forms": [
                {"form_id": f, "page": "/" + f, "builder": "wix", "steps": 1, "honeypot_field": False,
                 "fields": ["name", "phone", "email", "message"]} for f in forms]},
                "consent": {"form_test": True, "window_local": ["09:00", "17:00"], "max_tests_per_type": 10,
                            "recorded_at": 1}, "lead_log": []},
                "now": now, "local_time": "10:00", "tests_already_sent": 0, "observations": out}

        def quick(t0, d=60):
            return {"replies": [{"at": t0 + d, "channel": "email", "human": True}]}
        run1, run2 = 1769936400, 1772355600
        self.assertEqual(recurrence_oracle._form_read(test(run1 - 3600, ["contact"], lambda f, t0: quick(t0, 7200)),
                                                      run1)[4], {"contact"})

        def tl(runs, forms=None, as_of="2026-03-15T00:00:00Z"):
            fix = {"fix_id": "fx", "business_id": bid, "detector": "RR-S1", "key": "form_never_replied",
                   "verified_at": "2026-01-02T00:00:00Z"}
            if forms:
                fix["forms"] = forms
            return {"client_id": "client-0123456789abcdef", "fixes": [fix],
                    "consents": [{"business_id": bid, "detector": "RR-S1", "granted_at": "2026-01-01T00:00:00Z",
                                  "revoked_at": None}],
                    "schedule": {"first_run": "2026-02-01T09:00:00Z", "as_of": as_of},
                    "runs": [{"slot": slot, "run_at": slot, "data": [
                        {"business_id": bid, "detector": "RR-S1", "payload": {"form_test": t}}]} for slot, t in runs]}
        reps = recurrence_oracle.derive(tl([
            ("2026-02-01T09:00:00Z", test(run1 - 5 * 86400, ["a", "b"], lambda f, t0: quick(t0) if f == "a" else {})),
            ("2026-03-01T09:00:00Z", test(run2 - 5 * 86400, ["a"], lambda f, t0: quick(t0)))]))
        self.assertEqual(reps[0]["recurred"], [{"fix_id": "fx", "evidence": ["b"]}])
        self.assertEqual(reps[1]["unchecked"], [{"fix_id": "fx", "reason": "form_missing"}])
        first = tl([("2026-02-01T09:00:00Z", test(run1 - 5 * 86400, ["a"], lambda f, t0: quick(t0)))],
                   as_of="2026-02-15T00:00:00Z")
        for forms in (None, ["b"]):
            named = dict(first["fixes"][0], **({"forms": forms} if forms else {}))
            self.assertEqual(recurrence_oracle.derive(dict(first, fixes=[named]))[0]["unchecked"],
                             [{"fix_id": "fx", "reason": "form_missing"}])
        self.assertEqual(recurrence_oracle.derive(dict(first, fixes=[dict(first["fixes"][0], forms=["a"])]))[0]
                         ["still_fixed"], ["fx"])
        # a form tested at an earlier run (not named by the fix, no fault on it) is gone from the next crawl
        both = tl([("2026-02-01T09:00:00Z", test(run1 - 5 * 86400, ["a", "b"], lambda f, t0: quick(t0))),
                   ("2026-03-01T09:00:00Z", test(run2 - 5 * 86400, ["a"], lambda f, t0: quick(t0)))], forms=["a"])
        reps = recurrence_oracle.derive(both)
        self.assertEqual(reps[0]["still_fixed"], ["fx"])
        self.assertEqual(reps[1]["unchecked"], [{"fix_id": "fx", "reason": "form_missing"}])

    def test_oracle_on_crafted_inputs(self):
        """Parity cases from AEGIS round 1: a phone image on an extra viewport, and status case variants."""
        def page(**kw):
            return {"phone_display": "text", "tel_link": "ok", "call_button_px": 44,
                    "popup_covers_call_button": False, "sticky_call_bar": False, **kw}
        base = {"client_id": "client-0123456789abcdef",
                "schedule": {"first_run": "2026-02-01T09:00:00Z", "as_of": "2026-02-10T00:00:00Z"},
                "consents": []}
        tel = {"fix_id": "fix-tel", "business_id": "svc-aaaaaaaaaaaaaaaa", "detector": recurrence.S3,
               "key": "tel_missing", "verified_at": "2026-01-02T00:00:00Z"}
        attempt = {vp: page() for vp in recurrence.VIEWPORTS}
        attempt[recurrence.EXTRA_VP] = page(phone_display="image")
        tl = dict(base, fixes=[tel], runs=[{"slot": "2026-02-01T09:00:00Z", "run_at": "2026-02-01T09:00:00Z",
                                            "data": [{"business_id": tel["business_id"], "detector": recurrence.S3,
                                                      "payload": {"attempts": [attempt]}}]}])
        self.assertEqual(recurrence_oracle.derive(tl)[0]["recurred"],
                         [{"fix_id": "fix-tel", "evidence": [recurrence.EXTRA_VP]}])
        cart = {"fix_id": "fix-cart", "business_id": "svc-bbbbbbbbbbbbbbbb", "detector": recurrence.AC,
                "key": recurrence.AC_KEY, "verified_at": "2026-01-02T00:00:00Z"}
        for status in recurrence.ODD_STATUS:
            order = {"order_id": "ord-odd", "customer_id": "cus-odd", "placed_at": "2026-01-20T00:00:00Z",
                     "status": status, "source_platform": "shopify", "recovery_attempted": False,
                     "line_items": [{"sku": "sku-a", "unit_price_usd": "20.00", "quantity": 1}]}
            tl = dict(base, fixes=[cart], runs=[{"slot": "2026-02-01T09:00:00Z", "run_at": "2026-02-01T09:00:00Z",
                                                 "data": [{"business_id": cart["business_id"],
                                                           "detector": recurrence.AC,
                                                           "payload": {"orders": [order]}}]}])
            rep = recurrence_oracle.derive(tl)[0]
            self.assertEqual(rep["unchecked"], [{"fix_id": "fix-cart", "reason": "unknown_order_status"}], status)

    def test_theme_update_app_reinstall_staff_edit_recur(self):
        for sc in ("theme_update", "app_reinstall", "staff_edit", "ac_app_reinstall", "ac_staff_edit"):
            hits = sum(any(fid in [r["fix_id"] for r in rep["recurred"]] for rep in k["runs"])
                       for k, fid, _ in self._each(sc))
            self.assertGreater(hits, 5, sc)

    def test_flaky_page_is_not_a_recurrence(self):
        """A failed first render with a clean retry is still fixed, never recurred and never unchecked."""
        subjects = {t["timeline_id"]: t for t in SUBJECTS}
        seen = 0
        for k, fid, _ in self._each("flaky_ok"):
            fix = next(f for f in subjects[k["timeline_id"]]["fixes"] if f["fix_id"] == fid)
            for run in subjects[k["timeline_id"]]["runs"]:
                e = next((e for e in run["data"] if e["business_id"] == fix["business_id"]), None)
                atts = e and e["payload"].get("attempts")
                if atts and len(atts) == 2 and None in atts[0].values() and None not in atts[1].values():
                    rep = next(r for r in k["runs"] if r["slot"] == run["slot"])
                    if fid not in [r["fix_id"] for r in rep["recurred"]]:
                        self.assertIn(fid, rep["still_fixed"])
                        seen += 1
        self.assertGreater(seen, 5)

    def test_skipped_month_is_unchecked_never_still_fixed(self):
        skipped = 0
        for k in KEY:
            for rep in k["runs"]:
                if not rep["ran"]:
                    skipped += 1
                    self.assertEqual(rep["still_fixed"], [])
                    self.assertEqual({u["reason"] for u in rep["unchecked"]} - {"run_skipped"}, set())
                    self.assertGreater(_t(rep["detected_at"]), _t(rep["slot"]))
        self.assertGreater(skipped, 10)

    def test_consent_revoked_is_unchecked_with_its_reason(self):
        hits = 0
        for k, fid, _ in self._each("consent_revoked"):
            for rep in k["runs"]:
                self.assertNotIn(fid, rep["still_fixed"])
                hits += any(u == {"fix_id": fid, "reason": "no_consent"} for u in rep["unchecked"])
        self.assertGreater(hits, 10)

    def test_revoked_exactly_at_the_run_is_generated(self):
        edges = 0
        for seed in SEEDS:
            for t in recurrence.generate(seed)[0]:
                runs = {r["run_at"] for r in t["runs"]}
                contact = {f["business_id"] for f in t["fixes"] if f["detector"] in recurrence.CONTACT}
                edges += sum(c["revoked_at"] in runs for c in t["consents"] if c["business_id"] in contact)
        self.assertGreater(edges, 3)

    def test_fix_verified_exactly_at_a_slot_is_not_yet_due_there(self):
        edges = 0
        for t, k in zip(SUBJECTS, KEY):
            for f in t["fixes"]:
                for rep in k["runs"]:
                    if rep["slot"] == f["verified_at"]:
                        self.assertIn(f["fix_id"], rep["not_yet_due"])
                        edges += 1
        self.assertGreater(edges, 0)

    def test_tap_target_line_is_generated_on_both_sides(self):
        px = Counter(p["call_button_px"] for t in SUBJECTS for r in t["runs"] for e in r["data"]
                     for a in e["payload"].get("attempts", []) for p in a.values() if p is not None)
        self.assertGreater(px[23], 0)
        self.assertGreater(px[24], 0)

    def test_every_alert_deadline_is_detection_plus_24h(self):
        for k in KEY:
            for rep in k["runs"]:
                self.assertEqual(_t(rep["alert_deadline"]) - _t(rep["detected_at"]), timedelta(hours=24))


class KeyProven(unittest.TestCase):
    def test_dev_and_fresh_seeds_are_proven(self):
        for seed in (*SEEDS, FRESH):
            self.assertEqual(recurrence_oracle.check(*recurrence.generate(seed)), [], seed)

    def test_every_field_change_is_caught(self):
        """Change every field of every report row (and the first entry of each list of rows) of 40 timelines plus up to 10 that hold pending or superseded entries, one at
        a time, and require the oracle to notice. Each check runs on the one timeline, so the sweep stays fast."""
        tried = Counter()
        chosen = [(t, k) for t, k in zip(SUBJECTS, KEY)][:40] + [
            (t, k) for t, k in zip(SUBJECTS, KEY) if any(r["pending"] or r["superseded"] for r in k["runs"])][:10] + [
            (t, k) for t, k in zip(SUBJECTS, KEY) if any(r["needs_review"] for r in k["runs"])][:5]
        for t, k in chosen:
            for j, rep in enumerate(k["runs"]):
                for field, value in rep.items():
                    bad = copy.deepcopy(k)
                    bad["runs"][j][field] = _tampered(value)
                    self.assertNotEqual(recurrence_oracle.check([t], [bad]), [], (field, value))
                    tried[field] += 1
                    if isinstance(value, list) and value and isinstance(value[0], dict):
                        for sub in value[0]:
                            bad = copy.deepcopy(k)
                            bad["runs"][j][field][0][sub] = _tampered(value[0][sub])
                            self.assertNotEqual(recurrence_oracle.check([t], [bad]), [], (field, sub))
                            tried[f"{field}.{sub}"] += 1
        for name in ("still_fixed", "recurred.evidence", "pending.evidence", "unchecked.reason", "superseded",
                     "newly_found.known_fix_id", "newly_found.evidence", "unscanned.reason", "detected_at", "ran",
                     "not_yet_due", "needs_review.evidence", "needs_review.reason"):
            self.assertGreater(tried[name], 0, name)

    def test_a_yes_no_stored_as_a_number_is_caught(self):
        bad = copy.deepcopy(KEY)
        bad[0]["runs"][0]["ran"] = int(bad[0]["runs"][0]["ran"])
        self.assertNotEqual(recurrence_oracle.check(SUBJECTS, bad), [])

    def test_extra_and_missing_rows_are_caught(self):
        self.assertNotEqual(recurrence_oracle.check(SUBJECTS, KEY[1:]), [])
        self.assertNotEqual(recurrence_oracle.check(SUBJECTS, KEY + KEY[:1]), [])

    def test_corrupted_data_is_caught(self):
        """Negative controls: change the subject (a fault reappears, a run vanishes) and the old key is wrong."""
        subjects = copy.deepcopy(SUBJECTS)
        t = next(t for t, k in zip(subjects, KEY) if any(r["still_fixed"] for r in k["runs"]))
        t["runs"].pop()
        self.assertNotEqual(recurrence_oracle.check(subjects, KEY), [])
        subjects = copy.deepcopy(SUBJECTS)
        hit = False
        for t, k in zip(subjects, KEY):
            fixes = {f["business_id"]: f for f in t["fixes"] if f["detector"] == recurrence.S3}
            for r in t["runs"]:
                for e in r["data"]:
                    f = fixes.get(e["business_id"])
                    if f and "attempts" in e["payload"] and f["key"] == "tap_target_small":
                        for a in e["payload"]["attempts"]:
                            for p in a.values():
                                if p is not None:
                                    p["call_button_px"] = 10
                        hit = True
        self.assertTrue(hit)
        self.assertNotEqual(recurrence_oracle.check(subjects, KEY), [])

    def test_the_subject_carries_no_answer_words(self):
        text = "".join(common.canonical_json(t) for t in SUBJECTS).lower()
        for word in ("planted", "scenario", "onset", "recurred", "still_fixed", "theme_update", "staff_edit",
                     "app_reinstall", "flaky"):
            self.assertNotIn(word, text, word)

    def test_every_record_is_labelled_fixture(self):
        self.assertTrue(all(t["fixture"] == common.FIXTURE_LABEL for t in SUBJECTS))


if __name__ == "__main__":
    unittest.main()
