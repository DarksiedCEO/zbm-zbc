"""RR-F6 booking pool: determinism, the class counts, every planted trap, and the independent oracle agreeing with
the planted key (and noticing every tampered field)."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import build, common, f6_bookings, f6_bookings_oracle  # noqa: E402

SUBJECT, KEY = f6_bookings.generate("dev-a")
FRESH = secrets.token_hex(16)


class Shape(unittest.TestCase):
    def test_deterministic_and_seed_dependent(self):
        self.assertEqual(f6_bookings.generate("dev-a"), (SUBJECT, KEY))
        self.assertNotEqual(f6_bookings.generate("dev-b")[1], KEY)

    def test_at_least_300_requests_and_the_class_counts(self):
        self.assertGreaterEqual(len(KEY), 300)
        self.assertEqual(len(SUBJECT), sum(n for _c, n in f6_bookings.CLASSES))
        per_class = Counter(k["class"] for k in KEY)
        self.assertEqual(set(per_class), {c for c, _n in f6_bookings.CLASSES})
        self.assertEqual(per_class["concurrent"], 27)              # 12 batches: three of 3 requests, nine of 2
        # multi-request batches: 12 concurrent, 4 duplicate_id, 2 duplicate_read (closing read), 6 partial_confirm
        self.assertEqual(Counter(len(b["requests"]) for b in SUBJECT)[1], len(SUBJECT) - 24)

    def test_every_outcome_and_reason_is_present(self):
        outcomes = Counter(k["outcome"] for k in KEY)
        self.assertEqual(set(outcomes), {"booked", "booked_previously", "in_progress", "offer_alternatives",
                                         "take_message"})
        reasons = {r for k in KEY for r in k["reasons"]}
        for r in ("slot_taken", "outside_hours", "lead_time", "service_not_in_pack", "price_not_in_pack",
                  "caller_price_differs_from_pack", "authority_missing", "authority_wrong_tier", "authority_revoked",
                  "authority_not_yet_granted", "authority_wrong_client", "authority_wrong_action",
                  "authority_granter_unnamed", "local_time_ambiguous", "local_time_nonexistent", "off_grid",
                  "unknown_time_zone", "request_id_conflict", "calendar_unreadable", "vendor_write_failed",
                  "rollback_failed", "readback_failed", "readback_conflict", "confirm_failed", "booking_in_progress",
                  "entry_id_collision", "vendor_altered_entry", "duplicate_entry_ids", "partial_booking"):
            self.assertIn(r, reasons)
        self.assertTrue(any(k["idempotent_replay"] for k in KEY))
        self.assertTrue(any(k["needs_person"] for k in KEY))

    def test_null_and_not_a_fault_cases(self):
        """Null cases book cleanly; the traps that look like faults but are not are booked too."""
        booked = Counter(k["class"] for k in KEY if k["outcome"] == "booked")
        for c in ("clean", "buffer", "hours", "lead_time", "overnight", "dst", "price", "authority", "duplicate_id",
                  "concurrent", "vendor_fault", "stale_read", "cross_client_id", "booked_previously"):
            self.assertGreater(booked[c], 0, c)
        self.assertEqual(Counter(k["outcome"] for k in KEY if k["class"] == "clean"), {"booked": 40})

    def test_concurrent_batches_book_each_slot_once(self):
        for b in SUBJECT:
            rows = [k for k in KEY if k["scenario_id"] == b["scenario_id"]]
            if rows[0]["class"] != "concurrent":
                continue
            starts = Counter((tuple(k["booked_resources"]), k["start_utc"]) for k in rows if k["outcome"] == "booked")
            self.assertTrue(all(n == 1 for n in starts.values()))
            self.assertEqual(sum(k["outcome"] == "booked" for k in rows) + sum(k["reasons"] == ["slot_taken"]
                                                                               for k in rows), len(rows))

    def test_dst_traps_are_on_transition_nights(self):
        dst = {k["scenario_id"] for k in KEY if k["class"] == "dst"}
        on_night = 0
        for b in SUBJECT:
            if b["scenario_id"] not in dst:
                continue
            for q in b["requests"]:
                if q["start_local"][5:10] in ("03-08", "03-14", "11-01", "11-07"):
                    break
            else:
                continue
            on_night += 1
            self.assertEqual(b["pack"]["hours"]["sat"], [["18:00", "03:00"]])
        self.assertEqual(on_night, 18)              # all but the two summer lead-time cases

    def test_ids_hold_no_digits_and_the_seed_never_appears(self):
        text = "".join(common.canonical_json(r) for r in f6_bookings.generate(FRESH)[0])
        self.assertNotIn(FRESH, text)
        self.assertNotIn(FRESH[:8], text)
        for b in SUBJECT:
            self.assertTrue(b["scenario_id"][5:].isalpha())
            for q in b["requests"]:
                self.assertTrue(q["booking_request_id"][5:].isalpha())

    def test_the_subject_carries_no_answer_fields(self):
        for b in SUBJECT:
            self.assertEqual(set(b), {"fixture", "pool", "scenario_id", "now", "pack", "authority", "vendor", "requests"})
            for q in b["requests"]:
                self.assertEqual(set(q), {"booking_request_id", "received_at", "service_id", "start_local", "asks_price",
                                          "caller_stated_price"})

    def test_registered_and_pinned(self):
        self.assertIn(("f6_booking_requests.jsonl", "f6_answers.jsonl", f6_bookings.generate), build.SETS)
        for seed, pins in build.load_seeds()["dev_seeds"].items():
            self.assertIn("f6_booking_requests.jsonl", pins)
            self.assertIn("f6_answers.jsonl", pins)


class RoundOne(unittest.TestCase):
    """AEGIS round 1 (64480ab4): holds and confirmation (H1), client-scoped matching (H2), past replays."""

    def test_cross_client_rows_share_a_request_id_with_another_client(self):
        shared = 0
        for b in SUBJECT:
            klass = next(k["class"] for k in KEY if k["scenario_id"] == b["scenario_id"])
            if klass != "cross_client_id":
                continue
            rid = b["requests"][0]["booking_request_id"]
            others = [e for e in b["vendor"]["entries"] + [f["entry"] for f in b["vendor"]["faults"] if "entry" in f]
                      if e["booking_request_id"] == rid]
            self.assertTrue(others and all(e["client_id"] != b["pack"]["client_id"] for e in others))
            shared += 1
        self.assertEqual(shared, 10)
        self.assertTrue(all(k["outcome"] != "booked" or not k["idempotent_replay"]
                            for k in KEY if k["class"] == "cross_client_id"))

    def test_no_pending_hold_is_ever_answered_booked(self):
        for b in SUBJECT:
            client = b["pack"]["client_id"]
            for q in b["requests"]:
                held = [e for e in b["vendor"]["entries"] if e["client_id"] == client
                        and e["booking_request_id"] == q["booking_request_id"] and e["status"] == "pending"]
                if held:
                    rows = [k for k in KEY if k["booking_request_id"] == q["booking_request_id"]]
                    mixed = any(e["status"] == "confirmed" for e in b["vendor"]["entries"]
                                if e["client_id"] == client and e["booking_request_id"] == q["booking_request_id"])
                    # all pending: in progress; a mix of confirmed and pending: half a booking (AEGIS round 4)
                    want = ("take_message", ["partial_booking"], True) if mixed else ("in_progress",)
                    self.assertTrue(all((k["outcome"], k["reasons"], k["needs_person"])[:len(want)] == want
                                        for k in rows), rows)

    def test_the_stale_line_is_on_the_line_and_one_past(self):
        people = Counter(k["needs_person"] for k in KEY if k["class"] == "in_progress" and k["outcome"] == "in_progress")
        self.assertEqual(people, {False: 4, True: 6})     # ages 0 and exactly 300 s: no; 301 s, 1 h, future: yes
        mixed = [k for k in KEY if k["class"] == "in_progress" and k["outcome"] != "in_progress"]
        self.assertEqual([(k["reasons"], k["needs_person"]) for k in mixed], [(["partial_booking"], True)] * 2)

    def test_a_non_exact_read_back_always_asks_a_person(self):
        for k in KEY:
            if {"vendor_write_failed", "readback_conflict", "confirm_failed"} & set(k["reasons"]):
                self.assertTrue(k["needs_person"], k)

    def test_the_oracles_named_person_rule(self):
        for name in ("\u3164", "\u30fc", "\u0640", "\u115f\u1160", "\uffa0", "  - ", ""):
            self.assertFalse(f6_bookings_oracle.readable_name(name), repr(name))
        for name in ("Owner (fixture)", "D", "7", "\u674e", "Jos\u00e9"):
            self.assertTrue(f6_bookings_oracle.readable_name(name), repr(name))

    def test_the_oracles_ownership_is_client_scoped(self):
        w = f6_bookings_oracle.World(SUBJECT[0])
        mine = {"client_id": SUBJECT[0]["pack"]["client_id"], "booking_request_id": "r", "booking_id": "bk-x"}
        self.assertTrue(w.is_ours(mine, "r", "bk-y"))
        self.assertTrue(w.is_ours(dict(mine, booking_request_id="q"), "r", "bk-x"))
        self.assertFalse(w.is_ours(dict(mine, client_id="client-other"), "r", "bk-x"))


class RoundTwo(unittest.TestCase):
    """AEGIS round 2 (d7197a7e): collisions, no read no delete, altered entries, a late overlap."""

    def test_a_collision_never_writes_or_deletes(self):
        rows = [k for k in KEY if k["class"] == "id_collision"]
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(k["reasons"] == ["entry_id_collision"] and k["needs_person"] for k in rows))

    def test_the_colliding_entry_belongs_to_another_client(self):
        for b in SUBJECT:
            rows = [k for k in KEY if k["scenario_id"] == b["scenario_id"]]
            if rows[0]["class"] != "id_collision":
                continue
            bid = f6_bookings.booking_id(b["pack"]["client_id"], b["requests"][0]["booking_request_id"])
            taken = [e for e in b["vendor"]["entries"] + [f["entry"] for f in b["vendor"]["faults"] if "entry" in f]
                     if e["entry_id"].startswith(bid)]
            self.assertEqual(len(taken), 1)
            self.assertNotEqual(taken[0]["client_id"], b["pack"]["client_id"])

    def test_late_overlaps_and_altered_entries(self):
        late = Counter(k["outcome"] for k in KEY if k["class"] == "late_overlap")
        self.assertEqual(late, {"take_message": 4, "booked": 2})
        for k in KEY:
            if k["class"] == "vendor_altered":
                self.assertEqual(k["reasons"], ["rollback_failed", "vendor_altered_entry", "vendor_write_failed"])
                self.assertTrue(k["needs_person"])

    def test_a_failed_read_back_asks_a_person(self):
        for k in KEY:
            if "readback_failed" in k["reasons"]:
                self.assertTrue(k["needs_person"])


class RoundThree(unittest.TestCase):
    """AEGIS round 3 (574d77e5): reads with duplicate entry ids, replay twins, partial confirms."""

    def test_every_read_point_with_a_duplicate_id_fails_closed(self):
        rows = [k for k in KEY if k["class"] == "duplicate_read"]
        self.assertEqual(len(rows), 14)                    # 12 batches; the closing-read variant has two requests
        for k in rows:
            self.assertIn("duplicate_entry_ids", k["reasons"])
            self.assertTrue(k["needs_person"])
            self.assertEqual(k["outcome"], "take_message")
        firsts = Counter(tuple(r for r in k["reasons"] if r != "duplicate_entry_ids") for k in rows)
        self.assertEqual(set(firsts), {("calendar_unreadable",), ("readback_failed",),
                                       ("calendar_busy", "rollback_failed"), ("alternatives_unavailable", "slot_taken")})

    def test_a_duplicate_id_anywhere_in_the_key_asks_a_person_and_is_never_booked(self):
        for k in KEY:
            if "duplicate_entry_ids" in k["reasons"]:
                self.assertTrue(k["needs_person"])
                self.assertEqual(k["outcome"], "take_message")

    def test_the_replay_twin_overlaps_our_whole_booking_under_our_entry_id(self):
        seen = 0
        for b in SUBJECT:
            rows = [k for k in KEY if k["scenario_id"] == b["scenario_id"]]
            if rows[0]["class"] != "duplicate_read":
                continue
            ids = Counter(e["entry_id"] for e in b["vendor"]["entries"])
            twins = [e for e in b["vendor"]["entries"] if ids[e["entry_id"]] > 1]
            if len({e["client_id"] for e in twins}) == 2:  # ours and another client's under one entry id
                seen += 1
                ours = next(e for e in twins if e["client_id"] == b["pack"]["client_id"])
                theirs = next(e for e in twins if e["client_id"] != b["pack"]["client_id"])
                self.assertEqual((ours["resource_id"], ours["start"]), (theirs["resource_id"], theirs["start"]))
        self.assertEqual(seen, 2)

    def test_partial_confirms_ask_a_person_and_a_retry_finds_half_a_booking(self):
        rows = [k for k in KEY if k["class"] == "partial_confirm"]
        self.assertEqual(Counter(tuple(k["reasons"]) for k in rows),
                         {("confirm_failed", "rollback_failed"): 6, ("partial_booking",): 6, ("confirm_failed",): 3})
        self.assertTrue(all(k["needs_person"] and k["outcome"] == "take_message" for k in rows))
        with_delete_fault = 0
        for b in SUBJECT:
            if any(k["scenario_id"] == b["scenario_id"] and k["class"] == "partial_confirm" for k in KEY):
                kinds = sorted(f["kind"] for f in b["vendor"]["faults"])
                self.assertIn(kinds, (["confirm_fails"], ["confirm_fails", "delete_fails"]))
                self.assertTrue(all(f["resource_id"] for f in b["vendor"]["faults"] if f["kind"] == "confirm_fails"))
                with_delete_fault += kinds == ["confirm_fails", "delete_fails"]
        self.assertEqual(with_delete_fault, 3)       # AEGIS round 4: confirmed + pending left, the retry is partial

    def test_a_twin_arriving_before_the_second_confirm_stops_the_confirms(self):
        """AEGIS round 4: confirm_twin rows: a two-resource booking, another client's entry stored under one of our
        entry ids during the first confirm; the read before the second confirm fails, a person checks."""
        rows = [k for k in KEY if k["class"] == "confirm_twin"]
        self.assertEqual(len(rows), 6)
        self.assertTrue(all((k["outcome"], k["reasons"], k["needs_person"]) ==
                            ("take_message", ["duplicate_entry_ids", "readback_failed"], True) for k in rows))
        spots = Counter()
        for b in SUBJECT:
            if any(k["scenario_id"] == b["scenario_id"] and k["class"] == "confirm_twin" for k in KEY):
                (f,) = b["vendor"]["faults"]
                q = b["requests"][0]
                bid = f6_bookings.booking_id(b["pack"]["client_id"], q["booking_request_id"])
                needs = b["pack"]["services"][q["service_id"]]["needs"]
                self.assertEqual((f["kind"], len(needs)), ("foreign_before_confirm", 2))
                self.assertNotEqual(f["entry"]["client_id"], b["pack"]["client_id"])
                which = {f"{bid}-{needs[0][0]}": "first", f"{bid}-{needs[1][0]}": "second"}[f["entry"]["entry_id"]]
                spots[(which, f["entry"]["resource_id"] == needs[1][0])] += 1
        self.assertEqual(spots, {("second", False): 2, ("second", True): 2, ("first", False): 2})

    def test_half_a_booking_is_never_request_id_conflict_without_a_person(self):
        for k in KEY:
            if "partial_booking" in k["reasons"]:
                self.assertTrue(k["needs_person"])

    def test_the_oracle_treats_a_twin_read_as_failed(self):
        b = copy.deepcopy(next(b for b in SUBJECT if any(k["scenario_id"] == b["scenario_id"] and k["class"] == "clean"
                                                         for k in KEY)))
        e = {"entry_id": "ent-twin", "resource_id": b["pack"]["resources"][-1], "booking_id": "bk-twin",
             "booking_request_id": None, "client_id": "client-other", "service_id": None, "start": "2030-01-01T10:00Z",
             "end": "2030-01-01T11:00Z", "status": "confirmed", "held_at": "2025-12-01T09:00:00Z"}
        b["vendor"]["entries"] += [e, dict(e, start="2030-01-02T10:00Z", end="2030-01-02T11:00Z")]
        rows = f6_bookings_oracle.World(b).run()
        self.assertTrue(all(r["reasons"] == ["calendar_unreadable", "duplicate_entry_ids"] and r["needs_person"]
                            for r in rows))


class Oracle(unittest.TestCase):
    def test_dev_and_fresh_seeds_are_proven(self):
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            with self.subTest(seed=seed):
                self.assertEqual(f6_bookings_oracle.check(*f6_bookings.generate(seed)), [])

    def test_every_field_change_is_caught(self):
        swaps = {"outcome": lambda v: "booked" if v != "booked" else "take_message",
                 "reasons": lambda v: v[1:] if v else ["slot_taken"],
                 "start_utc": lambda v: None if v else "2026-01-01T00:00Z",
                 "booked_resources": lambda v: v[::-1] if len(v) > 1 else (v + ["x"]),
                 "booking_id": lambda v: None if v else "bk-x",
                 "alternatives": lambda v: v[1:] if v else ["2026-01-01T00:00Z"],
                 "price_quote": lambda v: None if v else "1",
                 "idempotent_replay": lambda v: not v, "needs_person": lambda v: not v,
                 "row": lambda v: v + 7, "booking_request_id": lambda v: v + "x", "class": lambda v: "nonsense"}
        for name, fn in swaps.items():
            for i in (0, 57, 180, len(KEY) - 1):
                key = copy.deepcopy(KEY)
                key[i][name] = fn(key[i][name])
                with self.subTest(field=name, row=i):
                    self.assertNotEqual(f6_bookings_oracle.check(SUBJECT, key), [])

    def test_a_yes_no_answer_stored_as_a_number_is_caught(self):
        key = copy.deepcopy(KEY)
        key[3]["needs_person"] = int(key[3]["needs_person"])
        self.assertNotEqual(f6_bookings_oracle.check(SUBJECT, key), [])

    def test_extra_and_missing_rows_are_caught(self):
        self.assertNotEqual(f6_bookings_oracle.check(SUBJECT, KEY[:-1]), [])
        self.assertNotEqual(f6_bookings_oracle.check(SUBJECT, KEY + [KEY[0]]), [])

    def test_negative_controls_a_changed_world_disagrees_with_the_key(self):
        """Damaging the subject (not the key) must be noticed: the key follows from the world, not from labels."""
        cases = 0
        for b_i, b in enumerate(SUBJECT):
            klass = next(k["class"] for k in KEY if k["scenario_id"] == b["scenario_id"])
            world = copy.deepcopy(SUBJECT)
            if klass == "buffer":
                for s in world[b_i]["pack"]["services"].values():
                    s["buffer_minutes"] = 0
            elif klass == "authority" and world[b_i]["authority"] is not None:
                world[b_i]["authority"] = None
            elif klass == "dst":
                world[b_i]["pack"]["time_zone"] = "America/Phoenix" if world[b_i]["pack"]["time_zone"] != \
                    "America/Phoenix" else "America/Los_Angeles"
            elif klass == "vendor_fault" and any(k["outcome"] != "booked" for k in KEY
                                                 if k["scenario_id"] == b["scenario_id"]):
                world[b_i]["vendor"]["faults"] = []     # a fault that changed the outcome
            else:
                continue
            got = f6_bookings_oracle.check(world, KEY)
            if klass in ("authority", "vendor_fault"):
                self.assertNotEqual(got, [], klass)
            cases += bool(got)
        self.assertGreater(cases, 40)

    def test_the_oracle_reads_the_clock_from_tzdata_not_the_generators_rule(self):
        src = (Path(f6_bookings_oracle.__file__)).read_text(encoding="utf-8")
        self.assertIn("from zoneinfo import ZoneInfo", src)
        self.assertNotIn("f6_bookings import", src)
        self.assertNotIn("from . import f6_bookings", src)


if __name__ == "__main__":
    unittest.main()
