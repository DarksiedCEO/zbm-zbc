"""Round 26, item 7 (rt-counterfeit R25-CF3): the sentences that stand beside a refusal in the runner's own source, not in credential_plan.HOW. What each must say is written down here by hand: an
emptied, exchanged or new one is red. (That they reach the screen is the collector's: runner2_support.on_the_screen.) Synthetic data only."""
import ast
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import credential_plan as c  # noqa: E402
import sitting_runner as sr  # noqa: E402

FILES = ("sitting_runner", "freeze_plan", "writer_binding", "provision_operator", "credential_plan", "capacity_report", "converged_values_readback")
# function: for each of its own sentences, in the order of the source, the words it must hold ("|" between them)
MUST = {
    "deployed_and_running": ["press Deploy for it. If nothing waits any more: press Redeploy|nobody has tried|a start command it does not take|Then take a new export"],
    "not_confirmed": ["the run is there|Look at the disk, then give `status`|make a new, empty directory"],
    "typed_instant": ["Look again|do not make them up"],
    "not_one_of_ours": ["do not delete or change it|with the evidence file of this step"],
    "run_dir": ["unlock the keychain|Look whether the disk is connected", "there is nothing at this path|make the directory first"],
    "(module)": ["Give no further command on this run|Call the coordinator", "crash of a NEW one|make the approved crash once more", "do not begin it again: status", "do not give this command again. status",
                 "without it, change nothing else"],
    "damaged": ["put nothing back and take nothing away|contact the coordinator|`stop` stops this run for good"],
    "not_read": ["Give the same command again|do not delete it and call the coordinator"],
    "items_gone": ["another Mac or another user|put nothing back and take nothing away|contact the coordinator|`stop` stops this run for good"],
    "all_damage": ["put nothing back and take nothing away|contact the coordinator|`stop` stops this run for good", "keep all of them|put nothing back and take nothing away|Look on Railway|contact the coordinator", "It may be all that is left|put nothing back and take nothing away|contact the coordinator"],
    "another_writing": ["the runner never corrects the key store|look on Railway first"],
    "create_manifest": ["Make a new directory, type its name by hand"],
    "Command.how_it_stands": ["nothing more, and contact the coordinator"],
    "held_by": ["no commit, no rollback, no deploy|Call the coordinator|Only when he says so", "Look on Railway whether it is so|if you are not sure: change nothing on Railway|contact the|Only if you saw that the file was wrong"],
    "newer_than_doubts": ["Wait until the time in this line is over|read the guard and the production export again"],
    "railway_cli": ["gave no answer in this terminal"],
    "what_else_is_here": ["Delete exactly this and nothing else|give the same command again", "it may be all that is left|put nothing back and take nothing away|contact the coordinator|For a new run (init) take a new, empty directory"],
    "freeze": ["change nothing on Railway and contact the coordinator"],
    "plan_of": ["copy it to where the plan was, or give it with --plan"],
    "whose_stop": ["given in its own directory at its own place", "Leave the STOP file in it, do not go on with any run in it"],
    "status": ["do none of the actions that are not done yet|It is too late"],
    "what_now": ["begin nothing more|activate, commit and deploy nothing more, and contact the coordinator"],
    "changes_since": ["a value that is not reported cannot be approved|put it back as sitting 1 left it, or call the coordinator"],
    "end_state_check": ["correct the one that differs|call the coordinator"],
    "converge_values": ["exporting again does not help"],
    "ids_are_what_they_say": ["its new deployment has an id of its own|copy the id of the ", "correct this file and give the same command again|had the two exchanged, and a record cannot be corrected"],
    "for_each": ["first see that your file shows what Railway shows now|Then deploy each of these once more|no second commit is needed", "Wait, then export again"],
    "verify_facts": ["contains a value of this run|the mail provider's own page"],
    "at_the_commit": ["the time just before its last commit", "a time for each service in staged_services and no other", "after the last commit"],
    "_verify_kind": ["in an admission run|take the others out", "the first due time is 11:00 UTC|If only the file is wrong, correct it", "change nothing, deploy nothing, and contact the coordinator"],
    "ledger_path_is_the_plans": ["If the file is wrong: correct it|Put the path back"],
    "repoint_check": ["Give under `before` the deployment that ran when you read it"],
    "too_old": ["read it on Railway again now, write a new file"],
    "same_compliance": ["read the guard again, then take the export again", "When no deployment of Compliance is on its way any more|one right after the other"],
    "every_compliance_row": ["Add its row and read the guard again|deployment_status REMOVED"],
    "export_first": ["take a new export|change nothing on Railway and contact the coordinator"],
    "repair_onetime": ["Tell the coordinator before the next step is begun"],
    "room_on_the_disk": ["touch nothing below ~/.codex/private"],
    "keep_doubt": ["Change nothing on Railway. Contact the coordinator with this screen"],
    "guard_doubt": ["if the file was wrong: read it again|leave the step as it is and contact the coordinator"],
    "guard_in_form": ["save it again with the encoding UTF-8", "Correct it|give the same begin again"],
    "not_begun_elsewhere": ["Look whether its disk is connected|contact the coordinator|put nothing back and take nothing away"],
    "_stop": ["there is no run in this directory"],
    "stop_without_the_records": ["when the other command has ended: give `stop` again", "unlock the keychain|give `stop` again until it answers 0", "the stop holds without its records|Contact the coordinator"],
    "init": ["Give --sitting1 letter for letter as the plan says"],
    "step_in_time": ["do not begin this step: it starts once per production"],
    "first_due_shown": ["set it on observer anew, commit and deploy observer before you close"],
    "_begin": ["BEFORE you type the phrase, nothing is begun yet|do not type the phrase, contact the coordinator", "perform actions, then close with evidence"],
    "confirm_custody": ["are not sure: do not go on to the writer, call the coordinator"],
    "confirm_decisions": ["is not sure: do not go on with the sitting and contact the coordinator"],
    "confirm_replaced": ["correct it from what Railway shows|change nothing on Railway and contact the coordinator"],
    "nothing_by_hand": ["Write down what was done|no rollback, no deploy, no redeploy|Then call the coordinator"],
    "clock_was_ahead": ["reading again does not help before the time that stands here|contact the coordinator", "read the guard and the production export again now|do not change it by hand|If it is not right, contact the coordinator"],
    "clock_not_before": ["this clock is wrong", "then give the same command again"],
    "WriterQuestion.refusal": ["give the same command again, in this run"],
    "compliance_unfit": ["leave log_ends_at out of the file|change nothing on Railway and contact the coordinator", "Do not deploy Compliance again while it starts|Then export again", "do not freeze|export again when the status is CRASHED",
                         "is a deployment that Railway did not start|Look on Railway why", "change nothing on Railway and contact the coordinator|Only if you saw that the word was wrong", "It ends at config.load: write|deploy Compliance once more before you freeze"],
    "sitting_report": ["a store that runs is never empty|measure it again"],
    "tell": ["Exchange nothing and give the same command again"],
}
# expressions without a sentence of their own: a constant, another function's answer or a list. Constants: the words they must hold
NAMED = {
    "COMMITTED_HOW": None, "OWN_CHANGES_WAIT": None, "TAKEN_HOW": None, "STAGED_OVER_HOW": None, "WAIT_HOW": "Look again in 5 minutes|Change nothing|do not look again, contact the coordinator", "NOT_FROM_THE_LIST": None, "STAGED_PARTLY_HOW": None,
    "NOTHING_BACK": "put nothing back and take nothing away|Look on Railway|contact the coordinator with this screen", "DISK_REFUSES": "Make room on this Mac|the stop holds already|until it answers 0", "HOW_NONE": None, "WAYS_OUT[reason]": None, "NO_SENTENCES": None}
