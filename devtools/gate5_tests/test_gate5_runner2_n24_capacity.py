"""N24 (Andre, 2026-12-24): the first sitting needs no client. It measures today's five stores, says that growth is not measured, and refuses with every
store and its reason. The operator's command and the runner answer the same for the same numbers. Synthetic numbers only."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[2]
GATE5 = ROOT / "deploy/gate5"
sys.path.insert(0, str(GATE5))
import sitting_runner as sr  # noqa: E402

HALF = {"compliance": 1048576, "finance": 262144, "ledger": 1048576, "legal": 262144, "seo": 262144}
# stage + repository + control reserve of capacity_profile.json, and 2 MiB, written out
ROOM = {"compliance": 12582912, "finance": 7864320, "ledger": 12582912, "legal": 7864320, "seo": 7864320}
# what an empty company has before its first client (the rehearsal of 2026-12-24)
EMPTY_COMPANY = {"compliance": (238212, 2), "finance": (92882, 2), "ledger": (39384, 3), "legal": (64527, 6), "seo": (1977, 2)}
BYTES, FILES, SPACE, GROWTH = ("HALF_OF_THE_BYTE_LIMIT_REACHED", "HALF_OF_THE_FILE_LIMIT_REACHED", "NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP",
                               "GROWTH_IS_NOT_MEASURED_HERE")

NOTE = ("today's bytes, files and free space of all five stores are below the limits (measured after begin); growth is NOT measured in production: "
        "there is no client before opening")


def stores(**over):
    out = {m: {"source_bytes": b, "source_files": f, "available_bytes": 4 * 2 ** 30} for m, (b, f) in EMPTY_COMPANY.items()}
    for m, change in over.items():
        out[m] = {**out[m], **change}
    return out


# name -> (the stores, the whole refusal or None)
TABLE = {
    "an empty company": (stores(), None),
    "one byte below half": (stores(**{m: {"source_bytes": n - 1} for m, n in HALF.items()}), None),
    **{"half of the bytes in " + m: (stores(**{m: {"source_bytes": n}}), "HOLD:%s:%s" % (m, BYTES)) for m, n in HALF.items()},
    "fifteen files": (stores(legal={"source_files": 15}), None),
    "sixteen files": (stores(legal={"source_files": 16}), "HOLD:legal:" + FILES),
    **{"just enough space in " + m: (stores(**{m: {"available_bytes": n}}), None) for m, n in ROOM.items()},
    **{"one byte too little space in " + m: (stores(**{m: {"available_bytes": n - 1}}), "HOLD:%s:%s" % (m, SPACE)) for m, n in ROOM.items()},
    "every reason, every store": (stores(finance={"source_bytes": 10 ** 9, "available_bytes": 0}, legal={"source_files": 40}, seo={"one_client_growth_bytes": 0}),
                                  "HOLD:finance:%s,finance:%s,legal:%s,seo:%s" % (BYTES, SPACE, FILES, GROWTH)),
    "a growth of nothing": (stores(ledger={"one_client_growth_bytes": 0}), "HOLD:ledger:" + GROWTH),
    "an unknown growth": (stores(ledger={"one_client_growth_bytes": None}), "HOLD:ledger:" + GROWTH),
    "a file of the old form": ({m: {"source_bytes": 100, "one_client_growth_bytes": 5} for m in EMPTY_COMPANY},
                               "HOLD:" + ",".join(m + ":" + GROWTH for m in ("compliance", "finance", "ledger", "legal", "seo"))),
    "nothing in two stores": (stores(finance={"source_bytes": 0}, seo={"source_files": 0}), "EMPTY_MEASUREMENT:finance,seo"),
}
# name -> (the stores, the code of a file that cannot be read as a measurement)
UNREADABLE = {
    "a store missing": ({k: v for k, v in stores().items() if k != "seo"}, "ALL_FIVE_STORES_REQUIRED"),
    "files not counted": (stores() | {"seo": {"source_bytes": 5, "available_bytes": 2 ** 32}}, "STORE_MEASUREMENT_SCHEMA"),
    "one field more": (stores(seo={"free": 1}), "STORE_MEASUREMENT_SCHEMA"),
    "one field more beside a growth": (stores(seo={"one_client_growth_bytes": 1, "free": 1}), "STORE_MEASUREMENT_SCHEMA"),
    "less than nothing": (stores(seo={"available_bytes": -1}), "NONNEGATIVE_BYTE_COUNTS_REQUIRED"),
    "true is no number": (stores(seo={"source_files": True}), "NONNEGATIVE_BYTE_COUNTS_REQUIRED"),
    "a number no disk has": (stores(seo={"source_bytes": 2 ** 63}), "NONNEGATIVE_BYTE_COUNTS_REQUIRED"),
}


class Both(unittest.TestCase):
    def runner(self, rows):
        now = dt.datetime.now(dt.timezone.utc)
        ctx = types.SimpleNamespace(chain=[{"step": "capacity", "status": "UNKNOWN", "at": (now - dt.timedelta(seconds=5)).isoformat()}], m={"kind": "admission"})
        try:
            return "passes", sr.verify("capacity", {"measured_at": now.isoformat(), "stores": rows}, None, {}, step="capacity", ctx=ctx)
        except sr.Refused as e:
            return str(e), getattr(e, "more", [])

    def command(self, rows):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "m.json")
            f.write_text(json.dumps({"measured_at": dt.datetime.now(dt.timezone.utc).isoformat(), "stores": rows}))
            p = subprocess.run([sys.executable, "-B", str(GATE5 / "capacity_report.py"), str(f)], capture_output=True, text=True, env={"PATH": os.environ["PATH"]})
        self.assertEqual(p.stderr, "")
        return p.returncode, json.loads(p.stdout)

    def test_the_same_answer_for_the_same_numbers(self):
        for name, (rows, refusal) in TABLE.items():
            with self.subTest(name):
                (code, more), (exit_status, said) = self.runner(rows), self.command(rows)
                self.assertEqual(said["refusal"], refusal)
                self.assertEqual((exit_status, said["status"]), (0, "TODAY_BELOW_THE_LIMITS_GROWTH_NOT_MEASURED") if refusal is None else (2, "HOLD"))
                if refusal is None:
                    self.assertEqual((code, said["note"]), ("passes", NOTE))
                    self.assertTrue(more.startswith(NOTE + "; source: "))
                else:
                    self.assertEqual(code, "CAPACITY_" + refusal)
                    self.assertTrue(more == said["ways_out"], (more, said["ways_out"]))
                    named = [":".join((w["store"], w["reason"])) if "reason" in w else w["store"] for w in more]
                    self.assertEqual(named, refusal.split(":", 1)[1].split(","))
                    self.assertTrue(all(w["how"] for w in more))

    def test_a_file_that_is_no_measurement(self):
        for name, (rows, code) in UNREADABLE.items():
            with self.subTest(name):
                self.assertEqual(self.runner(rows)[0], "CAPACITY_" + code)
                rc, said = self.command(rows)  # round 25: the same word as the runner's, and what to do
                self.assertEqual((rc, said["status"], said["refusal"], said["category"]), (2, "HOLD", "CAPACITY_" + code, "INVALID_OR_STALE_CAPACITY_MEASUREMENT"))
                self.assertEqual([list(x) for x in said["ways_out"]], [["how"]])

    def test_the_pass_says_what_was_not_measured_and_gives_no_number_for_it(self):
        note = self.runner(stores())[1]
        self.assertIn("growth is NOT measured in production: there is no client before opening", note)
        _, said = self.command(stores())
        self.assertEqual(said["growth"], "NOT_MEASURED_IN_PRODUCTION")
        self.assertNotIn("one_client", json.dumps(said))

    def test_every_reason_has_its_row_in_the_operators_table(self):
        text = (ROOT / "docs/deploy/gate5-cutover.md").read_text()
        self.assertEqual(set(re.findall(r"^\| `([A-Z_]+)` \|", text, re.M)), {BYTES, FILES, SPACE, GROWTH})


if __name__ == "__main__":
    unittest.main()
