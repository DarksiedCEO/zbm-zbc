"""Round 22, rule 56 (K38): the digest of Compliance's log and the receipt of the test alert are new values. One that this run already knows, wherever it stands (its
plan, its manifest, its records, the images, the ids, its own name), is a wrong copy and refuses; the right one is in the note and in the record. Synthetic data only."""
import json
import re
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402

ONE_SHOT, CONTROL = "compliance-commission", "control-activation"
NOT_ITS_OWN = "COMMISSION_LOG_DIGEST_IS_ANOTHER_VALUE_OF_THIS_RUN:COPY_IT_FROM_THE_OUTPUT_OF_THE_ONE_SHOT"
REUSED = "ALERT_RECEIPT_REUSED"


class Known(o22.Sitting):
    def up_to(self, last):
        """Everything before the close of that step, by the real commands. Returns its honest file."""
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in o22.STEPS:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step == last:
                return self.close_file(step)
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, self.close_file(step)), step)

    def on_disk(self, pattern):
        """Every value of that form in any file of the run: found here by reading the files, not by asking the runner."""
        text = b"".join(p.read_bytes() for p in sorted(self.run.iterdir()) if p.name != "writer-state.json").decode()
        return sorted(set(re.findall(pattern, text)))

    def refused_each(self, step, ev, field, values, want):
        before = self.state()
        for v in values:
            got = self.close(step, {**ev, field: v})
            self.assertTrue(got in want, (v, got))
        self.assertEqual(self.state(), before)

    def test_the_digest_of_the_log(self):
        ev = self.up_to(ONE_SHOT)
        digests = self.on_disk(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
        self.assertGreater(len(digests), 60)  # the code files, the plan, the images, the evidence, the records and their seals
        head = h.sr.sha(sorted(self.run.glob("rec-*.json"))[-1].read_bytes())
        self.refused_each(ONE_SHOT, ev, "log_sha256", [*digests, ev["seed_sha256"], head], (NOT_ITS_OWN,))
        self.assertIsNone(self.close(ONE_SHOT, ev))
        record = self.chain()[-1]
        self.assertEqual(record["facts"]["log_sha256"], ev["log_sha256"])
        self.assertIn("log digest " + ev["log_sha256"], record["note"])

    def test_the_receipt(self):
        ev = self.up_to(CONTROL)
        run_id = json.loads((self.run / "manifest.json").read_text())["run_id"]
        head = h.sr.sha(sorted(self.run.glob("rec-*.json"))[-1].read_bytes())
        ids = self.on_disk(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
        self.assertIn(run_id, ids)
        self.assertGreater(len(ids), 40)
        names = [n for n in self.frozen["target"]["services"] if len(n) > 7]
        own = [*ids, *map(str.upper, ids[:3]), head[:8], rs.PRODUCTION, *names, *[x for x in o22.STEPS if len(x) > 7], "alert delivery"]
        # An id of the plan is named by the older rule, unless a record holds it as well (the ids of new-resources).
        t = self.frozen["target"]
        planned = {**{i: "SERVICE" for i in t["services"].values()}, **{i: "VOLUME" for i in t["volumes"].values()}, t["project_id"]: "PROJECT", t["environment_id"]: "ENVIRONMENT"}
        recorded = {i for r in self.chain() if r["step"] == "new-resources" for k in ("services", "volumes") for i in ((r["facts"] or {}).get(k) or {}).values()}
        self.assertEqual((len(planned), len(recorded)), (21, 8))
        before = self.state()
        for v in own[:-1]:
            role = None if v.lower() in recorded else planned.get(v.lower())
            self.assertEqual(self.close(CONTROL, {**ev, "alert_delivery_receipt_id": v}), REUSED if role is None else "ID_IS_A_%s_ID:receipt:alert delivery" % role, v)
        self.assertEqual((self.close(CONTROL, {**ev, "alert_delivery_receipt_id": own[-1]}), self.state()), ("ALERT_RECEIPT_INVALID", before))
        self.assertIsNone(self.close(CONTROL, ev))
        record = self.chain()[-1]
        self.assertEqual(record["facts"]["alert_delivery_receipt_id"], ev["alert_delivery_receipt_id"])
        self.assertIn(json.dumps(ev["alert_delivery_receipt_id"]), record["note"])

    def test_a_piece_of_a_value_or_a_value_with_a_word(self):
        """Round 23, N13 (rt-labyrinth receipt_forms): short forms and labels of everything the run knows; honest receipts of several forms pass."""
        ev = self.up_to(CONTROL)
        ids = [i for i in self.on_disk(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")]
        digests = self.on_disk(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
        heads = [h.sr.sha(p.read_bytes()) for p in sorted(self.run.glob("rec-*.json"))]
        i = next(x for x in ids if x in json.dumps(self.chain()[-3:]))
        wrong = [i[:8], i[:13], i[-12:], "deployment:" + i, "id." + i.upper(), i.replace("-", "")[:20], digests[5][:12], digests[5][20:40], "image@" + digests[7][:9], rs.PRODUCTION[:8], "commit:" + rs.PRODUCTION[:7],
                 *[x[:8] for x in heads], "head_" + heads[2][:8]]
        before = self.state()
        for v in wrong:
            self.assertEqual(self.close(CONTROL, {**ev, "alert_delivery_receipt_id": v}), REUSED, v)
        self.assertEqual(self.state(), before)
        known = h.sr.known_values(h.sr.open_run(self.run, self.plan)[0], self.frozen)
        places = {m[k:k + 8] for m in known if re.fullmatch("[0-9a-f-]{32,}", m) for k in range(len(m) - 7)}
        self.assertLess(len(places), 45000)  # of 16 ** 8: 1 in 95,000
        for honest in ("49a3999c-0ce1-4ea6-ab68-afcd6dc2e794", "re_9f8Kq2LmZx7Vb", "<20261224.101112.abc@mail.example.com>"[1:-1], "msg_2Zq9XwTt0Yb1", "delivered-2026-12-24T10:11:12Z"):
            self.assertIsNone(h.sr.copied_from(honest, known), honest)
        self.assertIsNone(self.close(CONTROL, {**ev, "alert_delivery_receipt_id": "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794"}))


if __name__ == "__main__":
    unittest.main()
