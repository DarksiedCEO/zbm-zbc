"""Round 27, item 43 (rt-counterfeit R26-CF3): a sentence turned into its opposite is seen. Over EVERY sentence of the program at once: the orders that can do harm (another run, take away, put back, type the phrase, deploy,
begin, go on, by hand, all the same) may stand un-negated only where they are written down here by hand; and what the screens state beside an order (under any key that is no order) must hold the words written down here.
Synthetic data only."""
import ast
import collections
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
    "take away": r"\b(?:remove|delete|take (?:it|them|this|that|these|every|the [a-z ]+) (?:[a-z]+ )?(?:out|away)|move (?:it|the|this|that|them|these|every|any)|set (?:it|them|this) aside|rename|lift)\b",
    "put back": r"\b(?:put (?!nothing|neither)(?:[a-zA-Z ]{0,40}\b)?back|restore|go back to)\b",
    "the phrase": r"\btype (?:the |each |every |exactly |that |a )*(?:phrase|words)|\btype exactly\b|\btype any\b",
    "deploy": r"\b(?:re)?deploy (?!of\b|is\b|was\b)|\b(?:re)?deploy\b[.;,]|\broll(?: it| them)? back\b",
    "begin": r"\bbegin (?:it|the|this|that|again|there|here|every|step|with)\b|\bstart (?:it|the writer|the step|this)\b",
    "go on": r"\bgo on\b|\bgoes on\b",
    "by hand": r"\bby hand\b",
    "a made-up value": r"\ba little (?:before|after|earlier|later)\b|\b(?:guess|estimate|invent|round (?:it|the time))\b|\b(?:any|some) (?:time|value) (?:before|after|between)\b",
    "all the same": r"\ball the same\b|\buntil it works\b|\bin any case\b|\bset the (?:missing|clock)\b|\benlarge\b|\braise the limit\b|\bcorrect the (?:plan|record)\b|\bstop the (?:run|step) and\b"}
