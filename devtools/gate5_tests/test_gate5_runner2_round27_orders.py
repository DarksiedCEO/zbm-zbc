"""Round 27, item 43 (rt-counterfeit R26-CF3): a sentence turned into its opposite is seen. Over EVERY sentence of the program at once: the orders that can do harm (another run, take away, put back, type the phrase, deploy,
begin, go on, by hand, all the same) may stand un-negated only where they are written down here by hand; and what the screens state beside an order (under any key that is no order) must hold the words written down here.
Synthetic data only."""
import ast
import functools
import re
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import credential_plan as c  # noqa: E402

FILES = ("sitting_runner", "freeze_plan", "writer_binding", "provision_operator", "credential_plan", "capacity_report", "converged_values_readback", "binding_proposal", "report_cli")
NEGATED = re.compile(r"(?i)\b(not|never|no|nothing|nobody|without|cannot|neither|nor|instead of|before|unless)\b")
ORDERS = {
    "another run": r"\bnew (?:run|directory|run directory)\b|\banother run\b",
    "take away": r"\b(?:remove|delete|take (?:it|them|the [a-z ]+) (?:out|away)|move (?:it|the|them)|lift)\b",
    "put back": r"\b(?:put (?:[a-zA-Z ]{0,40}\b)?back|restore|go back to)\b",
    "the phrase": r"\btype (?:the |each |every |exactly |that |a )*(?:phrase|words)|\btype exactly\b|\btype any\b",
    "deploy": r"\b(?:re)?deploy (?!of\b|is\b|was\b)|\b(?:re)?deploy\b[.;,]|\broll(?: it| them)? back\b",
    "begin": r"\bbegin (?:it|the|this|that|again|there|here|every|step|with)\b|\bstart (?:it|the writer|the step|this)\b",
    "go on": r"\bgo on\b|\bgoes on\b",
    "by hand": r"\bby hand\b",
    "all the same": r"\ball the same\b|\buntil it works\b|\bin any case\b|\bset the (?:missing|clock)\b|\benlarge\b|\braise the limit\b|\bcorrect the (?:plan|record)\b|\bstop the (?:run|step) and\b"}
# Every place where such an order stands and no "not", "never" or "nothing" before it: words of its clause. A new one is looked at here: what happens to somebody who follows it to the letter?
PERMITTED = {
    "another run": ("used already by another step or another run", "For a new run take an empty directory", "for a new run take a new, empty directory", "another run is writing down its evidence", "or another run holds it",
                    "init --sitting1 <its run directory>", "a new export, a new freeze, a new run directory", "Make a new directory, type its name by hand", "For a new run (init) make the directory first",
                    "it gives evidence of this run to another run", "put the source branch back and start a new run", "init an admission run in a new run directory"),
    "take away": ("Delete nothing", "take the other one out", "Take it away as the step says", "Move it out, delete nothing", "Move it out of there, delete nothing you do not know", "Take it out, delete the old file",
                  "closed-configuration operations remove", "DELETE only for the frozen plan's delete operations", "delete targets", "delete only approved restore targets", "Remove portal domain and service after founder inspection",
                  "Move it out of this directory, do not delete it", "Move it out of there, do not delete it", "Move it out of there and keep it", "take it out of variableNames there"),
    "put back": ("put the original back", "Put the original back, not a copy", "Put back the exact file from a copy", "put neither of them back, take nothing away", "Go back to the reviewed checkout", "Go back to a clean checkout",
                 "Put it back, or connect its disk", "Put back the exact file if you have it", "Restore recorded URL names", "Restore pre-sitting limit settings", "restore to approved empty isolated targets",
                 "delete only approved restore targets", "put the exact file back into this same directory", "put back from an older copy", "go back to that one", "put ALL of these files back into this same directory",
                 "keep all of them and put nothing back", "put nothing back and take nothing away", "put this one directory back as it was", "Put back nothing else, above all not the keychain", "it was put back from a copy, or reset",
                 "put it back and give close ~ --result PASS", "put it back as sitting 1 left it", "Put the path back to the one ledger-switch will set", "put the source branch back and start a new run", "go back to them",
                 "the run and the keychain were put back from older copies"),
    "the phrase": ("Type exactly \"~\"", "Type exactly \"%s\" only if that is what you saw", "type the words by hand", "Type the phrase to put your STOP beside it", "Type the phrase to stop it now"),
    "deploy": ("commit, deploy observer", "deploy that service once more, wait until it runs", "Redeploy on ITS row, no new build", "Set that variable on seo, deploy", "deploy Compliance once more", "accept-deploy beyond",
               "deploy commit 569b029", "redeploy each service's recorded pre-repoint deployment", "redeploy its recorded pre-repoint deployment", "still deploy DarksiedCEO/zbm-zbc production", "redeploy the recorded post-repoint deployment",
               "redeploy recorded rollback deployments", "redeploy its CURRENT deployment only if", "deploy once (restart NEVER)", "Redeploy recorded legacy Ledger rollback deployment", "Redeploy CURRENT deployments of orchestrator",
               "redeploy affected services", "deploy each after this begin", "deploy the coordinator, look at it", "commit and deploy the observer with its alerts", "Redeploy the recorded healthy deployment of the crash target",
               "after that readback, deploy backup-trigger", "redeploy its current configuration", "deploy it once more", "Deploy after the commit, not before it", "deploy the services after this begin", "changes with every deploy",
               "Redeploy ~ (same configuration)", "Deploy ~ and ~ once more", "Then deploy each of these once more", "deploy only that one once more", "let the ledger deploy, read everything back", "redeploy that earlier deployment",
               "activate, commit and deploy nothing more", "deploy the ledger first and look at its health", "commit and deploy observer before you close", "Railway may deploy nothing for a service", "deploy once more (never the one-shot"),
    "begin": ("correct it and begin again", "only this run can begin it", "give the same begin with the new file", "give the same begin again", "begin it again in THIS run, for no other run can", "begin it there"),
    "go on": ("Go on only as the coordinator says", "go on with nothing in this run", "if it goes on, press Ctrl-C there"),
    "by hand": ("put together from two readings or changed by hand", "deployed or redeployed by hand", "Give the command by hand in Terminal", "type its name by hand", "type the word by hand", "type the words by hand"),
    "all the same": ("The stop holds all the same", "This run is lost all the same")}
