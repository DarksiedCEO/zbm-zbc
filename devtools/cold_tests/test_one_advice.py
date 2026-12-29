"""Round 15, items 13 and 19. Advice about one thing was written by hand in several places, and only some of them were changed. Now each stands once, in advice.py."""
import ast
import re
import unittest

import _runtime_path
import advice
import schedule_state
import supervisor_log

COLD = _runtime_path.REPOSITORY / "deploy/docker/maintenance/cold"
RUNBOOK = (_runtime_path.REPOSITORY / "docs/runbooks/cold-backup.md").read_text()
ADVISES = re.compile(r"what to do|\bdeploy (it|%|the|both|nothing|only|again|this)|BACKUP_RECOVERY_MODE of|RECONCILE_MODE|RECOVERY_STRIPE_KEY|start command|(call|contact) the coordinator|recover-trigger|recovery (check|report|yes)|repair reopen|runbook|put back|keep all|\bbook (it by a|nothing)\b|by a correction|one entry by hand|look at the (statement|status|log)", re.I)
STEP = re.compile(r"\b(re)?(deploy|start|restart|set|put|delete|remove|give|take)\b[^.;]{0,40}\b(ledger|finance|legal|compliance|seo|coordinator|observer|service|volumes?|variable)\b", re.I)  # advice in other words: a verb of doing beside the name of a thing
NAMES = {"recover-trigger", "BACKUP_RECOVERY_STRIPE_KEY", "FIN_RECONCILE_MODE", "LEGAL_RECONCILE_MODE", "COMPLIANCE_RECONCILE_MODE"}  # of a role and of variables, where they are read


def texts(path):
    """Every string of a program that is not a description of it."""
    tree = ast.parse(path.read_text())
    described = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr)}
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in described]


