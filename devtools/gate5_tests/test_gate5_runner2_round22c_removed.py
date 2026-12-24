"""Round 22, rule 44: a deploy setting that production no longer has is a field of its own, deploy:<key>:removed with the value true. The value "absent", which a start
command can really have, approves no removal, and a removal approves no value. Synthetic data only."""
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import test_gate5_runner2_round19_end as r19e  # noqa: E402

GONE, UNNAMED = "ADMISSION_UNNAMED_CHANGE:1:legal:deploy:", "ADMISSION_UNNAMED_CHANGE:1:orchestrator:deploy:"


class Removed(r19e.Admission):
    """The real freeze of an admission plan after a completed sitting 1."""
    ENTRY = ("legal", "deploy:restartPolicyType:removed", True)

    @staticmethod
    def without_it(b):
        del r19e.svc(b, "legal")["config"]["deploy"]["restartPolicyType"]

    @staticmethod
    def called_absent(b):
        r19e.svc(b, "orchestrator")["config"]["deploy"]["startCommand"] = "absent"

    def test_a_removal(self):
        for entry, code in ((("legal", "deploy:restartPolicyType", "absent"), GONE + "restartPolicyType:removed"),
                            (("legal", "deploy:restartPolicyType:removed", "absent"), GONE + "restartPolicyType:removed"),
                            (("legal", "deploy:restartPolicyType:removed", False), GONE + "restartPolicyType:removed"), (self.ENTRY, None)):
            with self.subTest(entry):
                self.decide(entry)
                got, said = self.freeze(self.production(self.without_it))
                self.assertEqual(got, code)
                if code:  # the entry it prints is the one that passes
                    self.assertEqual(self.refusal.more[0]["changed_since_sitting1_without_a_decision"], dict(zip(("service", "field", "value"), self.ENTRY)))
                else:
                    self.assertIn("legal deploy:restartPolicyType:removed = true", said)

    def test_a_start_command_called_absent(self):
        """Before, one entry stood for both: a command called absent, and no command."""
        self.decide(("orchestrator", "deploy:startCommand", "absent"))
        self.assertIsNone(self.freeze(self.production(self.called_absent))[0])
        for entry in (("orchestrator", "deploy:startCommand:removed", True), ("orchestrator", "deploy:startCommand:removed", "absent")):
            self.decide(entry)
            self.assertEqual(self.freeze(self.production(self.called_absent))[0], UNNAMED + "startCommand")


class Grammar(unittest.TestCase):
    def check(self, service, field):
        row = {"id": "D16-seo", "status": "RESOLVED", "blocks": [], "admission_changes": [{"service": service, "field": field, "value": True}]}
        return r19e.refused(fp.check_decisions, {"decisions": [row]})

    def test_the_form(self):
        self.assertIsNone(self.check("legal", "deploy:restartPolicyType:removed"))
        for field in ("deploy:restartPolicyType:gone", "deploy::removed", "deploy:a:removed:removed", ":removed"):
            self.assertEqual(self.check("legal", field), 'DECISIONS_ADMISSION_CHANGES:"D16-seo":NOT_OUR_WORDS', field)

    def test_the_start_command_of_an_admin_role_cannot_be_removed_either(self):
        for role in ("coordinator", "observer", "backup-trigger"):
            self.assertEqual(self.check(role, "deploy:startCommand:removed"),
                             'DECISIONS_ADMISSION_CHANGES:"D16-seo":NOT_OUR_WORDS:NO_DECISION_CAN_ALLOW_THIS_CHANGE_PUT_IT_BACK:' + role + ':"deploy:startCommand:removed":NOT_OUR_WORDS')


for _n in [n for n in dir(r19e.Admission) if n.startswith("test") and n not in vars(Removed)]:
    setattr(Removed, _n, None)
del _n


if __name__ == "__main__":
    unittest.main()