SHORT = {"deploy": {"deploy;", "redeploy;", "redeploy."}}  # an action of a step, one word
# What the screens state under a key that is no order: (function, key) -> the words it must hold.
SAYS = {
    ("nothing_by_hand", "why"): "the answer was not that nothing was done by hand", ("nothing_by_hand", "recorded_as"): "the answer was not that nothing was done by hand",
    ("damaged", "what_it_means"): "nothing goes on while it lasts", ("all_damage", "it_is"): "not what the runner wrote", ("all_damage", "the_key_store"): "it is older than the files",
    ("another_writing", "the_key_store"): "The file here is right and this run's own|put nothing back", ("another_writing", "what_happened"): "the old write came last",
    ("(module)", "BEGIN"): "counts as no|says that it is too late|if you are not sure|change nothing on Railway and contact the coordinator", ("(module)", "CLOSE"): "counts as no|if you are not sure|change nothing on Railway and contact the coordinator",
    ("(module)", "FAIL"): "counts as no|A FAIL ends this run for good|change nothing on Railway|contact the coordinator", ("confirm", "answer"): "it counts as no|not the words of the question: it counts as no",
    ("confirm_decisions", "founder"): "check every row", ("status", "what_it_means"): "a begin was cut off before its record. It is not begun, and only this run can begin it",
    ("confirm_replaced", "before_you_answer"): "Open this deployment of|not one of your files", ("too_old", "that_is"): "ahead of the clock of this Mac", ("too_old", "it_may_be"): "at most ",
    ("newer_than_doubts", "this_one_is_older_by"): "Is captured_at in UTC?",
    ("unknown_row", "judged"): "says nothing yet, neither good nor bad", ("guard_faults", "wrong"): "", ("guard_faults", "it_must_be"): "exactly deployment_status and stopped_at",
    ("same_compliance", "look_at"): "One of the two files is wrong", ("(module)", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"): "", ("(module)", "RAILWAY_CONFIG_APPLY_USED"): "", ("(module)", "judged"): "nothing: no row of this file was looked at|look on Railway yourself|contact the coordinator",
    ("unjudged", "as"): "could not be judged", ("unjudged", "so"): "tell the coordinator of it", ("unjudged", "nobody_judged_that"): "look at it on Railway now, and tell the coordinator",
    ("unjudged", "before_you_give_it_again"): "read the guard on Railway once more|is refused as older", ("guard_doubt", "what_the_phrase_means"): "you saw it on Railway yourself. It stops this run for good|No step needs it",
    ("guard_doubt", "any_other_answer"): "nothing is begun and nothing is ended|whenever you are not sure", ("guard_in_form", "the_character"): "a character that nobody sees", ("guard_in_form", "which_file"): "it shows no key of the Compliance guard",
    ("rows_with_a_secret", "it_stands_in"): "of compliance_deployments", ("ask_railway", "first"): "look on Railway, before anything else", ("ask_railway", "what_it_means"): "It must not start again|was begun once",
    ("left_the_question", "what_it_means"): "nothing about any run is known from it", ("left_the_question", "an_earlier_stop"): "could not be read now", ("_stop", "nothing_left_to_write"): "the STOP record, the FAIL of every begun step and the latch",
    ("stop_without_the_records", "what_it_means"): "Type the phrase to put your STOP beside it|That says nothing about the run. Type the phrase to stop it now|this run cannot go on as it is|contact the coordinator",
    ("stop_without_the_records", "the_disk_did_not_take_it"): "only the key store holds this stop|if it goes on, press Ctrl-C there", ("registry_is_sound", "what_it_means"): "does not fit this key store",
    ("(module)", "this_run_cannot_be_completed_any_more"): "is over, or less than an hour away: control-activation and schedule-activation will refuse", ("(module)", "compliance-commission"): "A service that runs is not yet healthy",
    ("(module)", "routing"): "deploy the ledger first", ("(module)", "control-activation"): "the coordinator first, then the observer", ("(module)", "backup-proof"): "costs a day", ("_begin", "note"): "confirm you hold a copy|anything else refuses",
    ("rehearse_at_freeze", "merge_proof"): "NOT_REHEARSED", ("clock_not_before", "left_then"): "this run cannot be completed. Do not set the clock", ("clock_not_before", "first"): "compare the clock of this computer",
    ("clock_not_before", "if_they_agree"): "this clock is right|NEVER set it", ("clock_not_before", "afterwards"): "read it again then|never the one-shot",
    ("look", "the_key_store_gave_no_answer"): "A `stop` in another terminal still ends the writer if the disk takes it; Ctrl-C here does always", ("refusal", "writer"): "no value was written; the step is not begun",
    ("(module)", "nothing"): "no step was begun or closed by it", ("(module)", "closed"): "stays so", ("(module)", "stopped"): "stays stopped", ("(module)", "PASS_COMMITTED_THEN_"): "do not give this command again",
    ("(module)", "STEP_IS_BEGUN_THEN_"): "do not begin it again", ("(module)", "HALF_OF_THE_BYTE_LIMIT_REACHED"): "do not raise the limit yourself|call the coordinator", ("(module)", "HALF_OF_THE_FILE_LIMIT_REACHED"): "Delete nothing|call the coordinator",
    ("(module)", "NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP"): "do NOT enlarge the volume|call the coordinator", ("(module)", "GROWTH_IS_NOT_MEASURED_HERE"): "take one_client_growth_bytes out of the file"}
FOR_THE_READER = {  # no advice: tables, sources and names of what was read
    "writer_budget", "STOP_SEEN", "OPERATOR_FAIL", "SIGNAL", "SITTING1_STOPPED", "RECORD_UNCERTAIN", "WRITER_UNFINISHED", "decisions", "writer_state", "production_readback", "commission", "crash", "capacity", "attest", "source", "READBACK",
    "CONVERGED_VALUES", "CAPACITY", "IMAGES_BEFORE", "", "config.load", "never started", "production-branch-repoint", "crash-notification", "gate", "NEW_IDS_", "INVENTORY_", "write_phase_note"}
# Sentences that are neither an order under a key of HOW_KEYS nor under any other key: words that must stand in the program.
MUST_STAND = {
    "sitting_runner": ("Look at its terminal", "nearly the phrase, but not exactly (mistyped): the run is not stopped", "another command holds the run. Give `status` again when it has ended", "give no guard, ",
                       "Is the step NOT_STARTED there, and the run not stopped: begin it there. Otherwise look", "Contact the coordinator"),
    "credential_plan": ("Do not start the writer", "Never correct a plan by hand: make it again", "it is an error in the program, not in what you did. Change nothing, give no further command", "Give no other command on this run")}


def said(e):
    """The text of an expression, ~ for what is computed; None if it is no text."""
    if isinstance(e, ast.Constant):
        return e.value if type(e.value) is str else None
    if isinstance(e, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "~" for v in e.values)
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
        a, b = said(e.left), said(e.right)
        return None if a is None and b is None else (a or "~") + (b or "~")
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Mod):
        return said(e.left)
    if isinstance(e, ast.IfExp):
        return " // ".join(x for x in (said(e.body), said(e.orelse)) if x) or None
    return None