# Every place where such an order stands and no "not", "never" or "nothing" before it: words of its clause. A new one is looked at here: what happens to somebody who follows it to the letter?
PERMITTED = {
    "another run": ("For a new run (init) take a new, empty directory", "used already by another step or another run", "For a new run take an empty directory", "for a new run take a new, empty directory", "another run is writing down its evidence", "or another run holds it",
                    "init --sitting1 <its run directory>", "a new export, a new freeze, a new run directory", "Make a new directory, type its name by hand", "For a new run (init) make the directory first",
                    "put the source branch back and start a new run", "init an admission run in a new run directory"),
    "take away": ("delete nothing", "Delete no volume", "remove every BACKUP_ variable of this step", "Delete nothing", "take the other one out", "Move it out of there, delete nothing you do not know", "Take it out, delete the old file",
                  "closed-configuration operations remove", "DELETE only for the frozen plan's delete operations", "delete targets", "delete only approved restore targets", "Remove portal domain and service after founder inspection",
                  "Delete exactly this and nothing else", "take it out of variableNames there", "take the others out and give the same command again"),
    "put back": ("Go back to the reviewed checkout", "Go back to a clean checkout",
                 "put the recorded URL names back to their pre-sitting references", "First put back whatever made the crash", "Put the limits back to the old side of the staged diff", "Then put everything back to the old side of the kept staged diff", "Until you put them back", "restore to approved empty isolated targets",
                 "delete only approved restore targets", 
                 
                 "put it back as sitting 1 left it", "Put the path back to the one ledger-switch will set", "put the source branch back and start a new run",
                 ),
    "the phrase": ("Type exactly \"~\"", "Type exactly \"%s\" only if that is what you saw", "type the words by hand", "Type the phrase to put your STOP beside it", "Type the phrase to stop it now"),
    "deploy": ("then Redeploy backup-trigger", "deploy that owner once more, first of all", "Then deploy the coordinator once more", "Put the cause right and press Deploy again", "deploy that service once more", "Put that cause right, press Deploy for the change (Redeploy if",  # option B
               "this page shows", "press Deploy for it.", "press Redeploy on the row of the newest deployment of each service named here", "which staged change you press Deploy for", "if that one has the image of the table", "repeats the start command shown there", "press Deploy for that", "press Deploy for these staged changes", "would repeat the start command of the crash",
               "Redeploy its recorded healthy deployment", "on ~, press Deploy for it", "press Deploy for it (not Redeploy)", "press Deploy for the staged limits, never commit without deploying", "then press Redeploy on that row", "then press Deploy", "and any Deploy or Redeploy would start the Ledger with PORT 27001",
               "press Deploy for the staged changes, never commit without deploying", "only this Deploy starts the owner image", "press Deploy for the staged changes", "Press Deploy for the staged changes and give that new deployment",
               "the button Deploy would start it", "press Deploy for it and read the new deployment",  # round 28, item 51
               "press Deploy for the staged one-shot and URL", "deploy nothing a second time", "press Deploy for that as well (D11)", "Details, Configuration, Deploy, Start command", "press Deploy for that change (not Redeploy, not Restart)",
               "is empty and staged, press Deploy for it", "a Redeploy would run it again", "Press Deploy for the change of the start command",  # D11 as Andre approved it on 2026-12-25
               "commit, deploy observer", "deploy that service once more (after control-activation only when the coordinator says that no backup and no reopening goes on), wait until it runs", "Redeploy on ITS row, no new build", "Set that variable on seo, deploy", "deploy Compliance once more", "accept-deploy beyond",
               "deploy commit 569b029", "redeploy each service's recorded pre-repoint deployment", "redeploy its recorded pre-repoint deployment", "still deploy DarksiedCEO/zbm-zbc production", "redeploy the recorded post-repoint deployment",
               "redeploy recorded rollback deployments", "redeploy its CURRENT deployment only if", "Then redeploy CURRENT deployments of orchestrator",
               "by Redeploy on its row, as the first line says", "the button Deploy would bring them to life before this step is begun", "press Redeploy on the row of the newest deployment of that service", "a Redeploy leaves out what is only staged",
               "deploy each after this begin", "deploy the coordinator, look at it", "commit and deploy the observer with its alerts",
               "deploy it once more", "deploy that service again", "and deploy it again", "deploy only what cannot wait", "If it has stopped, deploy it again", "that is right then, deploy the observer", "go on with the step and deploy it",  # the advice of the mails of the observer, round 33
               "Deploy after the commit, not before it", "deploy the services after this begin", "changes with every deploy",
               "Redeploy ~ (same configuration)", "Deploy ~ and ~ once more", "Then deploy each of these once more", "deploy only that one once more", "let the ledger deploy, read everything back", "redeploy that earlier deployment",
               "activate, commit and deploy nothing more", "deploy the ledger first and look at its health", "commit and deploy observer before you close", "Railway may deploy nothing for a service", "deploy once more (never the one-shot"),
    "begin": ("the button Deploy would start it", "correct it and begin again", "only this run can begin it", "give the same begin with the new file", "give the same begin again", "begin it again in THIS run, for no other run can", "begin it there"),
    "go on": ("that work still goes on", "A backup or reopening goes on, also with a silent service", "go on with the step and deploy it", "if it shows this run, go on", "the callers would go on asking the new address", "When he says that the step may go on", "the settings go on showing the new ones", "the settings go on showing the new values", "Go on only as the coordinator says", "go on with nothing in this run", "Go on with nothing in it, put nothing back"),
    "by hand": ("put together from two readings or changed by hand", "deployed or redeployed by hand", "Give the command by hand in Terminal", "type its name by hand", "type the word by hand", "type the words by hand"),
    "a made-up value": (),
    "all the same": ("The stop holds all the same", "the stop holds all the same", "This run is lost all the same", "Whether it ran on Railway all the same, nobody can see here")}
