"""Round 23, N20 (rt-gremlin zone.py): "+05:60" was read as +06:00 and "-08:99" as -09:39, in all three readers of an instant. Synthetic data only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402

AT = "2026-12-24T10:00:00"


def answer(read, x):
    try:
        return read(x)
    except (sr.Refused, fp.Refused) as e:
        return str(e)


class Offsets(unittest.TestCase):
    def test_what_each_reader_says(self):
        for zone, utc in (("+06:00", "2026-12-24T04:00:00.000000Z"), ("+05:59", "2026-12-24T04:01:00.000000Z"), ("-08:30", "2026-12-24T18:30:00.000000Z"), ("+05:60", None),
                          ("-08:60", None), ("-08:99", None), ("+00:60", None)):
            x = AT + zone
            self.assertEqual(answer(sr.instant_or_none, x), utc or "EVIDENCE_TIMESTAMP_NOT_CANONICAL", x)
            self.assertEqual(answer(sr.canonical_instant, x), utc or "EVIDENCE_TIMESTAMP_INVALID", x)
            self.assertEqual(answer(sr.typed_instant, x), utc or "COMMITTED_AT_NOT_READ", x)
            self.assertEqual(answer(fp._instant, x), utc is not None, x)
        self.assertEqual(sr.typed_instant(AT + "+0530"), "2026-12-24T04:30:00.000000Z")
        self.assertEqual(answer(sr.typed_instant, AT + "+0560"), "COMMITTED_AT_NOT_READ")

    def test_no_file_with_one_is_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "e.json"
            for zone, no in (("+05:59", None), ("+05:60", "EVIDENCE_TIMESTAMP_NOT_CANONICAL")):
                f.write_text(json.dumps({"rows": [{"captured_at": AT + zone}]}))
                got = answer(sr.load_evidence_full, str(f))
                self.assertEqual(got if type(got) is str else None, no)


if __name__ == "__main__":
    unittest.main()