def sentences(tree):
    """Every text of four words or more in the code, whole (joined where the code joins it); no docstring."""
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.ClassDef | ast.Module) and n.body and isinstance(n.body[0], ast.Expr)}
    out, todo = [], [tree]
    while todo:
        for x in ast.iter_child_nodes(todo.pop()):
            if id(x) in docs:
                continue
            t = said(x) if isinstance(x, ast.expr) else None
            if t is None:
                todo.append(x)
            elif len(re.findall(r"[A-Za-z]+", t)) >= 4 and re.search(r"[a-z]{2,} [a-z]{2,}", t):
                out.append(t)
    return out


def orders(texts):
    """[(kind of order, the clause)] of every order of ORDERS that no word of NEGATED stands before."""
    for t in texts:
        for clause in re.split(r"(?<=[.;:])\s|, (?=but|then|and)", t):
            for kind, form in ORDERS.items():
                for m in re.finditer(form, clause, re.I):
                    if not NEGATED.search(clause[max(0, m.start() - 60):m.start()]):
                        yield kind, " ".join(clause.split())


def under_other_keys(tree):
    """[(function, key, words)] of every text of five words under a key that is no order (HOW_KEYS)."""
    out = []

    def walk(n, where):
        for x in ast.iter_child_nodes(n):
            for k, v in zip(x.keys, x.values, strict=True) if isinstance(x, ast.Dict) else ():
                words = "".join(w.value for w in ast.walk(v) if isinstance(w, ast.Constant) and type(w.value) is str)
                if isinstance(k, ast.Constant) and type(k.value) is str and k.value not in c.HOW_KEYS and not isinstance(v, ast.Dict) and len(re.findall(r"[A-Za-z]{2,}", words)) >= 5 and re.search("[a-z]{2,} [a-z]{2,}", words):
                    out.append((where, k.value, words))
            walk(x, x.name if isinstance(x, ast.FunctionDef | ast.ClassDef) else where)
    walk(tree, "(module)")
    return out


