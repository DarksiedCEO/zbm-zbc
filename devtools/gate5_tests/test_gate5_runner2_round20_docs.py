"""Round 20: what the checklist says is what the runner does: the evidence files key by key, the statuses, the commands, the refusals it names."""
import copy
import re
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import evidence_table as E  # noqa: E402
import freeze_plan as fp  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round19_ids as r19  # noqa: E402
from table_pins import K  # noqa: E402

DOC = E.CHECKLIST.read_text()
R20 = DOC[DOC.index("### Round 20 "):]


class TheEvidenceTable(r19.Walk):
    maxDiff = None

    def test_the_checklist_has_the_table_as_it_is_now(self):
        self.assertEqual(E.written(), E.table(self.seen, K.sitting_runner.STEPS))

    def test_a_file_without_one_of_these_keys_is_refused(self):
        """Every key of every file, and of one row of each kind of rows, taken away alone."""
        n = 0
        for step, kind, ev, run, now in self.seen:
            if kind in ("decisions", "writer_state") or "environment" in ev:  # typed, the writer's own file, or an export (export_rows.py)
                continue
            places = [()] + [("services", name) for name in (ev.get("services") or {})]
            for place in places:
                row = ev
                for k in place:
                    row = row[k]
                for key in set(row) - {"committed_at", "after_the_one_shot", "own_start_commands", "trigger_runs", *(["supervisor_logs"] if kind == "schedule" else [])}:  # asked for by the close command itself: test_gate5_runner2_round21_pairs, round28_commission.TheClose, round28_deploy.TheCloseAsks
                    cut = copy.deepcopy(ev)
                    at = cut
                    for k in place:
                        at = at[k]
                    del at[key]
                    n += 1
                    self.assertIsNotNone(self.verify(step, kind, cut, run, now), (step, kind, place, key))
        self.assertGreater(n, 150)

    def test_the_older_rows_name_every_key_too(self):
        """rt-inquisitor p5_doc_table.py: the rows of the table that explains the evidence."""
        rows = DOC.split("| Step | Evidence the runner checks |")[1].split("```")[0]
        for step, kind in (("crash-notification", "crash"), ("routing", "routing"), ("compliance-commission", "commission"), ("capacity", "capacity"),
                           ("secret-commit", "secret_commit"), ("production-branch-repoint", "images_before")):
            row = next(x for x in rows.splitlines() if x.startswith("| " + step + " |"))
            ev = self.at(step, kind)[0]
            wanted = set(ev["services"]["ledger"]) if step in ("routing", "production-branch-repoint") else {
                "start_command_captured_at", "start_command_readback"} if kind == "commission" else {
                "end_state_export", "portal_health_read_from", "measured_at"} if kind == "capacity" else {"live_variable_names", "live_names_captured_at", "staged_names"} if kind == "secret_commit" else set(ev)
            self.assertEqual({k for k in wanted if k not in row}, set(), step)


class TheWords(unittest.TestCase):
    def test_every_status_is_in_its_group(self):
        text = R20[R20.index("**Deployment status.**"):R20.index("**No deployment is later")]
        groups = {"SUCCESS": "running", "SLEEPING": "asleep", **{w: "passing" for w in re.search(r"on\);\n(.*?) \(`SERVICE_NOT_RUNNING_YET`", text, re.S).group(1).split(", ")},
                  **{w: "down" for w in re.split(r",\s+", re.search(r"export again\); (FAILED.*?) \(`SERVICE", text, re.S).group(1))}}
        self.assertEqual(groups, K.freeze_plan.DEPLOYMENT_STATUSES)

    def test_every_refusal_it_names_is_one_the_code_has(self):
        code = "".join(f.read_text() for f in GATE5.glob("*.py"))
        for name in set(re.findall(r"`([A-Z][A-Z0-9_]{7,})[:`.*]", R20)):
            base = name.rstrip("_")
            self.assertTrue(base in code or base in ("ID_IS_A_RECEIPT_ID",) or (base.startswith("DEPLOYMENT_") and "_" + base.split("_", 1)[1] in code), name)

    def test_the_commands_it_shows_are_isolated(self):
        """`stop` alone prints how it is used: every command of the runner in the checklist has its options, or is said to have none."""
        for line in re.findall(r"`(python3 [^`]*sitting_runner\.py[^`]*)`", DOC):
            self.assertIn(" -I -B -P ", line, line)
            if " stop" in line:
                self.assertRegex(line, r"--run <")

    def test_the_credential_forms(self):
        """What it says is recognised, and what it says is not."""
        refused = lambda s: r13.refused(fp.credential_free, {"limitations": [s]})  # noqa: E731
        for s in ("Bearer abcdef12", "Basic QWxhZGRpbg", "tool --password hunter", "tool -p hunter", "mysql -pSecret9", "curl -u name:Xyz", "ghp_" + "a1B2" * 9,
                  "github_pat_" + "a1B2" * 9, "AKIA" + "ABCDEFGH12345678", "ASIA" + "ABCDEFGH12345678"):
            with self.subTest(s[:12]), self.assertRaises(ValueError):
                fp.credential_free({"limitations": [s]})
        for s in ("mysql -p48213", "curl -u 4821:9931", "mysql -p /Secret99x", "mysql -p.Secret99", "curl -u name:/Secret9"):
            with self.subTest(s):
                self.assertIn(s.replace("mysql ", "").split(" ")[-1], DOC)
                self.assertIsNone(refused(s))

    def test_the_seen_list_of_what_ends_a_run(self):
        self.assertEqual({kind for kind, _ in K.sitting_runner.ENDS.values()}, {"operator", "fact", "begun"})
        text = R20[:R20.index('"Could not read"')]
        self.assertEqual(text.count("\n- "), 4)


if __name__ == "__main__":
    unittest.main()
