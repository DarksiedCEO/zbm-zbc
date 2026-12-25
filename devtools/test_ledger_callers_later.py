"""devtools/ledger_callers.py: a caller that comes later, one at a time (the audit desk). The rules for the callers that
are there from the start stay in test_ledger_callers.py."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger_callers as lc

TOKEN = hashlib.sha256(b"made up, audit").hexdigest()
START = {hashlib.sha256(c.encode() * 9).hexdigest(): lc.entry(c) for c in lc.CALLERS}


class AuditDesk(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        for name in ("now.json", "deployed.json"):
            (self.dir / name).write_text(json.dumps(START))

    def run_tool(self, *args, tokens=()):
        given, out, err = iter(tokens), io.StringIO(), io.StringIO()
        code = lc.main(list(args), prompt=lambda _text: next(given), stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def files(self):
        return "--current", str(self.dir / "now.json"), "--deployed", str(self.dir / "deployed.json")

    def test_it_is_added_with_its_own_token_only_and_every_other_entry_stays(self):
        code, _, err = self.run_tool("add", "audit-py", *self.files(), "--out", str(self.dir / "next.json"),
                                     tokens=(TOKEN, TOKEN))
        self.assertEqual(code, 0, err)
        value = json.loads((self.dir / "next.json").read_text())
        mine = value.pop(hashlib.sha256(TOKEN.encode()).hexdigest())
        self.assertEqual(mine, {"caller": "audit-py", "departments": ["audit_desk"], "scope": "write"})
        self.assertEqual(value, START)
        self.assertNotIn(TOKEN, err)

    def test_the_value_with_it_can_be_checked_compared_and_rotated(self):
        self.run_tool("add", "audit-py", *self.files(), "--out", str(self.dir / "next.json"), tokens=(TOKEN, TOKEN))
        for name in ("now.json", "deployed.json"):
            (self.dir / name).write_text((self.dir / "next.json").read_text())
        code, _, err = self.run_tool("check", "--current", str(self.dir / "now.json"))
        self.assertEqual(code, 0)
        self.assertIn("every caller in devtools/ledger_callers.py is present", err)
        self.assertNotIn("not here yet", err)
        other = hashlib.sha256(b"another").hexdigest()
        code, out, err = self.run_tool("rotate", "audit-py", *self.files(), tokens=(other, other))
        self.assertEqual(code, 0, err)
        self.assertIn(hashlib.sha256(other.encode()).hexdigest(), out)
        (self.dir / "now.json").write_text(json.dumps(START))
        code, _, err = self.run_tool("compare", *self.files())
        self.assertNotEqual(code, 0)
        self.assertIn("audit-py: in the deployed value, not in the record", err)

    def test_a_value_without_it_is_whole_and_new_does_not_ask_for_it(self):
        code, _, err = self.run_tool("check", "--current", str(self.dir / "now.json"))
        self.assertEqual(code, 0)
        self.assertIn("not here yet, added when its service is deployed: audit-py", err)
        asked: list[str] = []
        lc.build_new(lambda text: asked.append(text) or hashlib.sha256(text.split(":")[0].encode()).hexdigest())
        self.assertFalse([a for a in asked if "audit" in a])

    def test_a_wider_grant_or_a_twin_token_is_refused(self):
        for change in ({"scope": "read"}, {"read_all": True}, {"departments": ["audit_desk", "finance"]}):
            wrong = {**START, hashlib.sha256(TOKEN.encode()).hexdigest(): {**lc.entry("audit-py"), **change}}
            (self.dir / "now.json").write_text(json.dumps(wrong))
            self.assertNotEqual(self.run_tool("check", "--current", str(self.dir / "now.json"))[0], 0, change)

    def test_the_department_is_the_one_the_desk_writes(self):
        source = (Path(__file__).resolve().parents[1] / "services/audit-py/src/ledger.py").read_text()
        self.assertIn(f'DEPARTMENT = "{lc.LATER["audit-py"][0]}"', source)


if __name__ == "__main__":
    unittest.main()