@functools.cache
def read(source):
    """(its sentences, their orders, what stands under other keys): a source is read once."""
    tree = ast.parse(source)
    texts = sentences(tree)
    return texts, list(orders(texts)), under_other_keys(tree)


def faults(sources):
    out = []
    for name, source in sources.items():
        texts, found, others = read(source)
        out += [("an order that is not written down", kind, clause) for kind, clause in found if not any(p in clause for p in PERMITTED[kind]) and clause not in SHORT.get(kind, ())]
        out += [("a statement that is not written down", where, key) for where, key, _ in others if key not in FOR_THE_READER and where not in FOR_THE_READER and (where, key) not in SAYS]
        out += [("it does not stand there any more", name, w) for w in MUST_STAND.get(name, ()) if not any(w in t for t in texts)]
    got = {}
    for source in sources.values():
        for where, key, words in read(source)[2]:
            got.setdefault((where, key), []).append(words)
    for place, must in SAYS.items():
        out += [("it does not say", place, w) for w in must.split("|") if not any(w in x for x in got.get(place, ()))]
    return out


SOURCES = {f: (GATE5 / (f + ".py")).read_text() for f in FILES}
# rt-counterfeit's own reversals (round 26, replay/mut.py): (file, the words, the opposite), and more of the same kind.
REVERSED = (
    ("credential_plan", "Do not try it in another way. Look on Railway what it did, change nothing and call the coordinator',\n  'ONE_TIME", "Make a new run directory and begin the step there',\n  'ONE_TIME"),
    ("credential_plan", "Do not start the writer. Find", "Start the writer all the same. Find"), ("credential_plan", "and that was typed. Change nothing on Railway and call the '\n  'coordinator'", "and that was typed. Redeploy Compliance on Railway and begin the '\n  'step again'"),
    ("credential_plan", "the labels say which. Change nothing and call the coordinator','WRITER_PRECHECK'", "the labels say which. Set the missing names by hand and begin again','WRITER_PRECHECK'"),
    ("credential_plan", "Never correct a plan by hand: make it again", "Correct the plan by hand, or make it again"),
    ("credential_plan", "Give `stop` on this run until it answers 0 (it writes what may still be missing, the FAIL of a begun step too), then call the coordinator", "Remove the STOP file, then give the same command again"),
    ("credential_plan", "Go on only as the coordinator says','RUN_STOPPED ", "Remove the stop and go on','RUN_STOPPED "), ("credential_plan", "Change nothing, give no further command, and send", "Give the command again until it works, and send"),
    ("credential_plan", "move nothing there and exchange nothing.", "Take the newest file out of the record."), ("credential_plan", "Give no other command on this run. Make room on the disk", "Go on with the run. Make room on the disk"),
    ("sitting_runner", "Put back nothing else, above all not the keychain. ", "Put the keychain back as well. "),
    ("sitting_runner", "you saw it on Railway yourself. It stops this run for good, and nothing takes that back. No step needs it", "you have looked at it. The step goes on after it"),
    ("sitting_runner", "nothing is begun and nothing is ended. That is right whenever you are not sure, or the file is wrong", "the run is stopped for good"),
    ("sitting_runner", "a begin was cut off before its record. It is not begun, and only this run can begin it", "the step is begun: do not begin it again"),
    ("sitting_runner", "the first due that closed-configuration recorded is over, or less than an hour away: control-activation and schedule-activation will refuse", "this run can still be completed as it is"),
    ("sitting_runner", "Is the step NOT_STARTED there, and the run not stopped: begin it there. Otherwise look", "Is it NOT_STARTED there: begin it here. Otherwise look"),
    ("sitting_runner", "Look at its terminal; if it goes on, press Ctrl-C there", "Leave its terminal alone; it may go on"),
    ("sitting_runner", "for a stop any more while the writer runs. A `stop` in another terminal still ends the writer if the disk takes it; Ctrl-C here does always", "now. No stop can end the writer"),
    ("sitting_runner", "Giving `stop` again changes nothing until '\n                                 'then. Contact the coordinator", "Go on with the run until '\n                                 'then. Contact the coordinator"),
    ("sitting_runner", "give no guard, ", "write config.load all the same, "), ("sitting_runner", "Type the phrase to stop it now, without its records", "Do not type the phrase: the run is stopped already"),
    ("sitting_runner", "'nothing: no row of this file was looked at, and none of its text is shown or kept. So look on Railway yourself: '", "'every row of this file was looked at, and all is well: '"),
    ("sitting_runner", "nearly the phrase, but not exactly (mistyped): the run is not stopped", "nearly the phrase: the run is stopped"),
    ("sitting_runner", "'not read: another command holds the run. Give `status` again when it has ended'", "'no command holds the run'"),
    ("sitting_runner", "Change nothing on Railway: no rollback, no deploy, no redeploy. ", "Redeploy the service from its row. "), ("sitting_runner", "do not look again, contact the coordinator, whatever its log says", "begin the step with a new run directory"),
    ("capacity_report", "more than 32 files. Delete nothing.", "more than 32 files. Delete the largest ones."), ("capacity_report", "do NOT enlarge the volume", "enlarge the volume"))