def said(node):
    """The text of constants of our own programs that are put together with +; whatever is not known here counts as nothing."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return said(node.left) + said(node.right)
    if isinstance(node, ast.Constant):
        return str(node.value)
    return getattr(advice, node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", ""), "")


class OnePlace(unittest.TestCase):
    def test_no_advice_stands_anywhere_else(self):
        """A refusal is a word that stands in supervisor_log, and what to do about it stands in advice.py."""
        words, seen = {supervisor_log.word(RuntimeError(t)) for _, t in texts(COLD / "supervisor_log.py")} & supervisor_log.WORDS, 0
        for path in sorted(COLD.glob("*.py")):
            if path.name in ("advice.py", "supervisor_log.py"):
                continue
            for line, text in texts(path):
                if (ADVISES.search(text) or STEP.search(text)) and text not in NAMES:
                    self.assertIn(supervisor_log.word(RuntimeError(text)), words, (path.name, line, text))
                    seen += 1
        self.assertGreaterEqual(seen, 5)

    def test_the_search_finds_one(self):
        for text in (advice.VOID, advice.OLDER, advice.GIVE_KEY, *advice.HELPS.values(), *advice.TO_DO.values(), advice.DAMAGED, advice.DISAGREE, advice.BOOK_NOTHING, advice.LOOK_AT_THE_BANK, advice.BY_HAND, advice.NOT_BY_HAND, advice.BRINGS_IT_TOO, advice.ONE_ENTRY, advice.TAKE_IT_BACK):
            with self.subTest(text):
                self.assertTrue(ADVISES.search(text), text)

    def test_the_search_finds_other_words_too(self):
        for text in ("restart the ledger", "redeploy legal", "give finance a new volume", "delete the variable", "put another volume in", "take the volume away"):
            self.assertTrue(STEP.search(text), text)

    def test_what_goes_over_the_wire_fits(self):
        """The observer takes a command of at most 200 characters, and refuses the whole report otherwise."""
        for who in ("finance,legal,compliance", "that service"):
            for text in (*advice.HELPS.values(), advice.NOT_READY, advice.EARLIER, advice.HEARD, advice.VOLUMES, advice.IN_RECOVERY, advice.LARGE_LEDGER, advice.LOCKED, advice.IN_USE, advice.UNWRITTEN, advice.TRIGGER, advice.ACCEPT + "0" * 64, advice.SAME_COMMIT, advice.AGAIN_AND_REOPEN):
                self.assertRegex(text % {"who": who} if "%(who)s" in text else text, "^[A-Za-z0-9 ,._-]{1,200}$")
        self.assertRegex(advice.OLDER % {"who": "ledger, finance, legal, compliance, seo"}, "^[A-Za-z0-9 ,._-]{1,200}$")

    def test_every_advice_that_travels_as_a_command_arrives(self):
        """Round 16, item 15. The class: whatever text these programs can put into `command` of a report goes through the observer's own check, with the longest names. The texts are read from the programs, so a new one is asked too."""
        names = set()
        for name in ("self_open.py", "recovery_service.py", "older_volumes.py"):
            tree = ast.parse((COLD / name).read_text())
            names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and getattr(n.value, "id", None) == "advice"} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and hasattr(advice, n.id) and n.id.isupper()}
        texts = {n: getattr(advice, n) for n in names - {"HELPS", "HOW_OLD", "OTHER_COPY", "NOTHING_OPENED", "SAME_TRIGGER", "ACCEPT", "SEE_NAMED", "COPY_BEFORE"} if isinstance(getattr(advice, n), str)} | advice.HELPS
        texts["ACCEPT"] = advice.ACCEPT + "0" * 64
        for n, end in (("named, copy", advice.COPY_BEFORE), ("named", advice.SAME_TRIGGER)):
            for name in ("x" * 80, "x" * 60 + " ... in full in the output"):
                texts[n + str(len(name))] = advice.SEE_NAMED % name + end
        self.assertLessEqual({"NEW_COORDINATOR", "OLDER", "MEMORY_GONE", "PUT_RIGHT", "NOT_READY", "HEARD"}, set(texts))
        report = {"notices": [], "refusal": None, "opened": None, "member": None, "word": "X", "kind": "shut"}
        for name, text in sorted(texts.items()):
            for who in ("that service", "compliance", "ledger,finance,legal,compliance,seo"):
                said = text % (" at " + who.replace(",", " and "), 9999) if name == "PUT_RIGHT" else text % {"who": who} if "%(who)s" in text else text
                got = schedule_state.understood({**report, "command": said, "word": "x"})  # a wrong word beside it, for this is asked only when something is wrong
                with self.subTest(name, who=who, long=len(said)):
                    self.assertEqual(got["command"], said)

    def test_no_refusal_is_cut_off_in_its_advice(self):
        """What a service or the coordinator refuses arrives with at most 100 characters (owner_wire)."""
        for name in ("after_recovery.py", "recovery_owner.py"):
            tree = ast.parse((COLD / name).read_text())
            for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "Refused"):
                text = said(call.args[0])
                self.assertLessEqual(len(text), 100, text)

    def test_the_question_comes_first_everywhere(self):
        for word in ("THE_SERVICE_WAITS_FOR_AN_APPROVAL_OF_ITS_LIST_ITS_LOG_NAMES_IT", "THE_SERVICE_WOULD_NOT_START_AGAIN_ITS_LOG_NAMES_THE_LIST_TO_BE_APPROVED"):
            self.assertIn(word, supervisor_log.WORDS)
            self.assertEqual((advice.HELPS[word], advice.BACKUP_REFUSED.get(word, advice.VOID)), (advice.VOID, advice.VOID))
        for name in ("a" * 16, advice.ASK_FIRST + "a" * 16):
            self.assertTrue(advice.void("legal", name, 2).startswith(advice.VOID % {"who": "legal"}))
        self.assertNotIn("LEGAL_RECONCILE_MODE", advice.void("legal", advice.ASK_FIRST + "a" * 16, 2))

    def test_the_rights_of_the_key_stand_in_one_list(self):
        """Item 78. What the recovery reads at Stripe, the text of the programs, and each place of the runbook that names the rights."""
        code = (COLD / "recovery_books.py").read_text()
        paths = set(re.findall("/v1/([a-z_]+)'", code)) | {p for names in re.findall(r"self[.]whole[(]'/v1/' [+] x[)] for x in [(]([^)]*)[)]", code) for p in re.findall("'([a-z_/]+)'", names)} | set(re.findall("/v1/([a-z_]+)/' [+]", code))
        self.assertEqual(paths, {"account", "balance", "balance_transactions", "charges", "refunds", "disputes", "payouts", "checkout/sessions", "payment_intents"})
        names = [n.lower().replace(" ", "") for n in re.split(", | and ", advice.RIGHTS)]
        self.assertEqual({p.replace("_", "").replace("/", "") for p in paths}, set(names))
        flat = " ".join(RUNBOOK.split())
        self.assertEqual((flat.count(advice.RIGHTS), len(re.findall("Balance transactions, Charges", flat))), (2, 2))
        self.assertIn(advice.RIGHTS, advice.NEW_KEY)
        self.assertIn(advice.RIGHTS, advice.TO_DO[advice.NO_RIGHT])

    def test_every_place_that_is_named_exists(self):
        """Item 63: a mail, or the runbook itself, sent a person to a heading that was not there. Each names exactly one: a heading, or the bold words with which a paragraph begins."""
        titles = [t.strip("*#:., ").lower().replace("`", "") for t in re.findall("^(#+ .*|[*]{2}[^*]+[*]{2})", RUNBOOK, re.M)]
        texts = [x for v in vars(advice).values() for x in (v.values() if type(v) is dict else [v]) if type(x) is str]
        named = [n for x in texts for n in re.findall("runbook, ([a-z -]+)", x)]
        inside = re.findall('"([A-Z][^"]*)" (?:above|below)', RUNBOOK) + re.findall("(?:[Ss]ee|[|]) ([A-Z][A-Za-z ]*), (?:above|below)", RUNBOOK)
        self.assertEqual((len(named) >= 9, len(inside)), (True, 5))
        for name in named + inside:
            self.assertEqual(len([t for t in titles if name.lower() in t]), 1, (name, titles))
        self.assertNotIn("Remote restore", RUNBOOK)

    def test_the_runbook_says_the_same(self):
        """Where the runbook advises about one of these, it is word for word the text of the programs."""
        flat = " ".join(RUNBOOK.split())
        for text in (advice.VOID.partition('. If no')[0] % {"who": "the service"}, advice.OLDER % {"who": "the service"}, advice.CANNOT_KNOW, advice.GIVE_KEY, advice.DISAGREE, advice.DIFFER, advice.HELD_INVOICES, advice.IS_ONE_OF_THESE_THE_SAME_WORK.removesuffix('. To go on'), advice.BEFORE_A_VOID, advice.STAY_HELD):
            self.assertIn(text, flat)
        for name in advice.VARIABLE.values():
            self.assertIn(name, flat)
        self.assertEqual(re.findall("go on with step 2|set the new name and deploy it once more", flat), [])


if __name__ == "__main__":
    unittest.main()