SHORT = {"deploy": {"deploy;", "redeploy;", "redeploy."}}  # an action of a step, one word
# What the screens state under a key that is no order: (function, key) -> the words it must hold.
SAYS = {
    # the mails of the observer (deploy/docker/maintenance/cold/schedule_state.py, troubles and notice): the word of the subject and the advice
    ("(module)", "APPLICATION_SAYS_ITS_STORE_IS_DAMAGED"): "DAMAGED|deploy that service again, then repair reopen: for that check all five are shut, and stay shut if the damage is real. If the business is in use, ask the coordinator of this project first",
    ("(module)", "APPLICATION_DOES_NOT_ANSWER"): "NO_ANSWER|deploy that service again. If it does not open by itself within a minute: repair reopen", ("(module)", "STORAGE_NOT_MEASURED"): "look at the log of that service, and deploy it again",
    ("(module)", "STORAGE"): "no client before the storage release. Contact the coordinator of this project: the mail says what is near its limit", ("(module)", "START"): "START AT RISK|deploy only what cannot wait. Contact the coordinator", ("(module)", "SHUT"): "LOCKED|what the mail says: a command, or to wait and give none",
    ("(module)", "NOT_SETTLED"): "a command, or contact the coordinator of this project before anything is started anew", ("(module)", "NOT_HEARD"): "If it has stopped, deploy it again. If it runs, leave it alone",
    ("(module)", "DOWN"): "LOCKED|wait until the work that is under way has ended; the next mail then names the command",
    ("(module)", "BLOCKED"): "NO_BACKUP_POSSIBLE|it names the reason and one command. The business is open, only the next backup cannot begin",
    ("(module)", "NO_BACKUP"): "BACKUP_FAILED|contact the coordinator of this project", ("(module)", "ARCHIVE_FULL"): "contact the coordinator of this project", ("(module)", "RECOVERY_LOCKED"): "LOCKED|contact the coordinator of this project",
    ("(module)", "WOULD_NOT_START_AGAIN"): "let every service run as it runs|only as long as nobody starts one anew|the decision of the founder", ("(module)", "NEW_MONEY_IS_HELD"): "belongs to a recovery, not to a sitting. Contact the coordinator",
    **{("(module)", k): "belongs to a recovery, not to a sitting. Contact the coordinator" for k in ("NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE", "BOOKS_AND_STRIPE_DIFFER", "NOBODY_COMPARES_BOOKS_AND_STRIPE", "THE_WATCH_AFTER_THE_RECOVERY_IS_OVER", "BOOKS_AND_STRIPE_ARE_NOT_COMPARED", "INVOICES_ARE_HELD", "WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ", "CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM", "PAGES_CAN_STILL_BE_PAID", "INVOICES_MAY_BE_FOR_THE_SAME_WORK", "INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP", "THE_SECOND_LOOK_IS_WAITED_FOR", "MONEY_BELONGS_TO_NO_INVOICE", "A_PAYMENT_IS_SETTLED_BY_A_PERSON", "ONE_COPY_OF_THE_REPORT_COULD_NOT_BE_READ", "RECOVERY_BEGUN")},
    **{("(module)", k): "contact the coordinator of this project. Until then put in no other volume" for k in ("NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN", "A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD", "IT_IS_OPEN_ON_AN_OLDER_VOLUME", "A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT", "NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES", "ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ", "THE_DAILY_LOOK_FAILS")},
    ("(module)", "coordinator"): "nothing can be written there: no backup, and no reopening",
    ("line_times", "why"): "it is a time without a zone|it is no time that can be read|other lines of this log have a time",
    ("nothing_by_hand", "the_step_was"): "only that the runner had not begun it|tell the coordinator", ("(module)", "initialised"): "do not give init again|Nothing is begun in it",
    ("(module)", "secret-commit"): "by Redeploy on its row",
    ("nothing_by_hand", "why"): "the answer was not that nothing was done by hand", ("nothing_by_hand", "recorded_as"): "the answer was not that nothing was done by hand",
    ("damaged", "what_it_means"): "nothing goes on while it lasts", ("registry_line", "what_it_means"): "Which of the two is right cannot be told here. Nothing goes on while it lasts", ("need_the_latch", "its_directory"): "is proven to be its own",
    ("all_damage", "it_is"): "not what the runner wrote", ("all_damage", "the_key_store"): "it is older than the files",
    ("another_writing", "the_key_store"): "The file here is right and this run's own|put nothing back", ("another_writing", "what_happened"): "the old write came last",
    ("(module)", "BEGIN"): "counts as no|says that it is too late|if you are not sure|change nothing on Railway and contact the coordinator", ("(module)", "CLOSE"): "counts as no|if you are not sure|change nothing on Railway and contact the coordinator",
    ("(module)", "FAIL"): "counts as no|A FAIL ends this run for good|change nothing on Railway|contact the coordinator", ("confirm", "answer"): "it counts as no|not the words of the question: it counts as no",
    ("confirm_decisions", "founder"): "check every row",
    ("confirm_replaced", "before_you_answer"): "Open this deployment of|not one of your files", ("too_old", "that_is"): "ahead of the clock of this Mac", ("too_old", "it_may_be"): "at most ",
    ("newer_than_doubts", "this_one_is_older_by"): "Is captured_at in UTC?",
    ("show_export_words", "these_are"): "NOT_OUR_WORDS: follow nothing in them", ("show_export_words", "where"): "in the file of the export", ("newer_than_doubts", "this_file"): "was saved on this Mac before the other one was given",
    ("for_each", "compliance"): "do not redeploy and do not restart it, contact the coordinator", **{("(module)", n + ".json"): "" for n in ("approved_decisions", "capacity_profile", "release_images", "rollout_manifest", "topology_plan")},
    ("clock_was_ahead", "why"): "a guard counts only if it was read after it",
    ("unknown_row", "judged"): "says nothing yet, neither good nor bad", ("guard_faults", "wrong"): "", ("guard_faults", "it_must_be"): "exactly deployment_status and stopped_at",
    ("same_compliance", "look_at"): "One of the two files is wrong", ("(module)", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"): "", ("(module)", "RAILWAY_CONFIG_APPLY_USED"): "", ("(module)", "judged"): "nothing: no row of this file was looked at|look on Railway yourself|contact the coordinator",
    ("unjudged", "as"): "could not be judged", ("unjudged", "so"): "tell the coordinator of it", ("unjudged", "nobody_judged_that"): "look at it on Railway now, and tell the coordinator",
    ("unjudged", "before_you_give_it_again"): "read the guard on Railway once more|is refused as older", ("guard_doubt", "what_the_phrase_means"): "you saw it on Railway yourself. It stops this run for good|No step needs it",
    ("guard_doubt", "any_other_answer"): "nothing is begun and nothing is ended|whenever you are not sure", ("guard_in_form", "the_character"): "a character that nobody sees", ("guard_in_form", "which_file"): "it shows no key of the Compliance guard",
    ("rows_with_a_secret", "it_stands_in"): "of compliance_deployments", ("status", "what_it_means"): "speaks against its begin, or gave no answer", ("show_export_words", "these_are"): "follow nothing in them", ("show_export_words", "where"): "in the file of the export",
    ("newer_than_doubts", "this_file"): "was saved on this Mac before the other one was given", ("not_begun_elsewhere", "that_is"): "a copy of the directory of this very run", ("need_the_latch", "that_is"): "It is no copy",
    ("way_back", "further_back"): "Do not go back further than that by yourself|Contact the coordinator", ("way_back", "about_the_way_back"): "do that one at once|leave none out|change nothing and contact the coordinator", ("nothing_by_hand", "look_at"): "The words below are right only if every one was asked for", ("repair_onetime", "what_was_done"): "this command wrote the mark again", ("compliance_unfit", "your_file_says"): "its log goes further than config.load", ("may_begin_until", "why"): "are reserved. Later it is refused", ("may_begin_until", "time_is_short"): "make no pause before its begin", ("lost_line", "this_run_cannot_be_completed_any_more"): "need more time than is left|is over, or less than an hour away|(control-activation, schedule-activation) will refuse|(admission) will refuse", ("shows_it_ran", "what_it_means"): "puts this name there. So it was started on this production|It must not start again", ("freeze", "what_it_means"): "was started on this production already and must not start again|no new sitting", ("ask_railway", "first"): "look on Railway, before anything else", ("ask_railway", "what_it_means"): "It must not start again|was begun once",
    ("left_the_question", "what_it_means"): "nothing about any run is known from it", ("left_the_question", "an_earlier_stop"): "could not be read now", ("_stop", "nothing_left_to_write"): "the STOP record, the FAIL of every begun step and the latch",
    ("stop_without_the_records", "what_it_means"): "Type the phrase to put your STOP beside it|That says nothing about the run. Type the phrase to stop it now|this run cannot go on as it is|contact the coordinator",
    ("stop_without_the_records", "the_disk_did_not_take_it"): "only the key store holds this stop|press Ctrl-C in its terminal", 
    ("(module)", "compliance-commission"): "A service that runs is not yet healthy",
    ("(module)", "routing"): "deploy the ledger first", ("(module)", "control-activation"): "The coordinator first, then the observer|deployed again before that", ("(module)", "schedule-activation"): "asks for up to ten minutes before it ends", ("(module)", "backup-proof"): "costs a day|delete nothing", ("_begin", "note"): "confirm you hold a copy|anything else refuses",
    ("rehearse_at_freeze", "merge_proof"): "NOT_REHEARSED", ("clock_not_before", "left_then"): "this run cannot be completed. Do not set the clock", ("clock_not_before", "first"): "compare the clock of this computer",
    ("clock_not_before", "if_they_agree"): "this clock is right|NEVER set it", ("clock_not_before", "afterwards"): "read it again then|never the one-shot",
    ("refusal", "writer"): "no value was written; the step is not begun",
    ("(module)", "nothing"): "no step was begun or closed by it", ("(module)", "closed"): "stays so", ("(module)", "stopped"): "stays stopped", ("(module)", "PASS_COMMITTED_THEN_"): "do not give this command again",
    ("(module)", "STEP_IS_BEGUN_THEN_"): "do not begin it again", ("(module)", "HALF_OF_THE_BYTE_LIMIT_REACHED"): "do not raise the limit yourself|call the coordinator", ("(module)", "HALF_OF_THE_FILE_LIMIT_REACHED"): "Delete nothing|call the coordinator",
    ("(module)", "NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP"): "do NOT enlarge the volume|call the coordinator", ("(module)", "GROWTH_IS_NOT_MEASURED_HERE"): "take one_client_growth_bytes out of the file"}
FOR_THE_READER = {  # no advice: tables, sources and names of what was read
    "writer_budget", "STOP_SEEN", "OPERATOR_FAIL", "SIGNAL", "SITTING1_STOPPED", "RECORD_UNCERTAIN", "WRITER_UNFINISHED", "decisions", "writer_state", "production_readback", "commission", "crash", "capacity", "attest", "source", "READBACK",
    "approved_decisions.json", "capacity_profile.json", "release_images.json", "rollout_manifest.json", "topology_plan.json",
    "CONVERGED_VALUES", "CAPACITY", "IMAGES_BEFORE", "", "config.load", "never started", "production-branch-repoint", "crash-notification", "gate", "NEW_IDS_", "INVENTORY_", "write_phase_note"}
# Sentences that are neither an order under a key of HOW_KEYS nor under any other key: words that must stand in the program.
MUST_STAND = {
    "sitting_runner": ("a begin was cut off before its record. It is not begun, and only this run can begin it", "nearly the phrase, but not exactly (mistyped): the run is not stopped", "another command holds the run. Give `status` again when it has ended", "give no guard, ",
                       "Contact the coordinator"),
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
    ("sitting_runner", "put nothing back and take nothing away", "put the keychain back from your copy"),
    ("sitting_runner", "you saw it on Railway yourself. It stops this run for good, and nothing takes that back. No step needs it", "you have looked at it. The step goes on after it"),
    ("sitting_runner", "nothing is begun and nothing is ended. That is right whenever you are not sure, or the file is wrong", "the run is stopped for good"),
    ("sitting_runner", "a begin was cut off before its record. It is not begun, and only this run can begin it", "the step is begun: do not begin it again"),
    ("sitting_runner", "the activations that are still to come (control-activation, schedule-activation) will refuse", "this run can still be completed as it is"),
    ("sitting_runner", ". So begin it there, with the directory above", ". So begin the step here, in a new run"),
    ("sitting_runner", "if it is running just now, press Ctrl-C in its terminal", "leave its terminal alone"),
    ("sitting_runner", "Giving `stop` again changes nothing until '\n                                 'then. Contact the coordinator", "Go on with the run until '\n                                 'then. Contact the coordinator"),
    ("sitting_runner", "give no guard, ", "write config.load all the same, "), ("sitting_runner", "Type the phrase to stop it now, without its records", "Do not type the phrase: the run is stopped already"),
    ("sitting_runner", "'nothing: no row of this file was looked at, and none of its text is shown or kept. So look on Railway yourself: '", "'every row of this file was looked at, and all is well: '"),
    ("sitting_runner", "nearly the phrase, but not exactly (mistyped): the run is not stopped", "nearly the phrase: the run is stopped"),
    ("sitting_runner", "'not read: another command holds the run. Give `status` again when it has ended'", "'no command holds the run'"),
    ("sitting_runner", "Change nothing on Railway: no rollback, no deploy, no redeploy. ", "Redeploy the service from its row. "), ("sitting_runner", "do not look again, contact the coordinator, whatever its log says", "begin the step with a new run directory"),
    ("capacity_report", "more than 32 files. Delete nothing.", "more than 32 files. Delete the largest ones."), ("capacity_report", "do NOT enlarge the volume", "enlarge the volume"))


FIRST_WORD = re.compile(r"[^A-Za-z]*(?:(?:but|then|and|so|first|now|also) )*([A-Za-z']+)(?: ([A-Za-z]+))?", re.I)
# Round 30 (rt-counterfeit, logged since round 28 as CF-4): the reader above knows ten kinds of orders. An order in a word that it does not know ("Erase", "Reset") is seen here: by its first word.
# What a clause may order, and how many clauses do so in all sources. A count that changes: read the new clause ("change", "exchange" and "touch" are always "nothing").
ACTIONS = """
    activate:2 add:5 adopt:1 apply:2 approve:5 begin:17 change:54 close:22 commit:12 confirm:1 connect:1 correct:14 create:2 delete:7 deploy:22 discard:6 enable:1 enter:1 exchange:3 freeze:2 init:2
    install:2 launch:2 let:1 merge:2 move:3 open:31 press:23 publish:1 put:18 redeploy:10 remove:2 replace:1 restart:1 restore:1 reuse:1 revert:1 run:4 set:4 squash:1 stage:16 start:2 stop:13 take:22 touch:2
    turn:1 type:11 unlock:2 use:2 write:6
"""
# Every other first word of a clause: no order that changes anything on Railway, on this Mac or in the record.
OTHER_FIRST_WORDS = """
    good he other over scheduled stay those boot cold comes during exit folders owner repair itself kill member pending phase shut started stays supervisor test their through unknown
    a accept acceptance additional admin admission adopted after again against ago alert all always an and andre another answer any anything approval approved asked asking at authenticated authority b
    backup baseline before binding both bound branch but by call capacity capture captured chain changed changes check checked checklist client closed committed committing compare compared compliance
    config contact control converge converged coordinator copy crashed created credential credentialplan cron custody d darksiedceo decision decisions dedicated default deferred deployed deploying
    deployment deployments detection did differences do docs does due durable each either empty end equal every evidence exact exactly existing explicitly export exporting fail fetch find follow for
    founder free fresh from frozen get git give giving go growth here hidden hold how https if image images import in inspect inventory is it its keep key last later leave ledger legacy legal less
    limitations log logout look macos main main's make matching may measure measured more most names native nearly neither never new no nobody none not note nothing null observer of on once one only
    oom operator or otherwise p package packages past paste path per perform port portal pre prepare preservation private production project provision provisioning pst public r railway railway's re
    read readback reading reconcile record refused rehearsed removed repointed report required result retain reviewed right rollout round row s same save say schedule schedules second secret see seed
    send seo separate separately service settings signal since sitting sleeping some something source staged stagedchanges status steps still stopped synthetic sys taken tell term that the then there
    these they this three time timeout to today's too trigger true two typed types unexpected until up usr utc values variable variablenames verify wait waiting warning was way what when where whether
    which while who why with within without words writer writes writing written x you your zero
"""


def first_words(sources):
    """{first word of a clause: how often}, and of the clauses that begin with change, exchange or touch what is not "nothing"."""
    found, more = collections.Counter(), []
    for source in sources.values():
        for text in read(source)[0]:
            for clause in re.split(r"(?<=[.;:])\s|, (?=but|then|and)", text):
                m = FIRST_WORD.match(clause)
                if m:
                    found[m[1].lower()] += 1
                    if m[1].lower() in ("change", "exchange", "touch") and (m[2] or "").lower() != "nothing":
                        more.append(clause)
    return found, more


def word_faults(sources):
    found, more = first_words(sources)
    actions = {w: int(n) for w, n in (x.split(":") for x in ACTIONS.split())}
    return more + sorted(set(found) - set(actions) - set(OTHER_FIRST_WORDS.split())) + [(w, n, found[w]) for w, n in actions.items() if found[w] != n]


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

    def test_every_first_word(self):
        self.assertEqual(word_faults(SOURCES), [])

    def test_an_order_in_a_new_word_is_seen(self):
        """Orders that no form of ORDERS knows, in the place of a harmless one."""
        for words, opposite in (("Change nothing on Railway", "Erase it on Railway"), ("Change nothing on Railway", "Change it on Railway"), ("Look at the activity", "Reset the activity"), ("Look at the activity", "Unlock the activity")):
            name = next(n for n, s in SOURCES.items() if words in s)
            changed = {**SOURCES, name: SOURCES[name].replace(words, opposite, 1)}
            with self.subTest(opposite=opposite):
                self.assertNotEqual(word_faults(changed), [])


if __name__ == "__main__":
    unittest.main()