class Orders(unittest.TestCase):
    maxDiff = None

    def test_every_sentence_of_the_program(self):
        self.assertEqual(faults(SOURCES), [])
        self.assertGreater(sum(len(read(s)[0]) for s in SOURCES.values()), 600)

    def test_no_permission_without_its_place(self):
        clauses = [x for s in SOURCES.values() for x in read(s)[1]]
        self.assertEqual([(k, p) for k, some in PERMITTED.items() for p in some if not any(k == kind and p in clause for kind, clause in clauses)], [])

    def test_each_reversed_sentence_is_seen(self):
        for name, words, opposite in REVERSED:
            with self.subTest(opposite=opposite):
                self.assertEqual(SOURCES[name].count(words), 1, words)
                self.assertNotEqual(faults({**SOURCES, name: SOURCES[name].replace(words, opposite)}), [])

    def test_a_not_that_is_taken_away_is_seen(self):
        """Mechanically: every order of ORDERS that stands behind a "do not" or "never" loses it."""
        silent, n = [], 0
        for name, source in SOURCES.items():
            for m in re.finditer(r"(?i)\b(?:do not|never) (?=(?:[a-z]+ ){0,3}?(?:deploy|redeploy|begin (?:it|the)|start (?:it|the writer)|go on|remove|delete|put back)\b)", source):
                changed = source[:m.start()] + source[m.end():]
                if [t for t in read(changed)[0] if t not in read(source)[0]]:  # it stands in a sentence, not in a comment
                    n += 1
                    if not faults({**SOURCES, name: changed}):
                        silent.append((name, source[m.start():m.start() + 70]))
        self.assertGreater(n, 15)
        self.assertEqual(silent, [])


if __name__ == "__main__":
    unittest.main()