ANSWERS = {"held['how']", "credential_plan.how_of('GUARD_DOUBT_NOT_READ')", "typed_commits(obj['committed_at'])", "how", "said", "next_of(now.opened, writer_word(chain, d))", "credential_plan.how_of(code) or LATE_HOW", "credential_plan.how_of(BASELINE_TOO_OLD)", "list(again)", "wait",
           "committed[0]", "instant_of(ev['captured_at'])", "credential_plan.how_of(code)", "credential_plan.how_of('THE_EARLIER_STOP_HOLDS')", "at", "next_of(name, None)", "['compliance']"}


def own_words(sources):
    """[(function, key, expression)] of every value that a line with a key of HOW_KEYS gets."""
    out = []

    def walk(n, where):
        for x in ast.iter_child_nodes(n):
            if isinstance(x, ast.Dict):
                out.extend((where, k.value, v) for k, v in zip(x.keys, x.values, strict=True) if isinstance(k, ast.Constant) and k.value in c.HOW_KEYS)
            if isinstance(x, ast.Assign):
                out.extend((where, t.slice.value, x.value) for t in x.targets if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value in c.HOW_KEYS)
            walk(x, ".".join([*([where] if where in classes else []), x.name]) if isinstance(x, ast.FunctionDef | ast.ClassDef) else where)
    for s in sources:
        tree = ast.parse(s)
        classes = {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
        walk(tree, "(module)")
    return out


def words_of(expression):
    """Its literal words, and those of a constant that is a part of it (round 27: NOTHING_BACK and the like)."""
    return " ".join(n.value if isinstance(n, ast.Constant) else str(getattr(sr, n.id, "")) for n in ast.walk(expression) if isinstance(n, ast.Constant) and type(n.value) is str or isinstance(n, ast.Name) and n.id.isupper())


def faults(sources):
    out, seen = [], {}
    for where, _, v in own_words(sources):
        if ast.unparse(v) not in ANSWERS and ast.unparse(v) not in NAMED:
            seen.setdefault(where, []).append(words_of(v))
    for where in sorted(set(seen) | set(MUST)):
        got, must = seen.get(where, []), MUST.get(where, [])
        if len(got) != len(must):
            out.append((where, "%d sentences, %d written down" % (len(got), len(must)), [x[:60] for x in got]))
        out += [(where, w, g[:200]) for g, m in zip(got, must) for w in m.split("|") if w not in g]
    return out


class OwnWords(unittest.TestCase):
    maxDiff = None
    SOURCES = [(GATE5 / (f + ".py")).read_text() for f in FILES]

    def test_each_says_what_it_must(self):
        self.assertEqual(faults(self.SOURCES), [])

    def test_no_name_without_use(self):
        used = {ast.unparse(v) for _, _, v in own_words(self.SOURCES)}
        self.assertEqual((set(NAMED) | ANSWERS) - used, set())

    def test_the_named_ones_say_something(self):
        import capacity_report
        import freeze_plan
        for name in NAMED:
            v = next(getattr(m, name.split("[")[0]) for m in (sr, freeze_plan, c, capacity_report) if hasattr(m, name.split("[")[0]))
            for text in v.values() if type(v) is dict else v if type(v) is tuple else (v,):
                self.assertGreater(len(text.split()), 5, name)
            for w in (NAMED[name] or "").split("|"):
                self.assertIn(w, str(v))

    def test_each_of_them_emptied_is_seen(self):
        """The reporter's attack, on every sentence and not only on his four."""
        n = 0
        for f, source in zip(FILES, self.SOURCES, strict=True):
            rows = [v for _, _, v in own_words([source]) if words_of(v) and ast.unparse(v) not in ANSWERS and ast.unparse(v) not in NAMED]
            others = [s for s in self.SOURCES if s is not source]
            lines = source.encode().split(b"\n")
            start = [0]
            for x in lines:
                start.append(start[-1] + len(x) + 1)
            for v in rows:
                a, b = start[v.lineno - 1] + v.col_offset, start[v.end_lineno - 1] + v.end_col_offset
                raw = source.encode()
                with self.subTest(file=f, line=v.lineno):
                    self.assertNotEqual(faults([(raw[:a] + b"''" + raw[b:]).decode(), *others]), [])
                n += 1
        self.assertGreater(n, 60)


if __name__ == "__main__":
    unittest.main()
